"""Legacy helper: report direct web access, without printing any credentials."""
import argparse
from pathlib import Path

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--remote", action="store_true")
args = parser.parse_args()
if args.remote:
    values = dict(line.strip().split("=", 1) for line in (root.parent / "xr-h1-ros2/.env.xr-sync").read_text().splitlines() if line.startswith("XR_SYNC_"))
    url = "http://" + values["XR_SYNC_HOST"].split("@")[-1] + ":8092"
else:
    url = "http://localhost:8092"
print(url + " — 无需登录")
