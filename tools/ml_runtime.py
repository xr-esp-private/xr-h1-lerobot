"""Shared CPU/CUDA policy runtime. Platform code never imports this module."""
import contextlib
import os
import resource
import torch


def select_device(device=None):
    value=device or os.environ.get('XR_ML_DEVICE','auto')
    if value not in ('auto','cpu','cuda'):raise ValueError('XR_ML_DEVICE需要auto/cpu/cuda')
    if value=='cpu':return 'cpu'
    try:
        if not torch.cuda.is_available():raise RuntimeError('CUDA不可用')
        # Availability alone may succeed while driver initialization fails.
        probe=torch.empty(1,device='cuda')
        torch.cuda.synchronize()
        del probe
        return 'cuda'
    except Exception as exc:
        if value=='cuda':raise RuntimeError('请求CUDA但初始化失败: '+str(exc)) from exc
        print('CUDA不可运行，自动使用CPU: '+str(exc),file=__import__('sys').stderr,flush=True)
        return 'cpu'


def configure(device):
    threads=int(os.environ.get('XR_ML_THREADS','4' if device=='cpu' else '2'))
    if not 1<=threads<=max(1,os.cpu_count() or 1):raise ValueError('CPU线程数超限')
    torch.set_num_threads(threads)


def precision(device):
    return torch.autocast('cuda',dtype=torch.bfloat16) if device=='cuda' else contextlib.nullcontext()


def synchronize(device):
    if device=='cuda':torch.cuda.synchronize()


def memory(device):
    return {'gpu_peak_bytes':torch.cuda.max_memory_allocated() if device=='cuda' else None,
        'process_peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024}


def place(policy,device):
    # CPU FP32 avoids assuming bf16/FP16 hardware/operator support.
    return policy.to(device,dtype=torch.float32) if device=='cpu' else policy.to(device)
