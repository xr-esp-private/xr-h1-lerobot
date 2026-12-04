from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import struct
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

VERSION = "0.1.0"
from .artifacts import SCHEMA,digest,safe_id,safe_file,validate_manifest
from .lan import VIRTUAL_INTERFACE_MARKERS, current_lan
CHUNK = 4 * 1024 * 1024

def interface_ipv4():
    """Map of network interface name to its IPv4 address (Linux only; empty when unavailable)."""
    addresses = {}
    try:
        import fcntl
        for _, name in socket.if_nameindex():
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                    packed = fcntl.ioctl(probe.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))
                addresses[name] = socket.inet_ntoa(packed[20:24])
            except OSError:
                continue
    except (AttributeError, ImportError, OSError):
        return {}
    return addresses


def detect_lan_host(stale=None):
    """Pick a live private LAN IPv4 when the configured address is no longer on this machine.

    DHCP environments renew addresses; deployment templates pin one at install time.
    Preference: any candidate inside the stale address's /24, then 192.168/16, then 10/8.
    """
    stale_network = None
    if stale:
        try:
            stale_network = ipaddress.ip_network(stale + "/24", strict=False)
        except ValueError:
            stale_network = None
    candidates = []
    for name, ip in interface_ipv4().items():
        address = ipaddress.ip_address(ip)
        if address.is_loopback or address.is_link_local or not address.is_private:
            continue
        if any(name == marker or name.startswith(marker) for marker in VIRTUAL_INTERFACE_MARKERS):
            continue
        if stale_network is not None and address in stale_network:
            return ip
        rank = 0 if address in ipaddress.ip_network("192.168.0.0/16") else (1 if address in ipaddress.ip_network("10.0.0.0/8") else 2)
        candidates.append((rank, 0 if name.startswith(("eth", "enp", "wlan", "wlp")) else 1, ip))
    for _, _, ip in sorted(candidates):
        return ip
    return None


def utc():
    return datetime.now(timezone.utc).isoformat()



def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp-" + secrets.token_hex(4))
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, allow_nan=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)





class Store:
    def __init__(self, path):
        self.path = str(path)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS objects (kind TEXT, id TEXT, value TEXT NOT NULL, PRIMARY KEY(kind,id))")
            db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, value TEXT NOT NULL)")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def put(self, kind, key, value):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO objects VALUES (?,?,?)", (kind, key, json.dumps(value, ensure_ascii=False)))

    def get(self, kind, key):
        with self.connect() as db:
            row = db.execute("SELECT value FROM objects WHERE kind=? AND id=?", (kind, key)).fetchone()
        return json.loads(row[0]) if row else None

    def all(self, kind):
        with self.connect() as db:
            rows = db.execute("SELECT value FROM objects WHERE kind=? ORDER BY rowid DESC", (kind,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def expire_discovered(self, cutoff):
        with self.connect() as db:
            db.execute("DELETE FROM objects WHERE kind='discovered' AND COALESCE(json_extract(value, '$.discovered_at'), 0) < ?", (cutoff,))

    def event(self, value):
        with self.connect() as db:
            db.execute("INSERT INTO events(value) VALUES (?)", (json.dumps({"at": utc(), **value}, ensure_ascii=False),))
            db.execute("DELETE FROM events WHERE id < (SELECT MAX(id)-10000 FROM events)")

    def scrub_job_events(self, jid, record=False):
        # Audit metadata remains; removed logs/results must not linger in job events.
        with self.connect() as db:
            for eid, raw in db.execute("SELECT id,value FROM events").fetchall():
                value = json.loads(raw)
                job = value.get("job")
                if isinstance(job, dict) and job.get("id") == jid:
                    if record:
                        value["job"] = {k: job[k] for k in ("id", "kind", "state") if k in job}
                        value["job"]["deleted"] = True
                    else:
                        job.pop("error", None)
                    db.execute("UPDATE events SET value=? WHERE id=?", (json.dumps(value, ensure_ascii=False), eid))

    def events(self, after):
        with self.connect() as db:
            rows = db.execute("SELECT id,value FROM events WHERE id>? ORDER BY id LIMIT 100", (after,)).fetchall()
        return [(r[0], json.loads(r[1])) for r in rows]


class Platform:
    def __init__(self, root, config=None):
        self.root = Path(root).resolve()
        self.config = dict(config or json.loads((self.root / "config/local.json").read_text()))
        adopted = os.environ.get("XR_LEROBOT_ADOPT_ROOT")
        if adopted:
            legacy_root = Path(adopted)
            if self.config.get("ros_worker_path") == str(legacy_root / "tools/ros/teleop_ros_worker.py"):
                self.config.pop("ros_worker_path")
            legacy_planner = legacy_root.parent / "xr-h1-project/install/setup.bash"
            if self.config["role"] == "collector" and legacy_planner.is_file():
                self.config.setdefault("guard_home_ros_setup", str(legacy_planner))
        if self.config["role"] not in ("collector", "trainer"):
            raise ValueError("未知角色")
        self.configured_host = self.config.get("host")
        initial_host = str(ipaddress.IPv4Address(self.configured_host or "127.0.0.1"))
        self.config = {**self.config, "host": initial_host}
        self.host_autodetected = None
        live_hosts = set(interface_ipv4().values())
        if self.configured_host and not self.config.get("discovery_interface"):
            detected = detect_lan_host(initial_host) if initial_host not in live_hosts else None
            if detected:
                self.host_autodetected = {"configured_host": initial_host, "actual_host": detected}
                self.config["host"] = detected
            self.host_is_real = self.config["host"] in live_hosts
        else:
            self.set_lan(current_lan(self.config.get("discovery_interface"), self.configured_host))
        self.var = self.root / "var"
        for name in ("identity", "db", "datasets", "uploads", "models", "jobs", "logs"):
            (self.var / name).mkdir(parents=True, exist_ok=True)
            os.chmod(self.var / name, 0o700)
        os.chmod(self.var, 0o700)
        os.chmod(self.var / "identity", 0o700)
        identity_path = self.var / "identity/identity.json"
        if not identity_path.exists():
            atomic_json(identity_path, {"device_id": str(uuid.uuid4())})
            os.chmod(identity_path, 0o600)
        self.secret = json.loads(identity_path.read_text())
        self.device_id = self.secret["device_id"]
        self.cert = self.var / "identity/cert.pem"
        self.key = self.var / "identity/key.pem"
        if not self.cert.exists():
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, self.device_id)])
            now = datetime.now(timezone.utc)
            cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                    .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
                    .not_valid_after(now + timedelta(days=3650))
                    .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                    .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(self.config["host"])), x509.DNSName("localhost")]), critical=False)
                    .sign(key, hashes.SHA256()))
            self.key.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            os.chmod(self.key, 0o600)
            self.cert.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        self.fingerprint = x509.load_pem_x509_certificate(self.cert.read_bytes()).fingerprint(hashes.SHA256()).hex()
        self.db = Store(self.var / "db/platform.sqlite3")
        if self.host_autodetected:
            # DHCP renewed the address after deployment; keep the audit trail of the substitution.
            self.db.event({"type": "host_autodetected", **self.host_autodetected})
        self.lock = threading.RLock()
        self.stops = {}
        self.processes = {}
        self.pair_code = None
        self.closing = threading.Event()
        self.discovery = None
        # Preserve historical pairings as-is on a wired deployment.
        from .wired_teleop import direct_enabled
        for kind in (() if direct_enabled(self) else ("peer", "discovered")):
            for device in self.db.all(kind):
                if not device.get("url") or (device.get("peer_url") and device["url"].startswith("http://")):
                    continue
                address = urlparse(device["url"]).hostname
                device.update(url=f"http://{address}:8092", peer_url=f"https://{address}:8094")
                self.db.put(kind, device["device_id"], device)

    def set_lan(self, lan):
        """Update the runtime host without changing the saved preference or device certificate."""
        host = lan.host if lan else "127.0.0.1"
        self.config = {**self.config, "host": host}
        self.host_is_real = lan is not None
        self.host_autodetected = (
            {"configured_host": self.configured_host, "actual_host": host}
            if host != self.configured_host else None
        )

    def identity(self):
        with self.lock:
            host = self.config["host"]
            host_source = "autodetected" if self.host_autodetected else "config"
        from .jetson_inference import inference_backend
        from .wired_teleop import direct_enabled
        peer_url = {} if direct_enabled(self) else {"peer_url": f"https://{host}:{self.config.get('peer_port',8094)}"}
        return {"device_id": self.device_id, "name": self.config["name"], "role": self.config["role"], "protocol": 1,
                "capabilities": ["trainer", "leader"] if self.config["role"] == "trainer" else ["collector"],
                "inference_backend": inference_backend(self.config),
                "version": VERSION, "url": f"http://{host}:{self.config['port']}",
                **peer_url, "fingerprint": self.fingerprint,
                "host_source": host_source}

    def free_check(self, extra=0):
        if shutil.disk_usage(self.var).free < self.config.get("min_free_bytes", 2 * 1024**3) + extra:
            raise ValueError("磁盘不足，保留空间不允许继续")

    def new_job(self, kind, spec, key=None):
        with self.lock:
            if key:
                prior = next((j for j in self.db.all("job") if j.get("key") == key and j["kind"] == kind), None)
                if prior:
                    if prior["spec"] != spec:
                        raise ValueError("幂等键已用于不同参数")
                    return prior, False
            job = {"id": uuid.uuid4().hex, "kind": kind, "state": "QUEUED", "created_at": utc(), "updated_at": utc(), "spec": spec, "key": key, "progress": 0}
            self.db.put("job", job["id"], job)
            self.stops[job["id"]] = threading.Event()
            return job, True

    def update_job(self, jid, **fields):
        with self.lock:
            job = self.db.get("job", jid)
            job.update(fields, updated_at=utc())
            self.db.put("job", jid, job)
            self.db.event({"type": "job", "job": job})
            return job

    def launch(self, job, fn):
        def run():
            try:
                fn(job)
            except Exception as exc:
                self.update_job(job["id"], state="FAILED", error=str(exc)[:1000])
        thread = threading.Thread(target=run, name=f"{job['kind']}-{job['id']}", daemon=True)
        thread.start()
        return thread

    def peer_client(self, peer, timeout=30, read_timeout=None, *, async_client=False):
        context = ssl.create_default_context(cadata=peer["cert"])
        context.check_hostname = False  # Exact self-signed certificate trust, address can change.
        # 2026-10-31 现场修正:大数据下载时无线抖动会让单次read超过默认30s→
        # "read timed out"任务失败成片。read_timeout单独放宽(默认120s),
        # connect保持短;无read_timeout时维持旧30s兼容。
        to = httpx.Timeout(timeout, read=read_timeout or timeout) if read_timeout else timeout
        client_type = httpx.AsyncClient if async_client else httpx.Client
        return client_type(base_url=peer["peer_url"], verify=context, headers={"Authorization": "Bearer " + peer["outgoing_token"]}, timeout=to, trust_env=False)

    def paired(self, did):
        peer = self.db.get("peer", did)
        if not peer:
            raise ValueError("设备未配对")
        return peer

    def recover(self):
        from .model_management import recover_model_deletions
        recover_model_deletions(self)
        for job in self.db.all("job"):
            if job['kind'] in ('official-session', 'official-policy') and job['state'] in ('QUEUED', 'RUNNING', 'CONNECTING', 'TELEOP', 'STOPPING'):
                from .official_workflow import recover_session
                recover_session(self, job)
                continue
            if job.get("deleted_at") and job.get("cleanup_pending"):
                from .job_management import cleanup
                try:
                    cleanup(self, job["id"], {"confirm": True, "job_id": job["id"]}, "recovery", record=True)
                except (OSError, ValueError) as exc:
                    self.db.event({"type": "job_cleanup_failed", "job_id": job["id"], "error": str(exc)})
            if job["state"] in ("RUNNING", "QUEUED", "RECORDING", "FINALIZING", "TRANSFERRING", "VERIFYING", "IMPORTING", "PULLING", "VALIDATING"):
                state = "RETRYABLE" if job["kind"] == "transfer" else "INTERRUPTED"
                self.update_job(job["id"], state=state, error="服务重启，需明确恢复/重试；未自动重复训练")
        for folder in (self.var / "datasets").iterdir():
            if folder.is_dir() and not (folder / "manifest.json").exists():
                atomic_json(folder / "recovery.json", {"state": "QUARANTINED", "reason": "未封存录制，可保留原始数据人工恢复", "at": utc()})


