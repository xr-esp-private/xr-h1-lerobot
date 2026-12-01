"""Non-motion official runtime probe. Never construct a robot or initialize ROS."""
import importlib
import importlib.metadata as metadata
import json
import sys
from pathlib import Path


def probe():
    versions = {name: metadata.version(name) for name in ("lerobot", "lerobot_robot_onero_h1", "torch", "numpy")}
    if versions["lerobot"] != "0.6.1" or versions["lerobot_robot_onero_h1"] != "0.2.5":
        raise ValueError("official_runtime_version_mismatch: " + json.dumps(versions))
    direct = metadata.distribution("lerobot_robot_onero_h1").read_text("direct_url.json")
    revision = json.loads(direct or "{}").get("vcs_info", {}).get("commit_id")
    expected = "e93a71c1adcf74d96f2cacab12c74e955ac94346"
    if revision != expected:
        raise ValueError("official_adapter_revision_unverified")
    # Imports prove the ROS/adapter Python dependencies can be loaded, without
    # connect(), a launcher, a ROS participant, or a teleop mode handshake.
    importlib.import_module("rclpy")
    importlib.import_module("onero_h1_lerobot.robot")
    return {"environment_verified": True, "ros_ready": False, "versions": versions,
            "adapter_revision": revision, "python": sys.executable, "prefix": sys.prefix,
            "motion_sent": False, "ros_initialized": False}


if __name__ == "__main__":
    output = Path(sys.argv[1])
    try:
        value = {"ok": True, **probe()}
    except Exception as error:
        value = {"ok": False, "environment_verified": False, "ros_ready": False,
                 "error": str(error), "motion_sent": False, "ros_initialized": False}
    output.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(value, ensure_ascii=False), flush=True)
    raise SystemExit(0 if value["ok"] else 1)
