"""DDS对端自愈地址解析测试（plan: 2026-11-09用户定稿，现场两次IP漂移事故的根治）。

- peer_url(mDNS持续刷新)优先于url(仅配对时写入)；
- url过期时用peer_url的新地址——服务重启即自愈；
- peer_url缺失/不可解析时回退url（兼容旧数据）；
- 跨/24网段忽略；同地址去重；每对端只取一个地址。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from xr_lerobot.ros_transport import dds_peer_addresses  # noqa: E402

OWN = '192.168.3.23'


def peer(url=None, peer_url=None):
    return {'device_id': 'x', **({'url': url} if url else {}), **({'peer_url': peer_url} if peer_url else {})}


def test_prefers_fresh_peer_url_over_stale_url():
    rows = [peer(url='http://192.168.3.29:8092', peer_url='https://192.168.3.12:8094')]
    assert dds_peer_addresses(rows, OWN) == ['192.168.3.12']


def test_falls_back_to_url_when_peer_url_missing():
    rows = [peer(url='http://192.168.3.12:8092')]
    assert dds_peer_addresses(rows, OWN) == ['192.168.3.12']


def test_falls_back_when_peer_url_unparseable():
    rows = [peer(url='http://192.168.3.12:8092', peer_url='https://invalid-host:8094')]
    assert dds_peer_addresses(rows, OWN) == ['192.168.3.12']


def test_ignores_out_of_subnet():
    rows = [peer(url='http://10.0.0.5:8092', peer_url='https://10.0.0.6:8094')]
    assert dds_peer_addresses(rows, OWN) == []


def test_skips_rows_without_addresses():
    rows = [peer(), peer(url='http://192.168.3.12:8092')]
    assert dds_peer_addresses(rows, OWN) == ['192.168.3.12']


def test_dedupes_and_one_address_per_peer():
    rows = [peer(url='http://192.168.3.12:8092', peer_url='https://192.168.3.12:8094'),
            peer(url='http://192.168.3.12:8092'),
            peer(url='http://192.168.3.40:8092')]
    assert dds_peer_addresses(rows, OWN) == ['192.168.3.12', '192.168.3.40']


def test_stale_url_same_subnet_does_not_shadow_fresh():
    # 两个地址都在网段内时也只取peer_url(新地址)，旧地址不进列表
    rows = [peer(url='http://192.168.3.29:8092', peer_url='https://192.168.3.12:8094')]
    assert dds_peer_addresses(rows, OWN) == ['192.168.3.12']
