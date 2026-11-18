"""ROS transport follows the current, authenticated LAN snapshot."""
import ipaddress
import time
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from xr_lerobot.core import Platform
from xr_lerobot.lan import Lan
from xr_lerobot.ros_transport import DDSNetwork, RosTransport, Worker, dds_network


def lan(address="192.168.1.5/24", name="enp2s0"):
    return Lan(name, ipaddress.IPv4Interface(address))


def peer(did, address, **fields):
    return {"device_id": did, "verified": True, "address_verified_at": 10,
            "peer_url": f"https://{address}:8094", "url": "http://192.168.1.4:8092", **fields}


def test_uses_verified_peer_url_and_actual_subnet():
    snapshot = dds_network(lan("192.168.1.5/23"), 3, [
        peer("good", "192.168.0.101"), peer("other", "192.168.0.101"),
        peer("old_epoch", "192.168.1.10", address_verified_at=8),
        peer("foreign_lan", "192.168.2.10"),
        peer("untrusted", "192.168.1.17", verified=False),
        peer("local", "192.168.1.5"),
        peer("broken", "unreachable"),
        {"device_id": "legacy", "verified": True, "url": "http://192.168.1.4:8092"},
    ], 9)
    assert snapshot.peers == (("good", "192.168.0.101"), ("other", "192.168.0.101"))
    root = ElementTree.fromstring(snapshot.xml())
    assert root.find(".//NetworkInterface").attrib == {"address": "192.168.1.5"}
    assert [row.get("Address") for row in root.findall(".//Peer")] == ["192.168.0.101"]
    assert dds_network(None, 2, [], 0) is None


class FakeProcess:
    def __init__(self, pid):
        self.pid = pid
        self.terminated = False
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0


def fake_lifecycle(monkeypatch, tmp_path, snapshot):
    p = Platform(tmp_path, {"role": "trainer", "port": 8092, "name": "test", "host": "192.168.1.5",
                            "ros_teleop_enabled": True, "ros_worker_path": str(
                                Path(__file__).resolve().parents[1] / "tools/ros/teleop_ros_worker.py")})
    transport = RosTransport(p, network_source=lambda: snapshot[0])
    transport.check_interval = .01
    transport.debounce = .02
    created = []

    def launch(network):
        if created:
            assert created[-1].process.terminated or created[-1].process.returncode is not None
        process = FakeProcess(2500 + len(created))
        channel = SimpleNamespace(close=lambda: None)
        log = SimpleNamespace(close=lambda: None)
        process.wait = lambda timeout: 0
        with transport.condition:
            transport.generation += 1
            worker = Worker(network, transport.generation, process, channel, log)
            transport.current = worker
            created.append(worker)
            transport._worker_message(worker, {"kind": "ready", "device_id": p.device_id})

    monkeypatch.setattr(transport, "_launch", launch)
    return transport, created


def eventually(condition, timeout=2):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(.005)


def test_late_network_rebinds_only_worker_and_rejects_old_session(monkeypatch, tmp_path):
    first = dds_network(lan(), 1, [peer("robot", "192.168.1.101")], 0)
    snapshot = [None]
    t, created = fake_lifecycle(monkeypatch, tmp_path, snapshot)
    t.start()
    try:
        assert t.status()["state"] == "waiting_network" and not t.ready and not created
        snapshot[0] = first
        eventually(lambda: t.ready)
        stale = created[0]
        t.register("session", "key", "robot", stale.generation)
        t.acks["session"] = {"seq": 91}
        t.pending_probes["old"] = ("robot", stale.generation)
        snapshot[0] = None
        eventually(lambda: t.current is None and t.status()["state"] == "waiting_network")
        snapshot[0] = dds_network(lan("192.168.3.5/24", "wlan0"), 3,
                                  [peer("robot", "192.168.3.101")], 0)
        eventually(lambda: t.ready and len(created) == 2)
        assert t.status()["local_ip"] == "192.168.3.5" and t.status()["peer_ips"] == ["192.168.3.101"]
        assert stale.stop.is_set() and stale.process.terminated and t.latest_ack("session") is None
        with pytest.raises(ValueError, match="已重建"):
            t.register("late-session", "key", "robot", stale.generation)
        with pytest.raises(ValueError, match="未绑定"):
            t.publish("robot", "session", {})
        t._worker_message(stale, {"kind":"stats", "value":{"old":True}})
        assert t.status()["worker_stats"] == {}
        assert not t.pending_probes
    finally:
        t.close()
    assert created[-1].process.terminated


def test_defers_unrelated_peer_changes_while_session_active(monkeypatch, tmp_path):
    lane = lan()
    old = dds_network(lane, 1, [peer("robot", "192.168.1.101"), peer("other", "192.168.1.4")], 0)
    snapshot = [old]
    t, created = fake_lifecycle(monkeypatch, tmp_path, snapshot)
    t.start()
    try:
        eventually(lambda: t.ready)
        t.register("session", "key", "robot", created[0].generation)
        snapshot[0] = dds_network(lane, 1, [peer("robot", "192.168.1.101"), peer("other", "192.168.1.6")], 0)
        time.sleep(.06)
        assert len(created) == 1
        snapshot[0] = dds_network(lane, 1, [peer("robot", "192.168.1.103"), peer("other", "192.168.1.6")], 0)
        eventually(lambda: t.ready and len(created) == 2)
        assert t.status()["peer_ips"] == ["192.168.1.103", "192.168.1.6"]
        assert not t.sessions
    finally:
        t.close()


def test_retries_dead_worker_with_current_addresses(monkeypatch, tmp_path):
    snapshot = [DDSNetwork(lan(), 2, (("robot", "192.168.1.101"),))]
    t, created = fake_lifecycle(monkeypatch, tmp_path, snapshot)
    t.start()
    try:
        eventually(lambda: t.ready)
        created[0].process.returncode = 3
        eventually(lambda: len(created) == 2 and t.ready)
        assert t.status()["worker_pid"] == 2501 and t.status()["peer_ips"] == ["192.168.1.101"]
    finally:
        t.close()


def test_readonly_probe_receives_reply_for_its_current_worker(monkeypatch, tmp_path):
    snapshot = [DDSNetwork(lan(), 1, (("robot", "192.168.1.101"),))]
    t, created = fake_lifecycle(monkeypatch, tmp_path, snapshot)
    t.start()
    try:
        eventually(lambda: t.ready)

        def send(worker, packet):
            assert packet["kind"] == "probe"
            t._worker_message(worker, {"kind": "probe_reply", "dst": "robot", "data_ready": True,
                              "value": {"device_id": "robot", "wire_version": t.wire.WIRE_VERSION,
                                        "nonce": packet["nonce"]}})

        monkeypatch.setattr(t, "_send", send)
        assert t.ensure_peer("robot", timeout=.5) == created[0].generation
        assert not t.pending_probes and not t.probes
    finally:
        t.close()
