import hashlib
import json
import time
from contextlib import contextmanager, nullcontext

import httpx
import pytest
from fastapi.testclient import TestClient

from xr_lerobot.app import create_app
from xr_lerobot.core import CHUNK, Platform, atomic_json
from xr_lerobot.receiving import acknowledge, batch_receive, claim, manifest_hash, pending, receive


@pytest.mark.parametrize('prior', ['empty', 'different', 'deleted', 'corrupt'])
def test_rsync_stages_and_verifies_before_publish(p, monkeypatch, prior):
    from xr_lerobot.receiving import rsync_pull
    import subprocess
    from pathlib import Path
    did = 'staged-receive'
    target = p.var / 'datasets' / did
    target.mkdir()
    if prior == 'different':
        (target / 'keep.txt').write_text('original')
        atomic_json(target / 'manifest.json', manifest(b'original', eid=did))
    if prior == 'deleted':
        p.db.put('dataset_lifecycle', did, {'state': 'PURGED'})
    class Process:
        stdout = []
        def __init__(self, cmd, **kwargs):
            assert '-ar' in cmd
            assert Path(cmd[-1]).parent == p.var / 'uploads'
            stage = Path(cmd[-1]) / did
            stage.mkdir()
            (stage / 'observations.jsonl').write_bytes(b'changed' if prior == 'corrupt' else b'incoming')
            atomic_json(stage / 'manifest.json', manifest(b'incoming', eid=did))
        def wait(self): return 0
    monkeypatch.setattr(subprocess, 'Popen', Process)
    job, _ = p.new_job('receive', {'episode_ids': [did], 'host': 'test-host'})
    if prior == 'corrupt':
        with pytest.raises(ValueError, match='校验失败'):
            rsync_pull(p, job)
        assert not list(target.iterdir())
        return
    rsync_pull(p, job)
    if prior == 'different':
        assert (target / 'keep.txt').read_text() == 'original'
        assert not (target / 'observations.jsonl').exists()
    elif prior == 'deleted':
        assert not list(target.iterdir())
    else:
        assert (target / 'observations.jsonl').read_bytes() == b'incoming'
from xr_lerobot.transfers import commit_upload, create_upload, put_chunk, send
from test_platform import manifest, p, client_for


def test_zero_length_file(p):
    m = manifest(b"")
    u = create_upload(p, m, "peer")
    assert commit_upload(p, u["id"], "peer")["state"] == "READY"
    assert (p.var / "datasets/episode-1/observations.jsonl").read_bytes() == b""


def setup_source(p):
    source = Platform(p.root / "source", {**p.config, "role": "collector"})
    data = b"a" * CHUNK + b"final verified block"
    m = manifest(data)
    folder = source.var / "datasets/episode-1"
    folder.mkdir()
    (folder / "observations.jsonl").write_bytes(data)
    atomic_json(folder / "manifest.json", m)
    source.db.put("peer", p.device_id, {"device_id": p.device_id, "role": "trainer", "incoming_token": "receiver-auth", "outgoing_token": "unused"})
    p.db.put("peer", source.device_id, {"device_id": source.device_id, "role": "collector"})
    transfer, _ = source.new_job("transfer", {"episode_id": "episode-1", "target_device_id": p.device_id, "kind": "dataset"})
    send(source, transfer)
    client = TestClient(create_app(source, discovery=False))
    client.headers["Authorization"] = "Bearer receiver-auth"
    return source, client, transfer, m


class _OldCollectorClient:
    """模拟旧采集端:无archive接口(404),回退逐文件分块路径。"""
    def __init__(self, inner):self._inner=inner
    def __getattr__(self, name):return getattr(self._inner, name)
    def get(self, url, *a, **k):
        from types import SimpleNamespace
        if url.endswith("/archive"):return SimpleNamespace(status_code=404)
        return self._inner.get(url, *a, **k)

def test_pull_disconnect_resume_and_receipt(p):
    source, client, transfer, m = setup_source(p)
    claim(source, transfer["id"], p.device_id)
    client = _OldCollectorClient(client)
    original_stream = client.stream
    @contextmanager
    def broken_stream(method, url, **kwargs):
        if kwargs["headers"]["Range"].startswith(f"bytes={CHUNK}-"):
            raise httpx.ConnectError("simulated link disconnected")
        with original_stream(method, url, **kwargs) as response:
            yield response
    client.stream = broken_stream
    # 模拟旧采集端(archive-prepare 404)→receive回退逐文件路径验证断点续传
    original_post = client.post
    from types import SimpleNamespace
    class _NoArchivePost:
        def __init__(self, inner):self._inner=inner
        def __getattr__(self,name):return getattr(self._inner,name)
        def post(self,url,*a,**k):
            if "/archive" in url:
                import httpx as _hx
                return _hx.Response(404,request=_hx.Request("POST",url))
            return self._inner.post(url,*a,**k)
    p.peer_client = lambda peer, **k: nullcontext(_NoArchivePost(client))
    job, _ = p.new_job("receive", {"source_device_id": source.device_id, "source_job_id": transfer["id"], "episode_id": "episode-1"})
    with pytest.raises(httpx.ConnectError):
        receive(p, job)
    assert p.db.all("upload")[0]["files"]["0"] == CHUNK
    assert not (p.var / "datasets/episode-1/manifest.json").exists()
    restarted = Platform(p.root, p.config)
    restarted.recover()
    restarted.peer_client = lambda peer, **k: nullcontext(_NoArchivePost(client))
    client.stream = original_stream
    source.update_job(transfer["id"], lease_until=0)
    claim(source, transfer["id"], p.device_id)
    next_job, _ = restarted.new_job("receive", job["spec"])
    receive(restarted, next_job)
    assert restarted.db.get("job", next_job["id"])["state"] == "SUCCEEDED"
    assert source.db.get("job", transfer["id"])["receipt_hash"] == manifest_hash(m)
    assert (source.var / "datasets/episode-1/manifest.json").exists()
    assert (restarted.var / "datasets/episode-1/observations.jsonl").read_bytes() == (source.var / "datasets/episode-1/observations.jsonl").read_bytes()


def test_archive_stream_pull_end_to_end(p):
    # 2026-10-30 用户定稿:打包拉取端到端;10-31改prepare+FileResponse断点续传。
    source, client, transfer, m = setup_source(p)
    claim(source, transfer["id"], p.device_id)
    p.peer_client = lambda peer, **k: nullcontext(client)
    job, _ = p.new_job("receive", {"source_device_id": source.device_id, "source_job_id": transfer["id"], "episode_id": "episode-1"})
    receive(p, job)  # receive内部:prepare→Range分块下载→校验→入库→回执
    assert p.db.get("job", job["id"])["state"] == "SUCCEEDED"
    assert source.db.get("job", transfer["id"])["receipt_hash"] == manifest_hash(m)
    assert (p.var / "datasets/episode-1/observations.jsonl").read_bytes() == (source.var / "datasets/episode-1/observations.jsonl").read_bytes()
    assert (p.var / "datasets/episode-1/manifest.json").exists()


def test_claim_ownership_lease_and_cancel(p):
    source, client, transfer, m = setup_source(p)
    assert not pending(source, "other")
    with pytest.raises(ValueError):
        claim(source, transfer["id"], "other")
    claim(source, transfer["id"], p.device_id)
    with pytest.raises(ValueError):
        claim(source, transfer["id"], p.device_id)
    with pytest.raises(ValueError):
        acknowledge(source, transfer["id"], p.device_id, {"complete": True, "manifest_hash": "0" * 64})
    assert source.db.get("job", transfer["id"])["state"] == "PULLING"
    admin = client_for(source)
    assert admin.post(f"/api/v1/jobs/{transfer['id']}/cancel").json()["state"] == "CANCELLED"
    assert acknowledge(source, transfer["id"], p.device_id, {"complete": True, "manifest_hash": manifest_hash(m)})["state"] == "CANCELLED"


def test_peer_only_pull_api(p):
    source, client, transfer, _ = setup_source(p)
    assert client.get("/api/v1/pending-transfers").status_code == 200
    assert client_for(source).get("/api/v1/pending-transfers").status_code == 403
    client.headers["Authorization"] = "Bearer invalid"
    assert client.post(f"/api/v1/transfers/{transfer['id']}/claim").status_code == 401


def test_bad_video_not_imported(p):
    data = b"not a video"
    u = create_upload(p, manifest(data, name="preview.mp4"), "peer")
    put_chunk(p, u["id"], 0, 0, data, hashlib.sha256(data).hexdigest(), "peer")
    with pytest.raises(ValueError, match="解码"):
        commit_upload(p, u["id"], "peer")
    assert not (p.var / "datasets/episode-1").exists()


def test_install_and_verified_rollback(p):
    from xr_lerobot.training import install_model
    p.config.update(role="collector", robot_model="fixture-h1", calibration_version="fixture-v1", observation_schema={"state": [14]}, action_schema={"target": [14]})
    for mid in ("model-one", "model-two"):
        folder = p.var / "models" / mid
        folder.mkdir()
        (folder / "weights.safetensors").write_bytes(b"fixture-only")
        m = manifest(b"fixture-only", name="weights.safetensors", eid=mid)
        m.update(kind="model", robot_model="fixture-h1", calibration_version="fixture-v1", observation_schema=p.config["observation_schema"], action_schema=p.config["action_schema"], architecture="pytorch-portable")
        atomic_json(folder / "manifest.json", m)
    install_model(p, {"model_id": "model-one"})
    install_model(p, {"model_id": "model-two"})
    client = client_for(p)
    result = client.post("/api/v1/model-installations/rollback")
    assert result.json()["model_id"] == "model-one" and not result.json()["execution_authorized"]
    (p.var / "models/model-two/weights.safetensors").write_bytes(b"tampered")
    assert client.post("/api/v1/model-installations/rollback").status_code == 409
    assert p.db.get("installation", "current")["model_id"] == "model-one"


def test_expired_code_and_identity_mismatch(p):
    client = client_for(p)
    code = client.post("/api/v1/pairing-code").json()["code"]
    p.pair_code["expires"] = time.time() - 1
    assert client.post("/api/v1/pairings/accept", json={"code": code}).status_code == 403
    other = Platform(p.root / "other", {**p.config, "role": "collector"})
    code = client.post("/api/v1/pairing-code").json()["code"]
    remote = other.identity()
    remote["fingerprint"] = "0" * 64
    response = client.post("/api/v1/pairings/accept", json={"code": code, "identity": remote, "cert": other.cert.read_text(), "incoming_token": "f" * 32})
    assert response.status_code == 409 and not p.db.all("peer")


@pytest.mark.parametrize('local_state', ['absent', 'empty', 'unsealed'])
def test_batch_archive_pull_end_to_end(p, tmp_path, local_state):
    # 2026-10-31 用户定稿:批量取回=一次打包全部→单流下载→sha校验→拆包入库。
    from xr_lerobot.core import Platform
    from xr_lerobot.app import create_app
    source = Platform(tmp_path / "src-batch", {**p.config, "role": "collector"})
    for i in (1, 2):
        folder = source.var / "datasets" / f"batch-{i}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "observations.jsonl").write_bytes(f"data-{i}".encode())
        atomic_json(folder / "manifest.json", manifest(f"data-{i}".encode(), eid=f"batch-{i}"))
    source.db.put("peer", p.device_id, {"device_id": p.device_id, "role": "trainer", "incoming_token": "receiver-auth", "outgoing_token": "unused"})
    p.db.put("peer", source.device_id, {"device_id": source.device_id, "role": "collector"})
    client = TestClient(create_app(source, discovery=False))
    client.headers["Authorization"] = "Bearer receiver-auth"
    prep = client.post("/api/v1/datasets/batch-archive-prepare", json={"episode_ids": ["batch-1", "batch-2"]})
    assert prep.status_code == 200, prep.text
    assert prep.json()["key"]
    # 同步等待后台打包完成取status(生产由接收端轮询)
    import time as _t
    for _ in range(100):
        st = client.get(f"/api/v1/datasets/batch-archive-status/{prep.json()['key']}")
        if st.status_code == 200 and st.json().get("state") == "ready": break
        _t.sleep(.05)
    info = st.json()
    assert info["size"] > 0 and len(info["datasets"]) == 2
    KEY = prep.json()["key"]
    # 单流Range下载模拟
    import httpx as _hx
    class _C:
        def post(self, url, json=None):
            if "batch-archive-prepare" in url:
                return _hx.Response(200, json={"key": KEY, "count": 2}, request=_hx.Request("POST", url))
            return _hx.Response(200, json={}, request=_hx.Request("POST", url))
        def get(self, url):
            if "batch-archive-status" in url:
                return _hx.Response(200, json={"state": "ready", **info}, request=_hx.Request("GET", url))
            return _hx.Response(404, request=_hx.Request("GET", url))
        def stream(self, method, url, **kw):
            r = client.get("/api/v1/datasets/batch-archive/" + KEY, headers=kw.get("headers") or {})
            class _R:
                status_code = r.status_code
                headers = r.headers
                def iter_bytes(self, n):
                    yield r.content
            import contextlib
            @contextlib.contextmanager
            def _ctx():
                yield _R()
            return _ctx()
    p.peer_client = lambda peer, **k: nullcontext(_C())
    target = p.var / 'datasets' / 'batch-1'
    if local_state != 'absent':
        target.mkdir()
    if local_state == 'unsealed':
        (target / 'keep.txt').write_text('do not overwrite')
    job, _ = p.new_job("receive", {"source_device_id": source.device_id, "episode_ids": ["batch-1", "batch-2"], "mode": "batch"})
    if local_state == 'unsealed':
        with pytest.raises(ValueError, match='未封存'):
            batch_receive(p, job)
        assert (target / 'keep.txt').read_text() == 'do not overwrite'
        assert not (target / 'manifest.json').exists()
        return
    batch_receive(p, job)
    state = p.db.get("job", job["id"])
    assert state["state"] == "SUCCEEDED"
    for i in (1, 2):
        assert (p.var / "datasets" / f"batch-{i}" / "observations.jsonl").read_bytes() == f"data-{i}".encode()
        assert (p.var / "datasets" / f"batch-{i}" / "manifest.json").exists()
