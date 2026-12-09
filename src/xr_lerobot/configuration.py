"""Single teaching workstation configuration and migration from paired deployments."""
import json
from pathlib import Path

DEFAULTS = {
    "name": "H1 示教与训练", "port": 8092, "min_free_bytes": 2 * 1024**3,
    "allow_hardware_execution": True, "ml_device": "auto",
    "ros_teleop_enabled": True,
}
WIRED = {
    "ros_direct_interface": "auto", "ros_direct_local_ip": "10.42.0.1",
    "ros_direct_robot_ip": "10.42.0.2", "ros_direct_device_id": "wired-h1",
}


def normalize(value):
    """Retain calibration and paths; never enable a former robot-side install."""
    value = dict(value)
    old_collector = value.pop("role", None) == "collector"
    if value.get("ros_direct_wired") is True:
        for key, item in WIRED.items():
            value.setdefault(key, item)
    # The 14-axis soft limits come from the OEM model and the coordinate hash
    # was never an OEM requirement, so a former hand-typed copy is dropped.
    for key in ("peer_port", "console_url", "discovery_interface", "ros_teleop_domain",
                "ros_direct_wired", "camera_ros_feed", "gateway_ros_setup",
                "guard_home_ros_setup", "ros_direct_joint_limits",
                "ros_direct_calibration_sha256"):
        value.pop(key, None)
    if old_collector:
        value["allow_hardware_execution"] = False
    return {**DEFAULTS, **value}


def load(root):
    path = Path(root) / "config/local.json"
    if not path.exists():
        path = Path(__file__).resolve().parents[2] / "config/default.json"
    return normalize(json.loads(path.read_text()) if path.exists() else {})
