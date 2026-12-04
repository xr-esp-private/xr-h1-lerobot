"""Select the current discovery interface and its on-link probe targets."""

import ipaddress
import json
import subprocess
from dataclasses import dataclass
from itertools import islice

VIRTUAL_INTERFACE_MARKERS = ("lo", "docker", "veth", "br-", "zt", "tun", "tap", "virbr", "wg")
MAX_TARGETS = 1022


@dataclass(frozen=True)
class Lan:
    name: str
    address: ipaddress.IPv4Interface

    @property
    def host(self):
        return str(self.address.ip)

    def contains_peer(self, host):
        try:
            address = ipaddress.IPv4Address(host)
        except (ValueError, TypeError):
            return False
        network = self.address.network
        return (address in network and address != self.address.ip
                and (network.prefixlen >= 31 or address not in (network.network_address, network.broadcast_address)))

    def targets(self):
        network = self.address.network
        if network.num_addresses <= MAX_TARGETS + 2:
            return [str(address) for address in network.hosts() if address != self.address.ip]
        neighbors = (row.get("dst", "") for row in ip_json("neigh", "show", "dev", self.name)
                     if row.get("lladdr") and not {"FAILED", "INCOMPLETE"}.intersection(row.get("state", ())))
        return list(islice(dict.fromkeys(host for host in neighbors if self.contains_peer(host)), MAX_TARGETS))


def ip_json(*args):
    try:
        output = subprocess.check_output(["ip", "-j", "-4", *args], stderr=subprocess.DEVNULL, timeout=1)
        return json.loads(output)
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def current_lan(interface=None, preferred_host=None, last_interface=None):
    candidates = {}
    for link in ip_json("address", "show", "up"):
        name = link["ifname"]
        if name.startswith(VIRTUAL_INTERFACE_MARKERS) or "LOOPBACK" in link.get("flags", ()) or link.get("operstate") in ("DOWN", "LOWERLAYERDOWN"):
            continue
        addresses = []
        for info in link.get("addr_info", ()):
            addr = ipaddress.IPv4Interface((info["local"], info["prefixlen"]))
            if addr.ip.is_private and not (addr.ip.is_loopback or addr.ip.is_link_local or addr.ip.is_unspecified):
                addresses.append(addr)
        if addresses:
            candidates[name] = addresses

    if interface:
        addresses = candidates.get(interface, [])
        if not addresses:return None
        address=next((addr for addr in addresses if str(addr.ip)==preferred_host),addresses[0])
        return Lan(interface,address)
    for name, addresses in candidates.items():
        for address in addresses:
            if str(address.ip) == preferred_host:
                return Lan(name, address)

    for route in sorted(ip_json("route", "show", "default"), key=lambda row: row.get("metric", 0)):
        name = route.get("dev")
        addresses = candidates.get(name)
        if addresses:
            address = next((addr for addr in addresses if str(addr.ip) == route.get("prefsrc")), addresses[0])
            return Lan(name, address)
    if last_interface:
        addresses = candidates.get(last_interface, [])
        return Lan(last_interface, addresses[0]) if addresses else None
    if len(candidates) == 1:
        name, addresses = next(iter(candidates.items()))
        return Lan(name, addresses[0])
    return None
