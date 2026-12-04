import importlib.util
from pathlib import Path


def load_wire():
    path = Path(__file__).parents[1] / "tools" / "ros" / "teleop_wire.py"
    spec = importlib.util.spec_from_file_location("wired_teleop_wire", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_wired_position_splits_left_and_right_at_original_axis_order():
    wire = load_wire()
    left = [0.1, -0.2, 0.3, -0.4, 0.5, -0.6, 0.7]
    right = [-0.7, 0.6, -0.5, 0.4, -0.3, 0.2, -0.1]
    assert wire.split_wired_position({"position_rad": left + right}) == (left, right)


def test_wired_position_rejects_missing_or_malformed_targets():
    wire = load_wire()
    for payload in ({}, {"position_rad": [0.0] * 13},
                    {"position_rad": [True] + [0.0] * 13},
                    {"position_rad": [0.0] * 14 + [True]}):
        try:
            wire.split_wired_position(payload)
            assert False, "malformed wired target accepted"
        except ValueError:
            pass


def test_position_lease_rejects_stale_input_and_never_repeats_target(monkeypatch):
    import pytest

    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "tools" / "ros"))
    from wired_position import PositionLease, arm_feedback

    left_names = [f"joint{i}-l" for i in reversed(range(1, 8))]
    assert arm_feedback("left", left_names, list(range(7))) == list(reversed(range(7)))
    with pytest.raises(ValueError, match="名称"):
        arm_feedback("right", left_names, [0.] * 7)

    lease = PositionLease()
    start = {"id": "session", "position_rad": [0.] * 14, "limits": [(-1., 1.)] * 14}
    lease.begin(start, [0.] * 14, 1.)
    update = {"id": "session", "position_rad": [.3] * 14, "seq": 1, "sent_at": 1.01}
    lease.submit(update, 1.02)
    assert lease.target(1.025, [0.] * 14)[1] == [.05] * 14
    assert lease.target(1.045, [0.] * 14) is None
    with pytest.raises(ValueError, match="过期"):
        lease.submit(update, 1.045)
    with pytest.raises(ValueError, match="断流"):
        lease.target(1.17, [0.] * 14)
    lease.stop()
    with pytest.raises(ValueError, match="已结束"):
        lease.submit({**update, "seq": 2, "sent_at": 1.18}, 1.18)


def test_direct_wired_transport_does_not_use_legacy_discovery(monkeypatch, tmp_path):
    import ipaddress
    import time
    from types import SimpleNamespace

    import pytest

    from xr_lerobot.lan import Lan
    from xr_lerobot.ros_transport import RosTransport

    p = SimpleNamespace(root=tmp_path, config={"role": "trainer", "ros_direct_wired": True,
                                               "ros_teleop_domain": 81})
    transport = RosTransport(p)

    def current_lan(interface, preferred_host):
        assert (interface, preferred_host) == ("enp2s0", "10.42.0.1")
        return Lan(interface, ipaddress.IPv4Interface("10.42.0.1/24"))

    monkeypatch.setattr("xr_lerobot.ros_transport.current_lan", current_lan)
    transport.current = SimpleNamespace(ready=True, failed=False, generation=3,
                                        network=transport._network(),
                                        process=SimpleNamespace(pid=123, poll=lambda: None))
    transport.wired_feedback = {side: {"position": q, "received_monotonic_s": time.monotonic()}
                                for side, q in (("left", [.1] * 7), ("right", [-.1] * 7))}
    assert transport.ensure_wired("wired-h1", timeout=0) == 3
    assert transport.status()["domain_id"] == 0
    assert transport.status()["peer_ips"] == ["10.42.0.2"]
    assert transport.wired_snapshot()["position_rad"] == [.1] * 7 + [-.1] * 7

    with pytest.raises(ValueError, match="位置订阅端"):
        transport.ensure_wired("wired-h1", timeout=0, commands=True)
    transport.wired_graph["commands_ready"] = True
    with pytest.raises(ValueError, match="健康反馈"):
        transport.ensure_wired("wired-h1", timeout=0, commands=True)
    transport.wired_graph["health_ready"] = True
    assert transport.ensure_wired("wired-h1", timeout=0, commands=True) == 3

    with pytest.raises(ValueError, match="会话已断开"):
        transport.wired_exchange("wired_stop", {"id": "old"}, generation=2)
    transport.wired_feedback["right"]["received_monotonic_s"] -= .2
    with pytest.raises(ValueError, match="新鲜"):
        transport.ensure_wired("wired-h1", timeout=0, commands=True)


def test_direct_wired_capture_reports_published_target_and_stops_on_feedback_loss(tmp_path):
    import pytest

    from test_follow_execution import SPEC, body, platform
    from xr_lerobot.action_adapter import JOINT_NAMES
    from xr_lerobot.wired_teleop import WiredTarget

    class Ros:
        alive = True
        calls = []

        def ensure_wired(self, did, *, commands=False):
            assert did == "wired-h1" and commands
            return 6

        def wired_status(self):
            return {"commands_ready": True, "health_ready": self.alive}

        def wired_snapshot(self):
            if self.alive:
                return {"position_rad": [0.] * 14, "feedback_age_s": .01}

        def wired_aux_snapshot(self):
            return {}

        def wired_exchange(self, operation, values, *, generation):
            assert generation == 6
            self.calls.append(operation)
            if operation == "wired_target":
                if not self.alive:
                    raise ValueError("原厂双臂反馈陈旧")
                return {"delivery": "published", "seq": values["seq"], "position_rad": [.01] * 14}
            return {"ok": True}

    p = platform(tmp_path, role="trainer", allow_hardware_execution=True, ros_direct_wired=True,
                 ros_direct_calibration_sha256="a" * 64,
                 ros_direct_joint_limits=[{"minimum_rad": -1., "maximum_rad": 1.} for _ in range(14)])
    p.ros_transport = Ros()
    target = WiredTarget(p, "wired-h1")
    session = target.begin({**SPEC, "mode": "hardware", "confirm": True, "handheld_capture": True,
                            "speed_mode": "source", "velocity_mode": "adaptive",
                            "action_contract": target.driver_state()["contract"]}, "key")
    sid = session["id"]
    hold_frame = body(capture_generation=0, velocity_rad_s=[0.] * 14)
    result = target.update(sid, hold_frame)
    assert result["phase"] == "aligning"
    assert result["driver"]["delivery"] == "published"
    assert p.ros_transport.calls == ["wired_begin", "wired_target"]

    target.call(f"follow-sessions/{sid}/capture-control",
                {"action": "resume", "position_rad": [0.] * 14, "event_id": "resume"})
    assert not target.update(sid, hold_frame)["accepted"]
    assert p.ros_transport.calls == ["wired_begin", "wired_target"]
    follow_frame = body(2, capture_generation=1, velocity_rad_s=[0.] * 14,
                        leader_observation={"seq": 2, "joint_names": JOINT_NAMES,
                                            "position_rad": [0.] * 14, "raw_motor_rad": [0.] * 14,
                                            "feedback_age_max_s": .01, "frame_span_s": .01})
    assert target.update(sid, follow_frame)["phase"] == "following"

    p.ros_transport.alive = False
    assert target.state(sid)["valid"] is False
    with pytest.raises(ValueError, match="反馈陈旧"):
        target.update(sid, {**follow_frame, "seq": 3})
    assert p.ros_transport.calls[-1] == "wired_stop"
    assert target.get(sid)["state"] == "FAILED"
    with pytest.raises(ValueError, match="尚未验证"):
        target.call("body-restore", {"confirm": True, "lift": {"position_m": 1.}})
    target.engine.close()


def test_wired_policy_reads_local_cameras_and_can_open_position_session(tmp_path, monkeypatch):
    import base64
    import time

    from test_follow_execution import SPEC
    from xr_lerobot.wired_teleop import WiredTarget

    class Ros:
        def ensure_wired(self, did, *, commands=False):
            assert did == "wired-h1"
            return 4

        def wired_status(self):
            return {"commands_ready": True, "health_ready": True, "gripper_ready": True}

        def wired_snapshot(self):
            return {"position_rad": [.11] * 14, "feedback_age_s": .02, "snapshot_monotonic_s": time.monotonic()}

        def wired_aux_snapshot(self):
            return {"gripper_opening": [.9, .8], "gripper_valid": [True, True],
                    "gripper_feedback_age_s": [.01, .01]}

        def wired_exchange(self, operation, values, *, generation):
            assert generation == 4
            if operation == "wired_target":
                return {"delivery": "published", "seq": values["seq"], "position_rad": values["position_rad"]}
            return {"ok": True}

    class Feed:
        ready = True
        cameras = None

        def set_subscription(self, on, timeout=3.0, cameras=None):
            self.cameras = cameras

        def frame(self, name, timeout=1.5):
            return {"jpeg": b"\xff\xd8\xff\xd9", "seq": 7, "recv_mono": time.monotonic(), "pipeline_s": 0.}

    feed = Feed()
    monkeypatch.setattr("xr_lerobot.wired_teleop.camera_feed", lambda p: feed)
    from test_follow_execution import platform
    p = platform(tmp_path, role="trainer", allow_hardware_execution=True, ros_direct_wired=True,
                 ros_direct_calibration_sha256="b" * 64,
                 ros_direct_joint_limits=[{"minimum_rad": -1., "maximum_rad": 1.} for _ in range(14)])
    p.ros_transport = Ros()
    target = WiredTarget(p, "wired-h1")
    obs = target.observation(["left", "head"])
    assert feed.cameras == ["left", "head"]
    assert obs["observation_transport"] == "wired"
    assert obs["position_rad"] == [.11] * 14
    assert base64.b64decode(obs["images"]["left"]).startswith(b"\xff\xd8")
    assert obs["gripper_opening"] == [.9, .8]
    session = target.begin({**SPEC, "source": "policy", "mode": "hardware", "confirm": True,
                            "record": False, "handheld_capture": False,
                            "action_contract": obs["contract"]}, "policy-key")
    assert session["spec"]["wired_h1"] is True and session["spec"]["source"] == "policy"
    target.engine.close()


def test_direct_recording_uses_published_positions_in_local_dataset(tmp_path, monkeypatch):
    import base64
    import time

    import pytest

    from test_follow_execution import platform
    from xr_lerobot.action_adapter import JOINT_NAMES
    from xr_lerobot.action_recording import ActionRecorder
    from xr_lerobot.demonstrations import inspect
    from xr_lerobot.follow_sender import LocalTarget

    p = platform(tmp_path, role="trainer")
    cameras = ["left", "right", "head"]
    local_images = LocalTarget(p).observation(cameras)["images"]
    jpegs = {name: base64.b64decode(local_images[name]) for name in cameras}
    monkeypatch.setattr("xr_lerobot.action_recording.httpx.Client",
                        lambda *a, **kw: pytest.fail("direct recording must not create a console HTTP client"))

    class Feed:
        def set_subscription(self, enabled):
            assert not enabled, "wired camera subscription must be prewarmed"

        def frame(self, name, timeout):
            now = time.monotonic()
            return {"jpeg": jpegs[name], "seq": time.monotonic_ns(), "recv_mono": now, "pipeline_s": .01}

    state = {"valid": True, "feedback_age_s": .002, "position_rad": [.04] * 14,
             "gripper_opening": [.5, .6], "gripper_valid": [True, True], "gripper_feedback_age_s": [.01, .01]}
    session = {"id": "direct",
               "contract": {"coordinate_space": "vendor_joint", "calibration_sha256": "a" * 64,
                            "joint_names": JOINT_NAMES, "unit": "rad", "representation": "absolute",
                            "robot_model": "xr-aih1"},
               "spec": {"wired_h1": True, "mode": "hardware", "source": "leader", "handheld_capture": True,
                        "leader_profile_version": "leader-v1", "mapping_version": "map-v1",
                        "task": "local", "fps": 5, "cameras": cameras}}
    recorder = ActionRecorder(p, session, lambda: state, ros_feed=Feed())
    folder = p.var / "datasets" / recorder.job["id"]
    stream = folder / "observations.jsonl"
    try:
        deadline = time.monotonic() + 4
        sequence = 0
        while not stream.is_file() or stream.read_bytes().count(b"\n") < 3:
            assert time.monotonic() < deadline, recorder.errors
            sequence += 1
            recorder.accepted({"phase": "following", "seq": sequence, "position_rad": [.08] * 14,
                               "capture_state": "RECORDING", "accepted_at": "example",
                               "accepted_monotonic_s": time.monotonic(),
                               "driver": {"delivery": "published", "published_position_rad": [.05] * 14}})
            time.sleep(.01)
    finally:
        recorder.finish(wait=True)

    manifest, runs = inspect(folder)
    assert manifest["action_delivery"] == "published"
    assert manifest["cameras"] == cameras
    assert sum(len(run) for run in runs) >= 3
    row = runs[0][0]
    assert row["action"] == [.05] * 14 and row["action_delivery"] == "published"
    assert row["position_rad"] == [.04] * 14
    assert row["gripper_position"] == [.5, .6]
    assert all((folder / row["images"][name]["path"]).is_file() for name in cameras)


def test_gateway_and_moveit_are_allowed_when_idle_but_activity_blocks(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "tools" / "ros"))
    from wired_position import CommandActivity

    activity = CommandActivity("/writer", 0.)
    endpoints = {
        "/left_arm/joint_position_command": {
            b"ours": "/writer", b"gateway": "/xr_body_gateway", b"moveit": "/arm_moveit_bridge",
        },
        "/record_data": {b"gateway2": "/xr_body_gateway"},
    }
    activity.refresh(endpoints, 1.)
    assert activity.monitoring(1.)
    assert activity.blockers(1.) == []
    assert activity.idle_publishers(1.) == ["/arm_moveit_bridge", "/xr_body_gateway"]
    assert activity.observe("/left_arm/joint_position_command", b"ours", 1.1) is None
    assert activity.observe("/left_arm/joint_position_command", b"gateway", 1.2) == "/xr_body_gateway"
    assert activity.blockers(1.3) == ["/xr_body_gateway"]
    assert activity.blockers(2.0) == []
    activity.action("left", True)
    assert activity.blockers(5.) == ["/arm_moveit_bridge"]
    activity.action("left", False)
    endpoints["/record_data"][b"external"] = "/unrecognized_sender"
    activity.refresh(endpoints, 5.)
    assert activity.blockers(5.) == ["/unrecognized_sender"]
    del endpoints["/record_data"][b"external"]
    activity.refresh(endpoints, 5.1)
    assert activity.observe("/record_data", b"new-gid", 5.2) == "/record_data"
    assert activity.blockers(5.3) == ["/record_data"]


def test_wired_zenoh_forces_the_ethernet_endpoint_without_legacy_discovery():
    from xr_lerobot.ros_transport import wired_ros_environment

    env = wired_ros_environment({"ros_direct_robot_ip": "10.42.0.2", "ros_direct_interface": "enp2s0"},
                                {"CYCLONEDDS_URI": "wlan0", "ROS_DOMAIN_ID": "81",
                                 "ROS_STATIC_PEERS": "192.168.3.37", "ROS_LOCALHOST_ONLY": "1",
                                 "RMW_ZENOH_SESSION_CONFIG_URI": "/tmp/legacy.json5"})
    assert env["ROS_DOMAIN_ID"] == "0"
    assert env["RMW_IMPLEMENTATION"] == "rmw_zenoh_cpp"
    assert env["ZENOH_CONFIG_OVERRIDE"] == (
        'mode="client";connect/endpoints=["tcp/10.42.0.2:7447#iface=enp2s0"];'
        'listen/endpoints=[];scouting/multicast/enabled=false')
    assert set(env) == {"ROS_DOMAIN_ID", "RMW_IMPLEMENTATION", "ZENOH_CONFIG_OVERRIDE"}


def test_handheld_job_cannot_fall_back_to_http_or_legacy_dds(monkeypatch, tmp_path):
    import pytest
    from fastapi.testclient import TestClient

    from test_follow_execution import platform
    from xr_lerobot.app import create_app
    from xr_lerobot.follow_sender import capture_target
    from xr_lerobot.wired_teleop import WiredTarget

    p = platform(tmp_path, role="trainer", ros_direct_wired=True, allow_hardware_execution=True)
    app = create_app(p, discovery=False)
    capture = p.handheld_capture
    capture.enabled = True
    capture.state = "PREPARING"
    capture.token = "wired-test"
    launched = []
    monkeypatch.setattr(p, "launch", lambda job, worker: launched.append(job))
    payload = {"target_device_id": "wired-h1", "mode": "hardware", "source": "leader",
               "handheld_capture": True, "continuous": True, "confirm": True,
               "speed_mode": "source", "velocity_mode": "adaptive"}
    with TestClient(app, base_url="http://test:8092") as client:
        assert client.post("/api/v1/follow-jobs", json=payload).status_code == 404
        for transport in ("http", "ros2"):
            with pytest.raises(ValueError):
                p.start_follow_job({**payload, "transport": transport}, capture.token)
            with pytest.raises(ValueError):
                capture_target(p, "wired-h1", transport=transport)
        assert not launched
        job = p.start_follow_job({**payload, "transport": "wired"}, capture.token)
        assert job["spec"]["transport"] == "wired" and launched == [job]
        target = capture_target(p, job["spec"]["target_device_id"], "hardware", job["spec"]["transport"])
        assert isinstance(target, WiredTarget)
        assert target.engine.live_id is None
        capture.enabled = False


def test_wired_app_exposes_local_workflows_and_rejects_historical_peer_access(tmp_path, monkeypatch):
    import json
    from fastapi.testclient import TestClient

    from test_follow_execution import platform
    from xr_lerobot.app import create_app

    p = platform(tmp_path, role="trainer", ros_direct_wired=True)
    p.db.put("peer", "old", {"device_id": "old", "incoming_token": "old-token",
                              "role": "collector", "url": "http://192.168.3.37:8092"})
    p.db.put("job", "old-transfer", {"id": "old-transfer", "kind": "transfer",
                                      "state": "RETRYABLE", "spec": {}})
    folder = p.var / "datasets" / "existing"
    folder.mkdir()
    (folder / "manifest.json").write_text(json.dumps({"episode_id": "existing", "task": "已存片段"}))
    app = create_app(p)
    monkeypatch.setattr(p.ros_transport, "start", lambda: None)
    with TestClient(app, base_url="http://test:8092") as web:
        assert p.discovery is None and p.ros_transport.wire is None
        cap = web.get("/api/v1/capabilities").json()
        assert cap["wired_only"] is True and "peer_url" not in cap
        routes = web.get("/openapi.json").json()["paths"]
        for root in ("bootstrap", "devices", "pairing-code", "pairings", "uploads", "batch-pull",
                     "transfers", "pending-transfers", "rsync-status", "collections",
                     "cameras", "follow-jobs", "follow-sessions", "follow-driver-state",
                     "model-installations", "local-policy-jobs", "leader/teleop-link"):
            assert all(path != f"/api/v1/{root}" and not path.startswith(f"/api/v1/{root}/") for path in routes)
        for route in ("datasets", "datasets/{did}/archive", "dataset-trash", "training-jobs",
                      "inference-jobs", "leader/wired-h1", "leader/handheld-capture/enable",
                      "leader/handheld-capture/linked-home-release", "leader/handheld-capture/button-calibration"):
            assert f"/api/v1/{route}" in routes
        assert web.get("/api/v1/datasets").json()[0]["episode_id"] == "existing"
        assert web.post("/api/v1/jobs/old-transfer/retry").status_code == 409
        assert p.db.get("job", "old-transfer")["state"] == "RETRYABLE"
    # The peer listener is absent in production; reject old tokens even when
    # an ASGI caller reaches the application through a different listener.
    with TestClient(app, base_url="https://test:8094") as peer:
        assert peer.get("/api/v1/datasets", headers={"Authorization": "Bearer old-token"}).status_code == 401
    assert p.db.get("peer", "old")["incoming_token"] == "old-token"


def test_wired_setup_aligns_measured_slave_pose_before_live_following(tmp_path):
    import pytest

    from test_follow_execution import SPEC, body, platform
    from xr_lerobot.action_adapter import JOINT_NAMES
    from xr_lerobot.follow_execution import INITIAL_ALIGNMENT_SPEED
    from xr_lerobot.wired_teleop import WiredTarget

    class Ros:
        def __init__(self):
            self.actual = [.036, .226, 1.172, -.4, -1.23, -.25, -.263,
                           -.085, .028, .007, .056, -.114, -.067, .364]
            self.published = []

        def ensure_wired(self, did, *, commands=False):
            assert did == "wired-h1" and commands
            return 1

        def wired_status(self):
            return {"commands_ready": True, "health_ready": True}

        def wired_snapshot(self):
            return {"position_rad": self.actual[:], "feedback_age_s": .01}

        def wired_aux_snapshot(self):
            return {}

        def wired_exchange(self, operation, values, *, generation):
            assert generation == 1
            if operation == "wired_target":
                self.published.append((values["position_rad"][:], values["gripper"]))
                previous = self.actual
                self.actual = values["position_rad"][:]
                assert max(abs(a-b) for a,b in zip(previous,self.actual)) <= INITIAL_ALIGNMENT_SPEED*.02+1e-9
                return {"delivery": "published", "seq": values["seq"], "position_rad": self.actual[:]}
            return {"ok": True}

    p = platform(tmp_path, role="trainer", allow_hardware_execution=True, ros_direct_wired=True,
                 ros_direct_calibration_sha256="a" * 64,
                 ros_direct_joint_limits=[{"minimum_rad": -2., "maximum_rad": 2.} for _ in range(14)])
    p.ros_transport = Ros()
    target = WiredTarget(p, "wired-h1")
    now = [100.]
    target.engine.clock = lambda: now[0]
    current = p.ros_transport.actual[:]
    held = ["left_joint_7", "right_joint_7"]
    goal = [current[i] if name in held else 0. for i,name in enumerate(JOINT_NAMES)]
    session = target.begin({**SPEC, "mode": "hardware", "confirm": True, "handheld_capture": True,
                            "continuous": True, "speed_mode": "source", "velocity_mode": "adaptive",
                            "held_joint_names": held, "action_contract": target.driver_state()["contract"]}, "key")
    sid = session["id"]
    path = f"follow-sessions/{sid}/capture-control"
    request = {"action": "resume", "position_rad": goal, "event_id": "resume"}
    with pytest.raises(ValueError, match="姿态差过大"):
        target.call(path, request)
    result = target.call(path, {**request, "align_initial": True})
    assert result["capture_initial_alignment"]["position_rad"] == current
    assert p.ros_transport.published == []
    try:
        source = [None if name in held else 0. for name in JOINT_NAMES]
        for seq in range(1, 500):
            now[0] += .02
            frame = body(seq, position_rad=goal, capture_generation=1, velocity_rad_s=[0.] * 14,
                         leader_observation={"seq": seq, "joint_names": JOINT_NAMES,
                                             "held_joint_names": held, "position_rad": source,
                                             "raw_motor_rad": source, "feedback_age_max_s": .01,
                                             "frame_span_s": .01})
            ack = target.update(sid, frame)
            command, gripper = p.ros_transport.published[-1]
            assert [command[6],command[13]] == [current[6],current[13]]
            assert gripper == [-1., -1.]
            if ack["phase"] == "following":
                assert command == goal and seq > 300
                assert "capture_initial_alignment" not in target.get(sid)
                break
            assert ack["phase"] == "aligning"
        else:
            pytest.fail("the simulated slave did not settle")
        with pytest.raises(ValueError, match="仅可在"):
            target.call(path, {**request, "event_id": "again", "align_initial": True})
    finally:
        target.engine.close()


def test_saved_pose_replay_holds_wrist_until_six_axes_arrive(tmp_path):
    import pytest

    from test_follow_execution import SPEC, body, platform
    from xr_lerobot.follow_execution import INITIAL_ALIGNMENT_SPEED
    from xr_lerobot.wired_teleop import WiredTarget

    class Ros:
        def __init__(self):
            self.actual = [0.] * 14
            self.commands = []

        def ensure_wired(self, did, *, commands=False):
            assert did == "wired-h1" and commands
            return 1

        def wired_status(self):
            return {"commands_ready": True}

        def wired_aux_snapshot(self):
            return {}

        def wired_snapshot(self):
            return {"position_rad": self.actual[:], "feedback_age_s": .01}

        def wired_exchange(self, operation, values, *, generation):
            if operation == "wired_target":
                command = values["position_rad"][:]
                self.commands.append((command, values["gripper"]))
                self.actual = command
                return {"delivery": "published", "seq": values["seq"], "position_rad": command}
            return {"ok": True}

    p = platform(tmp_path, role="trainer", allow_hardware_execution=True, ros_direct_wired=True,
                 ros_direct_calibration_sha256="a" * 64,
                 ros_direct_joint_limits=[{"minimum_rad": -2., "maximum_rad": 2.} for _ in range(14)])
    p.ros_transport = Ros()
    target = WiredTarget(p, "wired-h1")
    now = [100.]
    target.engine.clock = lambda: now[0]
    goal = [.32, -.6, -.4, 1.4, .85, .9, -.437] + [0.] * 6 + [.438]
    saved = {"position_rad": goal, "gripper_opening": [.5, .6]}
    session = target.begin({**SPEC, "mode": "hardware", "confirm": True, "handheld_capture": True,
                            "continuous": True, "speed_mode": "source", "velocity_mode": "adaptive",
                            "action_contract": target.driver_state()["contract"], "work_pose": saved}, "key")
    sid = session["id"]
    path = f"follow-sessions/{sid}/capture-control"
    initial = [0.] * 6 + [goal[6]] + [0.] * 6 + [goal[13]]
    request = {"action": "resume", "position_rad": initial, "event_id": "replay", "work_pose": saved}
    try:
        with pytest.raises(ValueError, match="姿态差过大"):
            target.call(path, request)
        off_path = initial[:]
        off_path[0] = .3
        with pytest.raises(ValueError, match="前六轴"):
            target.call(path, {**request, "replay": "work", "position_rad": off_path})
        result = target.call(path, {**request, "replay": "work"})
        assert result["capture_replay_wrists"]["position_rad"] == [0., 0.]
        now[0] += .02
        target.update(sid, body(position_rad=initial, phase="aligning", capture_generation=1,
                                velocity_rad_s=[0.] * 14, gripper_position=[.2, .2]))
        assert p.ros_transport.commands[-1] == ([0.] * 14, [-1., -1.])
        now[0] += .02
        target.update(sid, body(2, position_rad=goal, phase="aligning", capture_generation=1,
                                velocity_rad_s=[0.] * 14))
        assert [p.ros_transport.actual[i] for i in (6,13)] == [0., 0.]
        for seq in range(3, 145):
            now[0] += .02
            previous = p.ros_transport.actual[:]
            ack = target.update(sid, body(seq, position_rad=goal, phase="aligning", capture_generation=1,
                                          velocity_rad_s=[0.] * 14))
            assert ack["phase"] == "aligning"
            assert max(abs(p.ros_transport.actual[i]-previous[i]) for i in (6,13)) <= INITIAL_ALIGNMENT_SPEED*.02+1e-9
        assert p.ros_transport.actual == goal
        s = target.call(path, {"action": "hold", "event_id": "hold"})
        assert "capture_replay_wrists" not in s
        now[0] += .02
        assert target.call(path, {"action": "resume", "event_id": "record-resume",
                                  "position_rad": goal})["capture_generation"] == 3
    finally:
        target.engine.close()
