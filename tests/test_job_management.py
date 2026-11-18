import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from xr_lerobot.app import create_app
from xr_lerobot.core import Platform
from xr_lerobot.job_management import cleanup
from xr_lerobot.log_stream import stream, read_chunk, LIMIT


@pytest.fixture
def setup(tmp_path):
    p = Platform(tmp_path, {"role": "trainer", "name": "test", "host": "192.168.5.41", "port": 8092, "min_free_bytes": 0})
    j, _ = p.new_job("training", {"dataset_id": "data-1", "steps": 2}, "keep-key")
    folder = p.var / "jobs" / j["id"]
    folder.mkdir()
    (folder / "output.log").write_text('开始训练\n{"step":1,"loss":0.2}\n')
    (folder / "checkpoints").mkdir()
    (folder / "checkpoints/weights").write_bytes(b"checkpoint")
    for base in ("models", "datasets"):
        artifact = p.var / base / j["id"]
        artifact.mkdir()
        (artifact / "keep").write_bytes(b"independent")
    return p, TestClient(create_app(p, discovery=False), base_url="http://testserver:8092"), j, folder


def test_terminal_cleanup_and_idempotent_creation(setup):
    p, c, j, folder = setup
    jid = j["id"]
    p.update_job(jid, state="SUCCEEDED", result={"large": "removed"}, error="cached-log-excerpt")
    request = {"confirm": True, "job_id": jid}
    assert c.post(f"/api/v1/jobs/{jid}/clear-log", json=request).status_code == 200
    assert "cached-log-excerpt" not in json.dumps(p.db.events(0))
    assert not (folder / "output.log").exists() and (folder / "checkpoints/weights").exists()
    assert c.get(f"/api/v1/jobs/{jid}/log").json() == {"text": ""}
    assert c.post(f"/api/v1/jobs/{jid}/delete", json=request).status_code == 200
    assert not folder.exists() and not c.get("/api/v1/jobs").json()
    assert "removed" not in json.dumps(p.db.events(0))
    assert c.get(f"/api/v1/jobs/{jid}").status_code == 404
    assert c.get(f"/api/v1/jobs/{jid}/log-stream").status_code == 404
    assert c.post(f"/api/v1/jobs/{jid}/delete", json=request).status_code == 200
    prior, new = p.new_job("training", j["spec"], "keep-key")
    assert not new and prior.get("deleted_at") and "result" not in prior
    for base in ("models", "datasets"):
        assert (p.var / base / jid / "keep").read_bytes() == b"independent"


@pytest.mark.parametrize("state", ["QUEUED", "RUNNING", "VALIDATING", "RETRYABLE"])
def test_active_not_deletable(setup, state):
    p, c, j, folder = setup
    p.update_job(j["id"], state=state)
    for action in ("clear-log", "delete"):
        assert c.post(f"/api/v1/jobs/{j['id']}/{action}", json={"confirm": True, "job_id": j["id"]}).status_code == 409
    assert (folder / "output.log").exists()


def test_live_process_confirmation_and_peer_protection(setup):
    p, c, j, folder = setup
    jid = j["id"]
    p.update_job(jid, state="CANCELLED")
    assert c.post(f"/api/v1/jobs/{jid}/delete", json={"confirm": False, "job_id": jid}).status_code == 409
    p.processes[jid] = SimpleNamespace(poll=lambda: None)
    assert c.post(f"/api/v1/jobs/{jid}/delete", json={"confirm": True, "job_id": jid}).status_code == 409
    p.db.put("peer", "h1", {"device_id": "h1", "role": "collector", "incoming_token": "token"})
    peer = TestClient(create_app(p, discovery=False), base_url="https://testserver:8094")
    assert peer.post(f"/api/v1/jobs/{jid}/delete", json={"confirm": True, "job_id": jid}, headers={"Authorization": "Bearer token"}).status_code == 403
    assert folder.exists()


def test_cleanup_retry_after_io_failure(setup, monkeypatch):
    import xr_lerobot.job_management as module
    p, c, j, folder = setup
    jid = j["id"]
    p.update_job(jid, state="INTERRUPTED")
    original = module.shutil.rmtree
    def fail(path):
        raise OSError("temporary IO failure")
    monkeypatch.setattr(module.shutil, "rmtree", fail)
    with pytest.raises(OSError):
        cleanup(p, jid, {"confirm": True, "job_id": jid}, "admin", True)
    assert p.db.get("job", jid)["cleanup_pending"] and folder.exists()
    monkeypatch.setattr(module.shutil, "rmtree", original)
    p2 = Platform(p.root, p.config)
    p2.recover()
    assert not folder.exists() and not p2.db.get("job", jid)["cleanup_pending"]


def test_symlink_workdir_rejected(setup, tmp_path):
    p, c, j, folder = setup
    jid = j["id"]
    p.update_job(jid, state="SUCCEEDED")
    moved = tmp_path / "outside"
    folder.rename(moved)
    folder.symlink_to(moved, target_is_directory=True)
    assert c.post(f"/api/v1/jobs/{jid}/delete", json={"confirm": True, "job_id": jid}).status_code == 409
    assert (moved / "checkpoints/weights").exists()


def test_sse_initial_tail_append_resume_reset_and_end(setup):
    p, _, j, folder = setup
    jid = j["id"]
    p.update_job(jid, state="RUNNING")
    async def connected():
        return False
    async def run():
        gen = stream(p, jid, connected)
        first = await anext(gen)
        assert 'event: snapshot' in first and '开始训练' in first
        cursor = first.split('id: ')[1].split('\n')[0]
        assert 'event: state' in await anext(gen)
        with (folder / "output.log").open('a') as log:
            log.write('实时追加\n')
        addition = await anext(gen)
        assert 'event: log' in addition and '实时追加' in addition and '开始训练' not in addition
        await gen.aclose()
        resumed = stream(p, jid, connected, cursor)
        assert '实时追加' in await anext(resumed)
        await resumed.aclose()
        p.update_job(jid, state="SUCCEEDED")
        cleanup(p, jid, {"confirm": True, "job_id": jid}, "admin")
        ended = stream(p, jid, connected, cursor)
        assert 'event: snapshot' in await anext(ended)
        assert 'event: state' in await anext(ended)
        assert 'event: end' in await anext(ended)
        with pytest.raises(StopAsyncIteration):
            await anext(ended)
    asyncio.run(run())


def test_sse_bounded_utf8_chunk_and_cursor_out_of_range(setup):
    p, c, j, folder = setup
    path = folder / 'output.log'
    path.write_bytes(b'a'*(LIMIT-1)+'中文'.encode())
    text, offset = read_chunk(path, 0)
    rest, end = read_chunk(path, offset, True)
    assert text+rest == path.read_text() and end == path.stat().st_size
    p.update_job(j['id'], state="SUCCEEDED")
    response = c.get(f"/api/v1/jobs/{j['id']}/log-stream", headers={"Last-Event-ID": "0:999999999"})
    assert response.status_code == 200 and 'event: snapshot' in response.text and 'event: end' in response.text
    assert len(response.content) < 160000


def test_disconnect_and_deleted_stream_end(setup):
    p, _, j, folder = setup
    async def run():
        async def disconnected(): return True
        async def connected(): return False
        gen = stream(p, j['id'], disconnected)
        with pytest.raises(StopAsyncIteration): await anext(gen)
        live = stream(p, j['id'], connected)
        await anext(live)
        await anext(live)
        p.update_job(j['id'], state='SUCCEEDED')
        cleanup(p, j['id'], {'confirm': True, 'job_id': j['id']}, 'admin', True)
        assert '"deleted": true' in await anext(live)
        await live.aclose()
    asyncio.run(run())


def test_receive_retry_tombstones_prior_and_transfer_cleanup(setup):
    """重试即接管:旧失败记录消失、不可重复点击;传输任务(含RETRYABLE)可手动删记录。"""
    p, c, j, folder = setup
    prior, _ = p.new_job("receive", {"source_device_id": "peer-x", "episode_ids": ["e1", "e2"], "mode": "batch"})
    p.update_job(prior["id"], state="FAILED", error="接收已中断；重试将从断点续传")
    r = c.post(f"/api/v1/jobs/{prior['id']}/retry", json={})
    assert r.status_code == 200
    new = r.json()
    assert new["id"] != prior["id"] and new["spec"]["mode"] == "batch"
    ids = [x["id"] for x in c.get("/api/v1/jobs").json()]
    assert prior["id"] not in ids
    assert c.post(f"/api/v1/jobs/{prior['id']}/retry", json={}).status_code == 409
    p.update_job(new["id"], state="RETRYABLE", error="rsync退出码23")
    assert c.post(f"/api/v1/jobs/{new['id']}/delete", json={"confirm": True, "job_id": new["id"]}).status_code == 200


def test_dataset_export_retry_tombstones_prior(setup):
    """示教导出任务失败后可重试,旧记录同样立即接管消失。"""
    p, c, j, folder = setup
    prior, _ = p.new_job("dataset-export", {"dataset_ids": ["a" * 32, "b" * 32]})
    p.update_job(prior["id"], state="FAILED", error="导出失败：测试")
    r = c.post(f"/api/v1/jobs/{prior['id']}/retry", json={})
    assert r.status_code == 200 and r.json()["id"] != prior["id"]
    ids = [x["id"] for x in c.get("/api/v1/jobs").json()]
    assert prior["id"] not in ids
    assert c.post(f"/api/v1/jobs/{prior['id']}/retry", json={}).status_code == 409


def test_deleted_pull_task_cannot_be_claimed_or_block_source_deletion(setup):
    from xr_lerobot.dataset_management import blockers
    from xr_lerobot.receiving import acknowledge, claim, pending

    p, _, _, _ = setup
    job, _ = p.new_job("transfer", {"kind": "dataset", "episode_id": "clip-1", "target_device_id": "peer"})
    jid = job["id"]
    p.update_job(jid, state="RETRYABLE", transfer_mode="pull")
    assert pending(p, "peer") and blockers(p, "clip-1")
    cleanup(p, jid, {"confirm": True, "job_id": jid}, "admin", record=True)
    assert pending(p, "peer") == [] and blockers(p, "clip-1") == []
    with pytest.raises(ValueError, match="不可领取"):
        claim(p, jid, "peer")
    with pytest.raises(ValueError, match="身份或任务错误"):
        acknowledge(p, jid, "peer", {"bytes_received": 0})
