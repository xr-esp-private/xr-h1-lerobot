"""Install the teaching workstation into its existing official H1 environment."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from xr_lerobot.configuration import load
from xr_lerobot.core import atomic_json
from xr_lerobot.runtime_env import official_python


def commands(root=ROOT, python=None, device="auto"):
    py = str(python or official_python())
    return [[py, str(root / "tools/install_ml.py"), "--device", device],
            [py, "-c", "from xr_lerobot.leader.native import build; print(build())"]]


def main():
    parser = argparse.ArgumentParser(description="安装单机有线示教与训练平台")
    parser.add_argument("--host", help="网页显示的本机 IPv4 地址")
    parser.add_argument("--interface", help="连接原厂整机的有线网卡，auto 自动检测（默认）")
    parser.add_argument("--device", default=None, choices=("auto", "cpu", "cuda"))
    parser.add_argument("--skip-ui", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.host:
        import ipaddress
        ipaddress.IPv4Address(args.host)
    if sys.version_info[:2] != (3, 12):
        parser.error("官方 H1 环境需要 Python 3.12")
    saved = load(ROOT)
    device = args.device or saved.get('ml_device', 'auto')
    steps = commands(device=device)
    if not args.skip_ui:
        steps += [["npm", "ci", "--prefix", str(ROOT / "frontend")],
                  ["npm", "run", "build", "--prefix", str(ROOT / "frontend")]]
    if args.dry_run:
        print(json.dumps({"root": str(ROOT), "commands": steps}, indent=2))
        return
    for argv in steps:
        subprocess.run(argv, cwd=ROOT, check=True)
    value = load(ROOT)
    value["ml_device"] = device
    value.setdefault("leader_layout", "vendor-handheld-v1")
    if args.host:
        value["host"] = args.host
    if args.interface:
        value["ros_direct_interface"] = args.interface
    atomic_json(ROOT / "config/local.json", value)
    subprocess.run([steps[0][0], "-m", "xr_lerobot.cli", "init", "--root", str(ROOT)], check=True)
    print("安装完成；使用 tools/service.py install 启动用户服务。")


if __name__ == "__main__":
    main()
