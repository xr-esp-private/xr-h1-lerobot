import json

import httpx

from xr_lerobot.collector import record
from test_platform import p


def test_camera_failure_preserves_read_only_observation(p, monkeypatch):
    p.config.update(role="collector", console_url="http://console")
    requests = []
    real_client = httpx.Client
    def serve(request):
        requests.append((request.method, request.url.path))
        if request.url.path == "/api/status":
            sides = {s: {"joints": [{"name": f"{s}_verified_{i}", "position_rad": 0.0} for i in range(7)], "gripper": {"valid": False}} for s in ("left", "right")}
            return httpx.Response(200, json={"arms": {"available": True, "fresh": True, "age_seconds": .01, "state_space": "raw_motor", "arms": sides}})
        return httpx.Response(503, text="camera unplugged fixture")
    monkeypatch.setattr("xr_lerobot.collector.httpx.Client", lambda **kw: real_client(transport=httpx.MockTransport(serve), **kw))
    job, _ = p.new_job("collection", {"task": "failure test", "duration_s": 1, "fps": 5, "cameras": ["left"]})
    record(p, job)
    folder = p.var / "datasets" / job["id"]
    manifest = json.loads((folder / "manifest.json").read_text())
    assert p.db.get("job", job["id"])["state"] == "FAILED"
    assert manifest["category"] == "observation-only" and manifest["quality"]["camera_frames"]["left"] == 0
    assert manifest["joint_names"][0] == "left_verified_0"
    rows = [json.loads(line) for line in (folder / "observations.jsonl").read_text().splitlines()]
    assert rows and all(row["action"] is None for row in rows)
    assert all(method == "GET" for method, _ in requests)
    assert {path for _, path in requests} == {"/api/status", "/api/cameras/left/frame.jpg"}
