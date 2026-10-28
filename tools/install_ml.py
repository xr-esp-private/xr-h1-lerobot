"""One CPU/CUDA installation entry for standalone setup and xrctl."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]


def choose_backend(requested='auto',root=ROOT,run=subprocess.run):
    if requested not in ('auto','cpu','cuda'):raise ValueError('需要auto/cpu/cuda')
    if requested!='auto':return requested
    python=root/'.venv-lerobot/bin/python'
    if python.exists():
        try:
            probe=run([str(python),'-c',"import sys;sys.path.insert(0,'tools');from ml_runtime import select_device;print(select_device('auto'))"],
                cwd=root,capture_output=True,text=True,timeout=60)
            if probe.returncode==0 and probe.stdout.strip() in ('cpu','cuda'):return probe.stdout.strip()
        except (OSError,subprocess.TimeoutExpired):pass
    binary=shutil.which('nvidia-smi')
    if not binary and Path('/usr/lib/wsl/lib/nvidia-smi').exists():binary='/usr/lib/wsl/lib/nvidia-smi'
    if binary:
        try:
            probe=run([binary,'-L'],capture_output=True,text=True,timeout=15)
            if probe.returncode==0 and 'GPU ' in probe.stdout:return 'cuda'
        except (OSError,subprocess.TimeoutExpired):pass
    return 'cpu'


def commands(role,device,root=ROOT,python=sys.executable):
    if role not in ('trainer','collector'):raise ValueError('未知角色')
    if device not in ('cpu','cuda'):raise ValueError('需已解析的cpu/cuda')
    if role=='collector' and device!='cpu':raise ValueError('collector使用CPU依赖')
    lock='collector-ml.txt' if role=='collector' else ('trainer-cpu-ml.txt' if device=='cpu' else 'trainer-ml.txt')
    pip=[str(root/'.venv-lerobot/bin/python'),'-m','pip']
    install=pip+['install','--timeout','300','--no-deps']
    if device=='cuda':install+=['--extra-index-url','https://download.pytorch.org/whl/cu128']
    return [[python,'-m','venv',str(root/'.venv-lerobot')],install+['-r','config/locks/'+lock],pip+['check']]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--role',required=True,choices=['trainer','collector'])
    parser.add_argument('--device',default='auto',choices=['auto','cpu','cuda']);parser.add_argument('--dry-run',action='store_true')
    args=parser.parse_args()
    device='cpu' if args.role=='collector' else choose_backend(args.device)
    steps=commands(args.role,device)
    print(json.dumps({'role':args.role,'requested_device':args.device,'install_backend':device,'commands':steps}),flush=True)
    if args.dry_run:return
    for argv in steps:subprocess.run(argv,cwd=ROOT,check=True)
    # Keep auto for runtime: a CUDA build can still run CPU after a driver change.
    env={**os.environ,'XR_ML_DEVICE':args.device if args.role=='trainer' else 'cpu'}
    subprocess.run([str(ROOT/'.venv-lerobot/bin/python'),str(ROOT/'tools/probe_ml.py')],cwd=ROOT,env=env,check=True)


if __name__=='__main__':main()
