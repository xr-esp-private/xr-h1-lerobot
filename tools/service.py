"""Standalone allowlisted service management for a newly provisioned board."""
import argparse
import os
import pwd
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from xr_lerobot.runtime_env import official_python  # noqa: E402


def usb_helper_command(root=ROOT, user=None):
    user = user or pwd.getpwuid(os.getuid()).pw_name
    return ['sudo', '/usr/bin/python3', str(root / 'tools/install_usb_mapping.py'), '--user', user]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("install", "start", "stop", "restart", "status"))
    args = parser.parse_args()
    prefix = ["systemctl", "--user"]
    if args.action == "install":
        # Main installer and subsequent upgrades both enter here. sudo handles
        # the OS password prompt once; the web process never gets root access.
        print('配置网页 USB 绑定服务（如提示，请输入本机管理员密码）…', flush=True)
        subprocess.run(usb_helper_command(), check=True)
        unit = "\n".join(["[Unit]", "Description=XR H1 Embodied Intelligence", "After=network-online.target", "[Service]",
            f"WorkingDirectory={ROOT}",
            f"ExecStart={official_python()} -m xr_lerobot.cli serve --root {ROOT}", "Restart=on-failure", "RestartSec=3",
            "TimeoutStopSec=30", "KillMode=control-group", "UMask=0077", "NoNewPrivileges=true", "[Install]",
            "WantedBy=" + "default.target", ""])
        path = Path.home() / ".config/systemd/user/xr-lerobot.service"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(unit)
        subprocess.run(prefix + ["daemon-reload"], check=True)
        subprocess.run(prefix + ["enable", "--now", "xr-lerobot.service"], check=True)
        subprocess.run(prefix + ["restart", "xr-lerobot.service"], check=True)
    else:
        subprocess.run(prefix + [args.action, "xr-lerobot.service", "--no-pager"], check=True)
    if args.action in ("install", "start", "restart"):
        subprocess.run([str(official_python()), "-m", "xr_lerobot.cli", "wait", "--root", str(ROOT)], check=True)


if __name__ == "__main__":
    main()
