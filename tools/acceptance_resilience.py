"""Real two-host API interruption; leaves fixture and originals for inspection."""
import hashlib
import json
import subprocess
import time
import uuid
from acceptance import ROOT, ROS, call, clients, host, remote_root, wait


def control(action):
    subprocess.run([str(ROS / "tools/xrctl"), "lerobot", action, "local"], check=True, cwd=ROS)


def main():
    pc, h1 = clients
    pid = call(pc, "identity")["device_id"]
    eid = "network-fixture-" + uuid.uuid4().hex[:12]
    script = f"""
from pathlib import Path
from xr_lerobot.core import Platform, SCHEMA, atomic_json, digest
p = Platform({remote_root!r})
folder = p.var / 'datasets' / {eid!r}
folder.mkdir()
with (folder / 'payload.bin').open('wb') as f:
    for i in range(32):
        f.write(bytes([i]) * (4 * 1024 * 1024))
atomic_json(folder / 'manifest.json', {{'schema':SCHEMA,'episode_id':{eid!r},'state':'SEALED','category':'observation-only','kind':'dataset','provenance':'network fault fixture, not sensor data','files':[{{'path':'payload.bin','size':(folder/'payload.bin').stat().st_size,'sha256':digest(folder/'payload.bin')}}]}})
"""
    subprocess.run(["ssh", "-o", "BatchMode=yes", host, remote_root + "/.venv-agent/bin/python -"], input=script, text=True, check=True)
    transfer = call(h1, "transfers", {"episode_id": eid, "target_device_id": pid})
    interrupted = False
    before = None
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            source = call(h1, "jobs/" + transfer["id"])
            if source.get("bytes_sent", 0) >= 4 * 1024**2 and source["state"] == "PULLING":
                before = source["bytes_sent"]
                control("stop")
                interrupted = True
                break
            if source["state"] == "SUCCEEDED":
                raise RuntimeError("Transfer too fast to interrupt; no interruption evidence")
            time.sleep(.1)
        assert interrupted, "did not reach persisted block"
        time.sleep(2)
    finally:
        if interrupted:
            control("start")
    identity = call(pc, "identity")
    assert identity["device_id"] == pid
    result = wait(h1, transfer, timeout=210)
    src, dst = call(h1, "datasets/" + eid), call(pc, "datasets/" + eid)
    assert src == dst
    repeat = wait(h1, call(h1, "transfers", {"episode_id": eid, "target_device_id": pid}), timeout=60)
    assert call(pc, "datasets/" + eid) == src
    report = {"fixture": eid, "interrupted_after_bytes": before, "identity_preserved": True, "resumed": result, "duplicate": repeat, "source_retained": True}
    (ROOT / "var/acceptance-resilience.json").write_text(json.dumps(report, indent=2))
    print("real service interruption / restart / resume / deduplication OK", flush=True)


if __name__ == "__main__":
    main()
