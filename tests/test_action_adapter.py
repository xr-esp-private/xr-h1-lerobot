import json
import math

import pytest

from xr_lerobot.action_adapter import (JOINT_NAMES, contract, dispatch, motor_to_logical, move_calls,
                                       same_contract)


def test_retired_coordinate_hash_never_blocks_vendor_contracts():
    live = {"coordinate_space": "vendor_joint", "joint_names": JOINT_NAMES, "unit": "rad"}
    assert same_contract(live, {**live, "calibration_sha256": "a" * 64})
    assert not same_contract(live, {**live, "joint_names": list(reversed(JOINT_NAMES))})
    logical = {**live, "coordinate_space": "logical_joint", "calibration_sha256": "a" * 64}
    assert not same_contract(logical, {**logical, "calibration_sha256": "b" * 64})



@pytest.fixture
def profile():
    return {"applied": True, "joints": {name: {"direction": -1 if name.startswith("left") else 1,
        "motor_reference_rad": .2, "joint_reference_rad": 0, "joint_rad_per_motor_rad": 1}
        for name in JOINT_NAMES}}


def test_mapping_and_driver_coordinate_space(profile):
    binding = contract(json.dumps(profile).encode())
    values = {name.replace("joint", "motor"): .3 for name in JOINT_NAMES}
    logical = motor_to_logical(values, profile)
    assert logical[:7] == pytest.approx([-.1]*7)
    assert logical[7:] == pytest.approx([.1]*7)
    reordered = {**binding, "joint_names": list(reversed(JOINT_NAMES))}
    calls = move_calls(list(reversed(logical)), reordered, binding, request_id="test", efforts=[1]*7)
    assert calls[0]["method"] == "MoveJoints"
    assert calls[0]["signature"] == "(ssa(yddd)bu)"
    assert calls[0]["values"][2][0][1] == pytest.approx(-.1)
    assert calls[1]["values"][2][0][1] == pytest.approx(.1)


@pytest.mark.parametrize("key,value", [("unit", "deg"), ("coordinate_space", "raw_motor"),
    ("calibration_sha256", "different"), ("representation", "delta"), ("robot_model", "so101")])
def test_wrong_contract_rejected(profile, key, value):
    binding = contract(json.dumps(profile).encode())
    with pytest.raises(ValueError):
        move_calls([0]*14, {**binding, key: value}, binding, request_id="test", efforts=[1]*7)


@pytest.mark.parametrize("actions", [[0]*13, [0]*15, [math.nan]*14, [True]*14])
def test_invalid_actions_rejected(profile, actions):
    binding = contract(json.dumps(profile).encode())
    with pytest.raises(ValueError):
        move_calls(actions, binding, binding, request_id="test", efforts=[1]*7)


def test_driver_rejection_halts_both_sides_without_release(profile):
    binding = contract(json.dumps(profile).encode())
    calls = move_calls([0]*14, binding, binding, request_id="test", efforts=[1]*7)
    class Fake:
        def __init__(self): self.calls = []
        def call(self, method, signature, values):
            self.calls.append((method, values))
            return (not (method == "MoveJoints" and values[1] == "right"), "test", "message")
    backend = Fake()
    with pytest.raises(ValueError, match="Driver1"):
        dispatch(calls, backend)
    assert [call[0] for call in backend.calls] == ["MoveJoints", "MoveJoints", "Halt", "Halt"]


def test_only_applied_complete_calibration(profile):
    profile["applied"] = False
    with pytest.raises(ValueError): contract(json.dumps(profile).encode())
    profile["applied"] = True
    del profile["joints"][JOINT_NAMES[-1]]
    with pytest.raises(ValueError): contract(json.dumps(profile).encode())
