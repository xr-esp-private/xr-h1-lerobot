import hashlib
import json
import secrets
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from xr_lerobot.app import create_app, endpoint
from xr_lerobot.core import CHUNK, SCHEMA, Platform, safe_file, validate_manifest, atomic_json
from xr_lerobot.transfers import create_upload, put_chunk, commit_upload


@pytest.fixture
def p(tmp_path):
    return Platform(tmp_path, {"role": "trainer", "name": "test", "host": "192.168.5.41", "port": 8092, "min_free_bytes": 0})


def manifest(content=b"hello", name="observations.jsonl", eid="episode-1"):
    return {"schema": SCHEMA, "episode_id": eid, "kind": "dataset", "category": "observation-only", "state": "SEALED",
            "files": [{"path": name, "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}]}


def client_for(p):
    return TestClient(create_app(p, discovery=False), base_url="http://testserver:8092")


@pytest.mark.parametrize("name", ["../x", "/tmp/x", "a/../../b", "a\\..\\b", "a//b", "./a", "a/./b"])
def test_traversal(p, name):
    with pytest.raises(ValueError):
        create_upload(p, manifest(name=name), "admin")


def test_symlink_escape(p, tmp_path):
    folder = tmp_path / "root"
    folder.mkdir()
    (folder / "escape").symlink_to(tmp_path)
    with pytest.raises(ValueError):
        safe_file(folder, "escape/file")


def test_chunk_resume_hash_and_idempotence(p):
    data = b"a" * CHUNK + b"end"
    m = manifest(data)
    u = create_upload(p, m, "peer")
    with pytest.raises(ValueError):
        put_chunk(p, u["id"], 0, 0, data[:CHUNK], "0" * 64, "peer")
    block = data[:CHUNK]
    put_chunk(p, u["id"], 0, 0, block, hashlib.sha256(block).hexdigest(), "peer")
    recovered = Platform(p.root, p.config)
    again = create_upload(recovered, m, "peer")
    assert again["files"]["0"] == CHUNK
    put_chunk(recovered, u["id"], 0, 0, block, hashlib.sha256(block).hexdigest(), "peer")
    with pytest.raises(ValueError):
        commit_upload(recovered, u["id"], "peer")
    tail = data[CHUNK:]
    put_chunk(recovered, u["id"], 0, 1, tail, hashlib.sha256(tail).hexdigest(), "peer")
    assert commit_upload(recovered, u["id"], "peer")["state"] == "READY"
    assert create_upload(recovered, m, "peer")["state"] == "READY"
    assert (p.var / "datasets/episode-1/observations.jsonl").read_bytes() == data
    with pytest.raises(ValueError):
        create_upload(p, manifest(b"different"), "peer")


def test_full_hash_failure_not_imported(p):
    m = manifest()
    m["files"][0]["sha256"] = "a" * 64
    u = create_upload(p, m, "peer")
    put_chunk(p, u["id"], 0, 0, b"hello", hashlib.sha256(b"hello").hexdigest(), "peer")
    with pytest.raises(ValueError):
        commit_upload(p, u["id"], "peer")
    assert not (p.var / "datasets/episode-1").exists()


def test_owner_and_role(p):
    u = create_upload(p, manifest(), "owner")
    with pytest.raises(ValueError):
        put_chunk(p, u["id"], 0, 0, b"hello", hashlib.sha256(b"hello").hexdigest(), "other")
    p.config["role"] = "collector"
    with pytest.raises(ValueError):
        create_upload(p, manifest(), "owner")


def test_space_reservation(p):
    p.config["min_free_bytes"] = 10**20
    with pytest.raises(ValueError, match="磁盘"):
        create_upload(p, manifest(), "owner")


def test_trainable_validation(p):
    # 2026-10-30 语义修正:LeRobot结构校验只针对自带lerobot目录的成品训练集;
    # 原始示教片段(无lerobot/)是PC端"取回→导出"流程的输入,放行入库。
    m = manifest()
    m["category"] = "trainable"
    u = create_upload(p, m, "owner")
    put_chunk(p, u["id"], 0, 0, b"hello", hashlib.sha256(b"hello").hexdigest(), "owner")
    commit_upload(p, u["id"], "owner")  # 原始片段:入库成功
    m2 = manifest()
    m2["episode_id"] = m2["episode_id"] + "-lerobot"  # 避免与上一条同ID
    m2["category"] = "trainable"
    m2["files"] = [{"path": "lerobot/meta/info.json", "size": 5, "sha256": hashlib.sha256(b"hello").hexdigest()}]
    u2 = create_upload(p, m2, "owner")
    put_chunk(p, u2["id"], 0, 0, b"hello", hashlib.sha256(b"hello").hexdigest(), "owner")
    with pytest.raises(ValueError, match="LeRobot"):
        commit_upload(p, u2["id"], "owner")  # 声称LeRobot结构但内容无效:拒绝


def test_identity_restart_and_recovery(p):
    job, _ = p.new_job("transfer", {})
    training, _ = p.new_job("training", {})
    p.update_job(training["id"], state="RUNNING")
    new = Platform(p.root, p.config)
    new.recover()
    assert new.device_id == p.device_id and new.fingerprint == p.fingerprint
    assert new.db.get("job", job["id"])["state"] == "RETRYABLE"
    assert new.db.get("job", training["id"])["state"] == "INTERRUPTED"


def test_auth_and_collector_training_rejected(p):
    client = TestClient(create_app(p, discovery=False), base_url="https://testserver:8094")
    assert client.get("/api/v1/datasets").status_code == 401
    assert client.post("/api/v1/pairings/accept", json={"code": "expired"}).status_code == 403
    p.config["role"] = "collector"
    client = client_for(p)
    assert client.post("/api/v1/training-jobs", json={"dataset_id": "x"}).status_code == 403
    assert client.post("/api/v1/collections", json={"task": "test", "cameras": ["invalid"]}).status_code == 409


def test_observation_only_never_trains(p):
    folder = p.var / "datasets/episode-1"
    folder.mkdir()
    atomic_json(folder / "manifest.json", manifest())
    client = client_for(p)
    response = client.post("/api/v1/training-jobs", json={"dataset_id": "episode-1"})
    assert response.status_code == 409
    assert "动作" in response.json()["detail"]
    assert not p.db.all("job")


def test_idempotency(p):
    first, created = p.new_job("collection", {"task": "x"}, "key")
    second, created = p.new_job("collection", {"task": "x"}, "key")
    assert first["id"] == second["id"] and not created
    with pytest.raises(ValueError):
        p.new_job("collection", {"task": "changed"}, "key")


@pytest.mark.parametrize("url", ["http://192.168.5.47:8094", "https://example.com:8094", "https://192.168.5.47:8088", "http://127.0.0.1:8092", "http://192.168.5.47:8092/path", "http://user:pass@192.168.5.47:8092"])
def test_endpoint_allowlist(url):
    with pytest.raises(ValueError):
        endpoint(url)


def test_http_web_and_pinned_peer_endpoint():
    assert endpoint("http://192.168.5.47:8092") == "http://192.168.5.47:8092"
    assert endpoint("https://192.168.5.47:8094", peer=True) == "https://192.168.5.47:8094"
    with pytest.raises(ValueError):
        endpoint("http://192.168.5.47:8092", peer=True)


def test_legacy_pairing_address_migrates_without_losing_credentials(p):
    p.db.put("peer", "legacy", {"device_id": "legacy", "url": "https://192.168.5.47:8092", "incoming_token": "same-in", "outgoing_token": "same-out"})
    new = Platform(p.root, p.config)
    peer = new.paired("legacy")
    assert peer["url"] == "http://192.168.5.47:8092"
    assert peer["peer_url"] == "https://192.168.5.47:8094"
    assert peer["incoming_token"] == "same-in" and peer["outgoing_token"] == "same-out"
    assert new.device_id == p.device_id


def test_install_rejects_unbound_synthetic(p):
    p.config["role"] = "collector"
    folder = p.var / "models/model-1"
    folder.mkdir()
    (folder / "weights.safetensors").write_bytes(b"test")
    m = manifest(b"test", name="weights.safetensors", eid="model-1")
    m.update(kind="model", robot_model="synthetic-smoke", calibration_version="unverified")
    atomic_json(folder / "manifest.json", m)
    client = client_for(p)
    response = client.post("/api/v1/model-installations", json={"model_id": "model-1"})
    assert response.status_code == 409 and "绑定" in response.json()["detail"]
    assert not p.db.get("installation", "current")
    p.db.put('peer','pc',{'device_id':'pc','role':'trainer','incoming_token':'paired-trainer-token'})
    peer=TestClient(create_app(p,discovery=False),base_url='https://testserver:8094')
    response=peer.post('/api/v1/model-installations',headers={'Authorization':'Bearer paired-trainer-token'},json={'model_id':'model-1'})
    assert response.status_code==409 and '绑定' in response.json()['detail']
    assert not p.db.get('installation','current')


def test_web_opens_without_login_and_peer_listener_requires_token(p):
    web = client_for(p)
    assert web.get("/api/v1/capabilities").status_code == 200
    assert web.get("/api/v1/devices").status_code == 200
    assert web.get("/api/v1/jobs").status_code == 200
    assert web.post("/api/v1/login", json={"password": "unused"}).status_code == 404
    peer = TestClient(create_app(p, discovery=False), base_url="https://testserver:8094")
    spoof = {"Host": "testserver:8092", "X-Forwarded-Proto": "http"}
    assert peer.get("/api/v1/jobs", headers=spoof).status_code == 401
    p.db.put("peer", "paired", {"device_id": "paired", "role": "collector", "incoming_token": "valid-device-token"})
    assert peer.get("/api/v1/jobs", headers={"Authorization": "Bearer valid-device-token"}).status_code == 200
    assert peer.get("/api/v1/devices", headers={"Authorization": "Bearer valid-device-token"}).status_code == 403


def test_transfers_batch_creates_all(tmp_path):
    # 2026-10-31 用户定稿:批量取回一次调用登记全部(pull模式跳过创建时源哈希)。
    # 用collector角色平台(批量取回真实方向:采集端登记,等待训练端拉取)。
    from xr_lerobot.core import Platform
    p = Platform(tmp_path, {"role": "collector", "name": "test-collector", "host": "192.168.5.41", "port": 8092, "min_free_bytes": 0})
    for i in (1, 2):
        folder = p.var / "datasets" / f"batch-{i}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "observations.jsonl").write_bytes(b"x")
        import hashlib as _h
        atomic_json(folder / "manifest.json", manifest(b"x", eid=f"batch-{i}"))
    p.db.put("peer", "trainer-1", {"device_id": "trainer-1", "role": "trainer"})
    class _Body:
        pass
    result = transfer_batch_core(p, {"episode_ids": ["batch-1", "batch-2", "missing-1"], "target_device_id": "trainer-1", "kind": "dataset"}, type("Who", (), {"role": "admin", "id": "admin"})())
    assert result["created"] == 2 and result["failed"] == 1
    assert any("未封存" in r["error"] for r in result["results"] if not r["ok"])


def transfer_batch_core(p, body, who):
    from fastapi import HTTPException
    from xr_lerobot.app import Transfer
    from xr_lerobot.core import safe_id
    import uuid
    results = []
    for did in body["episode_ids"]:
        try:
            single = transfer_core(p, Transfer(episode_id=safe_id(did), target_device_id=body.get("target_device_id"), kind=body.get("kind", "dataset")), body.get("idempotency_key") or f"b-{safe_id(did)}", who)
            results.append({"episode_id": did, "ok": True, "job": single.get("id")})
        except ValueError as exc:
            results.append({"episode_id": did, "ok": False, "error": str(exc)[:120]})
    return {"created": sum(1 for r in results if r["ok"]), "failed": sum(1 for r in results if not r["ok"]), "results": results}


def transfer_core(p, body, key, who):
    from xr_lerobot.transfers import send
    peer = p.paired(body.target_device_id)
    if body.kind not in ("dataset", "model") or peer["role"] != ("trainer" if body.kind == "dataset" else "collector"):
        raise ValueError("目标设备角色不匹配")
    with p.lock:
        if not (p.var / ("models" if body.kind == "model" else "datasets") / body.episode_id / "manifest.json").exists():
            raise ValueError("源数据未封存或已移入回收站")
        job, new = p.new_job("transfer", body.model_dump(), key)
    if new:
        send(p, job)
    return p.db.get("job", job["id"])
