"""Own the LeRobot ROS worker and reconcile it with authenticated LAN discovery."""

import copy
import importlib.util
import ipaddress
import math
import json
import os
import re
import secrets
import select
import shlex
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO
from urllib.parse import urlparse
from xml.etree import ElementTree

from .lan import Lan, current_lan


@dataclass(frozen=True)
class DDSNetwork:
    lan: Lan
    generation: int
    peers: tuple[tuple[str, str], ...]

    def xml(self):
        root = ElementTree.Element("CycloneDDS")
        domain = ElementTree.SubElement(root, "Domain")
        general = ElementTree.SubElement(domain, "General")
        interfaces = ElementTree.SubElement(general, "Interfaces")
        ElementTree.SubElement(interfaces, "NetworkInterface", address=self.lan.host)
        for name, value in (("AllowMulticast", "spdp,asm"), ("MaxMessageSize", "1200B"),
                            ("FragmentSize", "1024B")):
            ElementTree.SubElement(general, name).text = value
        peers = ElementTree.SubElement(ElementTree.SubElement(domain, "Discovery"), "Peers")
        for address in sorted({address for _, address in self.peers}):
            ElementTree.SubElement(peers, "Peer", Address=address)
        return ElementTree.tostring(root, encoding="unicode")


def dds_network(lan, generation, peer_rows, verified_after):
    if lan is None:
        return None
    peers = {}
    for peer in peer_rows:
        if not peer.get("verified") or not peer.get("address_verified_at") or peer["address_verified_at"] < verified_after:
            continue
        try:
            endpoint = urlparse(peer.get("peer_url") or "")
            address = endpoint.hostname
            if endpoint.scheme == "https" and lan.contains_peer(address):
                peers[peer["device_id"]] = address
        except (TypeError, ValueError, KeyError):
            continue
    return DDSNetwork(lan, generation, tuple(sorted(peers.items())))


@dataclass
class Worker:
    network: DDSNetwork
    generation: int
    process: subprocess.Popen
    channel: socket.socket
    log: TextIO
    started: float = field(default_factory=time.monotonic)
    stop: threading.Event = field(default_factory=threading.Event)
    reader: threading.Thread | None = None
    ready: bool = False
    failed: bool = False


def wired_ros_environment(config, env):
    """Use the OEM router on the configured Ethernet device directly."""
    robot = ipaddress.IPv4Address(config.get("ros_direct_robot_ip", "10.42.0.2"))
    interface = config.get("ros_direct_interface", "enp2s0")
    if (not isinstance(interface, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}", interface)
        or interface.startswith(("wl", "lo"))):
        raise ValueError("原厂 ROS 直连需要明确的有线网卡")
    endpoint = json.dumps([f"tcp/{robot}:7447#iface={interface}"])
    result = dict(env)
    for key in ("RMW_ZENOH_SESSION_CONFIG_URI", "ZENOH_SESSION_CONFIG_URI", "CYCLONEDDS_URI",
                "ROS_LOCALHOST_ONLY", "ROS_AUTOMATIC_DISCOVERY_RANGE", "ROS_STATIC_PEERS"):
        result.pop(key, None)
    result.update(ROS_DOMAIN_ID="0", RMW_IMPLEMENTATION="rmw_zenoh_cpp",
                  ZENOH_CONFIG_OVERRIDE=f'mode="client";connect/endpoints={endpoint};'
                                        'listen/endpoints=[];scouting/multicast/enabled=false')
    return result


class RosTransport:
    check_interval = 1.0
    debounce = 1.0
    startup_timeout = 10.0

    def __init__(self, p, *, network_source=None):
        self.p = p
        self.network_source = network_source
        self.worker = Path(p.config.get("ros_worker_path", p.root / "tools/ros/teleop_ros_worker.py"))
        self.wire = None
        if not self.direct_wired and self.worker.with_name("teleop_wire.py").is_file():
            spec = importlib.util.spec_from_file_location("xr_teleop_wire_runtime", self.worker.with_name("teleop_wire.py"))
            self.wire = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.wire)
        self.condition = threading.Condition()
        self.stop = threading.Event()
        self.thread = None
        self.current = None
        self.generation = 0
        self.phase = "waiting_network" if p.config.get("ros_teleop_enabled") else "disabled"
        self.error = None
        self.worker_stats = {}
        self.pending_probes = {}
        self.probes = {}
        self.sessions = {}
        self.session_peers = {}
        self.acks = {}
        self.rejected = 0
        self.wired_feedback = {}
        self.wired_graph = {}
        self.wired_aux = {}
        self.wired_events = {}

    def _network(self, *, fresh=False):
        if self.network_source is not None:
            return self.network_source()
        if self.direct_wired:
            local = str(ipaddress.IPv4Address(self.p.config.get("ros_direct_local_ip", "10.42.0.1")))
            remote = str(ipaddress.IPv4Address(self.p.config.get("ros_direct_robot_ip", "10.42.0.2")))
            interface = self.p.config.get("ros_direct_interface", "enp2s0")
            if not isinstance(interface, str) or interface.startswith(("wl", "lo")):
                raise ValueError("直连必须使用有线网卡")
            lan = current_lan(interface=interface, preferred_host=local)
            if lan is None or lan.host != local or not lan.contains_peer(remote):
                return None
            return DDSNetwork(lan, 0, ((self.direct_device_id, remote),))
        from .discovery import ADDRESS_TTL
        discovery = self.p.discovery
        if discovery is None:
            return None
        with self.p.lock:
            cutoff = discovery.address_valid_after
            if fresh:
                cutoff = max(cutoff, time.time() - ADDRESS_TTL)
            return dds_network(discovery.lan, discovery.generation, self.p.db.all("peer"), cutoff)

    @property
    def direct_wired(self):
        return self.p.config.get("role")=="trainer" and self.p.config.get("ros_direct_wired") is True

    @property
    def direct_device_id(self):
        return self.p.config.get("ros_direct_device_id", "wired-h1")

    @staticmethod
    def _matches_peer(worker, network, did):
        if network is None or (network.lan, network.generation) != (worker.network.lan, worker.network.generation):
            return False
        address = dict(network.peers).get(did)
        return bool(address and dict(worker.network.peers).get(did) == address)

    @property
    def ready(self):
        with self.condition:
            worker = self.current
            return bool(worker and worker.ready and not worker.failed and worker.process.poll() is None)

    def status(self):
        with self.condition:
            worker = self.current
            return {
                "ready": self.ready, "enabled": self.p.config.get("ros_teleop_enabled", False),
                "domain_id": 0 if self.direct_wired else self.p.config.get("ros_teleop_domain", 81),
                "direct_wired": self.direct_wired,
                "wired_feedback_ready": self.wired_snapshot() is not None if self.direct_wired else False,
                "wired_graph": dict(self.wired_graph) if self.direct_wired else None,
                "error": self.error, "state": self.phase, "generation": self.generation,
                "worker_pid": worker.process.pid if worker else None,
                "interface": worker.network.lan.name if worker else None,
                "local_ip": worker.network.lan.host if worker else None,
                "peer_ips": sorted({ip for _, ip in worker.network.peers}) if worker else [],
                "rejected_frames": self.rejected, "frequency_hz": 50,
                "wire_version": self.wire.WIRE_VERSION if self.wire else None,
                "worker_stats": dict(self.worker_stats),
            }

    def _state(self, phase, error=None):
        with self.condition:
            if (self.phase, self.error) != (phase, error):
                self.phase, self.error = phase, error
                self.condition.notify_all()

    def start(self):
        with self.condition:
            if not self.p.config.get("ros_teleop_enabled") or self.thread is not None:
                return
            self.thread = threading.Thread(target=self._supervise, name="ros-teleop-supervisor", daemon=True)
            self.thread.start()

    def _active_peers(self):
        with self.condition:
            peers = set(self.session_peers.values())
        engine = getattr(self.p, "follow_execution", None)
        if engine is not None:
            with engine.lock:
                if engine.live_id:
                    session = engine.get(engine.live_id, "admin")
                    if session["spec"]["transport"] == "ros2":
                        peers.add(session["owner"] if session["owner"] != "admin" else None)
        return peers

    def _replacement(self, worker, desired, now, settled):
        if worker.failed or worker.process.poll() is not None:
            return "ROS2 worker 意外退出，正在恢复"
        if desired is None or (desired.lan, desired.generation) != (worker.network.lan, worker.network.generation):
            return "本机 DDS 网卡或地址已变化"
        if not worker.ready and now - worker.started >= self.startup_timeout:
            return "ROS2 worker 启动超时，请查看 ros-teleop.log"
        if desired.peers != worker.network.peers:
            old, new = dict(worker.network.peers), dict(desired.peers)
            changed = {did for did in old.keys() | new.keys() if old.get(did) != new.get(did)}
            active = self._active_peers()
            if None in active or changed.intersection(active) or (settled and not active):
                return "已验证的 DDS 对端地址已变化"
        return None

    def _supervise(self):
        desired = None
        stable_after = retry_at = 0.0
        retry_delay = 1.0
        try:
            while not self.stop.is_set() and not self.p.closing.is_set():
                now = time.monotonic()
                try:
                    latest = self._network()
                except (OSError, ValueError, sqlite3.Error) as exc:
                    reason = "已验证的网络状态暂不可用"
                    self._retire(reason)
                    self._state("error", reason + "：" + str(exc)[:240])
                    self.stop.wait(retry_delay)
                    retry_delay = min(30.0, 2 * retry_delay)
                    continue
                if latest != desired:
                    desired = latest
                    stable_after = now + self.debounce
                    retry_at, retry_delay = 0.0, 1.0
                worker = self.current
                if worker:
                    reason = self._replacement(worker, desired, now, now >= stable_after)
                    if reason:
                        failure = worker.failed or worker.process.poll() is not None or (
                            not worker.ready and now - worker.started >= self.startup_timeout
                        )
                        self._retire(reason)
                        self._state("error" if failure else "rebuilding", reason)
                        if failure:
                            retry_at = now + retry_delay
                            retry_delay = min(30.0, 2 * retry_delay)
                    elif worker.ready:
                        retry_delay = 1.0
                if self.current is None:
                    if desired is None:
                        self._state("waiting_network", "等待可用的局域网地址")
                    elif now >= max(stable_after, retry_at) and not self.stop.is_set() and not self.p.closing.is_set():
                        try:
                            self._launch(desired)
                        except (OSError, ValueError) as exc:
                            self._state("error", str(exc)[:300])
                            retry_at = now + retry_delay
                            retry_delay = min(30.0, 2 * retry_delay)
                self.stop.wait(self.check_interval)
        finally:
            self._retire()

    def _launch(self, network):
        if not self.worker.is_file() or (not self.direct_wired and self.wire is None):
            raise ValueError("ROS worker 源码未部署")
        setup = Path("/opt/ros/jazzy/setup.bash")
        if not setup.exists():
            raise ValueError("未安装 ROS2 Jazzy")
        folder = self.p.var / "ros"
        folder.mkdir(exist_ok=True)
        direct_wired = self.direct_wired
        if not direct_wired:
            config = folder / "cyclonedds.xml"
            xml = network.xml()
            with tempfile.NamedTemporaryFile(mode="w", dir=folder, encoding="utf-8", delete=False) as output:
                temp = Path(output.name)
                try:
                    output.write(xml)
                    output.flush()
                    temp.replace(config)
                finally:
                    temp.unlink(missing_ok=True)
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        log = None
        try:
            parent.setblocking(False)
            parent.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
            env = {**os.environ,
                   "ROS_DOMAIN_ID": "0" if direct_wired else str(self.p.config.get("ros_teleop_domain", 81)),
                   "RMW_IMPLEMENTATION": "rmw_zenoh_cpp" if direct_wired else "rmw_cyclonedds_cpp",
                   "PYTHONUNBUFFERED": "1"}
            env.pop("ROS_LOCALHOST_ONLY", None)
            env.pop("ROS_STATIC_PEERS", None)
            env.pop("CYCLONEDDS_URI", None)
            env.pop("ROS_AUTOMATIC_DISCOVERY_RANGE", None)
            if direct_wired:
                env = wired_ros_environment(self.p.config, env)
            else:
                env["CYCLONEDDS_URI"] = xml
                env["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "SUBNET"
            command = "source " + shlex.quote(str(setup)) + " && exec " + shlex.join([
                "/usr/bin/python3", str(self.worker), "--fd", str(child.fileno()),
                "--role", self.p.config["role"], "--device-id", self.p.device_id,
                *(["--direct-wired", "--sample-cache", str(folder)] if direct_wired else []),
            ])
            log = (self.p.var / "logs/ros-teleop.log").open("a")
            process = subprocess.Popen(["/bin/bash", "-c", command], env=env, pass_fds=(child.fileno(),),
                                       stdout=log, stderr=log)
        except BaseException:
            parent.close()
            if log:
                log.close()
            raise
        finally:
            child.close()
        with self.condition:
            self.generation += 1
            worker = Worker(network, self.generation, process, parent, log)
            self.current = worker
            self._state("rebuilding")
            worker.reader = threading.Thread(target=self._read, args=(worker,), name="ros-teleop-ipc", daemon=True)
        try:
            worker.reader.start()
        except RuntimeError as exc:
            worker.reader = None
            self._retire()
            raise ValueError("启动 ROS2 IPC 读取线程失败") from exc

    def _retire(self, reason=None):
        engine = getattr(self.p, "follow_execution", None)
        # The IPC reader uses engine.lock before dispatching a frame. Taking
        # the same lock first makes detaching the worker and stopping atomic
        # with respect to the last target delivered to the engine.
        with engine.lock if engine is not None else nullcontext():
            with self.condition:
                worker = self.current
                if worker is None:
                    return
                self.current = None
                worker.stop.set()
                self.sessions.clear()
                self.session_peers.clear()
                self.acks.clear()
                self.probes.clear()
                self.pending_probes.clear()
                self.worker_stats = {}
                self.wired_feedback.clear()
                self.wired_graph.clear()
                self.wired_aux.clear()
                self.wired_events.clear()
                self.condition.notify_all()
            if reason and engine is not None and engine.live_id:
                try:
                    session = engine.get(engine.live_id, "admin")
                    if session["spec"]["transport"] == "ros2":
                        engine.stop(session["id"], "admin", "capture_fault:" + reason)
                except Exception as exc:
                    self._state("error", "结束旧 ROS2 会话失败：" + str(exc)[:240])
        try:
            if self.direct_wired and worker.ready and worker.process.poll() is None:
                try:
                    worker.channel.send(b'{"kind":"close"}')
                    worker.process.wait(.3)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if worker.process.poll() is None:
                worker.process.terminate()
                try:
                    worker.process.wait(3)
                except subprocess.TimeoutExpired:
                    worker.process.kill()
                    worker.process.wait()
        finally:
            if worker.reader:
                worker.reader.join(2)
            worker.channel.close()
            worker.log.close()

    def close(self):
        self.stop.set()
        with self.condition:
            self.condition.notify_all()
        if self.thread:
            self.thread.join(8)

    def send(self, packet):
        self._send(self.current, packet)

    def _send(self, worker, packet, timeout=.25):
        data = json.dumps(packet, separators=(",", ":"), allow_nan=False).encode()
        deadline = time.monotonic() + timeout
        while True:
            with self.condition:
                if worker is None or worker is not self.current or not self.ready:
                    raise ValueError(self.error or "ROS2 worker 尚未就绪")
                try:
                    worker.channel.send(data)
                    return
                except BlockingIOError:
                    pass
                except OSError as exc:
                    raise ValueError("ROS2 IPC 已断开") from exc
            if time.monotonic() >= deadline:
                if packet.get("kind") == "target":
                    self.dropped = getattr(self, "dropped", 0) + 1
                    return
                raise ValueError("ROS2 发送队列拥塞，请稍候重试")
            time.sleep(.004)

    def ensure_peer(self, did, timeout=5):
        if self.direct_wired:
            raise ValueError("官方有线直连不使用旧 DDS 对端探测")
        nonce = secrets.token_hex(16)
        deadline = time.monotonic() + timeout
        worker = None
        try:
            while time.monotonic() < deadline and not self.stop.is_set():
                network = self._verification_network()
                with self.condition:
                    current = self.current
                    if worker and worker is not current:
                        raise ValueError("DDS worker 已重建，请重新探测")
                    if not self.ready or not self._matches_peer(current, network, did):
                        self.condition.wait(.1)
                        continue
                    worker = current
                    self.pending_probes[nonce] = (did, worker.generation)
                self._send(worker, {"kind": "probe", "dst": did, "nonce": nonce})
                with self.condition:
                    self.condition.wait(.1)
                    matched = worker is self.current and self.probes.pop(nonce, None) == did
                if matched:
                    network = self._verification_network()
                    with self.condition:
                        if worker is self.current and self.ready and self._matches_peer(worker, network, did):
                            return worker.generation
            raise ValueError(self.error or "ROS2 跨机探测未通过，请检查双方当前 DDS 网卡和对端地址")
        finally:
            with self.condition:
                self.pending_probes.pop(nonce, None)
                self.probes.pop(nonce, None)

    def _verification_network(self):
        try:
            return self._network(fresh=True)
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise ValueError("无法核对最新的 DDS 对端地址") from exc

    def session_generation(self, owner):
        network = self._verification_network() if owner != "admin" else None
        with self.condition:
            if not self.ready:
                raise ValueError("整机ROS2通信尚未就绪")
            if owner != "admin" and not self._matches_peer(self.current, network, owner):
                raise ValueError("整机尚未在当前网卡验证此 ROS2 对端地址")
            return self.current.generation

    def register(self, sid, key, did=None, generation=None):
        with self.condition:
            if generation is not None and (not self.ready or self.current.generation != generation):
                raise ValueError("DDS worker 已重建，本次跟随会话已失效")
            self.sessions[sid] = key
            self.session_peers[sid] = did
            self.acks.pop(sid, None)

    def unregister(self, sid):
        with self.condition:
            self.sessions.pop(sid, None)
            self.session_peers.pop(sid, None)
            self.acks.pop(sid, None)

    def publish(self, did, sid, payload):
        with self.condition:
            key = self.sessions.get(sid)
            worker = self.current
        if not key:
            raise ValueError("ROS2 会话未绑定或已因网络变化结束")
        self._send(worker, {"kind": "target", "dst": did, "wire": self.wire.sign({
            "session_id": sid, "destination": did, "payload": payload,
        }, key)})

    def ensure_wired(self, did, timeout=3., *, commands=False):
        if not self.direct_wired or did!=self.direct_device_id:
            raise ValueError("请选择本机配置的原厂有线整机")
        deadline=time.monotonic()+timeout
        with self.condition:
            while not self.stop.is_set():
                snapshot=self.wired_snapshot()
                if self.ready and snapshot is not None:
                    if not commands or (self.wired_graph.get("commands_ready") is True
                                        and self.wired_graph.get("health_ready") is True):
                        return self.current.generation
                remaining=deadline-time.monotonic()
                if remaining<=0:break
                self.condition.wait(min(.1,remaining))
            if self.ready and self.wired_snapshot() is not None:
                if not self.wired_graph.get("commands_ready"):
                    competing=self.wired_graph.get("competing_publishers",[])
                    if competing:
                        raise ValueError("原厂位置控制权未就绪，其他控制源："+", ".join(competing))
                    if self.wired_graph.get("native_motion_active"):
                        raise ValueError("原厂机械臂仍在执行其他运动")
                    if self.wired_graph and not self.wired_graph.get("command_monitor_ready"):
                        raise ValueError("原厂控制话题监测尚未就绪")
                    raise ValueError("原厂双臂位置订阅端未就绪")
                raise ValueError("原厂双臂健康反馈缺失、陈旧或存在故障")
            raise ValueError(self.error or "有线 ROS2 未收到新鲜的原厂双臂反馈，请检查网线与 Zenoh")

    def wired_exchange(self, operation, values, *, generation=None, timeout=.35):
        if not self.direct_wired:
            raise ValueError("直连有线遥操未启用")
        token=secrets.token_hex(8)
        with self.condition:
            worker=self.current
            if not self.ready or (generation is not None and worker.generation!=generation):
                raise ValueError("有线 ROS2 会话已断开，请人工重新接管")
            self.wired_events[token]=None
        try:
            self._send(worker,{**values,"kind":operation,"request":token},timeout=timeout)
            with self.condition:
                self.condition.wait_for(
                    lambda: worker is not self.current or self.wired_events.get(token) is not None,
                    timeout)
                answer=self.wired_events.get(token)
                if worker is not self.current or answer is None:
                    raise ValueError("有线 ROS2 本地发布结果未确认")
                if not answer.get("ok"):
                    raise ValueError(answer.get("error") or "有线 ROS2 指令被拒绝")
                return answer
        finally:
            with self.condition:self.wired_events.pop(token,None)

    def wired_status(self):
        with self.condition:
            return dict(self.wired_graph) if self.ready else {}

    def wired_aux_snapshot(self):
        now=time.monotonic()
        with self.condition:
            values={k:(v,now-at) for k,(v,at) in self.wired_aux.items() if 0<=now-at<=.5}
        grips=[values.get(s+'_gripper',(None,None)) for s in ('left','right')]
        return {**{k:v for k,(v,_) in values.items() if not k.endswith('_gripper')},
                'gripper_opening':[g[0] for g in grips],
                'gripper_valid':[g[0] is not None for g in grips],
                'gripper_feedback_age_s':[g[1] for g in grips]}

    def wired_snapshot(self, max_age=.2):
        now=time.monotonic()
        with self.condition:
            if not self.ready:return None
            rows=[self.wired_feedback.get(side) for side in ("left","right")]
            if not all(rows):return None
            ages=[now-row["received_monotonic_s"] for row in rows]
            if not all(0<=age<=max_age for age in ages) or abs(ages[0]-ages[1])>.1:
                return None
            return {"position_rad":rows[0]["position"]+rows[1]["position"],
                    "feedback_age_s":max(ages),
                    "snapshot_monotonic_s":now,
                    "active_id":self.wired_graph.get("active_id")}

    def latest_ack(self, sid):
        with self.condition:
            return copy.deepcopy(self.acks.get(sid))

    def _read(self, worker):
        try:
            while not worker.stop.is_set() and worker.process.poll() is None:
                if not select.select([worker.channel], [], [], .1)[0]:
                    continue
                latest = None
                for _ in range(128):
                    try:
                        packet = json.loads(worker.channel.recv(65000))
                    except (BlockingIOError, ValueError):
                        break
                    if not isinstance(packet, dict):
                        continue
                    if packet.get("kind") == "frame":
                        try:
                            checked = self._authenticate(packet, worker.generation)
                            if checked and (latest is None or checked[1]["seq"] > latest[1]["seq"]):
                                latest = checked
                        except (ValueError, KeyError, TypeError, AttributeError):
                            self.rejected += 1
                    else:
                        self._worker_message(worker, packet)
                if latest:
                    engine = self.p.follow_execution
                    with engine.lock:
                        if worker is self.current and not worker.stop.is_set():
                            self._receive(*latest)
        except OSError:
            pass
        finally:
            with self.condition:
                if worker is self.current:
                    worker.failed = True
                    self.condition.notify_all()

    def _worker_message(self, worker, packet):
        with self.condition:
            if worker is not self.current:
                return
            kind = packet.get("kind")
            if kind == "ready" and packet.get("device_id") == self.p.device_id:
                worker.ready = True
                self._state("ready")
            elif kind == "stats":
                self.worker_stats = packet.get("value", {})
                if self.direct_wired:
                    self.wired_graph = dict(self.worker_stats)
                    self.condition.notify_all()
            elif kind == "probe_reply" and self.wire:
                reply = packet.get("value")
                if isinstance(reply, dict) and packet.get("data_ready") is True:
                    nonce, did = reply.get("nonce"), packet.get("dst")
                    if (reply.get("device_id") == did and reply.get("wire_version") == self.wire.WIRE_VERSION
                            and self.pending_probes.get(nonce) == (did, worker.generation)):
                        self.probes[nonce] = did
                        self.condition.notify_all()
            elif kind == "ack" and self.wire:
                self._ack(packet.get("wire"))
            elif kind == "wired_feedback" and self.direct_wired:
                side=packet.get("side")
                q=packet.get("position")
                at=packet.get("received_monotonic_s")
                if (side in ("left","right") and isinstance(q,list) and len(q)==7
                    and all(type(v) in (float,int) and math.isfinite(v) for v in q)
                    and type(at) in (float,int) and 0<=time.monotonic()-at<=.2):
                    self.wired_feedback[side]={"position":q[:],"received_monotonic_s":at}
                    self.condition.notify_all()
            elif kind == "wired_aux" and self.direct_wired:
                name=packet.get("field")
                value=packet.get("value")
                at=packet.get("received_monotonic_s")
                if (name in ("left_gripper","right_gripper","lift_position_m","head_pitch_deg","head_yaw_deg")
                    and type(value) in (float,int) and math.isfinite(value)
                    and type(at) in (float,int) and 0<=time.monotonic()-at<=.5):
                    self.wired_aux[name]=(value,at)
            elif kind == "wired_result" and self.direct_wired:
                token=packet.get("request")
                if token in self.wired_events:
                    self.wired_events[token]=packet
                    self.condition.notify_all()

    def _ack(self,wire):
        try:
            sid=wire['body']['session_id']
            with self.condition:key=self.sessions.get(sid)
            if not key:return
            body=self.wire.verify(wire,key)
            with self.condition:
                if self.sessions.get(sid)!=key:return
                old=self.acks.get(sid)
                if type(body.get('seq')) is not int:return
                if old and body['seq']<=old['seq']:return
                self.acks[sid]={**body,'received_at':time.monotonic()};self.condition.notify_all()
        except (ValueError,KeyError,TypeError,AttributeError):self.rejected+=1
    def _authenticate(self,packet,generation=None):
        engine=getattr(self.p,'follow_execution',None)
        if engine is None:return None
        wire=packet['wire'];sid=wire['body'].get('session_id')
        with engine.lock:
            if sid!=engine.live_id:return None
            s=engine.get(sid,'admin')
            if s['state']!='ACTIVE' or s['spec'].get('transport')!='ros2':return None
            if generation is not None and s.get('ros_worker_generation')!=generation:return None
            body=self.wire.verify(wire,s['ros_key'])
            if body.get('destination')!=self.p.device_id:raise ValueError('ROS目标设备不匹配')
            at=packet.get('received_at')
            # 目标是绝对逻辑角：晚到但仍在TTL预算内的帧仍安全可用，与worker的
            # QoS lifespan同步放宽，避免无线抖动把可用帧当作陈旧帧丢弃。
            if not isinstance(at,(int,float)) or not 0<=time.monotonic()-at<=.5:raise ValueError('ROS帧已陈旧')
            payload=body['payload']
            if type(payload.get('seq')) is not int:raise ValueError('ROS序号无效')
            if payload['seq']<=s['seq']:return None
            return s,payload
    def _receive(self,s,payload):
        engine=self.p.follow_execution;sid=s['id'];seq=payload['seq']
        try:
            if payload.get('stop') is True:
                fault=payload.get('fault')
                if fault is not None and (not isinstance(fault,str) or len(fault)>1000):raise ValueError('停止原因错误')
                engine.stop(sid,s['owner'],'capture_fault:'+fault if fault else 'ros_operator_stop');ack={'seq':seq,'accepted':True,'stopped':True}
            else:
                result=engine.update(sid,payload,s['owner'],origin='ros2')
                snapshot_started=time.monotonic()
                try:state=engine.snapshot(max_age=.05)
                except Exception as snapshot_exc:
                    # update()成功后会话可能立即被poll()终止；原始“无活动驱动”文案
                    # 掩盖真实终止原因，这里向操作端透传会话记录里的问题。
                    ended=engine.get(sid,s['owner'])
                    reason=ended.get('reason') or ended.get('state')
                    raise ValueError('会话已终止:'+str(reason)) if reason else snapshot_exc
                ack={'seq':result['seq'],'accepted':True,'position_rad':state['position_rad'],'feedback_age_s':state['feedback_age_s'],'received_count':result['received_count'],'update_ms':result['update_ms'],
                    'feedback_snapshot_ms':(time.monotonic()-snapshot_started)*1000,
                    'joint_limit_names':result.get('joint_limit_names',[]),
                    'velocity_limited':s['spec'].get('speed_mode')!='source' and any(abs(v)>s['spec']['velocity'] for v in payload.get('velocity_rad_s',[]))}
        except Exception as exc:
            ack={'seq':seq,'accepted':False,'error':str(exc)[:300]}
            try:engine.stop(sid,s['owner'],'ros_target_rejected')
            except Exception:pass
        try:self.send({'kind':'ack_publish','wire':self.wire.sign({'session_id':sid,**ack},s['ros_key'])})
        except ValueError:pass
