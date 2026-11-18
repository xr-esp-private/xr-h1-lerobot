import http.client
import ipaddress
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from urllib.parse import urlparse

from zeroconf import IPVersion, ServiceBrowser, ServiceInfo, Zeroconf

from .discovery_probe import PEER_PORT, WEB_PORT, probe
from .lan import MAX_TARGETS, current_lan

SERVICE = "_xrlerobot._tcp.local."
SCAN_INTERVAL = 30
SCAN_CONCURRENCY = 24
PROBE_TIMEOUT = 1
DISCOVERY_TTL = 90
ADDRESS_TTL = 30


def pairing_revision(peer):
    return tuple(peer.get(key) for key in ("peer_url", "fingerprint", "incoming_token", "outgoing_token")) if peer else None


class Discovery:
    def __init__(self, platform):
        self.p = platform
        self.error = None
        self.lan = None
        self.initialized = False
        self.generation = 0
        self.address_valid_after = time.time()
        self.last_interface = None
        self.zc = None
        self.mdns_generation = None
        self.info = None
        self.browser = None
        self.threads = []
        self.stopping = threading.Event()
        self.wake = threading.Event()
        self.candidates = set()
        self.scan_requested = False
        self.failures = {}

    def start(self):
        self.refresh_network()
        for task in (self.watch_network, self.scan_loop, self.heartbeat):
            thread = threading.Thread(target=task, name=f"discovery-{task.__name__}", daemon=True)
            thread.start()
            self.threads.append(thread)

    def refresh_network(self):
        lan = current_lan(self.p.config.get("discovery_interface"), self.p.configured_host, self.last_interface)
        with self.p.lock:
            changed = lan != self.lan
            if changed:
                self.p.db.event({"type": "discovery_interface_changed",
                                 "previous_host": self.lan.host if self.lan else None,
                                 "host": lan.host if lan else None, "interface": lan.name if lan else None})
                self.lan = lan
                if lan:
                    self.last_interface = lan.name
                self.generation += 1
                self.address_valid_after = time.time()
                self.candidates.clear()
                self.failures.clear()
                self.scan_requested = True
                self.wake.set()
            if changed or not self.initialized:
                self.p.set_lan(lan)
                self.initialized = True
        if changed:
            self.close_mdns()
        if lan is None:
            self.error = "暂无可用的局域网地址"
        elif self.zc is None and not self.stopping.is_set():
            self.start_mdns(lan)

    def watch_network(self):
        try:
            while not self.stopping.wait(2):
                self.refresh_network()
        finally:
            self.close_mdns()

    def start_mdns(self, lan):
        try:
            self.zc = Zeroconf(interfaces=[lan.host], ip_version=IPVersion.V4Only)
            self.mdns_generation = self.generation
            identity = self.p.identity()
            self.info = ServiceInfo(SERVICE, self.p.device_id + "." + SERVICE,
                addresses=[socket.inet_aton(lan.host)], port=self.p.config["port"],
                properties={**{key: str(identity[key]) for key in ("device_id", "name", "role", "protocol", "fingerprint")},
                            "capabilities": ",".join(identity["capabilities"]),
                            "peer_port": str(self.p.config.get("peer_port", PEER_PORT))},
                server=self.p.device_id + ".local.")
            self.zc.register_service(self.info)
            self.browser = ServiceBrowser(self.zc, SERVICE, self)
            self.error = None
        except Exception as exc:
            self.error = str(exc)[:200]
            self.close_mdns()

    def close_mdns(self):
        with self.p.lock:
            zc, info, browser = self.zc, self.info, self.browser
            self.zc = self.info = self.browser = self.mdns_generation = None
        if browser:
            try:
                browser.cancel()
            except Exception as exc:
                self.error = str(exc)[:200]
        if zc:
            try:
                if info:
                    zc.unregister_service(info)
            except Exception:
                # The previous IPv4 address may already have disappeared.
                pass
            finally:
                try:
                    zc.close()
                except Exception as exc:
                    self.error = str(exc)[:200]

    def add_service(self, zc, service_type, name):
        self.update_service(zc, service_type, name)

    def update_service(self, zc, service_type, name):
        if zc is not self.zc:
            return
        info = zc.get_service_info(service_type, name, timeout=1500)
        with self.p.lock:
            if not info or zc is not self.zc or not self.is_current(self.mdns_generation) or not self.lan:
                return
            for host in info.parsed_addresses():
                if self.lan.contains_peer(host) and len(self.candidates) < MAX_TARGETS:
                    self.candidates.add(host)
            if self.candidates:
                self.wake.set()

    def remove_service(self, zc, service_type, name):
        pass  # HTTPS verification/expiry determines availability.

    def is_current(self, generation):
        return not self.stopping.is_set() and generation == self.generation

    def take_candidates(self):
        candidates = sorted(self.candidates)
        self.candidates.clear()
        return candidates

    def scan_loop(self):
        next_sweep = 0
        with ThreadPoolExecutor(max_workers=SCAN_CONCURRENCY, thread_name_prefix="discovery-probe") as workers:
            while not self.stopping.is_set():
                with self.p.lock:
                    lan, generation = self.lan, self.generation
                    sweep = self.scan_requested or time.monotonic() >= next_sweep
                    self.scan_requested = False
                    candidates = self.take_candidates()
                    self.wake.clear()
                if lan and (sweep or candidates):
                    if sweep:
                        next_sweep = time.monotonic() + SCAN_INTERVAL
                        with self.p.lock:
                            if self.is_current(generation):
                                self.p.db.expire_discovered(max(self.address_valid_after, time.time() - DISCOVERY_TTL))
                    remaining = iter(lan.targets() if sweep else ())
                    tried = set()
                    while self.is_current(generation) and len(tried) < MAX_TARGETS:
                        capacity = min(SCAN_CONCURRENCY, MAX_TARGETS - len(tried))
                        batch = list(islice((host for host in candidates if host not in tried), capacity))
                        tried.update(batch)
                        batch += list(islice((host for host in remaining if host not in tried),
                                             capacity - len(batch)))
                        if not batch:
                            break
                        tried.update(batch)
                        list(workers.map(lambda host: self.probe_candidate(lan, generation, host), batch))
                        with self.p.lock:
                            if self.is_current(generation):
                                candidates = [host for host in candidates if host not in tried] + self.take_candidates()
                    if len(tried) == MAX_TARGETS:
                        with self.p.lock:
                            if self.is_current(generation):
                                self.candidates.update(islice((host for host in candidates if host not in tried),
                                                              MAX_TARGETS - len(self.candidates)))
                else:
                    self.wake.wait(max(0.1, next_sweep - time.monotonic()) if lan else 2)

    def probe_candidate(self, lan, generation, host):
        if not self.is_current(generation) or not lan.contains_peer(host):
            return
        deadline = time.monotonic() + PROBE_TIMEOUT
        try:
            identity, fingerprint = probe(lan, host, "identity", deadline)
            did = identity.get("device_id")
            role = identity.get("role")
            if (not isinstance(did, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", did)
                    or did == self.p.device_id or role not in ("collector", "trainer")
                    or type(identity.get("protocol")) is not int or identity["protocol"] != 1
                    or identity.get("fingerprint") != fingerprint):
                return
            with self.p.lock:
                if not self.is_current(generation):
                    return
                peer = self.p.db.get("peer", did)
            peer_url = f"https://{host}:{PEER_PORT}"
            name = identity.get("name")
            candidate = {"device_id": did, "name": name[:120] if isinstance(name, str) and name else did,
                         "role": role, "protocol": 1, "fingerprint": fingerprint,
                         "url": f"http://{host}:{WEB_PORT}", "peer_url": peer_url}
            if peer:
                if peer.get("fingerprint") != fingerprint or peer.get("role") != role:
                    with self.p.lock:
                        latest = self.p.db.get("peer", did)
                        if self.is_current(generation) and pairing_revision(latest) == pairing_revision(peer):
                            latest["identity_conflict_at"] = time.time()
                            self.p.db.put("peer", did, latest)
                    return
                if (peer.get("address_verified_at", 0) >= max(self.address_valid_after, time.time() - 15)
                        and not peer.get("error")
                        and lan.contains_peer(urlparse(peer.get("peer_url") or "").hostname)):
                    return
                token = peer.get("outgoing_token")
                if not isinstance(token, str) or not token:
                    return
                authorized, _ = probe(lan, host, "capabilities", deadline, fingerprint=fingerprint, token=token)
                if authorized.get("device_id") != did or authorized.get("fingerprint") != fingerprint:
                    return
                candidate["capabilities"] = authorized.get("capabilities", [])
            self.save_candidate(candidate, peer, generation)
        except (OSError, http.client.HTTPException, ValueError):
            return

    def save_candidate(self, candidate, peer, generation):
        did = candidate["device_id"]
        now = time.time()
        with self.p.lock:
            latest = self.p.db.get("peer", did)
            if not self.is_current(generation) or pairing_revision(latest) != pairing_revision(peer):
                return
            if latest is None:
                self.p.db.put("discovered", did, {**candidate, "discovered_at": now, "verified": False})
                return
            old_url = latest.get("peer_url")
            latest.update(url=candidate["url"], peer_url=candidate["peer_url"],
                          capabilities=candidate["capabilities"], address_verified_at=now,
                          last_seen=now, verified=True, error=None)
            latest.pop("identity_conflict_at", None)
            self.p.db.put("peer", did, latest)
            self.failures.pop(did, None)
            if old_url != latest["peer_url"]:
                self.p.db.event({"type": "peer_address_changed", "device_id": did,
                                 "previous_peer_url": old_url, "peer_url": latest["peer_url"]})

    def save_heartbeat(self, peer, generation, started, capabilities=None, error=None):
        did = peer["device_id"]
        with self.p.lock:
            current = self.p.db.get("peer", did)
            if (not self.is_current(generation) or pairing_revision(current) != pairing_revision(peer)
                    or current.get("address_verified_at", 0) > started):
                return False
            if error is None:
                now = time.time()
                current.update(last_seen=now, address_verified_at=now,
                               verified=True, error=None, capabilities=capabilities)
                self.failures.pop(did, None)
            else:
                current["error"] = error
                failed = self.failures.get(did, 0) + 1
                self.failures[did] = failed
                if failed == 2:
                    self.scan_requested = True
                    self.wake.set()
            self.p.db.put("peer", did, current)
            return True

    def heartbeat(self):
        while not self.stopping.wait(5):
            for peer in self.p.db.all("peer"):
                with self.p.lock:
                    if self.stopping.is_set():
                        return
                    generation, lan = self.generation, self.lan
                started = time.time()
                try:
                    endpoint = urlparse(peer["peer_url"])
                    address = str(ipaddress.IPv4Address(endpoint.hostname))
                    if endpoint.scheme != "https" or endpoint.port != PEER_PORT:
                        raise ValueError("设备 HTTPS 地址无效")
                    source = lan if lan and lan.contains_peer(address) else None
                    identity, _ = probe(source, address, "capabilities", time.monotonic() + 7,
                                        fingerprint=peer["fingerprint"], token=peer["outgoing_token"])
                    if identity.get("device_id") != peer["device_id"] or identity.get("fingerprint") != peer["fingerprint"]:
                        raise ValueError("设备身份变化")
                    if self.save_heartbeat(peer, generation, started, capabilities=identity.get("capabilities", [])):
                        if self.p.config["role"] == "trainer" and peer["role"] == "collector":
                            self.poll_transfers(peer)
                except Exception as exc:
                    self.save_heartbeat(peer, generation, started, error=str(exc)[:200] or type(exc).__name__)

    def poll_transfers(self, peer):
        from .receiving import poll
        try:
            with self.p.peer_client(peer, timeout=7) as client:
                poll(self.p, peer, client)
        except Exception as exc:
            self.p.db.event({"type": "peer_receive_poll_error", "device_id": peer["device_id"],
                             "error": str(exc)[:200]})

    def close(self):
        self.stopping.set()
        self.wake.set()
        for thread in self.threads:
            thread.join(timeout=8)
