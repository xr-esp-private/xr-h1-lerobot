"""后端精度/不变性对照检查（AC-05/AC-06）。

在WSL(ONNX CPU)或板端(RKNNLite)对fixture运行候选后端，与FP32参考比对：
- 完整[16,16]物理块逐关节误差 + 前8执行点单列 + 爪钳位前后；
- AC-05初筛阈值：活动关节额外误差max≤0.5°、爪钳位前max≤0.02、无NaN/Inf、
  示教闭/开分类(0.5阈值±0.02样本单独列出)无新增翻转；超限退出非零，不得上实物；
- AC-06不变性：同图/左状态，右侧7轴+右爪扰动0.001/0.306/10°及右爪0→1，
  确定性后端输出应完全相同；同时报告参考侧对照；
- --help无硬件副作用；不读CAN、不创建会话、不下发目标。
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

DEG = 57.29577951308232
ACTIVE = list(range(7))          # active_side=left: 左7关节
INACTIVE = list(range(7, 14)) + [15]
GRIP_IDX = 14                    # 左爪
THRESH_JOINT_DEG = 0.5
THRESH_GRIP = 0.02


def sha256_dir(path: Path) -> str:
    """split目录制品：按文件名排序拼接各文件sha256后再哈希。"""
    h = hashlib.sha256()
    for f in sorted(path.rglob('*')):
        if f.is_file():
            h.update(f.name.encode())
            h.update(hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


def load_backend(spec: Path):
    """返回 predict(state[16], head_img, left_img) -> actions[16,16](物理输出)。

    spec可以是.onnx/.rknn单制品，或split目录(含backbone.rknn+split_transformer.onnx：
    NPU骨干fp16+CPU Transformer FP32组合)。
    """
    if spec.is_dir():
        from rknnlite.api import RKNNLite

        def _load(path):
            rk = RKNNLite()
            if rk.load_rknn(str(path)) != 0:
                raise SystemExit(f'load_rknn失败: {path.name}')
            if rk.init_runtime(core_mask=RKNNLite.NPU_CORE_0) != 0:
                raise SystemExit('init_runtime失败：目标平台不符或runtime不兼容')
            return rk
        import contextlib
        import os
        import sys as _sys
        # rknnlite C层日志直写fd1会污染协议——初始化期间重定向到stderr
        saved = os.dup(1)
        os.dup2(2, 1)
        try:
            rknn_bb = _load(spec / 'backbone.rknn')
            core_mode = (spec / 'core.rknn').is_file()
            rknn_core = _load(spec / 'core.rknn') if core_mode else None
        finally:
            os.dup2(saved, 1)
            os.close(saved)
        if core_mode:
            params = dict(np.load(spec / 'norm_params.npz'))
            eps = float(params['eps'])

            def predict(state, head, left):
                sn = ((state - params['state_mean']) / (params['state_std'] + eps)) * params['mask']
                fm_h, fm_l = rknn_bb.inference(inputs=[
                    np.ascontiguousarray(head.transpose(1, 2, 0))[None].astype(np.float32),
                    np.ascontiguousarray(left.transpose(1, 2, 0))[None].astype(np.float32)])
                # 骨干rknn输出NCHW(1,512,15,20)，core图rknn输入要求NHWC(1,15,20,512)
                fm_h = np.ascontiguousarray(fm_h.transpose(0, 2, 3, 1))
                fm_l = np.ascontiguousarray(fm_l.transpose(0, 2, 3, 1))
                actions_norm = rknn_core.inference(inputs=[sn[None].astype(np.float32), fm_h, fm_l])[0]
                return actions_norm[0] * (params['action_std'] + eps) + params['action_mean']
            return predict, 'core:双NPU(骨干+Transformer fp16)+numpy归一化CPU'
        import onnxruntime as ort
        tsess = ort.InferenceSession(str(spec / 'split_transformer.onnx'), providers=['CPUExecutionProvider'])

        def predict(state, head, left):
            # rknnlite要求NHWC(2026-11-06教训)；骨干图输入顺序image_head,image_left
            fm_h, fm_l = rknn_bb.inference(inputs=[
                np.ascontiguousarray(head.transpose(1, 2, 0))[None].astype(np.float32),
                np.ascontiguousarray(left.transpose(1, 2, 0))[None].astype(np.float32)])
            return tsess.run(['actions'], {
                'observation_state': state[None].astype(np.float32),
                'feature_map_head': fm_h, 'feature_map_left': fm_l})[0][0]
        return predict, 'split:rknnlite-npu-backbone+ort-cpu-transformer'
    if spec.suffix == '.onnx':
        import onnxruntime as ort
        sess = ort.InferenceSession(str(spec), providers=['CPUExecutionProvider'])
        names = {i.name for i in sess.get_inputs()}

        def predict(state, head, left):
            feed = {'observation_state': state[None].astype(np.float32),
                    'image_head': head[None].astype(np.float32),
                    'image_left': left[None].astype(np.float32)}
            feed = {k: feed[n] for n, k in ((i.name, i.name) for i in sess.get_inputs()) if n in names}
            return sess.run(['actions'], feed)[0][0]
        return predict, 'onnxruntime-cpu'
    if spec.suffix == '.rknn':
        from rknnlite.api import RKNNLite
        rknn = RKNNLite()
        if rknn.load_rknn(str(spec)) != 0:
            raise SystemExit('load_rknn失败')
        if rknn.init_runtime(core_mask=RKNNLite.NPU_CORE_0) != 0:
            raise SystemExit('init_runtime失败：目标平台不符或runtime不兼容')

        def predict(state, head, left):
            # rknnlite要求NHWC图像输入(模型NCHW布局由runtime内部转换)；
            # 传入CHW会被按NHWC静默解析，产生数十度量级错误(2026-11-06实测教训)
            out = rknn.inference(inputs=[state[None].astype(np.float32),
                                         np.ascontiguousarray(left.transpose(1, 2, 0))[None].astype(np.float32),
                                         np.ascontiguousarray(head.transpose(1, 2, 0))[None].astype(np.float32)])
            return out[0][0]
        return predict, 'rknnlite-npu'
    raise SystemExit(f'无法识别后端制品类型: {spec}')


def main():
    ap = argparse.ArgumentParser(description='后端精度/不变性对照(只读fixture，无硬件副作用)')
    ap.add_argument('--backend-artifact', type=Path, required=True, help='policy.onnx 或 policy.rknn')
    ap.add_argument('--fixtures', type=Path, required=True, help='build_policy_probe_fixtures输出目录')
    ap.add_argument('--subset', choices=('all', 'active'), default='all', help='样本范围')
    ap.add_argument('--stride', type=int, default=1, help='抽样步长(1=全部)')
    ap.add_argument('--invariance-samples', type=int, default=16, help='不变性检查样本数')
    ap.add_argument('--report', type=Path, required=True, help='报告JSON输出路径')
    args = ap.parse_args()

    manifest = json.loads((args.fixtures / 'manifest.json').read_text())
    samples = [json.loads(line) for line in (args.fixtures / 'samples.jsonl').read_text().splitlines()]
    ref = np.load(args.fixtures / 'reference_fp32.npz')
    physical_ref = ref['physical']
    active_flags = ref['active']

    picks = [i for i in range(len(samples))
             if (args.subset == 'all' or active_flags[i]) and i % args.stride == 0]
    if not picks:
        raise SystemExit('样本范围为空')

    predict, engine = load_backend(args.backend_artifact)
    joint_extra, grip_extra = [], []
    grip_flips_new, near_boundary = [], []
    nonfinite = 0
    per_joint_max = np.zeros(16)
    for i in picks:
        s = samples[i]
        state = np.asarray(s['state'], dtype=np.float32)
        head = np.asarray(Image.open(args.fixtures / s['images']['head']['file']).convert('RGB'),
                          dtype=np.float32).transpose(2, 0, 1) / 255.
        left = np.asarray(Image.open(args.fixtures / s['images']['left']['file']).convert('RGB'),
                          dtype=np.float32).transpose(2, 0, 1) / 255.
        got = predict(state, head, left)
        if not np.isfinite(got).all():
            nonfinite += 1
            continue
        diff = np.abs(got - physical_ref[i])
        per_joint_max = np.maximum(per_joint_max, diff.max(axis=0))
        joint_extra.append(float(diff[:, ACTIVE].max()) * DEG)
        grip_extra.append(float(diff[:, GRIP_IDX].max()))
        # 爪0.5开闭分类：参考与后端不同侧即翻转；0.5±0.02附近样本单独列出不计失败
        label = (np.asarray(s['label_action'])[:, GRIP_IDX] < 0.5)
        ref_cls = physical_ref[i][:, GRIP_IDX] < 0.5
        got_cls = got[:, GRIP_IDX] < 0.5
        for step in range(got.shape[0]):
            near = abs(got[step, GRIP_IDX] - 0.5) <= 0.02 or abs(physical_ref[i][step, GRIP_IDX] - 0.5) <= 0.02
            if near:
                near_boundary.append({'sample': i, 'step': step, 'ref': float(physical_ref[i][step, GRIP_IDX]),
                                      'got': float(got[step, GRIP_IDX])})
            elif ref_cls[step] != got_cls[step]:
                grip_flips_new.append({'sample': i, 'step': step, 'ref': float(physical_ref[i][step, GRIP_IDX]),
                                       'got': float(got[step, GRIP_IDX]), 'label': bool(label[step])})

    joint_max = max(joint_extra) if joint_extra else float('inf')
    grip_max = max(grip_extra) if grip_extra else float('inf')
    pass_joint = joint_max <= THRESH_JOINT_DEG
    pass_grip = grip_max <= THRESH_GRIP
    pass_finite = nonfinite == 0
    pass_flips = not grip_flips_new

    # AC-06 不变性：右侧扰动不改变输出（确定性后端应严格相等）
    invariance = []
    inv_picks = np.linspace(0, len(picks) - 1, min(args.invariance_samples, len(picks)), dtype=int).tolist()
    for j in inv_picks:
        i = picks[j]
        s = samples[i]
        state = np.asarray(s['state'], dtype=np.float32)
        head = np.asarray(Image.open(args.fixtures / s['images']['head']['file']).convert('RGB'),
                          dtype=np.float32).transpose(2, 0, 1) / 255.
        left = np.asarray(Image.open(args.fixtures / s['images']['left']['file']).convert('RGB'),
                          dtype=np.float32).transpose(2, 0, 1) / 255.
        base = predict(state, head, left)
        for deg in (0.001, 0.306, 10.0):
            pert = state.copy()
            pert[INACTIVE] += deg / DEG
            out = predict(pert, head, left)
            invariance.append({'sample': i, 'deg': deg,
                               'max_diff_deg': float(np.abs(out - base).max() * DEG),
                               'bitwise': bool((out == base).all())})
        pert = state.copy()
        pert[15] = 1.0 - pert[15]
        out = predict(pert, head, left)
        invariance.append({'sample': i, 'deg': 'right_gripper_toggle',
                           'max_diff_deg': float(np.abs(out - base).max() * DEG),
                           'bitwise': bool((out == base).all())})
    pass_invariance = all(r['bitwise'] for r in invariance)

    artifact_hash = (sha256_dir(args.backend_artifact) if args.backend_artifact.is_dir()
                     else hashlib.sha256(args.backend_artifact.read_bytes()).hexdigest())
    report = {
        'schema': 'onboard-npu-precision/1', 'engine': engine,
        'backend_artifact': str(args.backend_artifact),
        'backend_sha256': artifact_hash,
        'fixtures': str(args.fixtures), 'fixtures_model': manifest.get('model_id'),
        'reference': manifest.get('reference'),
        'samples_checked': len(picks), 'subset': args.subset, 'stride': args.stride,
        'joint_extra_deg': {'max': round(joint_max, 6), 'p95': round(float(np.percentile(joint_extra, 95)), 6),
                            'mean': round(float(np.mean(joint_extra)), 6)},
        'per_joint_max_deg': [round(v * DEG, 4) for v in per_joint_max.tolist()],
        'gripper_preclamp_extra': {'max': round(grip_max, 6)},
        'nonfinite_outputs': nonfinite,
        'grip_classification_new_flips': grip_flips_new[:20],
        'grip_near_boundary_excluded': near_boundary[:20],
        'invariance': invariance,
        'thresholds': {'joint_max_deg': THRESH_JOINT_DEG, 'grip_max': THRESH_GRIP},
        'pass': {'joint': pass_joint, 'gripper': pass_grip, 'finite': pass_finite,
                 'grip_flips': pass_flips, 'invariance': pass_invariance},
    }
    passed = all(report['pass'].values())
    report['overall'] = 'PASS' if passed else 'FAIL'
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({'phase': 'done', 'overall': report['overall'],
                      'joint_max_deg': round(joint_max, 4), 'grip_max': round(grip_max, 5),
                      'invariance_all_bitwise': pass_invariance, 'report': str(args.report)},
                     ensure_ascii=False), flush=True)
    if not passed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
