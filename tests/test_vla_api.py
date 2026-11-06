import json
from pathlib import Path

from fastapi.testclient import TestClient
from xr_lerobot.app import create_app
from xr_lerobot.core import Platform, atomic_json


def setup(tmp_path, role="trainer"):
    p = Platform(tmp_path, {"role": role, "name": "test", "host": "192.168.5.41", "port": 8092, "min_free_bytes": 0})
    model = p.var / "models/model-1"
    model.mkdir()
    atomic_json(model / "manifest.json", {"policy": "smolvla", "files": []})
    return p, TestClient(create_app(p, discovery=False), base_url="http://testserver:8092")


def test_inference_roles(tmp_path):
    p, client = setup(tmp_path, "collector")
    assert client.post("/api/v1/inference-jobs", json={"model_id": "model-1", "task": "test"}).status_code == 403
    p.config["role"] = "trainer"
    assert client.post("/api/v1/vla/actions", json={"confirm": True}).status_code == 403


def test_inference_once_and_gpu_exclusion(tmp_path, monkeypatch):
    p, client = setup(tmp_path)
    launched = []
    monkeypatch.setattr(p, "launch", lambda job, fn: launched.append(job["id"]))
    body = {"model_id": "model-1", "task": "test"}
    first = client.post("/api/v1/inference-jobs", json=body, headers={"X-Idempotency-Key": "once"})
    assert first.status_code == 200
    again = client.post("/api/v1/inference-jobs", json=body, headers={"X-Idempotency-Key": "once"})
    assert again.json()["id"] == first.json()["id"] and len(launched) == 1
    blocked = client.post("/api/v1/inference-jobs", json=body)
    assert blocked.status_code == 409 and "训练设备" in blocked.json()["detail"]
    different = client.post("/api/v1/inference-jobs", json={**body, "task": "changed"}, headers={"X-Idempotency-Key": "once"})
    assert different.status_code == 409


def test_unbound_model_rejected_before_driver_access(tmp_path, monkeypatch):
    p, client = setup(tmp_path, "collector")
    import xr_lerobot.app as module
    def forbidden(*args, **kwargs):
        raise AssertionError("must not access hardware")
    monkeypatch.setattr(module.subprocess, "run", forbidden)
    result = client.post("/api/v1/vla/actions", json={"confirm": True, "model_id": "model-1"})
    assert result.status_code == 409 and "绑定" in result.json()["detail"]


def test_act_offline_diagnosis_uses_existing_job_api_without_hardware(tmp_path,monkeypatch):
    p,client=setup(tmp_path)
    atomic_json(p.var/'models/model-1/manifest.json',{'policy':'act','files':[]})
    launched=[];monkeypatch.setattr(p,'launch',lambda job,fn:launched.append(job))
    response=client.post('/api/v1/inference-jobs',json={'model_id':'model-1','task':'示教动作检查'})
    assert response.status_code==200 and launched[0]['kind']=='inference'
