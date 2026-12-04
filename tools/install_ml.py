"""Add this repository to the official H1 LeRobot environment.

Does not create a second virtualenv and does not install or upgrade torch,
torchvision, or lerobot. Those stay at the versions from setup_arm_env.sh.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from xr_lerobot.runtime_env import APP_PACKAGES, official_python  # noqa: E402


def choose_backend(requested='auto', root=ROOT, run=subprocess.run):
    if requested not in ('auto', 'cpu', 'cuda'):
        raise ValueError('需要auto/cpu/cuda')
    if requested != 'auto':
        return requested
    python = official_python()
    if python.is_file():
        try:
            probe = run([str(python), '-c',
                         "import sys;sys.path.insert(0,'tools');from ml_runtime import select_device;print(select_device('auto'))"],
                        cwd=root, capture_output=True, text=True, timeout=60)
            if probe.returncode == 0 and probe.stdout.strip() in ('cpu', 'cuda'):
                return probe.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    binary = shutil.which('nvidia-smi')
    if not binary and Path('/usr/lib/wsl/lib/nvidia-smi').exists():
        binary = '/usr/lib/wsl/lib/nvidia-smi'
    if binary:
        try:
            probe = run([binary, '-L'], capture_output=True, text=True, timeout=15)
            if probe.returncode == 0 and 'GPU ' in probe.stdout:
                return 'cuda'
        except (OSError, subprocess.TimeoutExpired):
            pass
    return 'cpu'


def commands(role, device, root=ROOT, python=None):
    if role not in ('trainer', 'collector'):
        raise ValueError('未知角色')
    if device not in ('cpu', 'cuda'):
        raise ValueError('需已解析的cpu/cuda')
    if role == 'collector' and device != 'cpu':
        raise ValueError('collector使用CPU依赖')
    py = str(python or official_python())
    pip = [py, '-m', 'pip', 'install', '--upgrade-strategy', 'only-if-needed',
           '--constraint', 'config/official-ml-constraints.txt']
    return [pip + list(APP_PACKAGES),
            [py, '-m', 'pip', 'install', '--no-deps', '-e', '.'],
            [py, '-m', 'pip', 'check']]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--role', required=True, choices=['trainer', 'collector'])
    parser.add_argument('--device', default='auto', choices=['auto', 'cpu', 'cuda'])
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    python = official_python()
    if not python.is_file():
        raise SystemExit('未找到官方环境 ' + str(python) + '。请先完成官方安装并 source ~/h1_env.sh')
    device = 'cpu' if args.role == 'collector' else choose_backend(args.device)
    steps = commands(args.role, device, python=python)
    print(json.dumps({'role': args.role, 'requested_device': args.device, 'install_backend': device,
                      'python': str(python), 'commands': steps}, ensure_ascii=False), flush=True)
    if args.dry_run:
        return
    for argv in steps:
        subprocess.run(argv, cwd=ROOT, check=True)
    env = {**os.environ, 'XR_ML_DEVICE': args.device if args.role == 'trainer' else 'cpu'}
    subprocess.run([str(python), str(ROOT / 'tools/probe_ml.py')], cwd=ROOT, env=env, check=True)


if __name__ == '__main__':
    main()
