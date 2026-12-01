"""Non-motion tests for official URDF leader zero-gravity compensation and HandheldCapture."""
import math
import threading
import pytest

from xr_lerobot.leader.gravity import LeaderGravityCompensation, TORQUE_LIMITS_NM
from xr_lerobot.leader.native import Core
from xr_lerobot.leader.capture_hold import CaptureHold
from xr_lerobot.leader.handheld import HANDHELD_LAYOUT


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


def test_native_core_gravity_payload_encoding_and_bounds():
    core = Core()
    for joint in range(1, 7):
        cid, payload = core.gravity_payload(joint, 0.05, 1.2 if joint <= 4 else -0.5)
        assert cid == joint
        assert len(payload) == 8
    with pytest.raises(ValueError):
        core.gravity_payload(7, 0.05, 0.0)
    with pytest.raises(ValueError):
        core.gravity_payload(1, 0.05, 9.0)  # exceeds 8.0 N·m ceiling
    with pytest.raises(ValueError):
        core.gravity_payload(5, 0.05, 3.0)  # exceeds 2.5 N·m ceiling
    with pytest.raises(ValueError):
        core.gravity_payload(1, 1.0, 0.0)   # exceeds kd ceiling


class FakeTransport:
    def __init__(self):
        self.token = None
        self.home_cmds = []
        self.gravity_cmds = []
        self.disabled = []

    def begin_home(self, token):
        assert self.token is None
        self.token = token

    def home_command(self, joint, token, position=None, kp=0.0, kd=0.0):
        assert token is self.token
        self.home_cmds.append((joint, position, kp, kd))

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
    assert hold.public()["state"] == "GRAVITY_COMPENSATION"
    assert hold.owns("left") is True
    assert hold.is_holding("left") is False
    assert hold.is_free("left") is True
    assert leader.arms["left"]["transport"].disabled == []

    # Tick in zero-gravity mode and verify real URDF torques are sent
    for _ in range(15):
        now[0] += 0.02
        leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1)
        leader.set_pose("right", [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4], status=1)
        hold.tick("left")
        hold.tick("right")
    left_cmds = leader.arms["left"]["transport"].gravity_cmds[-6:]
    assert len(left_cmds) == 6
    # J2 gravity torque at left pose 1 is ~2.68936 N·m
    assert abs(left_cmds[1][2] - 2.68935985) < 1e-4

    # 3. Switch seamlessly GRAVITY_COMPENSATION -> HELD without releasing USB token
    token_before = leader.arms["left"]["transport"].token
    hold.hold()
    assert leader.arms["left"]["transport"].token is token_before
    for _ in range(45):
        now[0] += 0.02
        leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1)
        leader.set_pose("right", [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4], status=1)
        hold.tick("left")
        hold.tick("right")
    assert hold.public()["state"] == "HELD"
    assert hold.is_holding("left") is True

    # 4. Explicit release from GRAVITY_COMPENSATION cleanly disables motors
    hold.gravity_comp_side("left")
    hold.release_side("left")
    for _ in range(35):
        now[0] += 0.02
        st = 0 if leader.arms["left"]["transport"].disabled else 1
        leader.set_pose("left", [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=st)
        hold.tick("left")
    assert len(leader.arms["left"]["transport"].disabled) == 6
    assert hold.owns("left") is False
