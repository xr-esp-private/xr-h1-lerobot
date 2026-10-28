import contextlib
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest


def runtime(monkeypatch,available=False):
    def forbidden(*a,**kw):raise AssertionError('CPU path called CUDA')
    calls=[]
    torch=SimpleNamespace(cuda=SimpleNamespace(is_available=lambda:available,synchronize=lambda:calls.append("sync"),max_memory_allocated=forbidden),
        empty=lambda *a,**kw:calls.append('probe') or object(),float32='fp32',bfloat16='bf16',set_num_threads=lambda n:calls.append(n),autocast=forbidden)
    monkeypatch.setitem(sys.modules,'torch',torch)
    spec=importlib.util.spec_from_file_location('tested_ml_runtime',Path(__file__).parents[1]/'tools/ml_runtime.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module,calls


def test_cpu_path_never_uses_cuda_even_when_available(monkeypatch):
    m,calls=runtime(monkeypatch,True);monkeypatch.setenv('XR_ML_DEVICE','cpu');monkeypatch.setenv('XR_ML_THREADS','1')
    device=m.select_device();assert device=='cpu';m.configure(device);assert calls==[1]
    with m.precision(device):m.synchronize(device)
    assert m.memory(device)['gpu_peak_bytes'] is None
    seen=[]
    policy=SimpleNamespace(to=lambda *a,**kw:seen.append((a,kw)) or 'placed')
    assert m.place(policy,device)=='placed' and seen==[(('cpu',),{'dtype':'fp32'})]


def test_backend_auto_detection_and_explicit_unavailable_cuda(monkeypatch):
    m,_=runtime(monkeypatch);monkeypatch.delenv('XR_ML_DEVICE',raising=False)
    assert m.select_device()=='cpu'
    with pytest.raises(RuntimeError):m.select_device('cuda')
    with pytest.raises(ValueError):m.select_device('invalid')
    monkeypatch.setenv('XR_ML_THREADS','0')
    with pytest.raises(ValueError):m.configure('cpu')
    m,_=runtime(monkeypatch,True);assert m.select_device()=='cuda'


def test_auto_falls_back_on_driver_initialization_failure(monkeypatch):
    m,calls=runtime(monkeypatch,True)
    def broken(*a,**kw):raise RuntimeError('driver initialization failed')
    monkeypatch.setattr(sys.modules['torch'],'empty',broken)
    assert m.select_device('auto')=='cpu'
    with pytest.raises(RuntimeError,match='初始化失败'):m.select_device('cuda')
