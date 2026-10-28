import json
import subprocess
import time
from acceptance import ROOT, ROS, call, clients, host, remote_root

h1 = clients[1]
identity = call(h1, "identity")
sealed = call(h1, "datasets")
job = call(h1, "collections", {"task": "录制进程重启恢复验收", "cameras": ["left"], "fps": 5, "duration_s": 60})
for _ in range(40):
    state = call(h1, "jobs/" + job["id"])
    if state.get("samples", 0) >= 5:
        break
    time.sleep(.2)
assert state.get("samples", 0) >= 5
subprocess.run([str(ROS / "tools/xrctl"), "lerobot", "restart", "remote"], check=True, cwd=ROS)
assert call(h1, "identity")["device_id"] == identity["device_id"]
assert call(h1, "jobs/" + job["id"])["state"] == "INTERRUPTED"
after = {d["episode_id"]: d for d in call(h1, "datasets")}
assert all(after[d["episode_id"]] == d for d in sealed)
script = f"""
import json
from pathlib import Path
folder=Path({remote_root!r})/'var/datasets'/{job['id']!r}
report=json.loads((folder/'recovery.json').read_text())
assert not (folder/'manifest.json').exists()
assert (folder/'observations.jsonl').stat().st_size>0
print(json.dumps(report))
"""
recovery = json.loads(subprocess.check_output(["ssh", "-o", "BatchMode=yes", host, remote_root + "/.venv-agent/bin/python -"], input=script, text=True))
(ROOT / "var/acceptance-collector-restart.json").write_text(json.dumps({"job_id": job["id"], "identity_preserved": True, "sealed_datasets_preserved": len(sealed), "recovery": recovery}, ensure_ascii=False, indent=2))
print("real collector restart / partial data quarantined / sealed data preserved OK", flush=True)
