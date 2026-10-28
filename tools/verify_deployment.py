import hashlib
import json
import subprocess
import httpx
from acceptance import ROOT, call, clients, host, remote_root
from xr_lerobot.core import Platform

files = sorted([*ROOT.glob("src/xr_lerobot/**/*.py"), *[f for f in (ROOT / "vendor/xr_arm_reference").rglob("*") if f.is_file()], *ROOT.glob("tools/native/*"), *[f for f in (ROOT / "frontend/src").rglob("*") if f.is_file()], *ROOT.glob("tools/*.py"), *ROOT.glob("config/locks/*.txt"), *[ROOT / "config" / n for n in ("source.json", "vlm-assets.json", "trainer.json", "collector.json")], *ROOT.glob("frontend/dist/assets/*"), ROOT / "frontend/dist/index.html", ROOT / "vendor/lerobot/pyproject.toml"])
local = {str(f.relative_to(ROOT)): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
script = f"""
import hashlib,json
from pathlib import Path
root=Path({remote_root!r})
names={list(local)!r}
print(json.dumps({{n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in names}}))
"""
remote = json.loads(subprocess.check_output(["ssh", "-o", "BatchMode=yes", host, remote_root + "/.venv-agent/bin/python -"], input=script, text=True))
assert local == remote, "deployed source/static hashes differ"
report = {"source_hashes": local, "endpoints": []}
for client in clients:
    response = client.get("/")
    response.raise_for_status()
    assert hashlib.sha256(response.content).hexdigest() == local["frontend/dist/index.html"]
    for name in local:
        if name.startswith("frontend/dist/assets/"):
            response = client.get("/" + name.removeprefix("frontend/dist/"))
            response.raise_for_status()
            assert hashlib.sha256(response.content).hexdigest() == local[name]
    report["endpoints"].append({"health": call(client, "health"), "capabilities": call(client, "capabilities"), "devices": call(client, "devices")})
response = httpx.get("http://" + host.split("@")[1] + ":8088/api/status", timeout=5, trust_env=False)
response.raise_for_status()
report["existing_console_ok"] = True
script = f"from xr_lerobot.core import Platform; import json; print(json.dumps(Platform({remote_root!r}).db.all('discovered')))"
discovered = json.loads(subprocess.check_output(["ssh", "-o", "BatchMode=yes", host, remote_root + "/.venv-agent/bin/python -"], input=script, text=True))
report["discovery_observations"] = {"pc": Platform(ROOT).db.all("discovered"), "h1": discovered}
(ROOT / "var/acceptance-deployment.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
print("both live services / source and static hashes / original console OK", flush=True)
