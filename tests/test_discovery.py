import pytest

from xr_lerobot.core import Platform, detect_lan_host
from xr_lerobot.discovery import Discovery, SERVICE


class FakeInfo:
    def __init__(self, addresses, port, properties):
        self._addresses = addresses
        self.port = port
        self.properties = properties

    def parsed_addresses(self):
        return list(self._addresses)


class FakeZeroconf:
    def __init__(self, info):
        self._info = info

    def get_service_info(self, service_type, name, timeout=1500):
        return self._info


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


def seeded_peer_platform(monkeypatch, tmp_path, fingerprint=b"fp-1"):
    monkeypatch.setattr("xr_lerobot.core.interface_ipv4", lambda: {"wlp3s0": "192.168.3.49"})
    p = Platform(tmp_path, config("192.168.3.49"))
    did = "collector-1"
    p.db.put("peer", did, {"device_id": did, "role": "collector", "fingerprint": fingerprint.decode(), "url": "http://192.168.3.23:8092", "peer_url": "https://192.168.3.23:8094", "cert": "", "outgoing_token": "", "incoming_token": ""})
    return p, did


def announcement(did, fingerprint=b"fp-1", ip="192.168.3.20"):
    return FakeZeroconf(FakeInfo([ip], 8092, {b"device_id": did.encode(), b"fingerprint": fingerprint, b"role": b"collector", b"peer_port": b"8094"}))


def test_update_service_refreshes_paired_peer_address(monkeypatch, tmp_path):
    p, did = seeded_peer_platform(monkeypatch, tmp_path)
    Discovery(p).update_service(announcement(did), SERVICE, did + "." + SERVICE)
    peer = p.db.get("peer", did)
    assert peer["url"] == "http://192.168.3.20:8092"
    assert peer["peer_url"] == "https://192.168.3.20:8094"
    discovered = p.db.get("discovered", did)
    assert discovered["url"] == "http://192.168.3.20:8092" and discovered["verified"] is False


def test_update_service_ignores_foreign_fingerprint(monkeypatch, tmp_path):
    p, did = seeded_peer_platform(monkeypatch, tmp_path)
    Discovery(p).update_service(announcement(did, fingerprint=b"fp-other"), SERVICE, did + "." + SERVICE)
    peer = p.db.get("peer", did)
    assert peer["url"] == "http://192.168.3.23:8092"


def test_resolve_peer_updates_row_through_explicit_lookup(monkeypatch, tmp_path):
    p, did = seeded_peer_platform(monkeypatch, tmp_path)
    discovery = Discovery(p)
    discovery.zc = announcement(did)
    row = discovery.resolve_peer(did)
    assert row["peer_url"] == "https://192.168.3.20:8094"


def test_resolve_peer_without_zeroconf_returns_none(monkeypatch, tmp_path):
    p, did = seeded_peer_platform(monkeypatch, tmp_path)
    assert Discovery(p).resolve_peer(did) is None
