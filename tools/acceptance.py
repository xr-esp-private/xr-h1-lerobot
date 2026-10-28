"""Authorized read-only capture / data transfer acceptance. Never invokes robot motion."""
import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
ROS = ROOT.parent / "xr-h1-ros2"
values = dict(line.strip().split("=", 1) for line in (ROS / ".env.xr-sync").read_text().splitlines() if line.startswith("XR_SYNC_"))
host = values["XR_SYNC_HOST"]
remote_root = str(Path(values["XR_SYNC_REMOTE_ROOT"]).parent / "xr-h1-lerobot")
config = json.loads((ROOT / "config/local.json").read_text())
urls = [f"http://{config['host']}:{config['port']}", "http://" + host.split("@")[1] + ":8092"]
clients = [httpx.Client(base_url=url, timeout=15, trust_env=False) for url in urls]


def call(client, path, body=None):
    result = client.get("/api/v1/" + path) if body is None else client.post("/api/v1/" + path, json=body)
    if result.is_error:
        raise RuntimeError(f"{path}: {result.status_code} {result.text[:500]}")
    return result.json()


def wait(client, job, timeout=180):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        result = call(client, "jobs/" + job["id"])
        if result["state"] != last:
            print(job["kind"], result["state"], flush=True)
            last = result["state"]
        if result["state"] in ("SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"):
            if result["state"] != "SUCCEEDED":
                raise RuntimeError(result.get("error", result["state"]))
            return result
        time.sleep(1)
    raise RuntimeError("task timeout")


def main():
    pc, h1 = clients
    identities = [call(c, "identity") for c in clients]
    peers = call(pc, "devices")
    report = {"identities": identities, "before_pairing_discovery": peers, "captures": [], "transfers": []}
    if not any(d["device_id"] == identities[1]["device_id"] and d.get("paired") for d in peers):
        code = call(h1, "pairing-code", {})["code"]
        call(pc, "pairings", {"url": urls[1], "code": code})
    print("paired", flush=True)
    for i in range(2):
        job = call(h1, "collections", {"task": f"只读采集验收 {i+1}", "cameras": ["left"], "fps": 5, "duration_s": 4})
        result = wait(h1, job)
        report["captures"].append(result)
        transfer = call(h1, "transfers", {"episode_id": result["episode_id"], "target_device_id": identities[0]["device_id"]})
        report["transfers"].append(wait(h1, transfer))
        src = call(h1, "datasets/" + result["episode_id"])
        dst = call(pc, "datasets/" + result["episode_id"])
        assert src == dst and src["category"] == "observation-only"
        print("hashes and retained source OK", result["samples"], flush=True)
    report["after_pairing_devices"] = call(pc, "devices")
    (ROOT / "var/acceptance-capture.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print("capture/transfer acceptance OK", flush=True)


if __name__ == "__main__":
    main()
