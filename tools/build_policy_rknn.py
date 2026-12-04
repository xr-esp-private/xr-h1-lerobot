"""ONNX→RKNN 转换构建工具（T03）。

按 docs/agent-tasks/onboard-rk3576-npu/plan.md 5.4/9.2：
- 分支1 full非INT8图：do_quantization=False，编译后报告实际精度/算子落点，
  不把"未量化"当作"全图FP32 NPU"；
- 源SEALED模型绝不写入：先把checkpoint复制到独立build目录再操作；
- 两段执行：导出段用官方 H1 环境里的 torch/lerobot，转换段需 rknn-toolkit2
  (.venv-npu-convert)；同一工具按可导入性自动完成已具备的段，未具备的段
  明确提示用哪个解释器重跑；
- 每次输出目录必须不存在，拒绝覆盖；全部日志落盘；--help无硬件副作用。
"""
import argparse
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from xr_lerobot.runtime_env import official_python  # noqa: E402


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def can_import(*names: str) -> bool:
    import importlib.util
    return all(importlib.util.find_spec(n) for n in names)


def stage_export(model_dir: Path, out: Path, log):
    """复制checkpoint到build目录并在副本上导出ONNX；源模型只读。"""
    checkpoint = model_dir / 'checkpoint' / 'policy'
    src = out / 'policy-src'
    src.mkdir(parents=True, exist_ok=False)
    for name in ('config.json', 'model.safetensors', 'policy_preprocessor.json',
                 'policy_postprocessor.json', 'policy_preprocessor_step_3_normalizer_processor.safetensors',
                 'policy_postprocessor_step_0_unnormalizer_processor.safetensors', 'split.json'):
        source = checkpoint / name
        if source.is_file():
            shutil.copy2(source, src / name)
            log(f'copied {name} ({source.stat().st_size} bytes)')
    result = subprocess.run(
        [str(official_python()), str(ROOT / 'tools/export_policy_onnx.py'), str(src), '--verify'],
        capture_output=True, text=True, cwd=ROOT)
    log(result.stdout)
    log(result.stderr)
    onnx = src / 'policy.onnx'
    if result.returncode != 0 or not onnx.is_file():
        raise SystemExit(f'ONNX导出失败(在build副本上执行，源未动): rc={result.returncode}')
    return onnx


def stage_convert(out: Path, target: str, precision: str, variant: str, log_file):
    import os

    from rknn.api import RKNN
    if variant == 'split':
        onnx = out / 'split' / 'split_backbone.onnx'
        artifact = out / 'split' / 'backbone.rknn'
    elif variant == 'core':
        onnx = out / 'split-core' / 'split_core.onnx'
        artifact = out / 'split-core' / 'core.rknn'
    else:
        onnx = out / 'policy-src' / 'policy.onnx'
        artifact = out / 'policy.rknn'
    if not onnx.is_file():
        raise SystemExit(f'缺少{onnx.name}：请先用官方 H1 环境运行导出段')
    # RKNN是C扩展，verbose输出直接写fd1/2；Python级redirect无效，须OS级dup2落盘
    saved_out, saved_err = os.dup(1), os.dup(2)
    log_name = artifact.parent / (artifact.stem + '-conversion.log')
    conv_log = log_name.open('w')
    os.dup2(conv_log.fileno(), 1)
    os.dup2(conv_log.fileno(), 2)
    try:
        rknn = RKNN(verbose=True)
        # ONNX内已含归一化(full: normalizer+mask；split: 图像mean/std折入骨干)——不得重复配置
        rknn.config(mean_values=None, std_values=None, target_platform=target)
        if rknn.load_onnx(model=str(onnx)) != 0:
            raise SystemExit('load_onnx失败')
        # 非INT8。do_quantization=False不代表全图FP32/全NPU，落点见日志
        if rknn.build(do_quantization=False) != 0:
            raise SystemExit('build失败(未量化图)')
        if rknn.export_rknn(str(artifact)) != 0:
            raise SystemExit('export_rknn失败')
        rknn.release()
    finally:
        os.dup2(saved_out, 1)
        os.dup2(saved_err, 2)
        os.close(saved_out)
        os.close(saved_err)
        conv_log.close()
        log_file.flush()
    return artifact


def main():
    ap = argparse.ArgumentParser(description='构建RKNN后端制品(独立build目录，源SEALED模型只读，无硬件副作用)')
    ap.add_argument('--model-dir', type=Path, required=True, help='含manifest.json的模型包根')
    ap.add_argument('--target', default='rk3576', help='目标平台(当前任务仅rk3576)')
    ap.add_argument('--precision', default='fp16', choices=('fp16', 'fp32'), help='full非INT8图的精度请求')
    ap.add_argument('--variant', default='full', choices=('full', 'split', 'core'),
                    help='full=全图；split=骨干NPU+Transformer CPU(需--dataset)')
    ap.add_argument('--dataset', type=Path, default=None, help='split等价自检用的lerobot数据根')
    ap.add_argument('--output', type=Path, required=True, help='build输出目录(必须不存在)')
    args = ap.parse_args()

    if args.target != 'rk3576':
        raise SystemExit('本任务仅支持rk3576；换芯片必须重新转换与验收')
    out = args.output
    resuming = False
    if out.exists():
        # 仅允许续跑本工具前一段留下的build目录：build.json在、ONNX哈希一致、尚无rknn制品
        prior = out / 'build.json'
        if not prior.is_file() or (out / 'policy.rknn').is_file():
            raise SystemExit(f'输出目录已存在，拒绝覆盖: {out}')
        meta_prior = json.loads(prior.read_text())
        if meta_prior.get('target_platform') != args.target or meta_prior.get('precision') != args.precision:
            raise SystemExit('已有build目录参数不一致，请换新目录')
        expected_rel = {'split': 'split/split_backbone.onnx', 'core': 'split-core/split_core.onnx'}.get(meta_prior.get('variant'), 'policy-src/policy.onnx')
        expected_onnx = out / expected_rel
        if not expected_onnx.is_file() or meta_prior.get('onnx_sha256') != sha256_file(expected_onnx):
            raise SystemExit('已有build目录的ONNX缺失或哈希变化，请换新目录重导出')
        resuming = True
    if not resuming:
        out.mkdir(parents=True)
    log_path = out / 'conversion.log'
    log_file = log_path.open('w')

    def log(msg):
        for line in str(msg).splitlines() or ['']:
            log_file.write(line + '\n')
        log_file.flush()

    model_manifest = json.loads((args.model_dir / 'manifest.json').read_text())
    meta = meta_prior if resuming else {'schema': 'onboard-npu-build/1',
            'source_model_id': model_manifest.get('episode_id'),
            'source_manifest_sha256': sha256_file(args.model_dir / 'manifest.json'),
            'target_platform': args.target, 'precision': args.precision, 'variant': args.variant,
            'branch': {'full': 'full_non_int8', 'split': 'split_backbone_npu_transformer_cpu',
                       'core': 'norm_cpu_transformer_npu'}[args.variant], 'host': f'{platform.system()}/{platform.machine()}',
            'python': sys.version.split()[0]}
    meta['resumed'] = resuming

    onnx_rel = {'split': 'split/split_backbone.onnx', 'core': 'split-core/split_core.onnx'}.get(args.variant, 'policy-src/policy.onnx')
    onnx_path = out / onnx_rel
    try:
        if not onnx_path.is_file():
            log('== stage export (torch+lerobot) ==')
            # 两变体都先复制checkpoint到build副本(full会顺带产出全图ONNX便于对照)——源SEALED零写入
            stage_export(args.model_dir, out, log)
            if args.variant in ('split', 'core'):
                if args.dataset is None:
                    raise SystemExit('split/core导出需要--dataset做真实样本等价自检')
                if args.variant == 'core':
                    core_dir = out / 'split-core'
                    result = subprocess.run(
                        [str(official_python()), str(ROOT / 'tools/export_policy_split_core.py'),
                         str(out / 'policy-src'), '--dataset', str(args.dataset),
                         '--output-dir', str(core_dir)], capture_output=True, text=True, cwd=ROOT)
                    log(result.stdout); log(result.stderr)
                    if result.returncode != 0 or not onnx_path.is_file():
                        raise SystemExit(f'core导出失败: rc={result.returncode}')
                    meta['core_exactness'] = json.loads((core_dir / 'split_core_manifest.json').read_text())['exactness']
                else:
                    split_dir = out / 'split'
                    result = subprocess.run(
                        [str(official_python()), str(ROOT / 'tools/export_policy_split.py'),
                         str(out / 'policy-src'), '--dataset', str(args.dataset),
                         '--output-dir', str(split_dir)], capture_output=True, text=True, cwd=ROOT)
                    log(result.stdout)
                    log(result.stderr)
                    if result.returncode != 0 or not onnx_path.is_file():
                        raise SystemExit(f'split导出失败: rc={result.returncode}')
                    meta['split_exactness'] = json.loads((split_dir / 'split_manifest.json').read_text())['exactness']
            elif not onnx_path.is_file():
                raise SystemExit('full导出未产出policy.onnx')
            meta['onnx_sha256'] = sha256_file(onnx_path)
            meta['onnx_size'] = onnx_path.stat().st_size
            if not can_import('rknn'):
                meta['stages_done'] = ['export']
                (out / 'build.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2))
                print(json.dumps({'phase': 'export-done', 'next': '用 .venv-npu-convert 重跑本命令完成转换段',
                                  'output': str(out)}, ensure_ascii=False))
                return
        if can_import('rknn'):
            log('== stage convert (rknn-toolkit2) ==')
            import rknn  # noqa: F401 记录SDK版本
            meta['rknn_toolkit_version'] = getattr(rknn, '__version__', 'unknown')
            artifact = stage_convert(out, args.target, args.precision, args.variant, log_file)
            meta['rknn_sha256'] = sha256_file(artifact)
            meta['rknn_size'] = artifact.stat().st_size
            meta['stages_done'] = ['export', 'convert']
            meta['note'] = 'do_quantization=False；算子实际精度/落点以conversion.log为准，不据此声称全图NPU'
            (out / 'build.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2))
            print(json.dumps({'phase': 'done', 'artifact': str(artifact),
                              'size': meta['rknn_size'], 'output': str(out)}, ensure_ascii=False))
        else:
            raise SystemExit('缺少rknn-toolkit2：请用 .venv-npu-convert/bin/python 重跑本命令')
    except SystemExit:
        raise
    except Exception:
        log(traceback.format_exc())
        raise SystemExit(f'构建异常，详见 {log_path}')
    finally:
        log_file.close()


if __name__ == '__main__':
    main()
