"""Headless Jetson inference session.

The RK platform keeps the existing run page. This module only accepts a
command connection on the internal NIC, runs the current policy worker, and
returns actions plus log lines. It does not open the web service.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import select
import shlex
import socket
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

MAX_LINE = 20 * 1024 * 1024
MODEL_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


@dataclass(frozen=True)
class ServiceSettings:
    bind: str
    port: int
    token: str
    model_root: Path
    worker_python: str
    worker_script: str

    def command(self, model: Path) -> list[str]:
        return [self.worker_python, self.worker_script, str(model)]


def load_service_settings(raw: dict) -> ServiceSettings:
    bind = str(raw.get("bind") or "")
    try:
        address = ipaddress.ip_address(bind)
    except ValueError as exc:
        raise ValueError("推理服务必须绑定明确的 IPv4") from exc
    if not isinstance(address, ipaddress.IPv4Address) or str(address) == "0.0.0.0":
        raise ValueError("推理服务必须绑定明确的 IPv4")
    port = int(raw.get("port", 8096))
    token = str(raw.get("token") or "")
    if not 1 <= port <= 65535 or len(token) < 16:
        raise ValueError("推理服务需要有效端口和至少 16 位 token")
    root = Path(raw.get("model_root") or "").expanduser()
    python = str(raw.get("worker_python") or sys.executable)
    script = str(raw.get("worker_script") or "")
    if not root.is_absolute() or not script:
        raise ValueError("推理服务需要绝对模型目录和 worker 脚本")
    return ServiceSettings(str(address), port, token, root, python, script)


def inference_backend(config: dict) -> str:
    raw = config.get("jetson_inference")
    configured = isinstance(raw, dict) and (raw.get("host") or raw.get("interface") or raw.get("token"))
    return "jetson" if configured else "local"


def client_settings(config: dict) -> dict | None:
    raw = config.get("jetson_inference")
    if not isinstance(raw, dict) or not (raw.get("host") or raw.get("interface") or raw.get("token")):
        return None
    token = str(raw.get("token") or "")
    port = int(raw.get("port", 8096))
    interface = str(raw.get("interface") or "orin0")
    mac = _mac(str(raw.get("mac") or ""))
    if len(token) < 16 or not 1 <= port <= 65535:
        raise ValueError("jetson_inference 需要端口和至少 16 位 token")
    host = str(raw.get("host") or "")
    if host:
        address = ipaddress.ip_address(host)
        if not isinstance(address, ipaddress.IPv4Address):
            raise ValueError("计算板地址无效")
        host = str(address)
    user = str(raw.get("user") or "nvidia")
    remote_root = str(raw.get("remote_root") or "/home/nvidia/xr-h1-jetson-inference")
    if (not re.fullmatch(r"[A-Za-z0-9._-]{1,32}", user)
            or not re.fullmatch(r"[A-Za-z0-9._:-]{1,16}", interface)
            or not re.fullmatch(r"/[A-Za-z0-9._/-]{1,200}", remote_root) or ".." in remote_root):
        raise ValueError("计算板用户、网卡或目录无效")
    return {"host": host, "port": port, "user": user, "token": token,
            "remote_root": remote_root.rstrip("/"), "interface": interface, "mac": mac}


def _mac(value: str) -> str:
    text = value.strip().lower().replace("-", ":")
    if text and not re.fullmatch(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}", text):
        raise ValueError("计算板 MAC 地址无效")
    return text


def select_neighbor(neighbors: list[tuple[str, str]], mac: str = "", last_host: str = "") -> tuple[str, str] | None:
    """Pick the Orin from one internal link. A saved MAC wins over a saved IP."""
    usable = [(host, _mac(found)) for host, found in neighbors if host and found]
    if mac:
        matched = [item for item in usable if item[1] == mac]
        return matched[0] if len(matched) == 1 else None
    if len(usable) == 1:
        return usable[0]
    if last_host:
        matched = [item for item in usable if item[0] == last_host]
        return matched[0] if len(matched) == 1 else None
    return None


def discover_jetson(interface: str, mac: str = "", last_host: str = "",
                    neighbor_source=None, ssh_source=None) -> tuple[str, str] | None:
    neighbors = (neighbor_source or load_neighbors)(interface)
    found = select_neighbor(neighbors, mac, last_host)
    if found:
        return found
    hosts = (ssh_source or scan_ssh)(interface)
    if len(hosts) != 1:
        return None
    refreshed = (neighbor_source or load_neighbors)(interface)
    found_mac = next((item[1] for item in refreshed if item[0] == hosts[0]), "")
    if found_mac:
        found_mac = _mac(found_mac)
    if mac and found_mac != mac:
        return None
    return hosts[0], found_mac


def load_neighbors(interface: str) -> list[tuple[str, str]]:
    try:
        output = subprocess.check_output(["ip", "-j", "neigh", "show", "dev", interface], text=True, timeout=2)
        rows = json.loads(output)
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    found = []
    for row in rows:
        host, mac = str(row.get("dst") or ""), str(row.get("lladdr") or "")
        state = set(row.get("state") or [])
        if not host or not mac or state & {"FAILED", "INCOMPLETE"}:
            continue
        try:
            found.append((host, _mac(mac)))
        except ValueError:
            continue
    return found


def scan_ssh(interface: str) -> list[str]:
    """Find the one host answering SSH on this link. Used only when ARP has no match."""
    try:
        output = subprocess.check_output(["ip", "-j", "-4", "addr", "show", "dev", interface], text=True, timeout=2)
        rows = json.loads(output)
        info = next(item for item in rows[0].get("addr_info", []) if item.get("family") == "inet")
        network = ipaddress.ip_network(f"{info['local']}/{info['prefixlen']}", strict=False)
        own = str(info["local"])
    except (OSError, subprocess.SubprocessError, ValueError, StopIteration, KeyError, IndexError):
        return []
    if network.prefixlen < 24 or network.num_addresses > 512:
        return []

    def open_ssh(host: str) -> str | None:
        probe = socket.socket()
        probe.settimeout(0.2)
        try:
            probe.connect((host, 22))
            return host
        except OSError:
            return None
        finally:
            probe.close()

    with concurrent_scan() as pool:
        return [host for host in pool.map(open_ssh, (str(host) for host in network.hosts() if str(host) != own)) if host]


def concurrent_scan():
    from concurrent.futures import ThreadPoolExecutor
    return ThreadPoolExecutor(max_workers=32)


def remember_jetson(platform, host: str, mac: str):
    raw = dict(platform.config.get("jetson_inference") or {})
    raw["host"] = host
    if mac:
        raw["mac"] = mac
    platform.config["jetson_inference"] = raw
    path = Path(platform.root) / "config/local.json"
    if not path.is_file():
        return
    saved = json.loads(path.read_text())
    current = dict(saved.get("jetson_inference") or {})
    current["host"] = host
    if mac:
        current["mac"] = mac
    saved["jetson_inference"] = current
    from .core import atomic_json
    atomic_json(path, saved)


def refresh_jetson(platform, discover=None) -> str | None:
    discover = discover_jetson if discover is None else discover
    raw = platform.config.get("jetson_inference")
    if not isinstance(raw, dict):
        return None
    settings = client_settings(platform.config)
    if settings is None:
        return None
    found = discover(settings["interface"], settings["mac"], settings["host"])
    if found is None:
        if not settings["host"]:
            raise ValueError("内网口上没有找到计算板")
        return None
    host, mac = found
    if host == settings["host"] and (not mac or mac == settings["mac"]):
        return None
    previous = settings["host"] or "未知"
    remember_jetson(platform, host, mac or settings["mac"])
    if host != settings["host"]:
        return f"计算板地址已从 {previous} 更新为 {host}"
    return None


def bridge_command(platform, model: Path) -> tuple[list[str], dict[str, str]] | None:
    if not isinstance(platform.config.get("jetson_inference"), dict):
        return None
    if not (platform.config["jetson_inference"].get("host") or platform.config["jetson_inference"].get("interface")
            or platform.config["jetson_inference"].get("token")):
        return None
    note = refresh_jetson(platform)
    settings = client_settings(platform.config)
    if settings is None or not settings["host"]:
        raise ValueError("内网口上没有找到计算板")
    argv = [sys.executable, str(platform.root / "tools/jetson_policy_bridge.py"), str(model / "checkpoint/policy")]
    env = {
        "XR_JETSON_HOST": settings["host"],
        "XR_JETSON_PORT": str(settings["port"]),
        "XR_JETSON_USER": settings["user"],
        "XR_JETSON_TOKEN": settings["token"],
        "XR_JETSON_REMOTE_ROOT": settings["remote_root"],
    }
    if note:
        env["XR_JETSON_NOTE"] = note
        env["XR_JETSON_RESTART"] = "1"
    return argv, env


def model_id_from_policy(policy: Path) -> str:
    if policy.name != "policy" or policy.parent.name != "checkpoint":
        raise ValueError("策略目录须为 checkpoint/policy")
    model_id = policy.parent.parent.name
    if not MODEL_ID.fullmatch(model_id):
        raise ValueError("模型编号无效")
    return model_id


def remote_policy_path(remote_root: str, model_id: str) -> str:
    return f"{remote_root}/models/{model_id}/checkpoint/policy"


class _Line:
    """One socket. Reads stay on the caller thread; writes may come from the log thread."""

    def __init__(self, sock: socket.socket):
        self.socket = sock
        self.lock = threading.Lock()
        self.buffer = b""

    def send(self, message: dict):
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode()
        with self.lock:
            self.socket.sendall(data)

    def read(self) -> dict:
        while b"\n" not in self.buffer:
            if len(self.buffer) > MAX_LINE:
                raise ValueError("推理消息过大")
            part = self.socket.recv(65536)
            if part == b"":
                raise ConnectionError("推理连接已关闭")
            self.buffer += part
        line, self.buffer = self.buffer.split(b"\n", 1)
        if len(line) > MAX_LINE:
            raise ValueError("推理消息过大")
        message = json.loads(line.decode())
        if not isinstance(message, dict):
            raise ValueError("推理消息格式错误")
        return message


def _allowed_model(settings: ServiceSettings, model: str) -> Path:
    path = Path(model).resolve()
    root = settings.model_root.resolve()
    if path != root and root not in path.parents:
        raise ValueError("模型路径超出允许目录")
    if not path.is_dir():
        raise ValueError("模型目录不存在")
    return path


def _read_worker(process: subprocess.Popen, timeout: float) -> dict:
    assert process.stdout is not None
    ready, _, _ = select.select([process.stdout], [], [], timeout)
    if not ready:
        raise TimeoutError("推理超时")
    line = process.stdout.readline()
    if not line:
        raise RuntimeError("推理进程已退出")
    return json.loads(line)


def _forward_stderr(process: subprocess.Popen, wire: _Line):
    assert process.stderr is not None
    for line in process.stderr:
        text = line.rstrip()
        if not text:
            continue
        try:
            wire.send({"op": "log", "text": text[:500]})
        except Exception:
            for _rest in process.stderr:
                pass
            return


def handle_connection(settings: ServiceSettings, sock: socket.socket):
    wire = _Line(sock)
    process: subprocess.Popen | None = None
    try:
        start = wire.read()
        if start.get("op") != "start" or not secrets.compare_digest(str(start.get("token") or ""), settings.token):
            wire.send({"op": "error", "error": "推理服务拒绝启动"})
            return
        wire.socket.settimeout(None)
        model = _allowed_model(settings, str(start.get("model") or ""))
        backend = str(start.get("backend") or "auto")
        if backend not in ("auto", "torch", "onnx_cpu", "rknn"):
            raise ValueError("未知策略后端")
        process = subprocess.Popen(
            settings.command(model), cwd=model.parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, bufsize=1, start_new_session=True,
            env={**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                 "PYTHONUNBUFFERED": "1", "XR_POLICY_BACKEND": backend},
        )
        threading.Thread(target=_forward_stderr, args=(process, wire), daemon=True).start()
        assert process.stdin is not None
        ready = _read_worker(process, 120)
        if ready.get("ready") is not True:
            wire.send({"op": "error", "error": "策略加载失败"})
            return
        wire.send({"op": "ready", **{key: value for key, value in ready.items() if key != "op"}})
        while True:
            message = wire.read()
            operation = message.get("op")
            if operation == "stop":
                wire.send({"op": "stopped"})
                return
            if operation != "infer":
                wire.send({"op": "error", "error": "未知推理命令"})
                return
            payload = {key: value for key, value in message.items() if key != "op"}
            process.stdin.write(json.dumps(payload, allow_nan=False) + "\n")
            process.stdin.flush()
            result = _read_worker(process, 30)
            wire.send({"op": "result", "result": result})
    except Exception as exc:
        try:
            wire.send({"op": "error", "error": str(exc)[:300]})
        except Exception:
            pass
    finally:
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(3)
            except subprocess.TimeoutExpired:
                process.kill()


def listening_address(configured: str, assigned: set[str] | None = None) -> str:
    """Bind the saved address, or the current address in its subnet after DHCP."""
    if ipaddress.ip_address(configured).is_loopback:
        return configured
    if assigned is None:
        assigned = local_ipv4()
    if configured in assigned:
        return configured
    network = ipaddress.ip_network(configured + "/24", strict=False)
    matches = [ip for ip in assigned if ipaddress.ip_address(ip) in network and not ipaddress.ip_address(ip).is_loopback]
    if len(matches) == 1:
        return matches[0]
    raise ValueError(f"绑定地址 {configured} 不在本机")


def local_ipv4() -> set[str]:
    try:
        output = subprocess.check_output(["ip", "-j", "-4", "addr"], text=True, timeout=2)
        rows = json.loads(output)
    except (OSError, subprocess.SubprocessError, ValueError):
        return set()
    found = set()
    for row in rows:
        for info in row.get("addr_info", []):
            if info.get("family") == "inet" and info.get("local"):
                found.add(str(info["local"]))
    return found


def serve(settings: ServiceSettings, *, once: bool = False, started: threading.Event | None = None):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((listening_address(settings.bind), settings.port))
        server.listen(1)
        if started is not None:
            started.set()
        while True:
            connection, _address = server.accept()
            connection.settimeout(30)
            with connection:
                handle_connection(settings, connection)
            if once:
                return


class InferenceClient:
    def __init__(self, host: str, port: int, token: str):
        self.token = token
        self.socket = socket.create_connection((host, port), timeout=10)
        self.socket.settimeout(180)
        self.wire = _Line(self.socket)

    def close(self):
        try:
            self.wire.send({"op": "stop"})
        except Exception:
            pass
        self.socket.close()

    def _until(self, message: dict, done: set[str]) -> dict:
        self.wire.send(message)
        while True:
            incoming = self.wire.read()
            operation = incoming.get("op")
            if operation == "log":
                text = str(incoming.get("text") or "")
                if text:
                    print(text, file=sys.stderr, flush=True)
                continue
            if operation in done or operation == "error":
                return incoming
            raise ValueError("推理服务返回了无法识别的消息")

    def start(self, model: str, backend: str = "auto") -> dict:
        message = self._until({"op": "start", "token": self.token, "model": model, "backend": backend}, {"ready"})
        if message.get("op") != "ready":
            raise RuntimeError(str(message.get("error") or "推理服务启动失败"))
        return {key: value for key, value in message.items() if key != "op"}

    def infer(self, payload: dict) -> dict:
        message = self._until({"op": "infer", **payload}, {"result"})
        if message.get("op") != "result":
            raise RuntimeError(str(message.get("error") or "推理失败"))
        result = message.get("result")
        if not isinstance(result, dict):
            raise RuntimeError("推理结果格式错误")
        return result


def client_from_env() -> dict:
    host = os.environ.get("XR_JETSON_HOST", "")
    token = os.environ.get("XR_JETSON_TOKEN", "")
    if not host or len(token) < 16:
        raise ValueError("缺少计算板地址或 token")
    return {
        "host": host,
        "port": int(os.environ.get("XR_JETSON_PORT", "8096")),
        "user": os.environ.get("XR_JETSON_USER", "nvidia"),
        "token": token,
        "remote_root": os.environ.get("XR_JETSON_REMOTE_ROOT", "/home/nvidia/xr-h1-jetson-inference").rstrip("/"),
    }


def prepare_remote(settings: dict, policy: Path, run=subprocess.run):
    """Copy one model to the board and start its inference service."""
    model_id = model_id_from_policy(policy)
    target = f"{settings['user']}@{settings['host']}"
    remote_model = f"{settings['remote_root']}/models/{model_id}"
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", target]
    quiet = {"stdout": subprocess.DEVNULL, "stderr": None, "check": True}
    run([*ssh, "mkdir", "-p", shlex.quote(remote_model)], **quiet)
    run(["rsync", "-a", "--delete", str(policy.parent.parent) + "/", f"{target}:{shlex.quote(remote_model)}/"], **quiet)
    active = run([*ssh, "systemctl", "--user", "is-active", "--quiet", "xr-jetson-inference"],
                 stdout=subprocess.DEVNULL, stderr=None, check=False)
    action = "restart" if os.environ.get("XR_JETSON_RESTART") == "1" or active.returncode != 0 else ""
    if action:
        run([*ssh, "systemctl", "--user", action, "xr-jetson-inference"], **quiet)
    return remote_policy_path(settings["remote_root"], model_id)


def bridge_main(argv: list[str] | None = None):
    args = list(sys.argv[1:] if argv is None else argv)
    prepare = "--no-prepare" not in args
    args = [arg for arg in args if arg != "--no-prepare"]
    if len(args) != 1:
        raise SystemExit("用法: jetson_policy_bridge.py [--no-prepare] <checkpoint/policy>")
    policy = Path(args[0]).resolve()
    note = os.environ.get("XR_JETSON_NOTE")
    if note:
        print(note, file=sys.stderr, flush=True)
    settings = client_from_env()
    model = prepare_remote(settings, policy) if prepare else remote_policy_path(settings["remote_root"], model_id_from_policy(policy))
    client = InferenceClient(settings["host"], settings["port"], settings["token"])
    try:
        print(json.dumps(client.start(model, os.environ.get("XR_POLICY_BACKEND", "auto")), ensure_ascii=False), flush=True)
        for line in sys.stdin:
            if not line.strip():
                continue
            print(json.dumps(client.infer(json.loads(line)), ensure_ascii=False), flush=True)
    finally:
        client.close()
