import ipaddress
import json
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from xr_lerobot import discovery, discovery_probe, lan
from xr_lerobot.app import create_app
from xr_lerobot.core import Platform, detect_lan_host
from xr_lerobot.discovery import Discovery, SERVICE
from xr_lerobot.lan import Lan


def config(host):
    return {"role": "trainer", "name": "test", "host": host, "port": 8092, "min_free_bytes": 0}


def test_detect_prefers_stale_subnet(monkeypatch):
    monkeypatch.setattr("xr_lerobot.core.interface_ipv4", lambda: {"wlp3s0": "192.168.3.20", "docker0": "172.17.0.1"})
    assert detect_lan_host("192.168.3.23") == "192.168.3.20"


def test_detect_skips_virtual_and_prefers_home_ranges(monkeypatch):
    monkeypatch.setattr("xr_lerobot.core.interface_ipv4", lambda: {"lo": "127.0.0.1", "docker0": "172.17.0.1", "veth1a2b": "172.18.0.2", "enp2s0": "192.168.5.11", "usb0": "10.0.0.5"})
    assert detect_lan_host(None) == "192.168.5.11"


def test_detect_returns_none_without_lan(monkeypatch):
    monkeypatch.setattr("xr_lerobot.core.interface_ipv4", lambda: {"lo": "127.0.0.1"})
    assert detect_lan_host("192.168.3.23") is None


def test_platform_autodetects_when_configured_host_gone(monkeypatch, tmp_path):
    monkeypatch.setattr("xr_lerobot.core.interface_ipv4", lambda: {"wlp3s0": "192.168.3.20"})
    p = Platform(tmp_path, config("192.168.3.23"))
    assert p.config["host"] == "192.168.3.20"
    assert p.host_is_real is True
    identity = p.identity()
    assert identity["url"] == "http://192.168.3.20:8092"
    assert identity["host_source"] == "autodetected"
    events = [row for _, row in p.db.events(0) if row.get("type") == "host_autodetected"]
    assert events and events[0]["configured_host"] == "192.168.3.23" and events[0]["actual_host"] == "192.168.3.20"


def test_platform_keeps_live_configured_host(monkeypatch, tmp_path):
    monkeypatch.setattr("xr_lerobot.core.interface_ipv4", lambda: {"wlp3s0": "192.168.3.49"})
    p = Platform(tmp_path, config("192.168.3.49"))
    assert p.config["host"] == "192.168.3.49"
    assert p.host_is_real is True
    assert p.identity()["host_source"] == "config"
    assert all(row.get("type") != "host_autodetected" for _, row in p.db.events(0))


def test_platform_without_detectable_address_stays_configured(monkeypatch, tmp_path):
    monkeypatch.setattr("xr_lerobot.core.interface_ipv4", lambda: {})
    p = Platform(tmp_path, config("192.168.3.23"))
    assert p.config["host"] == "192.168.3.23"
    assert p.host_is_real is False


def lan_for(address, interface="eth0"):
    return Lan(interface, ipaddress.IPv4Interface(address))


def make_peer(p, remote, old="192.168.1.4"):
    row = {
        **remote.identity(), "url": f"http://{old}:8092",
        "peer_url": f"https://{old}:8094", "cert": remote.cert.read_text(),
        "outgoing_token": "existing-outgoing-token", "incoming_token": "existing-incoming-token",
        "last_seen": time.time() - 120, "verified": True,
    }
    p.db.put("peer", remote.device_id, row)
    return row


def test_selects_live_hint_explicit_interface_and_measured_subnet(monkeypatch):
    links = [
        {"ifname": "eth0", "addr_info": [{"local": "192.168.1.7", "prefixlen": 23}]},
        {"ifname": "wlan0", "addr_info": [{"local": "10.1.2.3", "prefixlen": 24}]},
        {"ifname": "wlan1", "addr_info": [{"local": "192.168.60.1", "prefixlen": 24}]},
        {"ifname": "docker0", "addr_info": [{"local": "172.17.0.1", "prefixlen": 16}]},
    ]
    routes = [{"dev": "wlan0", "metric": 41}, {"dev": "eth0", "metric": 100}]
    monkeypatch.setattr(lan, "ip_json", lambda *args: links if args[0] == "address" else routes)
    assert lan.current_lan(preferred_host="192.168.1.99").host == "10.1.2.3"
    ethernet = lan.current_lan(preferred_host="192.168.1.7")
    assert ethernet.address.network.prefixlen == 23
    assert len(ethernet.targets()) == 509
    assert "192.168.0.123" in ethernet.targets()
    assert lan.current_lan("wlan0", "192.168.1.7").host == "10.1.2.3"
    assert lan.current_lan("wlan2") is None
    links[:] = [links[2]]
    routes.clear()
    assert lan.current_lan(last_interface="wlan0") is None


def test_platform_boots_without_a_configured_address(monkeypatch, tmp_path):
    active = lan_for("192.168.1.101/24", "wlan0")
    monkeypatch.setattr("xr_lerobot.core.current_lan", lambda *args: active)
    p = Platform(tmp_path, {"role": "collector", "name": "test", "port": 8092})
    assert p.host_is_real and p.configured_host is None
    assert p.identity()["url"] == "http://192.168.1.101:8092"


def test_large_prefix_uses_only_on_link_neighbors(monkeypatch):
    neighbors = [
        {"dst": "10.4.1.2", "lladdr": "example", "state": ["STALE"]},
        {"dst": "10.4.1.3", "state": ["INCOMPLETE"]},
        {"dst": "10.5.1.4", "lladdr": "example", "state": ["REACHABLE"]},
        {"dst": "10.4.1.3", "lladdr": "example", "state": ["FAILED"]},
    ]
    monkeypatch.setattr(lan, "ip_json", lambda *args: neighbors)
    assert lan_for("10.4.1.1/16").targets() == ["10.4.1.2"]


def test_rebinds_mdns_after_address_change_and_link_loss(monkeypatch, tmp_path):
    p = Platform(tmp_path, config("192.168.1.4"))
    current = lan_for("192.168.3.14/24", "wlan0")
    monkeypatch.setattr(discovery, "current_lan", lambda *args: current)
    registered = []

    class FakeZeroconf:
        def __init__(self, interfaces, ip_version):
            self.host = interfaces[0]
            self.closed = False

        def register_service(self, info):
            registered.append((self.host, info.parsed_addresses(), info.name))

        def unregister_service(self, info):
            pass

        def close(self):
            self.closed = True

    class FakeBrowser:
        def __init__(self, *args):
            self.cancelled = False

        def cancel(self):
            self.cancelled = True

    monkeypatch.setattr(discovery, "Zeroconf", FakeZeroconf)
    monkeypatch.setattr(discovery, "ServiceBrowser", FakeBrowser)
    finder = Discovery(p)
    finder.refresh_network()
    old_mdns, old_browser = finder.zc, finder.browser
    old_generation = finder.generation
    current = None
    finder.refresh_network()
    assert old_mdns.closed and old_browser.cancelled
    assert not finder.is_current(old_generation)
    assert not p.host_is_real
    current = lan_for("192.168.1.101/24", "wlan0")
    finder.refresh_network()
    assert p.identity()["url"] == "http://192.168.1.101:8092"
    assert p.configured_host == "192.168.1.4"
    assert registered == [
        ("192.168.3.14", ["192.168.3.14"], f"{p.device_id}.{SERVICE}"),
        ("192.168.1.101", ["192.168.1.101"], f"{p.device_id}.{SERVICE}"),
    ]
    finder.close_mdns()


def test_devices_invalidates_last_address_and_unpaired_rows_on_lan_switch(monkeypatch, tmp_path):
    p = Platform(tmp_path / "trainer", config("192.168.1.7"))
    remote = Platform(tmp_path / "collector", {**config("192.168.1.4"), "role": "collector"})
    paired = make_peer(p, remote)
    finder = Discovery(p)
    p.discovery = finder
    with TestClient(create_app(p, discovery=False), base_url="http://localhost:8092") as web:
        seen = time.time()
        p.db.put("peer", remote.device_id, {**paired, "address_verified_at": seen, "last_seen": seen})
        p.db.put("discovered", "unpaired", {"device_id": "unpaired", "discovered_at": seen})
        assert len(web.get("/api/v1/devices").json()) == 2
        monkeypatch.setattr(discovery, "current_lan", lambda *args: lan_for("192.168.3.101/24"))
        monkeypatch.setattr(Discovery, "start_mdns", lambda self, lan: None)
        finder.refresh_network()
        current, = web.get("/api/v1/devices").json()
        assert current["paired"] and current["connection"] == "offline"
        assert current["address_state"] == "last-known"


def test_mdns_only_enqueues_on_link_addresses_from_current_browser(tmp_path):
    class FakeZeroconf:
        def get_service_info(self, *args, **kwargs):
            return self

        def parsed_addresses(self):
            return ["192.168.1.101", "192.168.60.1", "fe80::123", "192.168.1.7"]

    p = Platform(tmp_path, config("192.168.1.7"))
    finder = Discovery(p)
    finder.lan = lan_for("192.168.1.7/24")
    finder.zc = FakeZeroconf()
    finder.mdns_generation = finder.generation
    finder.update_service(FakeZeroconf(), SERVICE, "old")
    assert not finder.candidates
    finder.update_service(finder.zc, SERVICE, "current")
    assert finder.candidates == {"192.168.1.101"}
    assert not p.db.all("discovered")


def test_scan_and_heartbeat_discard_results_after_link_change(monkeypatch, tmp_path):
    p = Platform(tmp_path / "trainer", config("192.168.1.7"))
    remote = Platform(tmp_path / "collector", {**config("192.168.1.4"), "role": "collector"})
    peer = make_peer(p, remote)
    finder = Discovery(p)
    finder.lan = lan_for("192.168.1.7/24")

    def delayed_probe(*args, **kwargs):
        if args[2] == "capabilities":
            finder.generation += 1
        return remote.identity(), remote.fingerprint

    monkeypatch.setattr(discovery, "probe", delayed_probe)
    finder.probe_candidate(finder.lan, 0, "192.168.1.101")
    assert p.db.get("peer", remote.device_id) == peer
    assert not finder.save_heartbeat(peer, 0, time.time(), error="late failure")


def test_second_heartbeat_failure_requests_scan(tmp_path):
    p = Platform(tmp_path / "trainer", config("192.168.1.7"))
    remote = Platform(tmp_path / "collector", {**config("192.168.1.4"), "role": "collector"})
    peer = make_peer(p, remote)
    finder = Discovery(p)
    assert finder.save_heartbeat(peer, 0, time.time(), error="offline")
    assert not finder.scan_requested
    assert finder.save_heartbeat(peer, 0, time.time(), error="offline")
    assert finder.scan_requested and finder.wake.is_set()


def test_discovered_candidate_cannot_overwrite_concurrent_pairing(monkeypatch, tmp_path):
    p = Platform(tmp_path / "trainer", config("192.168.1.7"))
    remote = Platform(tmp_path / "collector", {**config("192.168.1.4"), "role": "collector"})
    old = make_peer(p, remote)
    finder = Discovery(p)
    finder.lan = lan_for("192.168.1.7/24")
    replacement = {**old, "outgoing_token": "new-pairing-token"}

    def racing_probe(*args, **kwargs):
        if args[2] == "capabilities":
            p.db.put("peer", remote.device_id, replacement)
        return remote.identity(), remote.fingerprint

    monkeypatch.setattr(discovery, "probe", racing_probe)
    finder.probe_candidate(finder.lan, 0, "192.168.1.101")
    assert p.db.get("peer", remote.device_id) == replacement


@contextmanager
def peer_https(host, port, remote, received, token=None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            header = self.headers.get("Authorization")
            received.append((self.path, header))
            public = self.path == "/api/v1/identity"
            ok = public or (token and header == f"Bearer {token}")
            payload = [] if self.path == "/api/v1/datasets" else remote.identity()
            body = json.dumps(payload).encode()
            self.send_response(200 if ok else 401)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer((host, port), Handler) as server:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(remote.cert, remote.key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join(timeout=2)


def test_active_scan_replaces_offline_address_and_enables_https_data(monkeypatch, tmp_path):
    # WSL mirrored mode routes test loopback aliases through its virtual switch.
    monkeypatch.delattr(socket, "SO_BINDTODEVICE", raising=False)
    p = Platform(tmp_path / "trainer", config("192.168.1.7"))
    remote = Platform(tmp_path / "collector", {**config("192.168.1.4"), "role": "collector"})
    newcomer = Platform(tmp_path / "newcomer", {**config("192.168.1.9"), "role": "collector"})
    peer = make_peer(p, remote, old="127.0.0.2")
    attempts = []
    unknown_attempts = []
    finder = Discovery(p)
    finder.lan = lan_for("127.0.0.1/29", "lo")
    with TestClient(create_app(p, discovery=False), base_url="http://localhost:8092") as web:
        offline = web.get("/api/v1/devices").json()[0]
        assert offline["connection"] == "offline" and offline["address_state"] == "last-known"
        with peer_https("127.0.0.5", 0, remote, attempts, peer["outgoing_token"]) as port:
            with peer_https("127.0.0.2", port, newcomer, unknown_attempts):
                monkeypatch.setattr(discovery_probe, "PEER_PORT", port)
                monkeypatch.setattr(discovery, "PEER_PORT", port)
                thread = threading.Thread(target=finder.scan_loop, daemon=True)
                finder.threads.append(thread)
                thread.start()
                try:
                    until = time.monotonic() + 4
                    while not p.db.get("discovered", newcomer.device_id) or p.paired(remote.device_id)["peer_url"] == peer["peer_url"]:
                        assert time.monotonic() < until
                        time.sleep(.02)
                    devices = {row["device_id"]: row for row in web.get("/api/v1/devices").json()}
                    row = devices[remote.device_id]
                    assert row["url"] == "http://127.0.0.5:8092"
                    assert row["peer_url"] == f"https://127.0.0.5:{port}"
                    assert row["connection"] == "online" and row["address_state"] == "current"
                    assert row["paired"] and "outgoing_token" not in row
                    unknown = devices[newcomer.device_id]
                    assert not unknown["paired"] and unknown["url"] == "http://127.0.0.2:8092"
                    response = web.get(f"/api/v1/devices/{remote.device_id}/proxy/datasets")
                    assert response.status_code == 200 and response.json() == []
                    assert p.paired(remote.device_id)["incoming_token"] == peer["incoming_token"]
                    assert p.paired(remote.device_id)["outgoing_token"] == peer["outgoing_token"]
                    assert p.paired(remote.device_id)["cert"] == peer["cert"]
                    assert not finder.save_heartbeat(peer, 0, time.time(), error="late failure")
                    assert any(row.get("type") == "peer_address_changed" for _, row in p.db.events(0))
                finally:
                    finder.close()
    assert ("/api/v1/identity", None) in attempts
    assert ("/api/v1/capabilities", "Bearer existing-outgoing-token") in attempts
    assert unknown_attempts == [("/api/v1/identity", None)]


def test_active_scan_rejects_id_reuse_and_never_sends_token(monkeypatch, tmp_path):
    monkeypatch.delattr(socket, "SO_BINDTODEVICE", raising=False)
    p = Platform(tmp_path / "trainer", config("192.168.1.7"))
    remote = Platform(tmp_path / "collector", {**config("192.168.1.4"), "role": "collector"})
    imposter = Platform(tmp_path / "replacement", {**config("192.168.1.4"), "role": "collector"})
    imposter.device_id = remote.device_id
    peer = make_peer(p, remote, old="127.0.0.5")
    attempts = []
    finder = Discovery(p)
    finder.lan = lan_for("127.0.0.1/29", "lo")
    with peer_https("127.0.0.5", 0, imposter, attempts) as port:
        monkeypatch.setattr(discovery_probe, "PEER_PORT", port)
        finder.probe_candidate(finder.lan, 0, "127.0.0.5")
        try:
            discovery_probe.probe(finder.lan, "127.0.0.5", "capabilities", time.monotonic() + 1,
                                  fingerprint=remote.fingerprint, token=peer["outgoing_token"])
        except ValueError as exc:
            assert "指纹" in str(exc)
        else:
            raise AssertionError("wrong certificate accepted with paired token")
    assert attempts == [("/api/v1/identity", None)]
    current = p.paired(remote.device_id)
    assert current.pop("identity_conflict_at") > 0
    assert current == peer
    assert not p.db.all("discovered")


def test_pairing_uses_reachable_bootstrap_address(monkeypatch, tmp_path):
    import httpx

    p = Platform(tmp_path / "trainer", config("192.168.1.7"))
    remote = Platform(tmp_path / "collector", {**config("192.168.1.4"), "role": "collector"})
    identity = {**remote.identity(), "url": "http://192.168.1.4:8092", "peer_url": "https://192.168.1.4:8094"}
    called = []

    class Client:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, url):
            called.append(url)
            return httpx.Response(200, json={**identity, "cert": remote.cert.read_text()},
                                  request=httpx.Request("GET", url))

        def post(self, url, json):
            called.append(url)
            return httpx.Response(200, json={**identity, "incoming_token": "accepted-token"},
                                  request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "Client", Client)
    with TestClient(create_app(p, discovery=False), base_url="http://localhost:8092") as web:
        result = web.post("/api/v1/pairings",
                          json={"url": "http://192.168.1.101:8092", "code": remote.fingerprint[:16] + "-code"})
    assert result.status_code == 200
    assert called == ["http://192.168.1.101:8092/api/v1/bootstrap", "https://192.168.1.101:8094/api/v1/pairings/accept"]
    assert p.paired(remote.device_id)["url"] == "http://192.168.1.101:8092"
