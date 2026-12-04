"""Standalone allowlisted service management for a newly provisioned board."""
import argparse
import json
import os
import pwd
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from xr_lerobot.runtime_env import official_python  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("install", "start", "stop", "restart", "status"))
    args = parser.parse_args()
    role = json.loads((ROOT / "config/local.json").read_text())["role"]
    user_service = role == "trainer"
    prefix = ["systemctl", "--user"] if user_service else (["systemctl"] if os.geteuid() == 0 else ["sudo", "systemctl"])
    if args.action == "install":
        user = pwd.getpwuid(os.getuid()).pw_name
        unit = "\n".join(["[Unit]", "Description=XR H1 Embodied Intelligence", "After=network-online.target", "[Service]",
            *([] if user_service else [f"User={user}"]), f"WorkingDirectory={ROOT}",
            f"ExecStart={official_python()} -m xr_lerobot.cli serve --root {ROOT}", "Restart=on-failure", "RestartSec=3",
            "TimeoutStopSec=30", "KillMode=control-group", "UMask=0077", "NoNewPrivileges=true", "[Install]",
            "WantedBy=" + ("default.target" if user_service else "multi-user.target"), ""])
        if user_service:
            path = Path.home() / ".config/systemd/user/xr-lerobot.service"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(unit)
        else:
            temporary = ROOT / "config/xr-lerobot.service"
            temporary.write_text(unit)
            subprocess.run((["install"] if os.geteuid() == 0 else ["sudo", "install"]) + ["-m", "0644", str(temporary),
                "/etc/systemd/system/xr-lerobot.service"], check=True)
        subprocess.run(prefix + ["daemon-reload"], check=True)
        subprocess.run(prefix + ["enable", "--now", "xr-lerobot.service"], check=True)
        subprocess.run(prefix + ["restart", "xr-lerobot.service"], check=True)
    else:
        subprocess.run(prefix + [args.action, "xr-lerobot.service", "--no-pager"], check=True)
    if args.action in ("install", "start", "restart"):
        subprocess.run([str(official_python()), "-m", "xr_lerobot.cli", "wait", "--root", str(ROOT)], check=True)


if __name__ == "__main__":
    main()
