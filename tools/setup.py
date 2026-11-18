"""Portable installation from a clean checkout; no stored device identity is copied."""
import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def commands(role, root=ROOT, python=sys.executable, source_url=None, device="auto"):
    source = json.loads((ROOT / "config/source.json").read_text())
    vendor = root / "vendor/lerobot"
    result = []
    repository = source_url or source["repository"]
    if not (vendor / ".git").exists():
        result += [["git", "init", str(vendor)], ["git", "-C", str(vendor), "remote", "add", "origin", repository],
            ["git", "-C", str(vendor), "fetch", "--depth", "1", "origin", source["commit"]],
            ["git", "-C", str(vendor), "checkout", "--detach", "FETCH_HEAD"]]
    env=".venv-agent"
    result.append([python,"-m","venv",str(root/env)])
    result.append([str(root/env/"bin/python"),"-m","pip","install","--timeout","300","--no-deps",
        "-r",f"config/locks/{role}-agent.txt"])
    result.append([python,str(root/"tools/install_ml.py"),"--role",role,"--device",device])
    return result


def verify_vendor(root=ROOT):
    source = json.loads((ROOT / "config/source.json").read_text())
    actual = subprocess.check_output(["git", "-C", str(root / "vendor/lerobot"), "rev-parse", "HEAD"], text=True).strip()
    if actual != source["commit"]:
        raise RuntimeError("LeRobot 源码提交不一致；请核对 config/source.json，不继续安装")


def main():
    parser = argparse.ArgumentParser(description="从干净仓库安装采集端或训练端")
    parser.add_argument("--role", choices=("collector", "trainer"), required=True)
    parser.add_argument("--host", help="优先使用的局域网 IPv4，可省略")
    parser.add_argument("--interface", help="多网卡时指定用于设备发现的网卡名")
    parser.add_argument("--console-url", default="http://127.0.0.1:8088")
    parser.add_argument("--source-url", help="案例仓库镜像 URL；仍必须包含固定提交")
    parser.add_argument("--device", default="auto", choices=("auto", "cpu", "cuda"), help="默认自动选择训练设备")
    parser.add_argument("--skip-ui", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    import ipaddress
    if args.host:
        ipaddress.IPv4Address(args.host)
    if sys.version_info[:2] != (3, 12):
        parser.error("精确锁要求 Python 3.12")
    machine = platform.machine()
    if (args.role == "trainer" and machine != "x86_64") or (args.role == "collector" and machine not in ("aarch64", "arm64")):
        parser.error("trainer 锁用于 x86_64 CPU/CUDA，collector 锁用于 ARM64")
    config = ROOT / "config/local.json"
    if config.exists() and json.loads(config.read_text())["role"] != args.role:
        parser.error("已有设备角色不同；请使用独立目录，避免复用另一角色的身份")
    steps = commands(args.role, source_url=args.source_url, device=args.device)
    if args.role == "trainer":
        steps += [[str(ROOT / ".venv-agent/bin/python"), "-c", "from xr_lerobot.leader.native import build; print(build())"]]
    if not args.skip_ui:
        steps += [["npm", "ci", "--prefix", str(ROOT / "frontend")], ["npm", "run", "build", "--prefix", str(ROOT / "frontend")]]
    if args.dry_run:
        print(json.dumps({"root": str(ROOT), "role": args.role, "commands": steps}, indent=2))
        return
    verified = False
    for argv in steps:
        if not verified and argv[0] != "git":
            verify_vendor()
            verified = True
        subprocess.run(argv, cwd=ROOT, check=True)
    config = ROOT / "config/local.json"
    if not config.exists():
        value = json.loads((ROOT / f"config/{args.role}.json").read_text())
        value.pop("host", None)
        if args.host:
            value["host"] = args.host
        if args.interface:
            value["discovery_interface"] = args.interface
        value.update(console_url=args.console_url, ml_device=args.device if args.role=="trainer" else "cpu")
        config.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    subprocess.run([str(ROOT / ".venv-agent/bin/xr-lerobot"), "init", "--root", str(ROOT), "--role", args.role], check=True)
    print("安装完成；使用 tools/service.py 安装服务，或相邻 ROS tools/xrctl lerobot apply。")


if __name__ == "__main__":
    main()
