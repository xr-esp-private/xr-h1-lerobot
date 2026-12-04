"""Save a snapshot of the official environment. Do not pin vendor/lerobot."""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
role = json.loads((ROOT / "config/local.json").read_text())["role"]
folder = ROOT / "config/locks"
folder.mkdir(exist_ok=True)
official = Path(os.environ.get("H1_LEROBOT_VENV", Path.home() / ".venvs" / "h1-lerobot"))
targets = [("agent", ROOT / ".venv-agent")]
if (official / "bin/python").is_file():
    targets.append(("ml", official))
else:
    print("skip ml lock: official venv is not installed")
for kind, env in targets:
    script = "import importlib.metadata,json; print(json.dumps({d.metadata['Name'].lower():d.version for d in importlib.metadata.distributions()}))"
    packages = json.loads(subprocess.check_output([str(env / "bin/python"), "-c", script], text=True))
    if kind == "agent":
        packages.pop("xr-h1-lerobot", None)
    lines = [f"# {role} / Python 3.12 / {kind}; torch and lerobot stay in the official H1 environment."]
    lines.extend(f"{k}=={v}" for k, v in sorted(packages.items()))
    if kind == "agent":
        lines.append("-e .")
    else:
        lines.append("# lerobot==0.6.1 torch==2.8.0 torchvision==0.23.0 are owned by the official installer")
    (folder / f"{role}-{kind}.txt").write_text("\n".join(lines) + "\n")
    print(f"locked {role}-{kind}: {len(packages)} packages")
