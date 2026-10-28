import ipaddress
import socket
import threading
import time

from zeroconf import IPVersion, ServiceBrowser, ServiceInfo, Zeroconf

SERVICE = "_xrlerobot._tcp.local."


class Discovery:
    def __init__(self, platform):
        self.p = platform
        self.error = None
        self.zc = None
        self.info = None
        self.browser = None
        self.thread = None

    def start(self):
        host = self.p.config["host"]
        try:
            self.zc = Zeroconf(interfaces=[host], ip_version=IPVersion.V4Only)
        except Exception:
            try:
                # The configured address can vanish after a DHCP renewal; browse everywhere instead of dying.
                self.zc = Zeroconf(ip_version=IPVersion.V4Only)
            except Exception as exc:
                self.zc = None
                self.error = str(exc)
        if self.zc is not None:
            try:
                if getattr(self.p, "host_is_real", True):
                    identity = self.p.identity()
                    self.info = ServiceInfo(SERVICE, self.p.device_id + "." + SERVICE,
                        addresses=[socket.inet_aton(host)], port=self.p.config["port"],
                        properties={**{k: str(identity[k]) for k in ("device_id", "name", "role", "protocol", "fingerprint")}, "capabilities": ",".join(identity["capabilities"]), "peer_port": str(self.p.config.get("peer_port",8094))},
                        server=self.p.device_id + ".local.")
                    self.zc.register_service(self.info)
                else:
                    self.error = f"配置地址 {host} 不在本机网卡上且未能自动探测，仅监听不公告"
                self.browser = ServiceBrowser(self.zc, SERVICE, self)
            except Exception as exc:
                self.error = str(exc)
        self.thread = threading.Thread(target=self.heartbeat, daemon=True)
        self.thread.start()

    def add_service(self, zc, service_type, name):
        self.update_service(zc, service_type, name)

    def update_service(self, zc, service_type, name):
        info = zc.get_service_info(service_type, name, timeout=1500)
        if not info:
            return
        properties = {k.decode(): v.decode() for k, v in info.properties.items() if v is not None}
        did = properties.get("device_id")
        addresses = info.parsed_addresses()
        if did and did != self.p.device_id and addresses:
            ip = ipaddress.ip_address(addresses[0])
            network = ipaddress.ip_network(self.p.config["host"] + "/24", strict=False)
            if ip not in network:
                return
            prior = self.p.db.get("peer", did)
            url = f"http://{ip}:{info.port}"
            peer_url = f"https://{ip}:{properties.get('peer_port') or 8094}"
            if prior and prior["fingerprint"] == properties.get("fingerprint"):
                prior["url"] = url
                prior["peer_url"] = peer_url
                self.p.db.put("peer", did, prior)
            self.p.db.put("discovered", did, {**properties, "url": url, "peer_url": peer_url, "discovered_at": time.time(), "verified": False})

    def remove_service(self, zc, service_type, name):
        pass  # Heartbeat determines availability; history remains visible.

    def resolve_peer(self, did):
        """Explicit mDNS lookup; heals peers that changed address while no announcement was heard."""
        if self.zc is None:
            return None
        try:
            self.update_service(self.zc, SERVICE, did + "." + SERVICE)
        except Exception:
            return None
        return self.p.db.get("peer", did)

    def heartbeat(self):
        cycles = 0
        while not self.p.closing.wait(5):
            cycles += 1
            for peer in self.p.db.all("peer"):
                if cycles % 6 == 0:
                    peer = self.resolve_peer(peer["device_id"]) or peer
                update = {}
                try:
                    with self.p.peer_client(peer, timeout=7) as client:
                        result = client.get("/api/v1/identity")
                        result.raise_for_status()
                        if result.json()["device_id"] != peer["device_id"]:
                            raise ValueError("设备身份变化")
                        if self.p.config["role"] == "trainer" and peer["role"] == "collector":
                            from .receiving import poll
                            poll(self.p, peer, client)
                    update = {"last_seen": time.time(), "verified": True, "error": None, "capabilities": result.json().get("capabilities", [])}
                except Exception as exc:
                    latest = self.resolve_peer(peer["device_id"])
                    if not (latest and latest.get("peer_url") != peer.get("peer_url")):
                        # Only record the failure when the lookup could not produce a fresh address;
                        # the next cycle probes the updated one instead of blaming the old address.
                        update["error"] = str(exc)[:200]
                with self.p.lock:
                    current = self.p.db.get("peer", peer["device_id"])
                    current.update(update)
                    self.p.db.put("peer", peer["device_id"], current)

    def close(self):
        if self.browser:
            self.browser.cancel()
        if self.zc:
            if self.info:
                self.zc.unregister_service(self.info)
            self.zc.close()
