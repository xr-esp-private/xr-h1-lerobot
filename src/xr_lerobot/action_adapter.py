"""H1 logical-joint adapter. No geometry, ROS, CAN or motor writes here."""
import hashlib
import json
import math

JOINT_NAMES = [f"{side}_joint_{i}" for side in ("left", "right") for i in range(1, 8)]


def finite(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError("动作必须为有限数值")
    return float(value)


def contract(profile_bytes):
    profile = json.loads(profile_bytes)
    if profile.get("applied") is not True:
        raise ValueError("只能使用已生效的标定")
    for name in JOINT_NAMES:
        j = profile.get("joints", {}).get(name, {})
        if j.get("direction") not in (-1, 1) or finite(j.get("joint_rad_per_motor_rad", 1)) <= 0:
            raise ValueError("关节方向/比例未标定")
        finite(j.get("motor_reference_rad"))
        finite(j.get("joint_reference_rad", 0))
    return {"version": 1, "robot_model": "xr-aih1", "coordinate_space": "logical_joint", "unit": "rad",
        "representation": "absolute", "joint_names": JOINT_NAMES, "gripper": "separate_opening_0_1",
        "calibration_sha256": hashlib.sha256(profile_bytes).hexdigest()}


def same_contract(left, right):
    """Compare live and saved contracts.

    The wired vendor contract no longer carries the retired hand-made
    `calibration_sha256` binding, so poses and jobs recorded before that field
    was removed must stay comparable. Logical (leader-calibrated) contracts
    keep the strict comparison, where the hash is a real calibration identity.
    """
    if not isinstance(left, dict) or not isinstance(right, dict):
        return left == right
    if "vendor_joint" not in (left.get("coordinate_space"), right.get("coordinate_space")):
        return left == right
    return ({k: v for k, v in left.items() if k != "calibration_sha256"}
            == {k: v for k, v in right.items() if k != "calibration_sha256"})


def motor_to_logical(values, profile):
    """For converting historical raw observations, never for inventing action labels."""
    result = []
    for name in JOINT_NAMES:
        j = profile["joints"][name]
        result.append(finite(j.get("joint_reference_rad", 0)) + finite(j["direction"]) * finite(j.get("joint_rad_per_motor_rad", 1)) *
            (finite(values[j.get("source_motor", name.replace("joint", "motor"))]) - finite(j["motor_reference_rad"])))
    return result


def move_calls(actions, model_contract, current_contract, *, request_id, velocity=.0872664626,
               efforts=None, timeout_ms=8000):
    """Actions MUST have passed the model's saved unnormalizer before this call.

    Reorder by feature name, never by an assumed SO101/Aloha motor convention.
    Driver1 is the existing calibrated-coordinate owner and retains its own
    soft limits, temperature/effort checks, command slots and stop handling.
    """
    for key in ("version", "robot_model", "coordinate_space", "unit", "representation", "calibration_sha256"):
        if model_contract.get(key) != current_contract.get(key):
            raise ValueError("模型动作合同/标定不匹配: " + key)
    names = model_contract.get("joint_names", [])
    if len(names) != 14 or len(set(names)) != 14 or set(names) != set(JOINT_NAMES):
        raise ValueError("必须显式绑定 H1 左右各 7 轴，夹爪不可占用臂关节维度")
    if not isinstance(actions, list) or len(actions) != 14:
        raise ValueError("需要 14 维反归一化动作")
    target = dict(zip(names, map(finite, actions)))
    velocity = finite(velocity)
    if not 0 < velocity <= math.radians(10) or type(timeout_ms) is not int or not 1 <= timeout_ms <= 60000:
        raise ValueError("速度/超时超出驱动适配范围")
    # Explicit effort limits are supplied by the installed driver's contract.
    if not isinstance(efforts, list) or len(efforts) != 7 or any(finite(v) <= 0 for v in efforts):
        raise ValueError("需要驱动的 7 轴额定力矩限值")
    return [{"method": "MoveJoints", "signature": "(ssa(yddd)bu)", "values": [request_id + "-" + side, side,
        [[i, target[f"{side}_joint_{i}"], velocity, finite(efforts[i-1])] for i in range(1, 8)], True, timeout_ms]}
        for side in ("left", "right")]


def dispatch(calls, backend):
    """No guard/geometric prediction. Never report a rejected driver call as success."""
    results = []
    try:
        for call in calls:
            reply = backend.call(call["method"], call["signature"], tuple(call["values"]))
            if not reply or reply[0] is not True:
                raise ValueError("Driver1 拒绝动作: " + str(reply))
            results.append({"side": call["values"][1], "accepted": True, "code": reply[1], "message": reply[2]})
    except Exception:
        # If a side starts and the other rejects, stop the first; Halt retains
        # holding torque, rather than dropping a suspended arm.
        for call in calls:
            try:
                backend.call("Halt", "(ss)", (call["values"][0], "vla_direct_dispatch_failed"))
            except Exception:
                pass
        raise
    return results
