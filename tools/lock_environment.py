"""Save per-device exact dependency snapshots; paths are project-relative."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
role = json.loads((ROOT / "config/local.json").read_text())["role"]
folder = ROOT / "config/locks"
folder.mkdir(exist_ok=True)
for kind, env in (("agent", ".venv-agent"), ("ml", ".venv-lerobot")):
    script = "import importlib.metadata,json; print(json.dumps({d.metadata['Name'].lower():d.version for d in importlib.metadata.distributions()}))"
    packages = json.loads(subprocess.check_output([str(ROOT / env / "bin/python"), "-c", script], text=True))
    packages.pop("lerobot" if kind == "ml" else "xr-h1-lerobot", None)
    lines = [f"# {role} / Python 3.12 / {kind}; install from project root."]
    lines.extend(f"{k}=={v}" for k, v in sorted(packages.items()))
    lines.append("-e ./vendor/lerobot" if kind == "ml" else "-e .")
    (folder / f"{role}-{kind}.txt").write_text("\n".join(lines) + "\n")
    print(f"locked {role}-{kind}: {len(packages)} packages")
