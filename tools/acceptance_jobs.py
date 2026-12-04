import json
import os
import subprocess
from pathlib import Path
import time
import uuid
from acceptance import ROOT, ROS, call, clients

pc = clients[0]
dataset = next(d for d in call(pc, "datasets") if d["category"] == "trainable")
spec = {"dataset_id": dataset["episode_id"], "steps": 100000, "batch_size": 2, "preset": "act-smoke"}
key = str(uuid.uuid4())

def start():
    response = pc.post("/api/v1/training-jobs", json=spec, headers={"X-Idempotency-Key": key})
    response.raise_for_status()
    return response.json()

job = start()
assert start()["id"] == job["id"]
response = pc.post("/api/v1/training-jobs", json=spec)
assert response.status_code == 409
for _ in range(120):
    metrics = call(pc, f"jobs/{job['id']}/metrics")
    if len(metrics) >= 2:
        break
    state = call(pc, f"jobs/{job['id']}")
    if state["state"] == "FAILED":
        raise RuntimeError(state.get("error"))
    time.sleep(.5)
else:
    raise RuntimeError("training metrics timeout")
call(pc, f"jobs/{job['id']}/cancel", {})
for _ in range(30):
    state = call(pc, f"jobs/{job['id']}")
    if state["state"] == "CANCELLED":
        break
    time.sleep(.5)
assert state["state"] == "CANCELLED"
try:
    os.killpg(state["pid"], 0)
except ProcessLookupError:
    pass
else:
    raise RuntimeError("worker group remains alive")
checkpoint = ROOT / "var/jobs" / job["id"] / "checkpoints/policy/model.safetensors"
assert checkpoint.exists(), "cancel lost completed checkpoint"
verify = "from safetensors import safe_open\nimport sys\nwith safe_open(sys.argv[1],framework='pt') as f:\n assert len(f.keys())>0\n"
subprocess.run([str(Path.home() / ".venvs/h1-lerobot/bin/python"), "-c", verify, str(checkpoint)], check=True)
cancelled = state
key = str(uuid.uuid4())
next_job = start()
for _ in range(120):
    state = call(pc, f"jobs/{next_job['id']}")
    if call(pc, f"jobs/{next_job['id']}/metrics") and (ROOT / "var/jobs" / next_job["id"] / "checkpoints/policy/model.safetensors").exists():
        break
    if state["state"] == "FAILED":
        raise RuntimeError(state.get("error"))
    time.sleep(.5)
assert state.get("pid")
subprocess.run([str(ROS / "tools/xrctl"), "lerobot", "restart", "local"], check=True, cwd=ROS)
state = call(pc, f"jobs/{next_job['id']}")
assert state["state"] == "INTERRUPTED"
checkpoint = ROOT / "var/jobs" / next_job["id"] / "checkpoints/policy/model.safetensors"
subprocess.run([str(Path.home() / ".venvs/h1-lerobot/bin/python"), "-c", verify, str(checkpoint)], check=True)
try:
    os.killpg(state["pid"], 0)
except ProcessLookupError:
    pass
else:
    raise RuntimeError("restart left worker group alive")
(ROOT / "var/acceptance-jobs.json").write_text(json.dumps({"idempotency": True, "single_gpu_guard": True, "cancelled": cancelled, "interrupted": state, "checkpoint_retained": True}, indent=2))
print("idempotent launch / single GPU / cancellation / API restart / checkpoint retained OK", flush=True)
