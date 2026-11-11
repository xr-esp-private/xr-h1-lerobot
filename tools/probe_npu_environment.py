"""板端/本机 NPU 环境只读探针（AC-01）。

在目标机上运行：记录解释器、RKNN runtime/driver 可见性、内存与 CPU 拓扑。
只读——不读CAN、不创建执行会话、不初始化NPU上下文(初始化需显式--smoke-model
且仅在板端配好候选制品后使用)。--help无副作用；失败返回非零。
"""
import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path


def try_import(name):
    try:
        module = __import__(name)
        return {'importable': True, 'version': getattr(module, '__version__', None)}
    except Exception as exc:
        return {'importable': False, 'error': f'{type(exc).__name__}: {exc}'}


def read_first(path):
    try:
        return Path(path).read_text().strip()
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(description='NPU环境只读探测(无CAN/无会话/无NPU初始化)')
    ap.add_argument('--output', type=Path, required=True, help='environment.json输出路径(父目录需存在)')
    ap.add_argument('--smoke-model', type=Path, default=None,
                    help='显式提供候选RKNN制品路径时才做真实init_runtime冒烟(默认不做)')
    args = ap.parse_args()

    report = {
        'schema': 'onboard-npu-environment/1', 'host': f'{platform.system()}/{platform.machine()}',
        'python': sys.version.split()[0], 'executable': sys.executable,
        'device_tree_model': read_first('/proc/device-tree/model'),
        'device_tree_compatible': read_first('/proc/device-tree/compatible'),
        'rknpu_driver_version': read_first('/sys/module/rknpu/version'),
        'imports': {name: try_import(name) for name in ('rknnlite', 'rknn', 'numpy', 'PIL')},
        'librknnrt_candidates': [str(p) for p in (
            Path('/usr/lib/librknnrt.so'), Path('/usr/lib/aarch64-linux-gnu/librknnrt.so')) if p.exists()],
    }
    mem = subprocess.run(['free', '-m'], capture_output=True, text=True)
    if mem.returncode == 0:
        parts = mem.stdout.splitlines()[1].split()
        report['mem_mb'] = {'total': int(parts[1]), 'used': int(parts[2]), 'available': int(parts[6])}
    freqs = {}
    cpu_base = Path('/sys/devices/system/cpu')
    for entry in cpu_base.glob('cpu[0-9]*/cpufreq/cpuinfo_max_freq'):
        cpu = entry.parent.parent.name.removeprefix('cpu')
        if cpu.isdigit():
            freqs[cpu] = int(entry.read_text().strip())
    if freqs:
        big = sorted(c for c, f in freqs.items() if f == max(freqs.values()))
        report['cpu_topology'] = {'cores': len(freqs), 'big_cores': big,
                                  'max_freq_khz': {'min': min(freqs.values()), 'max': max(freqs.values())}}

    if args.smoke_model is not None:
        if not args.smoke_model.is_file():
            raise SystemExit(f'候选制品不存在: {args.smoke_model}')
        probe = try_import('rknnlite')
        if not probe['importable']:
            raise SystemExit('板端缺少rknnlite，无法冒烟')
        try:
            from rknnlite.api import RKNNLite
            rknn = RKNNLite()
            if rknn.load_rknn(args.smoke_model) != 0:
                raise SystemExit('load_rknn失败')
            if rknn.init_runtime(core_mask=RKNNLite.NPU_CORE_0) != 0:
                raise SystemExit('init_runtime失败(目标平台不符或runtime不兼容)')
            rknn.release()
            report['smoke_init'] = {'ok': True, 'model': str(args.smoke_model)}
        except SystemExit:
            raise
        except Exception as exc:
            report['smoke_init'] = {'ok': False, 'error': f'{type(exc).__name__}: {exc}'}

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({'phase': 'done', 'output': str(args.output),
                      'driver': report['rknpu_driver_version'],
                      'lite2': report['imports']['rknnlite']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
