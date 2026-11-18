import hashlib
import json
import threading
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from xr_lerobot.app import create_app
from xr_lerobot.core import SCHEMA, Platform, atomic_json
from xr_lerobot.dataset_management import move_to_trash, summary, restore, purge, trash_list, deleted
from xr_lerobot.transfers import create_upload


@pytest.fixture
def setup(tmp_path):
    p = Platform(tmp_path, {"role": "trainer", "name": "test", "host": "192.168.5.41", "port": 8092, "min_free_bytes": 0})
    folder = p.var / "datasets/data-1"
    folder.mkdir()
    data = b"test-video-and-state"
    (folder / "state.jsonl").write_bytes(data)
    m = {"schema": SCHEMA, "episode_id": "data-1", "state": "SEALED", "kind": "dataset", "category": "observation-only", "task": "temporary test", "files": [{"path": "state.jsonl", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}]}
    atomic_json(folder / "manifest.json", m)
    c = TestClient(create_app(p, discovery=False), base_url="http://testserver:8092")
    return p, c, m


def body(p):
    return {"confirm": True, "manifest_hash": summary(p, "data-1")["manifest_hash"]}


def test_delete_restore_and_restart(setup):
    p, c, m = setup
    request = body(p)
    original = (p.var / "datasets/data-1/state.jsonl").read_bytes()
    assert c.post("/api/v1/datasets/data-1/trash", json=request).status_code == 200
    assert not c.get("/api/v1/datasets").json()
    assert c.get("/api/v1/datasets/data-1/files/state.jsonl").status_code == 404
    assert c.post("/api/v1/datasets/data-1/trash", json=request).json()["already_deleted"]
    p2 = Platform(p.root, p.config)
    p2.recover()
    assert trash_list(p2)[0]["manifest"] == m and deleted(p2, "data-1")
    restore(p2, "data-1", request, "admin")
    assert (p.var / "datasets/data-1/state.jsonl").read_bytes() == original
    assert not trash_list(p2) and not deleted(p2, "data-1")
    assert restore(p2, "data-1", request, "admin")["already_restored"]
    with pytest.raises(ValueError):
        restore(p2, "data-1", {}, "admin")


def test_purge_confirmation_tombstone_and_no_automatic_reimport(setup):
    p, c, m = setup
    request = body(p)
    move_to_trash(p, "data-1", request, "admin")
    with pytest.raises(ValueError, match="完整"):
        purge(p, "data-1", request, "admin")
    with pytest.raises(ValueError, match="已删除"):
        create_upload(p, m, "admin")
    request["episode_id"] = "data-1"
    result = purge(p, "data-1", request, "admin")
    assert result["state"] == "PURGED" and not (p.var / "trash/data-1").exists()
    assert purge(p, "data-1", request, "admin")["already_purged"]
    assert deleted(Platform(p.root, p.config), "data-1")
    with pytest.raises(ValueError, match="已删除"):
        create_upload(p, m, "admin")
    assert {e[1]["type"] for e in p.db.events(0)} >= {"dataset_trashed", "dataset_purged"}


@pytest.mark.parametrize("kind,spec,state", [
    ("training", {"dataset_id": "data-1"}, "QUEUED"),
    ("training", {"dataset_id": "data-1"}, "RUNNING"),
    ("transfer", {"episode_id": "data-1"}, "WAITING_RECEIVER"),
    ("transfer", {"episode_id": "data-1"}, "PULLING"),
    ("transfer", {"episode_id": "data-1"}, "RETRYABLE"),
    ("receive", {"episode_id": "data-1"}, "VERIFYING"),
])
def test_active_dependency_blocks_without_moving_files(setup, kind, spec, state):
    p, c, _ = setup
    request = body(p)
    j, _ = p.new_job(kind, spec)
    p.update_job(j["id"], state=state)
    response = c.post("/api/v1/datasets/data-1/trash", json=request)
    assert response.status_code == 409 and "正在使用" in response.json()["detail"]
    assert (p.var / "datasets/data-1/state.jsonl").is_file()


def test_models_and_uploads_are_explained(setup):
    p, _, m = setup
    model = p.var / "models/model-1"
    model.mkdir()
    atomic_json(model / "manifest.json", {"episode_id": "model-1", "dataset_id": "data-1"})
    assert summary(p, "data-1")["blockers"][0]["kind"] == "model"
    with pytest.raises(ValueError, match="模型"):
        move_to_trash(p, "data-1", body(p), "admin")
    (model / "manifest.json").unlink()
    p.db.put("upload", "upload-1", {"id": "upload-1", "manifest": m, "state": "TRANSFERRING"})
    assert summary(p, "data-1")["blockers"][0]["kind"] == "upload"


def test_stale_confirmation_and_symlink_protection(setup, tmp_path):
    p, c, _ = setup
    request = body(p)
    assert c.post("/api/v1/datasets/data-1/trash", json={**request, "confirm": False}).status_code == 409
    assert c.post("/api/v1/datasets/data-1/trash", json={**request, "manifest_hash": "changed"}).status_code == 409
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    (p.var / "datasets/escape").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="符号链接"):
        move_to_trash(p, "escape", request, "admin")
    (p.var / "trash").mkdir(exist_ok=True)
    (p.var / "trash").rmdir()
    (p.var / "trash").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="根目录"):
        trash_list(p)
    assert (outside / "keep").read_text() == "keep"


def test_peer_cannot_delete_trainer_data(setup):
    p, _, _ = setup
    p.db.put("peer", "paired", {"device_id": "paired", "role": "collector", "incoming_token": "test-token"})
    peer = TestClient(create_app(p, discovery=False), base_url="https://testserver:8094")
    response = peer.post("/api/v1/datasets/data-1/trash", json=body(p), headers={"Authorization": "Bearer test-token"})
    assert response.status_code == 403
    p.config["role"] = "collector"
    p.db.put("peer", "paired", {"device_id": "paired", "role": "trainer", "incoming_token": "test-token"})
    assert peer.post("/api/v1/datasets/data-1/trash", json=body(p), headers={"Authorization": "Bearer test-token"}).status_code == 200


def test_delete_is_serialized_with_registration(setup):
    p, _, _ = setup
    request = body(p)
    entered = threading.Event()
    outcome = []
    def deleting():
        entered.set()
        try:
            move_to_trash(p, "data-1", request, "admin")
        except ValueError:
            outcome.append("blocked")
    with p.lock:
        thread = threading.Thread(target=deleting)
        thread.start()
        assert entered.wait(2)
        p.new_job("training", {"dataset_id": "data-1"})
    thread.join(3)
    assert outcome == ["blocked"] and not thread.is_alive()


def test_restore_after_rename_before_db_commit(setup):
    p, _, _ = setup
    request = body(p)
    move_to_trash(p, "data-1", request, "admin")
    (p.var / "trash/data-1/dataset").rename(p.var / "datasets/data-1")
    assert not trash_list(p)
    assert restore(p, "data-1", request, "admin")["already_restored"]
    assert not (p.var / "trash/data-1").exists()


def test_proxy_stream_preserves_range_and_does_not_allow_arbitrary_routes(setup, monkeypatch):
    p, c, _ = setup
    p.db.put("peer", "h1", {"device_id": "h1"})
    seen = []
    def transport(request):
        seen.append(request)
        return httpx.Response(206, headers={"Content-Type": "video/mp4", "Content-Range": "bytes 2-5/10", "Content-Length": "4", "Accept-Ranges": "bytes"}, stream=httpx.ByteStream(b"2345"))
    monkeypatch.setattr(p, "peer_client", lambda peer: httpx.Client(base_url="https://192.168.5.47:8094", transport=httpx.MockTransport(transport)))
    response = c.get("/api/v1/devices/h1/proxy/datasets/data-1/files/left.mp4", headers={"Range": "bytes=2-5"})
    assert response.status_code == 206 and response.content == b"2345"
    assert response.headers["content-range"] == "bytes 2-5/10" and seen[0].headers["range"] == "bytes=2-5"
    assert c.post("/api/v1/devices/h1/proxy/vla/actions", json={}).status_code == 403
    assert len(seen) == 1


def test_direct_permanent_delete_does_not_leave_recoverable_trash(setup):
    p, c, m = setup
    request = {**body(p), "episode_id": "data-1"}
    assert c.post("/api/v1/datasets/data-1/delete-permanently", json={**request, "confirm": False}).status_code == 409
    assert c.post("/api/v1/datasets/data-1/delete-permanently", json=request).json()["state"] == "PURGED"
    assert not (p.var / "datasets/data-1").exists() and not trash_list(p)
    assert c.post("/api/v1/datasets/data-1/delete-permanently", json=request).json()["already_purged"]
    with pytest.raises(ValueError, match="已删除"):
        create_upload(p, m, "admin")


def test_direct_delete_interrupted_cleanup_cannot_restore(setup, monkeypatch):
    import xr_lerobot.dataset_management as module
    p, c, m = setup
    request = {**body(p), "episode_id": "data-1"}
    original = module.shutil.rmtree
    monkeypatch.setattr(module.shutil, "rmtree", lambda path: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        module.delete_permanently(p, "data-1", request, "admin")
    assert trash_list(p)[0]["state"] == "PURGING"
    with pytest.raises(ValueError, match="不能恢复"):
        restore(p, "data-1", request, "admin")
    monkeypatch.setattr(module.shutil, "rmtree", original)
    assert module.delete_permanently(p, "data-1", request, "admin")["state"] == "PURGED"
    assert not trash_list(p)


def test_direct_delete_rejects_active_dependency(setup):
    p, c, m = setup
    request = {**body(p), "episode_id": "data-1"}
    p.new_job("training", {"dataset_id": "data-1"})
    assert c.post("/api/v1/datasets/data-1/delete-permanently", json=request).status_code == 409
    assert (p.var / "datasets/data-1/state.jsonl").exists()


def test_legacy_short_id_and_missing_files_can_delete_and_restore(setup):
    p, c, original = setup
    legacy = {k:v for k,v in original.items() if k != 'files'}
    legacy['episode_id'] = 'data'
    manifest = p.var / 'datasets/data-1/manifest.json'
    atomic_json(manifest, legacy)
    before = manifest.read_bytes()
    row = c.get('/api/v1/datasets').json()[0]
    assert row['episode_id'] == 'data-1' and row['stored_episode_id'] == 'data'
    assert row['storage_bytes'] == len(b'test-video-and-state')
    assert c.get('/api/v1/datasets/data-1').json() == row
    request = body(p)
    assert c.post('/api/v1/datasets/data-1/trash', json=request).status_code == 200
    assert not c.get('/api/v1/datasets').json()
    trashed = c.get('/api/v1/dataset-trash').json()[0]
    assert trashed['manifest_hash'] == request['manifest_hash']
    assert trashed['bytes'] == len(b'test-video-and-state')
    assert c.post('/api/v1/datasets/data-1/restore', json=request).status_code == 200
    assert manifest.read_bytes() == before


def test_legacy_inventory_change_requires_new_confirmation(setup):
    p, c, m = setup
    atomic_json(p.var/'datasets/data-1/manifest.json', {k:v for k,v in m.items() if k!='files'})
    request = body(p)
    (p.var/'datasets/data-1/state.jsonl').write_bytes(b'changed')
    assert c.post('/api/v1/datasets/data-1/trash',json=request).status_code == 409
    assert (p.var/'datasets/data-1/state.jsonl').read_bytes() == b'changed'


def test_legacy_purge_can_resume_after_payload_was_removed(setup, monkeypatch):
    import xr_lerobot.dataset_management as module
    p, c, m = setup
    atomic_json(p.var/'datasets/data-1/manifest.json', {k:v for k,v in m.items() if k!='files'})
    request = {**body(p), 'episode_id':'data-1'}
    move_to_trash(p,'data-1',request,'admin')
    remove = module.shutil.rmtree
    def interrupted(path):
        remove(path)
        raise OSError('interrupted after removal')
    monkeypatch.setattr(module.shutil,'rmtree',interrupted)
    with pytest.raises(OSError):purge(p,'data-1',request,'admin')
    assert trash_list(p)[0]['manifest_hash'] == request['manifest_hash']
    monkeypatch.setattr(module.shutil,'rmtree',remove)
    assert purge(p,'data-1',request,'admin')['state'] == 'PURGED'


def test_legacy_alias_dependency_is_still_blocked(setup):
    p,c,m=setup
    atomic_json(p.var/'datasets/data-1/manifest.json',{k:v for k,v in {**m,'episode_id':'old-short-id'}.items() if k!='files'})
    p.new_job('training',{'dataset_id':'old-short-id'})
    assert summary(p,'data-1')['blockers']
    assert c.post('/api/v1/datasets/data-1/trash',json=body(p)).status_code == 409


def test_zero_file_manifest_can_be_removed(setup):
    p,c,m=setup
    (p.var/'datasets/data-1/state.jsonl').unlink()
    atomic_json(p.var/'datasets/data-1/manifest.json',{**m,'files':[],'samples':0})
    assert summary(p,'data-1')['bytes'] == 0
    assert c.post('/api/v1/datasets/data-1/trash',json=body(p)).status_code == 200


def test_trash_purge_resumes_interrupted_move_from_active_directory(setup, monkeypatch):
    from xr_lerobot.dataset_management import delete_permanently

    p, c, _ = setup
    request = {**body(p), "episode_id": "data-1"}
    active = p.var / "datasets/data-1"
    original = Path.rename

    def interrupt(path, target):
        if path == active:
            raise OSError("interrupted before moving the dataset")
        return original(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", interrupt)
        with pytest.raises(OSError):
            delete_permanently(p, "data-1", request, "admin")

    assert active.is_dir()
    assert trash_list(p)[0]["state"] == "PURGING"
    assert c.post("/api/v1/datasets/data-1/restore", json=request).status_code == 409
    response = c.post("/api/v1/datasets/data-1/purge", json=request)
    assert response.json()["state"] == "PURGED"
    assert not active.exists() and not trash_list(p)
    assert c.get("/api/v1/datasets").json() == []


def test_old_purge_record_does_not_claim_success_for_active_dataset(setup):
    p, c, _ = setup
    request = {**body(p), "episode_id": "data-1"}
    p.db.put("dataset_lifecycle", "data-1", {"state": "PURGED", "manifest_hash": request["manifest_hash"]})
    assert c.post("/api/v1/datasets/data-1/purge", json=request).status_code == 404
    assert c.post("/api/v1/datasets/data-1/delete-permanently", json=request).json()["state"] == "PURGED"
    assert not (p.var / "datasets/data-1").exists()
