import hashlib
import json
import secrets
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from xr_lerobot.app import create_app
from xr_lerobot.core import CHUNK, SCHEMA, Platform, safe_file, validate_manifest, atomic_json


@pytest.fixture
def p(tmp_path):
    return Platform(tmp_path, {"role": "trainer", "name": "test", "host": "192.168.5.41", "port": 8092, "min_free_bytes": 0})


def manifest(content=b"hello", name="observations.jsonl", eid="episode-1"):
    return {"schema": SCHEMA, "episode_id": eid, "kind": "dataset", "category": "observation-only", "state": "SEALED",
            "files": [{"path": name, "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}]}


def client_for(p):
    return TestClient(create_app(p, discovery=False), base_url="http://testserver:8092")




def test_symlink_escape(p, tmp_path):
    folder = tmp_path / "root"
    folder.mkdir()
    (folder / "escape").symlink_to(tmp_path)
    with pytest.raises(ValueError):
        safe_file(folder, "escape/file")












def test_identity_restart_and_recovery(p):
    job, _ = p.new_job("transfer", {})
    training, _ = p.new_job("training", {})
    p.update_job(training["id"], state="RUNNING")
    new = Platform(p.root, p.config)
    new.recover()
    assert new.device_id == p.device_id
    assert new.db.get("job", job["id"])["state"] == "RETRYABLE"
    assert new.db.get("job", training["id"])["state"] == "INTERRUPTED"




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
