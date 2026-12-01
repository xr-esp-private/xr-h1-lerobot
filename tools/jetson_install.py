#!/usr/bin/env python3
"""Install the Jetson inference runtime. This does not start a web service.

Run it on the Orin board, from a checkout of this repository:

    python3 tools/jetson_install.py
    sudo python3 tools/jetson_install.py --apply --now 2026-11-23T05:40:00Z

Without --apply it only prints what it found. The CUDA packages are the
JetPack packages for this board, and the PyTorch wheel is the aarch64 CUDA
13.2 build. The desktop CUDA 12.8 lock is not installed here.
"""
from __future__ import annotations

import argparse
import os
import pwd
import secrets
import shutil
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = Path("/home/nvidia/xr-h1-jetson-inference")
UNIT_NAME = "xr-jetson-inference.service"


def run(argv: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    print("+", " ".join(argv), flush=True)
    return subprocess.run(argv, check=check)


def read_text(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def board_report() -> dict:
    release = read_text(Path("/etc/nv_tegra_release")).strip()
    model = read_text(Path("/proc/device-tree/model")).replace("\x00", "").strip()
    return {
        "model": model,
        "tegra": release.splitlines()[0] if release else "",
        "arch": os.uname().machine,
        "nvcc": shutil.which("nvcc") or "",
    }


def require_board(report: dict):
    if report["arch"] != "aarch64" or "R39" not in report["tegra"] or "Orin" not in report["model"]:
        raise SystemExit("这个安装脚本只用于 L4T R39 的 Jetson Orin。当前: " + str(report))


def ensure_clock(now: str | None):
    year = int(subprocess.check_output(["date", "+%Y"], text=True).strip() or "0")
    if year >= 2026:
        print("时钟可用", flush=True)
        return
    if not now:
        raise SystemExit("板上时钟早于 2026，安装会无法校验下载证书。请加上 --now 2026-11-23T05:40:00Z")
    run(["date", "-u", "-s", now])


def install_jetpack():
    if shutil.which("nvcc"):
        print("已有 nvcc，跳过 nvidia-jetpack", flush=True)
        return
    run(["apt-get", "update"])
    run(["apt-get", "install", "-y", "nvidia-jetpack"])


def install_python(root: Path):
    venv = root / ".venv"
    python = venv / "bin/python"
    if not python.exists():
        run([sys.executable, "-m", "venv", str(venv)])
    run([str(python), "-m", "pip", "install", "--upgrade", "pip"])
    filtered = []
    for line in (ROOT / "config/locks/collector-ml.txt").read_text().splitlines():
        if line.startswith(("torch==", "torchvision==", "nvidia-")):
            continue
        filtered.append(line)
    requirement = root / "config/jetson-ml.txt"
    requirement.parent.mkdir(parents=True, exist_ok=True)
    requirement.write_text("\n".join(filtered) + "\n")
    print("+ pip install jetson ml requirements", flush=True)
    subprocess.run([str(python), "-m", "pip", "install", "-r", str(requirement)], check=True, cwd=ROOT)
    run([str(python), "-m", "pip", "install", "--pre", "torch", "torchvision",
         "--extra-index-url", "https://download.pytorch.org/whl/cu132"])
    code = (
        "import torch\n"
        "x=torch.ones(2, device='cuda')\n"
        "print(torch.__version__, (x+x).tolist())\n"
    )
    run([str(python), "-c", code])
    run([str(python), "-m", "pip", "install", "-e", str(ROOT)])


def internal_endpoint() -> tuple[str, str]:
    """Current address on the RK link, plus the MAC the RK will pin."""
    try:
        import json
        rows = json.loads(subprocess.check_output(["ip", "-j", "-4", "addr"], text=True, timeout=2))
    except (OSError, subprocess.SubprocessError, ValueError):
        return "192.168.251.2", ""
    for row in rows:
        mac = str(row.get("address") or "")
        for info in row.get("addr_info", []):
            local = str(info.get("local") or "")
            if local.startswith("192.168.251."):
                return local, mac
    return "192.168.251.2", ""


def write_runtime(root: Path) -> str:
    token_path = root / "config/jetson-inference.token"
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token = token_path.read_text().strip() if token_path.exists() else secrets.token_hex(24)
    token_path.write_text(token + "\n")
    token_path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    host, _mac = internal_endpoint()
    config = {
        "bind": host,
        "port": 8096,
        "token": token,
        "model_root": str(root / "models"),
        "worker_python": str(root / ".venv/bin/python"),
        "worker_script": str(ROOT / "tools/live_policy_worker.py"),
    }
    import json
    path = root / "config/jetson-inference.json"
    path.write_text(json.dumps(config, indent=2) + "\n")
    path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    (root / "models").mkdir(parents=True, exist_ok=True)
    return token


def board_user() -> str:
    return os.environ.get("SUDO_USER") or os.environ.get("USER") or "nvidia"


def write_unit(root: Path):
    user = board_user()
    home = Path(pwd.getpwnam(user).pw_dir)
    unit = textwrap.dedent(f"""\
        [Unit]
        Description=XR H1 Jetson inference service
        After=network-online.target
        Wants=network-online.target

        [Service]
        Type=simple
        WorkingDirectory={ROOT}
        ExecStart={root / ".venv/bin/python"} {ROOT / "tools/jetson_inference_service.py"} --config {root / "config/jetson-inference.json"}
        Restart=on-failure
        RestartSec=3
        NoNewPrivileges=true
        UMask=0077

        [Install]
        WantedBy=default.target
        """)
    destination = home / ".config/systemd/user" / UNIT_NAME
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(unit)
    shutil.chown(destination, user)
    run(["loginctl", "enable-linger", user])
    uid = pwd.getpwnam(user).pw_uid
    environment = {**os.environ, "XDG_RUNTIME_DIR": f"/run/user/{uid}", "HOME": str(home)}
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, user=user, env=environment)


def main():
    parser = argparse.ArgumentParser(description="为 Orin 安装无网页的推理环境")
    parser.add_argument("--apply", action="store_true", help="真正安装；不加这个参数只做检查")
    parser.add_argument("--now", help="时钟错误时用于拨正的 UTC 时间，例如 2026-11-23T05:40:00Z")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    args = parser.parse_args()
    report = board_report()
    print(report, flush=True)
    if not args.apply:
        print("未修改系统。确认后再执行 --apply。", flush=True)
        return
    if os.geteuid() != 0:
        raise SystemExit("安装 CUDA 需要 sudo python3 tools/jetson_install.py --apply")
    require_board(report)
    ensure_clock(args.now)
    install_jetpack()
    install_python(args.root)
    token = write_runtime(args.root)
    user = board_user()
    for path in args.root.rglob("*"):
        shutil.chown(path, user)
    shutil.chown(args.root, user)
    write_unit(args.root)
    host, mac = internal_endpoint()
    print(textwrap.dedent(f"""\
        计算板推理环境已安装，服务未监听网页端口。
        整机 config/local.json 增加：
        "jetson_inference": {{
          "host": "{host}",
          "interface": "orin0",
          "mac": "{mac}",
          "port": 8096,
          "user": "{os.environ.get('SUDO_USER') or 'nvidia'}",
          "remote_root": "{args.root}",
          "token": "{token}"
        }}
        下次开机地址变了，整机会按这块网卡的 MAC 在 orin0 上重新找到它，并写回 local.json。
        token 同时写在 {args.root}/config/jetson-inference.token
        """), flush=True)


if __name__ == "__main__":
    main()
