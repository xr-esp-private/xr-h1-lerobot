import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from xr_lerobot.app import create_app
from xr_lerobot.core import Platform,atomic_json

ROOT=Path(__file__).parents[1]

def installer():
    spec=importlib.util.spec_from_file_location('install_ml',ROOT/'tools/install_ml.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

@pytest.mark.parametrize('device',['cpu','cuda'])
def test_installer_uses_exact_device_lock(tmp_path,device):
    steps=installer().commands('trainer',device,tmp_path)
    assert steps[1][-1]=='config/locks/'+('trainer-cpu-ml.txt' if device=='cpu' else 'trainer-ml.txt')
    assert '--no-deps' in steps[1] and steps[-1][-1]=='check'
    if device=='cpu':
        lock=(ROOT/steps[1][-1]).read_text()
        assert 'torch==2.8.0+cpu' in lock and 'torchvision==0.23.0+cpu' in lock
        assert 'nvidia-' not in lock and 'triton==' not in lock


def test_installer_cpu_when_existing_runtime_has_no_cuda(tmp_path):
    m=installer();python=tmp_path/'.venv-lerobot/bin/python';python.parent.mkdir(parents=True);python.touch()
    calls=[]
    def run(argv,**kwargs):calls.append(argv);return SimpleNamespace(returncode=0,stdout='cpu\n')
    assert m.choose_backend('auto',tmp_path,run)=='cpu'
    assert len(calls)==1
    assert m.choose_backend('cuda',tmp_path,run)=='cuda'
    with pytest.raises(ValueError):m.commands('collector','cuda',tmp_path)


@pytest.mark.parametrize('role,ready,expected',[('trainer',True,True),('trainer',False,False),('collector',True,False)])
def test_cpu_training_capability_obeys_role_and_readiness(tmp_path,role,ready,expected):
    p=Platform(tmp_path,{'role':role,'name':'test','host':'192.168.3.34','port':8092,'min_free_bytes':0})
    atomic_json(p.var/'ml-status.json',{'ready':ready,'training_ready':ready,'cuda':False,'device':'cpu'})
    client=TestClient(create_app(p,discovery=False),base_url='http://testserver:8092')
    cap=client.get('/api/v1/capabilities').json()
    assert cap['train']==expected and cap['ml']['device']=='cpu'
    if expected:
        folder=p.var/'datasets/cpu-data';folder.mkdir()
        atomic_json(folder/'manifest.json',{'category':'trainable','files':[]})
        calls=[];p.launch=lambda job,fn:calls.append(job)
        response=client.post('/api/v1/training-jobs',json={'dataset_id':'cpu-data','preset':'smolvla','steps':1,'batch_size':1})
        assert response.status_code==200 and len(calls)==1
        blocked=client.post('/api/v1/training-jobs',json={'dataset_id':'cpu-data','preset':'act','steps':1})
        assert blocked.status_code==409 and '训练设备' in blocked.json()['detail']


def test_diagnose_reports_cpu_and_missing_environment_without_importing_torch(tmp_path,monkeypatch):
    from xr_lerobot import cli
    p=Platform(tmp_path,{'role':'trainer','name':'test','host':'192.168.3.34','port':8092,'min_free_bytes':0})
    calls=[]
    def run(argv,**kwargs):
        calls.append((argv,kwargs))
        return SimpleNamespace(returncode=0,stdout=json.dumps({'ready':True,'device':'cpu','training_ready':True}),stderr='')
    monkeypatch.setattr(cli.subprocess,'run',run)
    result=cli.diagnose(p)
    assert result['device']=='cpu'
    assert calls[0][0][1]==str(tmp_path/'tools/probe_ml.py')
    assert calls[0][1]['env']['XR_ML_DEVICE']=='auto'
    def missing(*a,**kw):raise FileNotFoundError('no ML venv')
    monkeypatch.setattr(cli.subprocess,'run',missing)
    assert cli.diagnose(p)['ready'] is False


def test_training_advice_from_dataset_shape(tmp_path, monkeypatch):
    """推荐引擎:读导出训练集info.json,按分辨率/帧数给批大小与步数并附依据。"""
    import xr_lerobot.training as _tr
    monkeypatch.setattr(_tr, "_detect_gpu", lambda: (None, 0))   # 无GPU分支
    p = Platform(tmp_path, {"role": "trainer", "name": "t", "host": "127.0.0.1", "port": 8092, "min_free_bytes": 0})
    from xr_lerobot.training import advice
    assert advice(p, "f" * 32)["available"] is False    # 无lerobot目录→不可用
    did = "a" * 32
    meta = p.var / "datasets" / did / "lerobot" / "meta"; meta.mkdir(parents=True)
    atomic_json(meta / "info.json", {"total_frames": 12242, "total_episodes": 527,
        "features": {"observation.images.left": {"shape": [1200, 1600, 3]}, "observation.state": {"shape": [14]}}})
    r = advice(p, did)
    assert r["available"] and r["batch_size"] == 1 and 10000 <= r["steps"] <= 50000
    assert any("1200×1600" in x for x in r["reasons"]) and len(r["reasons"]) >= 3
