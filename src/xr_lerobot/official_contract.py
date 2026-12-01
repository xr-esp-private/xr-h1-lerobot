"""Official H1 workflow contracts; no ROS, Torch, network or motion side effects.

Recording ownership is always the local Platform, independent of role.  Old
logical/raw data keep their original schema and must never be silently relabeled.
"""
from __future__ import annotations

import math
import os
from pathlib import Path

ENGINE = "onero-official-0.6.1"
ADAPTER_VERSION = "0.2.5"
ADAPTER_REVISION = "e93a71c1adcf74d96f2cacab12c74e955ac94346"
FEATURE_NAMES = tuple(name for side in ("left", "right")
                      for name in (*[f"{side}_joint_{i}.pos" for i in range(1, 8)], f"{side}_gripper.pos"))
CAMERAS = ("head", "left", "right", "head_depth_rgb")


def local_owner(platform):
    """Do not inspect peers, console_url or collector/trainer to choose storage."""
    base = Path(platform.var) / "datasets"
    if base.is_symlink() or not base.resolve().is_relative_to(Path(platform.var).resolve()):
        raise ValueError("official_dataset_root_invalid")
    return {"owner_device_id": platform.device_id, "recording_device_id": platform.device_id,
            "data_root": str(base.resolve()), "storage": "local-ros",
            "recording_role": platform.config["role"]}


def action_contract():
    return {"schema": "xr.official-h1-action/v1", "engine": ENGINE,
            "coordinate_space": "vendor_joint", "unit": "rad", "representation": "absolute",
            "joint_names": list(FEATURE_NAMES), "shape": [16],
            "gripper_unit": "opening_0_1", "feature_layout": "interleaved"}


def validate_vector(values):
    if not isinstance(values, (list, tuple)) or len(values) != 16:
        raise ValueError("official_action_shape_invalid")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        raise ValueError("official_action_nonfinite")
    if any(not 0 <= values[i] <= 1 for i in (7, 15)):
        raise ValueError("official_gripper_outside_limits")
    return list(map(float, values))


def validate_info(info):
    """Validate the feature contract, not the physical quality or parquet content."""
    features = info.get("features", {})
    for name in ("observation.state", "action"):
        row = features.get(name, {})
        if row.get("shape") != [16] or row.get("names") != list(FEATURE_NAMES):
            raise ValueError("official_feature_mismatch: " + name)
        if row.get("dtype") not in ("float32", "float64"):
            raise ValueError("official_feature_dtype_invalid: " + name)
    for key in ("total_frames", "total_episodes"):
        if type(info.get(key)) is not int or info[key] <= 0:
            raise ValueError("official_dataset_empty: " + key)
    fps = info.get("fps")
    if isinstance(fps, bool) or not isinstance(fps, (float, int)) or not math.isfinite(fps) or fps <= 0:
        raise ValueError("official_dataset_fps_invalid")
    return {"samples": info["total_frames"], "episodes": info["total_episodes"], "fps": fps}


def record_spec(body):
    allowed = {"task", "fps", "duration_s", "cameras", "teleop_type", "confirm_motion"}
    if not isinstance(body, dict) or set(body) - allowed:
        raise ValueError("official_unknown_record_field")
    # Even passive official recording may launch the leader and send mode 20.
    # This interface deliberately does not represent it as a read-only action.
    if body.get("confirm_motion") is not True:
        raise ValueError("official_motion_confirmation_required")
    task = body.get("task", "")
    if not isinstance(task, str) or not task.strip() or len(task) > 500:
        raise ValueError("official_task_invalid")
    fps, duration = body.get("fps", 30), body.get("duration_s", 60)
    if type(fps) is not int or not 1 <= fps <= 60:
        raise ValueError("official_fps_invalid")
    if type(duration) is not int or not 1 <= duration <= 3600:
        raise ValueError("official_duration_invalid")
    cameras = body.get("cameras", ["head", "left", "right"])
    if (not isinstance(cameras, list) or any(not isinstance(v, str) or v not in CAMERAS for v in cameras)
            or len(cameras) != len(set(cameras))):
        raise ValueError("official_cameras_invalid")
    mode = body.get("teleop_type", "homogeneous")
    if mode not in ("homogeneous", "vr"):
        raise ValueError("official_teleop_type_invalid")
    return {"task": task.strip(), "fps": fps, "duration_s": duration, "cameras": list(cameras),
            "teleop_type": mode, "confirm_motion": True, "engine": ENGINE}


def runtime_status(platform):
    """Filesystem/config preflight only. Never import official code or run a CLI."""
    runtime = platform.config.get("official_runtime") or {}
    blockers = []
    def required_path(key, executable=False):
        value = runtime.get(key)
        if not isinstance(value, str) or not Path(value).is_absolute() or not Path(value).is_file():
            blockers.append("official_" + key + "_missing")
            return None
        if executable and not os.access(value, os.X_OK):
            blockers.append("official_" + key + "_not_executable")
        return value
    python = required_path("python", True)
    setup = required_path("ros_setup")
    domain = runtime.get("ros_domain_id")
    if type(domain) is not int or not 0 <= domain <= 232:
        blockers.append("official_ros_domain_invalid")
    rmw = runtime.get("rmw_implementation")
    if rmw not in ("rmw_zenoh_cpp", "rmw_fastrtps_cpp", "rmw_cyclonedds_cpp"):
        blockers.append("official_rmw_invalid")
    return {**local_owner(platform), "engine": ENGINE, "python": python, "ros_setup": setup,
            "ros_domain_id": domain, "rmw_implementation": rmw,
            "configured": not blockers, "blockers": blockers,
            "environment_verified": False, "ros_ready": False,
            "adapter_version_expected": ADAPTER_VERSION, "adapter_revision_expected": ADAPTER_REVISION,
            "lerobot_version_expected": "0.6.1", "schema": action_contract()}


def record_command(platform, job_id, spec):
    """Build an argv vector for the local worker; never a shell-built task command."""
    from .core import safe_id
    safe_id(job_id)
    status = runtime_status(platform)
    if not status["configured"]:
        raise ValueError("; ".join(status["blockers"]))
    base = Path(status["data_root"])
    task_root = base / job_id
    dataset_home = task_root / "working"
    if (task_root.is_symlink() or dataset_home.is_symlink()
            or not dataset_home.resolve().is_relative_to(base.resolve())):
        raise ValueError("official_task_directory_invalid")
    argv = [status["python"], "-m", "onero_h1_lerobot.cli.record_episode", "--repo-id", "xr/" + job_id,
            "--root", str(dataset_home), "--no-stamp", "--task=" + spec["task"], "--fps", str(spec["fps"]),
            "--duration", str(spec["duration_s"]), "--teleop-type", spec["teleop_type"],
            "--stop-topic", "/xr/official/" + job_id + "/stop_recording"]
    argv += ["--cameras", ",".join(spec["cameras"])] if spec["cameras"] else ["--no-cameras"]
    env = {"HF_LEROBOT_HOME": str(dataset_home), "ROS_DOMAIN_ID": str(status["ros_domain_id"]),
           "RMW_IMPLEMENTATION": status["rmw_implementation"], "PYTHONUNBUFFERED": "1"}
    # ROS setup is loaded by a controlled worker using positional args, never by
    # interpolating the task or any request field into shell source.
    return {"argv": argv, "env": env, "ros_setup": status["ros_setup"],
            "dataset_path": str(dataset_home / "xr" / job_id), **local_owner(platform)}


def ros_command(runtime, argv, tag):
    """Apply the explicit runtime domain/RMW after sourcing local ROS setup."""
    return ['/bin/bash', '--noprofile', '--norc', '-c',
            'set -e; source "$1"; shift; export ROS_DOMAIN_ID="$1" RMW_IMPLEMENTATION="$2"; shift 2; exec "$@"',
            tag, runtime['ros_setup'], str(runtime['ros_domain_id']), runtime['rmw_implementation'], *argv]
