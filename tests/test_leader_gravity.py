"""Offline parity and mode lifecycle tests for leader zero gravity."""
import json
import math
from pathlib import Path
import threading
import pytest

from xr_lerobot.leader.gravity import LeaderGravityCompensation, TORQUE_LIMITS_NM
from xr_lerobot.leader.native import Core
from xr_lerobot.leader.capture_hold import CaptureHold
from xr_lerobot.leader.handheld import HANDHELD_LAYOUT
from xr_lerobot.leader.official_gravity import OfficialGravity


# Ground-truth RBDL InverseDynamics(model, q, 0, 0, tau) verified on 192.168.3.204
# against /home/wlab/robot_ws/src/armcontrol/urdf/v3.2/damiao_{left,right}.urdf.
RBDL_REFERENCE = {
    "left": [
        ([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
         [0.00960657, 0.00445609, -0.00000002, 0.00004127, -0.00000005, -0.00000058, 0.0]),
        ([0.3, 0.8, -0.5, -1.1, 0.4, 0.6, 0.0],
         [-0.50826706, 2.68935985, -0.95058614, -0.88774692, -0.07786502, 0.05795073, 0.0]),
        ([-0.7, 1.4, 0.9, 0.5, -0.8, -0.4, 0.2],
         [0.27618584, 3.09198626, 0.70691736, 0.32253674, 0.05826770, 0.07595713, 0.0]),
    ],
    "right": [
        ([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
         [-0.00923879, -0.00371441, 0.0, 0.00044321, 0.0, -0.00000001, 0.0]),
        ([0.3, 0.8, -0.5, -1.1, 0.4, 0.6, 0.0],
         [-0.27710369, 1.96444006, 0.61580685, -0.53268448, 0.03356977, 0.13447206, 0.0]),
        ([-0.7, 1.4, 0.9, 0.5, -0.8, -0.4, 0.2],
         [-0.43019871, 3.02454674, -0.01703747, -1.12077982, -0.02430594, 0.04872792, 0.0]),
    ],
}


def test_gravity_solver_matches_official_rbdl():
    solver = LeaderGravityCompensation()
    assert solver.available is True
    for side, cases in RBDL_REFERENCE.items():
        for q, expected in cases:
            actual = solver.torques(side, q, clamp=False)
            assert len(actual) == 7
            for a, b in zip(actual, expected):
                assert abs(a - b) < 1e-6, (side, q, actual, expected)


def test_gravity_solver_clamps_and_rejects_nonfinite():
    solver = LeaderGravityCompensation()
    clamped = solver.torques("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], scale=10.0, clamp=True)
    for val, limit in zip(clamped, TORQUE_LIMITS_NM):
        assert -limit <= val <= limit
    with pytest.raises(ValueError):
        solver.torques("left", [math.nan, 0, 0, 0, 0, 0])


@pytest.mark.parametrize("side", ("left", "right"))
def test_official_binary_torque_parity(side):
    ref = json.loads(Path(__file__).with_name("fixtures").joinpath("arm_record_gravity.json").read_text())
    solver = OfficialGravity(side)
    assert ref["period_s"] == .01
    for row in ref["samples"]:
        assert solver.step(row["q"]) == pytest.approx(row[side], abs=1e-10)


def test_native_core_gravity_payload_encoding_and_bounds():
    core = Core()
    for joint in range(1, 7):
        cid, payload = core.gravity_payload(joint, 0.05, 1.2 if joint <= 4 else -0.5)
        assert cid == joint
        assert len(payload) == 8
    # Torque fields from the official control_mit quantizer, keeping zero gains.
    for joint, torque_nm, bits in [(1, 1.2, 2129), (2, 2.774707734076809, 2236), (5, -.5, 2013)]:
        _, payload = core.gravity_payload(joint, 0.0, torque_nm)
        assert payload == bytes.fromhex("7f ff 7f f0 00 00") + bits.to_bytes(2, "big")
    with pytest.raises(ValueError):
        core.gravity_payload(7, 0.05, 0.0)
    with pytest.raises(ValueError):
        core.gravity_payload(1, 0.05, 9.0)  # exceeds 8.0 N·m ceiling
    with pytest.raises(ValueError):
        core.gravity_payload(5, 0.05, 3.0)  # exceeds 2.5 N·m ceiling
    with pytest.raises(ValueError):
        core.gravity_payload(1, 1.0, 0.0)   # exceeds kd ceiling


def test_compensated_hold_preserves_position_and_official_effort_encoding():
    core = Core()
    for joint in (2, 5):
        address, mixed = core.compensated_hold_payload(joint, .8, 11., .2, 1.2)
        _, position = core.home_payload(joint, .8, 11., .2)
        _, gravity = core.gravity_payload(joint, 0., 1.2)
        assert address == joint
        assert mixed[:6] == position[:6] and mixed[6] >> 4 == position[6] >> 4
        assert mixed[6] & 0xf == gravity[6] & 0xf and mixed[7] == gravity[7]
    with pytest.raises(ValueError):
        core.compensated_hold_payload(5, .8, 11., .2, 2.6)
    with pytest.raises(ValueError):
        core.compensated_hold_payload(5, .8, 13., .2, 1.2)


class FakeTransport:
    def __init__(self):
        self.token = None
        self.home_cmds = []
        self.gravity_cmds = []
        self.compensated_cmds = []
        self.disabled = []

    def begin_home(self, token):
        assert self.token is None
        self.token = token

    def home_command(self, joint, token, position=None, kp=0.0, kd=0.0, *, torque_ff=None):
        assert token is self.token
        self.home_cmds.append((joint, position, kp, kd))
        if torque_ff is not None:
            self.compensated_cmds.append((joint, position, kp, kd, torque_ff))

    def gravity_command(self, joint, token, kd=0.0, torque_ff=0.0):
        assert token is self.token
        self.gravity_cmds.append((joint, kd, torque_ff))

    def disable(self, joint):
        self.disabled.append(joint)

    def end_home(self, token):
        if token is self.token:
            self.token = None


class FakeLeader:
    def __init__(self, clock):
        self.lock = threading.RLock()
        self.clock = clock
        self.layout = HANDHELD_LAYOUT
        self.home = type("H", (), {"active": False})()
        self.calibration = type("C", (), {"active": {"source_layout": HANDHELD_LAYOUT}})()
        self.arms = {
            side: {"connected": True, "confirmed": True, "passive_only": False, "transport": FakeTransport()}
            for side in ("left", "right")
        }
        self.samples = {}
        self.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=0)
        self.set_pose("right", [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4], status=0)

    def set_pose(self, side, q, status=1):
        now = self.clock()
        for i, val in enumerate(q, 1):
            self.samples[f"{side}_joint_{i}"] = {
                "raw_rad": val, "velocity_rad_s": 0.0, "torque_nm": 0.0,
                "mos_c": 30.0, "rotor_c": 35.0,
                "status": status, "received_monotonic": now,
            }


def test_capture_hold_gravity_compensation_lifecycle():
    now = [10.0]
    clock = lambda: now[0]
    leader = FakeLeader(clock)
    hold = CaptureHold(leader, clock=clock)

    assert hold.public()["gravity_available"] is True
    assert hold.is_free("left") is True
    assert hold.is_holding("left") is False

    # 1. Hold both arms from disabled state
    hold.hold()
    assert hold.is_holding("left") is True
    for _ in range(45):
        now[0] += 0.02
        leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1)
        leader.set_pose("right", [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4], status=1)
        hold.tick("left")
        hold.tick("right")
    assert hold.public()["state"] == "HELD"

    # 2. Switch seamlessly HELD -> GRAVITY_COMPENSATION (no disable drop!)
    hold.gravity_comp()
    assert hold.public()["sides"]["left"] == "GRAVITY_ENTERING"
    assert hold.owns("left") is True
    assert not hold.is_free("left")
    assert leader.arms["left"]["transport"].disabled == []

    # Tick in zero-gravity mode and verify real URDF torques are sent
    for _ in range(30):
        now[0] += 0.01
        leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1)
        leader.set_pose("right", [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4], status=1)
        hold.tick("left")
        hold.tick("right")
    left_cmds = leader.arms["left"]["transport"].gravity_cmds[-6:]
    assert len(left_cmds) == 6
    assert all(kd == 0.0 for _, kd, _ in left_cmds)
    # Stable J2 from model 11 in the pinned official binary.
    assert left_cmds[1][2] == pytest.approx(2.774707734076809, abs=1e-8)
    assert len(leader.arms["left"]["transport"].gravity_cmds) >= 15 * 6
    assert hold.public()["state"] == "GRAVITY_COMPENSATION"
    assert hold.is_free("left")
    left = leader.arms["left"]["transport"]
    assert left.compensated_cmds[1][2] > 0.

    # 3. Switch seamlessly GRAVITY_COMPENSATION -> HELD without releasing USB token
    token_before = leader.arms["left"]["transport"].token
    hold.hold()
    assert left.token is token_before
    hold.tick("left")
    first_hold = left.compensated_cmds[-6:]
    assert [q for _, q, _, _, _ in first_hold] == [0.3, 0.8, -0.5, -1.1, 0.4, 0.6]
    assert [tau for _, _, _, _, tau in first_hold] == pytest.approx([tau for _, _, tau in left_cmds])
    assert all(kp == kd == 0. for _, _, kp, kd, _ in first_hold)
    for _ in range(45):
        now[0] += 0.02
        leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1)
        leader.set_pose("right", [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4], status=1)
        hold.tick("left")
        hold.tick("right")
    assert hold.public()["state"] == "HELD"
    assert hold.is_holding("left") is True
    assert left.compensated_cmds[-5][2] == 40.
    assert left.compensated_cmds[-5][4] == pytest.approx(
        OfficialGravity("left").static_effort([0.3, 0.8, -0.5, -1.1, 0.4, 0.6])[1])
    assert not left.disabled

    # 4. Explicit release from GRAVITY_COMPENSATION cleanly disables motors
    hold.gravity_comp_side("left")
    for _ in range(16):
        now[0] += 0.01
        leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1)
        hold.tick("left")
    hold.release_side("left")
    for _ in range(35):
        now[0] += 0.02
        st = 0 if leader.arms["left"]["transport"].disabled else 1
        leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=st)
        hold.tick("left")
    assert len(leader.arms["left"]["transport"].disabled) == 6
    assert hold.owns("left") is False

def test_cannot_partially_enter_dual_gravity():
    leader = FakeLeader(lambda: 10.)
    leader.arms["right"]["connected"] = False
    hold = CaptureHold(leader, clock=leader.clock)
    with pytest.raises(ValueError, match="right"):
        hold.gravity_comp()
    assert hold.public()["state"] == "RELEASED"
    assert leader.arms["left"]["transport"].token is None


def test_direct_gravity_start_and_feedback_timeout():
    now = [10.]
    leader = FakeLeader(lambda: now[0])
    hold = CaptureHold(leader, clock=leader.clock)
    hold.gravity_comp_side("left")
    transport = leader.arms["left"]["transport"]
    assert transport.token is None
    hold.tick("left")
    assert [j for j, q, _, _ in transport.home_cmds if q is None] == list(range(1, 7))
    assert all(kp == kd == 0 for _, _, kp, kd in transport.home_cmds)
    assert [j for j, _, _ in transport.gravity_cmds] == list(range(1, 7))
    now[0] += .21
    hold.tick("left")
    assert hold.public()["state"] == "FAULT"
    assert len(transport.gravity_cmds) == 6


def test_gravity_recovers_from_a_scheduler_gap_without_replaying_samples():
    now = [10.]
    leader = FakeLeader(lambda: now[0])
    hold = CaptureHold(leader, clock=leader.clock)
    hold.gravity_comp_side("left")
    hold.tick("left")
    transport = leader.arms["left"]["transport"]
    # A fresh pose arrives after a gap beyond the normal control interval.
    now[0] += .15
    q = [-.7, 1.4, .9, .5, -.8, -.4]
    leader.set_pose("left", q)
    hold.tick("left")
    assert len(transport.gravity_cmds) == 12
    assert [tau for _, _, tau in transport.gravity_cmds[-6:]] == pytest.approx(
        OfficialGravity("left").step(q), abs=1e-10
    )
    hold.tick("left")
    assert len(transport.gravity_cmds) == 12


def test_cancel_slow_release_reanchors_enabled_motor_and_finishes_committed_disable():
    now = [10.]
    leader = FakeLeader(lambda:now[0])
    hold = CaptureHold(leader, clock=lambda:now[0])
    left = [0.3, 0.8, -0.5, -1.1, 0.4, 0.6]
    right = [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4]
    hold.hold()
    for _ in range(45):
        now[0] += .02
        leader.set_pose('left', left)
        leader.set_pose('right', right)
        hold.tick('left')
        hold.tick('right')
    assert hold.public()['state']=='HELD'

    hold.release_slow('left')
    hold.release_slow('right')
    now[0] += 2.01
    leader.set_pose('left', left)
    hold.tick('left')
    assert 'disabled_at' in hold.arms['left']
    right[1] -= .03
    leader.set_pose('right', right)
    hold.cancel_release()
    assert hold.arms['left']['phase']=='RELEASING'
    assert hold.arms['right']['phase']=='ENABLING'
    assert hold.arms['right']['target']==right
    now[0] += .03
    leader.set_pose('left', left, status=0)
    leader.set_pose('right', right)
    hold.tick('left')
    hold.tick('right')
    assert not hold.owns('left')
    assert not leader.arms['right']['transport'].disabled


def test_adopt_enabled_takes_over_live_motors_with_torque_matching_preload():
    now = [20.]
    leader = FakeLeader(lambda: now[0])
    hold = CaptureHold(leader, clock=lambda: now[0])
    pose = [0.1, 0.8, -0.4, -1.2, 0.3, 0.5]
    static_tau = OfficialGravity("left").static_effort(pose)
    leader.set_pose("left", pose, status=1)
    # Simulate J2 currently holding 1.6 N·m more than static gravity model (e.g. from external PD offset).
    leader.samples["left_joint_2"]["torque_nm"] = static_tau[1] + 1.6

    assert hold.adopt_enabled("left") is True
    assert hold.owns("left") and hold.arms["left"]["phase"] == "HELD"
    # Preload delta = 1.6 / 40.0 = 0.04 rad so total MIT torque matches measured torque immediately.
    assert hold.arms["left"]["target"][1] == pytest.approx(0.8 + 0.04)
    tr = leader.arms["left"]["transport"]
    assert not tr.disabled
    assert len(tr.compensated_cmds) == 6
    assert tr.compensated_cmds[1] == pytest.approx((2, 0.84, 40., 1., static_tau[1]))

    # Rejects duplicate adopt, faulted status, stale feedback, or partial enable cleanly without releasing tokens.
    assert hold.adopt_enabled("left") is False
    leader.set_pose("right", pose, status=1)
    leader.samples["right_joint_4"]["status"] = 0
    assert hold.adopt_enabled("right") is False
    assert leader.arms["right"]["transport"].token is None
    leader.samples["right_joint_4"]["status"] = 8
    assert hold.adopt_enabled("right") is False
    assert leader.arms["right"]["transport"].token is None
    leader.samples["right_joint_4"]["status"] = 1
    leader.samples["right_joint_4"]["received_monotonic"] = now[0] - 0.5
    assert hold.adopt_enabled("right") is False
    assert leader.arms["right"]["transport"].token is None


def test_hold_adopts_enabled_motors_reported_as_float_status():
    # 2026-12-11 现场：零重力下关节 status=1.0，轨迹测试按“必须先卸力”拒绝。
    now = [30.]
    leader = FakeLeader(lambda: now[0])
    hold = CaptureHold(leader, clock=lambda: now[0])
    leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1.0)
    leader.set_pose("right", [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4], status=1.0)
    state = hold.hold()
    assert state["state"] == "HELD" and state["error"] is None
    assert leader.arms["left"]["transport"].disabled == []
    assert leader.arms["right"]["transport"].disabled == []


def test_hold_still_rejects_a_partially_enabled_arm():
    now = [30.]
    leader = FakeLeader(lambda: now[0])
    hold = CaptureHold(leader, clock=lambda: now[0])
    leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1.0)
    leader.samples["left_joint_2"]["status"] = 0
    leader.set_pose("right", [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4], status=0)
    with pytest.raises(ValueError, match="电机状态异常"):
        hold.hold()
    assert "left" not in hold.arms


def test_adopt_reuses_an_existing_control_token_without_disabling():
    now = [30.]
    leader = FakeLeader(lambda: now[0])
    hold = CaptureHold(leader, clock=lambda: now[0])
    leader.set_pose("left", [0.1, 0.2, 0.3, 0.4, 0.5, 0.6], status=1.0)
    token = object()
    transport = leader.arms["left"]["transport"]
    transport.token = token
    transport._home_token = token
    assert hold.adopt_enabled("left") is True
    assert hold.arms["left"]["token"] is token
    assert transport.disabled == []


def test_cancel_return_transitions_gravity_and_mixed_states_to_held_without_disable():
    now = [40.]
    leader = FakeLeader(lambda: now[0])
    hold = CaptureHold(leader, clock=lambda: now[0])

    # Hold both arms first, then put left into GRAVITY_COMPENSATION (mixed TRANSITION state).
    hold.hold()
    for _ in range(45):
        now[0] += .02
        leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1)
        leader.set_pose("right", [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4], status=1)
        hold.tick("left")
        hold.tick("right")
    hold.gravity_comp_side("left")
    for _ in range(20):
        now[0] += .01
        leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1)
        hold.tick("left")
    assert hold.public()["state"] == "TRANSITION"
    assert hold.public()["sides"] == {"left": "GRAVITY_COMPENSATION", "right": "HELD"}

    # Cancelling return on session end must transition left back to ENABLING -> HELD without disabling.
    hold.cancel_return()
    assert leader.arms["left"]["transport"].disabled == []
    assert hold.arms["left"]["phase"] == "ENABLING"
    assert hold.arms["right"]["phase"] == "HELD"

    for _ in range(45):
        now[0] += .02
        leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1)
        leader.set_pose("right", [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4], status=1)
        hold.tick("left")
        hold.tick("right")
    assert hold.public()["state"] == "HELD"
    assert leader.arms["left"]["transport"].disabled == []

    # Unleased GRAVITY_PENDING is discarded cleanly.
    del hold.arms["left"]
    leader.arms["left"]["transport"].token = None
    leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=0)
    hold.gravity_comp_side("left")
    assert hold.arms["left"]["phase"] == "GRAVITY_PENDING"
    hold.cancel_return()
    assert "left" not in hold.arms
