import json
from pathlib import Path

import pytest

from xr_lerobot import exporting
from xr_lerobot.core import Platform, atomic_json


@pytest.mark.parametrize("outcome", ["incompatible", "failed", "cancelled", "success"])
def test_export_checks_environment_and_cleans_unpublished_output(tmp_path, monkeypatch, outcome):
    p = Platform(tmp_path, {"role": "trainer", "name": "export-test", "host": "127.0.0.1",
                            "port": 8092, "min_free_bytes": 0})
    ids = ["clip-a", "clip-b"]
    values = []
    for i, did in enumerate(ids):
        manifest = {"episode_id": did, "active_side": "left", "leader_profile_version": "profile",
                    "mapping_version": "mapping", "action_contract": {}, "calibration_version": "calibration",
                    "task": "export", "fps": 5,
                    "environment": {"id": str(i) if outcome == "incompatible" else "shared",
                                    "position_rad": [0.] * 14, "gripper_opening": [0., 0.]}}
        atomic_json(p.var / "datasets" / did / "manifest.json", manifest)
        values.append((manifest, []))
    monkeypatch.setattr(exporting, "bundle", lambda _: values)
    job, _ = p.new_job("dataset-export", {"dataset_ids": ids, "downsample": "none"})
    job_dir = p.var / "jobs" / job["id"]
    published = p.var / "datasets" / job["id"]
    calls = []

    def worker(*_):
        calls.append(outcome)
        output = Path(json.loads((job_dir / "export-request.json").read_text())["output"])
        assert output.parent.parent == job_dir and not published.exists()
        atomic_json(output / "meta/info.json", {"total_frames": 3, "total_episodes": 2})
        if outcome == "failed":
            raise ValueError("worker failed")
        return outcome != "cancelled"

    monkeypatch.setattr(exporting, "worker", worker)
    if outcome in ("failed", "incompatible"):
        message = "worker failed" if outcome == "failed" else "作业姿态版本不同"
        with pytest.raises(ValueError, match=message):
            exporting.export(p, job)
    else:
        exporting.export(p, job)

    assert calls == ([] if outcome == "incompatible" else [outcome])
    assert not list(job_dir.glob("export-*/*"))
    assert published.exists() == (outcome == "success")
    if outcome == "success":
        manifest = json.loads((published / "manifest.json").read_text())
        assert manifest["source_episode_ids"] == ids
        assert p.db.get("job", job["id"])["state"] == "SUCCEEDED"
