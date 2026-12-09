"""Exercise the real worker IPC loop and timer without requiring a ROS install."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_worker_switches_and_releases_subscription_objects(monkeypatch):
    path = Path(__file__).resolve().parents[1] / 'tools/ros/camera_worker.py'
    spec = importlib.util.spec_from_file_location('camera_worker_lifecycle', path)
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    live = set()
    destroyed = []

    class Node:
        def __init__(self, name): pass
        def create_timer(self, period, callback): self.timer = callback
        def create_subscription(self, *args):
            sub = object()
            live.add(sub)
            return sub
        def destroy_subscription(self, sub):
            assert sub in live, 'ROS expects the subscription object'
            live.remove(sub)
            destroyed.append(sub)

    node = Node('test')
    packets = iter([
        {'kind': 'sub', 'on': True, 'cameras': ['head', 'left']},
        {'kind': 'sub', 'on': True, 'cameras': ['head']},
        {'kind': 'sub', 'on': False},
        None,
    ])

    class IPC:
        def setblocking(self, value): pass
        def setsockopt(self, *args): pass
        def send(self, data): return len(data)
        def recv(self, size):
            node.timer()
            packet = next(packets)
            return b'' if packet is None else (json.dumps(packet)+'\n').encode()

    monkeypatch.setitem(sys.modules, 'rclpy', SimpleNamespace(init=lambda: None))
    monkeypatch.setitem(sys.modules, 'rclpy.node', SimpleNamespace(Node=lambda name: node))
    monkeypatch.setitem(sys.modules, 'rclpy.qos', SimpleNamespace(qos_profile_sensor_data=object()))
    monkeypatch.setitem(sys.modules, 'sensor_msgs', SimpleNamespace())
    monkeypatch.setitem(sys.modules, 'sensor_msgs.msg', SimpleNamespace(CompressedImage=object()))
    monkeypatch.setattr(sys, 'argv', ['camera_worker.py', '--fd', '42'])
    worker.socket = SimpleNamespace(socket=lambda **kw: IPC(), SOL_SOCKET=1, SO_SNDBUF=2, SO_RCVBUF=3)
    worker.threading = SimpleNamespace(Lock=__import__('threading').Lock,
        Thread=lambda **kw: SimpleNamespace(start=lambda: None))
    with pytest.raises(SystemExit):
        worker.main()
    assert not live
    assert len(destroyed) == 3


def test_prewarm_without_observations_expires_and_can_reopen(monkeypatch, tmp_path):
    from xr_lerobot import camera_feed
    feed = camera_feed.CameraFeed(SimpleNamespace(root=tmp_path))
    feed.proc = SimpleNamespace(poll=lambda: None)
    calls = []
    feed.ipc = SimpleNamespace(send=lambda packet: calls.append(json.loads(packet)))
    clock = [21.]
    monkeypatch.setattr(camera_feed, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(camera_feed, 'select', SimpleNamespace(select=lambda *args: ([feed.ipc], [], [])))
    monkeypatch.setattr(camera_feed, '_recv_framed', lambda *args: b'{"kind":"ack"}')
    feed.set_subscription(True, cameras=['head', 'left'])
    clock[0] = 32.
    feed.expire_observation()
    assert [c['on'] for c in calls] == [True, False]
    assert feed.last_observation_at is None
    feed.set_subscription(True, cameras=['head'])
    assert feed.last_observation_at == 32.


def test_wired_camera_retries_after_router_startup_failure(monkeypatch, tmp_path):
    from xr_lerobot import camera_feed

    setup = tmp_path / 'setup.bash'
    setup.touch()
    monkeypatch.setattr(camera_feed, 'ROS_SETUP', setup)
    (tmp_path / 'logs').mkdir()
    worker = tmp_path / 'tools/ros/camera_worker.py'
    worker.parent.mkdir(parents=True)
    worker.write_text("""
from pathlib import Path
import socket
import sys

attempt = Path(__file__).with_suffix('.attempt')
if not attempt.exists():
    attempt.touch()
    raise SystemExit(1)

ipc = socket.socket(fileno=int(sys.argv[2]))
message = b'{"kind":"ready"}'
ipc.sendall(len(message).to_bytes(4, 'big') + message)
while ipc.recv(4096):
    pass
""")
    feed = camera_feed.CameraFeed(SimpleNamespace(root=tmp_path, var=tmp_path, config={'ros_direct_interface':'eth0'}), wired=True)
    try:
        assert not feed.start() and feed.failed and feed.proc is None and feed.ipc is None
        assert not feed.start()
        feed.retry_at = 0.
        assert feed.start() and feed.ready and not feed.failed
    finally:
        feed.close()
