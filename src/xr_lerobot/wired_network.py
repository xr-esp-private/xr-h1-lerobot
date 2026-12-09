"""Find the OEM Ethernet link without changing addresses or probing motion APIs."""
import ipaddress
import re
import socket
import struct
from pathlib import Path

from .lan import Lan, VIRTUAL_INTERFACE_MARKERS, ip_json


def ethernet_interface(name, sys_net=Path('/sys/class/net')):
    if not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9_.-]{1,15}', name):
        return False
    base = sys_net / name
    return (not name.startswith((*VIRTUAL_INTERFACE_MARKERS, 'wl'))
            and (base/'device').exists() and not (base/'wireless').exists()
            and (base/'type').read_text().strip() == '1')


def endpoint_reachable(lan, robot):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(.25)
            # IP_UNICAST_IF pins this probe to the same device as Zenoh's iface.
            # Unlike SO_BINDTODEVICE it does not require elevated privileges.
            sock.setsockopt(socket.IPPROTO_IP, 50, struct.pack('!I', socket.if_nametoindex(lan.name)))
            sock.bind((lan.host, 0))
            sock.connect((robot, 7447))
        return True
    except OSError:
        return False


def resolve_wired_lan(config):
    robot = str(ipaddress.IPv4Address(config.get('ros_direct_robot_ip', '10.42.0.2')))
    interface = config.get('ros_direct_interface') or 'auto'
    manual = interface != 'auto'
    if manual and not ethernet_interface(interface):
        raise ValueError(f'指定有线网卡 {interface} 不存在或不是物理以太网卡；可设为 auto 自动检测')
    preferred = config.get('ros_direct_local_ip')
    candidates = []
    for row in ip_json('address', 'show', 'up'):
        name = row.get('ifname')
        if manual and name != interface:
            continue
        try:
            if (not ethernet_interface(name) or 'LOOPBACK' in row.get('flags', ())
                    or row.get('operstate') in ('DOWN', 'LOWERLAYERDOWN')):
                continue
        except OSError:
            continue
        addresses = []
        for info in row.get('addr_info', ()):
            try:
                address = ipaddress.IPv4Interface((info['local'], info['prefixlen']))
            except (KeyError, ValueError, TypeError):
                continue
            lan = Lan(name, address)
            if not address.ip.is_loopback and not address.ip.is_unspecified and lan.contains_peer(robot):
                addresses.append(lan)
        # One candidate per physical interface, with the configured source as a hint.
        if addresses:
            candidates.append(next((a for a in addresses if a.host == preferred), addresses[0]))
    if not candidates:
        return None
    # A valid system route takes precedence; Wi-Fi/virtual routes cannot win.
    if not manual:
        for route in ip_json('route', 'get', robot):
            lan = next((a for a in candidates if a.name == route.get('dev')), None)
            if lan and endpoint_reachable(lan, robot):
                return lan
    reachable = [a for a in candidates if endpoint_reachable(a, robot)]
    if len(reachable) > 1:
        names = '、'.join(a.name for a in reachable)
        raise ValueError(f'检测到多条可连接整机的有线链路：{names}；请用 --interface 指定其中一条')
    return reachable[0] if reachable else None
