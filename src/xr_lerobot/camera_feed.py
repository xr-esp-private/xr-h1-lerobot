"""Lazy camera-feed subprocess manager; falls back silently to HTTP capture.

Enabled per-device by config["camera_ros_feed"]=true on the collector. The
worker subscribes to vendor CompressedImage topics on ROS domain 0 (see
tools/ros/camera_worker.py); frames arrive with acquisition-time estimates in
the platform's monotonic clock domain:
    acquisition_mono = recv_mono - pipeline_delay_estimate
where the delay estimate is the live surplus of (recv - stamp) over its
running minimum, so mixed clock bases cancel out.
"""
import base64
import json
import os
import select
import shlex
import struct
import socket
import subprocess
import threading
import time
from pathlib import Path

CAMERAS = ("left", "right", "head")
# stamp==0(厂商未盖戳)时的保守管线预算:30Hz采集+JPEG编码+本机传输。
NO_STAMP_PIPELINE_S = 0.06


def _recv_framed(sock, deadline):
    """非阻塞收长度前缀帧;超过deadline抛OSError,绝不无限阻塞持锁。"""
    def _recv(n):
        while True:
            if time.monotonic() > deadline:
                raise OSError("feed exchange timeout")
            try:
                part = sock.recv(n)
                if not part:
                    raise OSError("feed closed")
                return part
            except BlockingIOError:
                if not select.select([sock], [], [], min(.05, max(0., deadline - time.monotonic())))[0]:
                    continue
    header = b""
    while len(header) < 4:
        header += _recv(4 - len(header))
    (length,) = struct.unpack(">I", header)
    data = b""
    while len(data) < length:
        data += _recv(min(1 << 20, length - len(data)))
    return data


class CameraFeed:
    def __init__(self, p):
        self.p = p
        self.worker = Path(p.root) / "tools/ros/camera_worker.py"
        self.proc = None
        self.ipc = None
        # RLock:start()持锁期间会经ready属性重入同一把锁,普通Lock自死锁
        # (2026-10-17:预热线程自锁导致首个录制会话begin永久挂起)。
        self.lock = threading.RLock()
        self.failed = False
        self.last_observation_at = None

    def expire_observation(self):
        """Release an idle read-only subscriber without interrupting execution/recording."""
        with self.lock:
            at=self.last_observation_at
            if at is None or time.monotonic()-at<10:return
            if getattr(getattr(self.p,'follow_execution',None),'live_id',None):return
            self.last_observation_at=None
            self.set_subscription(False)

    @property
    def ready(self):
        with self.lock:
            return bool(self.proc and self.proc.poll() is None and self.ipc)

    def start(self):
        setup = Path("/opt/ros/jazzy/setup.bash")
        if not setup.exists() or not self.worker.exists():
            self.failed = True
            return False
        with self.lock:
            if self.ready or self.failed:
                return self.ready
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
            parent.setblocking(False)
            parent.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
            parent.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 262144)
            parent.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
            parent.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
            env = {**os.environ, "ROS_DOMAIN_ID": "0", "RMW_IMPLEMENTATION": "rmw_cyclonedds_cpp",
                   "PYTHONUNBUFFERED": "1"}
            env.pop("CYCLONEDDS_URI", None)
            env.pop("ROS_LOCALHOST_ONLY", None)
            log = (self.p.var / "logs/camera-feed.log").open("a")
            command = "source %s && exec /usr/bin/python3 %s --fd %d" % (
                shlex.quote(str(setup)), shlex.quote(str(self.worker)), child.fileno())
            self.proc = subprocess.Popen(["/bin/bash", "-c", command], env=env,
                                         pass_fds=(child.fileno(),), stdout=log, stderr=log)
            child.close()
            self.ipc = parent
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    break
                if select.select([self.ipc], [], [], .3)[0]:
                    try:
                        packet = json.loads(_recv_framed(self.ipc, deadline))
                        if packet.get("kind") == "ready":
                            return True
                    except (OSError, ValueError):
                        pass
            self.close()
            self.failed = True
            return False

    def set_subscription(self, on, timeout=3.0, cameras=None):
        """录制开始/结束时开/关订阅;空闲时worker零CPU。

        cameras=None订阅全部(录制语义);策略观测传所需相机列表,
        省去无关30Hz流反序列化(P1热点:三路全订在RK3576上挤占编码/发布)。
        """
        if not self.ready:
            return
        payload = {"kind": "sub", "on": bool(on)}
        if cameras:
            payload["cameras"] = sorted(set(c for c in cameras if c in ("left", "right", "head")))
        request = json.dumps(payload).encode() + b"\n"
        deadline = time.monotonic() + timeout
        try:
            with self.lock:
                # Also expire prewarm subscriptions that never received an observation.
                if on:self.last_observation_at=time.monotonic()
                self.ipc.send(request)
                while time.monotonic() < deadline:
                    if not select.select([self.ipc], [], [], min(.3, deadline - time.monotonic()))[0]:
                        continue
                    reply = json.loads(_recv_framed(self.ipc, deadline))
                    if reply.get("kind") == "ack":
                        return
        except (BlockingIOError, OSError, ValueError):
            pass

    def frame(self, camera, timeout=1.5):
        """Latest frame dict: jpeg,seq,acquisition_mono(age换算后); None=不可用。"""
        if camera not in CAMERAS or not self.ready:
            return None
        request = json.dumps({"kind": "frame", "camera": camera}).encode() + b"\n"
        deadline = time.monotonic() + timeout
        # 请求-应答整体持锁:三相机并行取帧时避免线程间串包。
        while time.monotonic() < deadline:
            try:
                with self.lock:
                    self.ipc.send(request)
                    while time.monotonic() < deadline:
                        if not select.select([self.ipc], [], [], min(.3, deadline - time.monotonic()))[0]:
                            break
                        reply = json.loads(_recv_framed(self.ipc, deadline))
                        if reply.get("camera") != camera or reply.get("kind") != "frame":
                            continue
                        if reply.get("error"):
                            return None
                        recv_ns = int(reply["recv_ns"])
                        delay_ns = reply.get("delay_ns")
                        fallback = int(NO_STAMP_PIPELINE_S * 1e9)
                        pipeline = delay_ns if isinstance(delay_ns, int) and delay_ns > 0 else fallback
                        return {"jpeg": base64.b64decode(reply["jpeg_b64"]), "seq": int(reply["seq"]),
                                "stamp_ns": int(reply.get("stamp_ns") or 0), "recv_mono": recv_ns / 1e9,
                                "pipeline_s": pipeline / 1e9}
            except (BlockingIOError, OSError, ValueError):
                continue
        return None

    def close(self):
        with self.lock:
            if self.proc:
                self.proc.terminate()
                try:
                    self.proc.wait(3)
                except subprocess.TimeoutExpired:
                    self.proc.kill(); self.proc.wait()
                self.proc = None
            if self.ipc:
                self.ipc.close()
                self.ipc = None


def ensure(p):
    """采集端惰性启动;失败静默(录制器自动回退HTTP路径)。"""
    if p.config.get("role") != "collector" or p.config.get("camera_ros_feed") is not True:
        return None
    feed = getattr(p, "camera_feed", None)
    if feed is None:
        feed = CameraFeed(p)
        p.camera_feed = feed
    if not feed.ready and not feed.failed:
        feed.start()
    return feed if feed.ready else None
