import ipaddress
from types import SimpleNamespace

import pytest

from xr_lerobot import wired_network as net
from xr_lerobot.lan import Lan


def link(name, host='10.42.0.1', prefix=24):
    return dict(ifname=name,operstate='UP',flags=['UP'],addr_info=[dict(local=host,prefixlen=prefix)])


@pytest.fixture
def network(monkeypatch):
    data=dict(links=[link('enp129s0'),link('wlan0','192.168.3.32')],route=[dict(dev='enp129s0')],alive={'enp129s0'})
    monkeypatch.setattr(net,'ip_json',lambda *args: data['links'] if args[0]=='address' else data['route'])
    monkeypatch.setattr(net,'ethernet_interface',lambda name: name in {'enp129s0','enxUSB','eth0'})
    monkeypatch.setattr(net,'endpoint_reachable',lambda lan,robot: lan.name in data['alive'])
    return data


def test_auto_uses_oem_route_and_detects_host_instead_of_hardcoded_name(network):
    network['links'][0]=link('enp129s0','10.42.0.8')
    lan=net.resolve_wired_lan({})
    assert (lan.name,lan.host)==('enp129s0','10.42.0.8')


def test_unrelated_default_route_does_not_hide_ethernet_candidate(network):
    network['route']=[dict(dev='wlan0')]
    assert net.resolve_wired_lan({}).name=='enp129s0'


def test_route_without_reachable_router_falls_back_to_other_physical_link(network):
    network['links'].append(link('enxUSB'));network['alive']={'enxUSB'}
    assert net.resolve_wired_lan({}).name=='enxUSB'


def test_route_selects_one_link_but_ambiguous_fallback_requires_manual_selection(network):
    network['links'].append(link('enxUSB'));network['alive'].add('enxUSB')
    assert net.resolve_wired_lan({}).name=='enp129s0'
    network['route']=[]
    with pytest.raises(ValueError,match='多条'):
        net.resolve_wired_lan({})
    assert net.resolve_wired_lan({'ros_direct_interface':'enxUSB'}).name=='enxUSB'


def test_manual_unreachable_never_switches_to_another_card(network):
    network['links'].append(link('enxUSB'));network['alive']={'enxUSB'}
    assert net.resolve_wired_lan({'ros_direct_interface':'enp129s0'}) is None
    with pytest.raises(ValueError,match='不存在'):
        net.resolve_wired_lan({'ros_direct_interface':'enp2s0'})


def test_no_link_then_usb_hotplug_and_address_change_are_redetected(network):
    network['links']=[]
    assert net.resolve_wired_lan({}) is None
    network['links']=[link('enxUSB')];network['alive']={'enxUSB'}
    first=net.resolve_wired_lan({});assert first.name=='enxUSB'
    network['links']=[link('enxUSB','10.42.0.9')]
    assert net.resolve_wired_lan({}) != first
    network['links'][0]['operstate']='DOWN'
    assert net.resolve_wired_lan({}) is None


def test_wifi_virtual_wrong_subnet_and_unreachable_links_are_not_selected(network):
    network['links']=[link('wlan0'),link('docker0'),link('enp129s0','192.168.3.32')]
    assert net.resolve_wired_lan({}) is None
    network['links']=[link('enp129s0')];network['alive']=set()
    assert net.resolve_wired_lan({}) is None


def test_real_interface_filter_rejects_wifi_even_with_renamed_interface(tmp_path):
    for name in ['eth0','renamedwifi','virtual']:
        p=tmp_path/name;p.mkdir();(p/'type').write_text('1')
        if name!='virtual':(p/'device').mkdir()
    (tmp_path/'renamedwifi/wireless').mkdir()
    assert net.ethernet_interface('eth0',tmp_path)
    assert not net.ethernet_interface('renamedwifi',tmp_path)
    assert not net.ethernet_interface('virtual',tmp_path)
    assert not net.ethernet_interface('../eth0',tmp_path)


def test_probe_pins_tcp_to_interface_and_local_source_without_sending_payload(monkeypatch):
    calls=[]
    class Sock:
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def settimeout(self,v):calls.append(('timeout',v))
        def setsockopt(self,*a):calls.append(('interface',a))
        def bind(self,v):calls.append(('bind',v))
        def connect(self,v):calls.append(('connect',v))
    monkeypatch.setattr(net.socket,'socket',lambda *a:Sock())
    monkeypatch.setattr(net.socket,'if_nametoindex',lambda n:7)
    assert net.endpoint_reachable(Lan('eth0',ipaddress.IPv4Interface('10.42.0.1/24')),'10.42.0.2')
    assert ('bind',('10.42.0.1',0)) in calls
    assert ('connect',('10.42.0.2',7447)) in calls


def test_ros_rebuilds_on_network_identity_change(network,tmp_path):
    from xr_lerobot import ros_transport as ros
    from unittest.mock import patch
    p=SimpleNamespace(root=tmp_path,config={})
    transport=ros.RosTransport(p)
    with patch.object(ros,'resolve_wired_lan',net.resolve_wired_lan):
        first=transport._network()
        worker=SimpleNamespace(network=first,failed=False,ready=True,process=SimpleNamespace(poll=lambda:None))
        assert transport._replacement(worker,first,0,True) is None
        network['links']=[link('enxUSB')];network['alive']={'enxUSB'}
        second=transport._network()
        assert transport._replacement(worker,second,0,True)
        network['links']=[]
        assert transport._replacement(worker,transport._network(),0,True)


def test_camera_closes_old_subscription_on_network_change(tmp_path):
    from xr_lerobot.camera_feed import CameraFeed
    first=SimpleNamespace(lan=Lan('eth0',ipaddress.IPv4Interface('10.42.0.1/24')))
    transport=SimpleNamespace(selected_network=first)
    feed=CameraFeed(SimpleNamespace(root=tmp_path,ros_transport=transport),wired=True)
    calls=[]
    feed.network=first
    feed.proc=SimpleNamespace(poll=lambda:None,terminate=lambda:calls.append('terminate'),wait=lambda n:None)
    feed.ipc=SimpleNamespace(close=lambda:calls.append('close'))
    assert feed.ready
    transport.selected_network=None
    assert not feed.ready and feed.proc is None and feed.ipc is None
    assert calls==['terminate','close']
