"""Explicit SSH rollout to previously enrolled LeRobot devices."""
import argparse
import hashlib
import http.client
import ipaddress
import json
import re
import shlex
import ssl
import subprocess
import sys
import zipfile
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from xr_bundle import HASH, ReleaseError

SSH = ['-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no',
       '-o', 'ConnectTimeout=5', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=3']
USER = re.compile(r'[a-zA-Z_][a-zA-Z0-9_-]*\Z')
ALIAS = re.compile(r'[a-zA-Z0-9_.-]+\Z')
STAGE = re.compile(r'/[^\s:]+/\.cache/xr-lerobot-upload\.[a-zA-Z0-9]+\Z')


def local_address(value):
    try:
        address = ipaddress.IPv4Address(value)
    except (ipaddress.AddressValueError, TypeError) as exc:
        raise ReleaseError('设备没有可用的 IPv4 地址') from exc
    if not address.is_private or address.is_unspecified or address.is_multicast:
        raise ReleaseError('设备地址不属于内网')
    return str(address)


def candidates(url):
    opener = build_opener(ProxyHandler({}))
    with opener.open(url.rstrip('/') + '/api/v1/devices', timeout=5) as response:
        peers = json.load(response)
    return {item['device_id']: item['peer_url'].split('/')[2].split(':')[0] for item in peers
            if item.get('address_state') == 'current' and item.get('peer_url', '').startswith('https://')}


def verify_device(host, entry):
    expected = entry['fingerprint'].replace(':', '').lower()
    if not HASH.fullmatch(expected):
        raise ReleaseError('设备台账缺少有效证书指纹')
    conn = http.client.HTTPSConnection(host, 8094, timeout=4, context=ssl._create_unverified_context())
    try:
        conn.connect()
        actual = hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest()
        if actual != expected:
            raise ReleaseError('设备 TLS 证书指纹不同')
        conn.request('GET', '/api/v1/identity')
        response = conn.getresponse()
        identity = json.loads(response.read(32768))
        if response.status != 200 or (identity.get('device_id'), identity.get('role')) != (
                entry['device_id'], entry['role']):
            raise ReleaseError('设备身份或角色与台账不符')
    finally:
        conn.close()


def run(target, options, argv, timeout=60):
    return subprocess.run(['ssh', *options, target, shlex.join(map(str, argv))],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)


def transfer(args, entry, found):
    raw = found.get(entry['device_id']) or entry.get('address')
    address = local_address(raw)
    role = entry['role']
    if role not in ('collector', 'trainer') or not USER.fullmatch(entry['user']):
        raise ReleaseError('台账角色或 SSH 用户无效')
    try:
        verify_device(address, entry)
        offline = False
    except OSError:
        if not entry.get('adopt_root'):
            raise
        offline = True
    options = list(SSH)
    alias = entry.get('host_key_alias')
    if alias:
        if alias.startswith('-') or not ALIAS.fullmatch(alias):
            raise ReleaseError('SSH 主机密钥别名无效')
        options += ['-o', 'HostKeyAlias=' + alias]
    target = entry['user'] + '@' + address
    if offline:
        # A stopped legacy service has no TLS port. Check its persisted
        # identity via the already pinned SSH host before sending any files.
        script = ('from pathlib import Path; import json,sys,ssl,hashlib; '
                  'root=Path(sys.argv[1]); pem=(root/"var/identity/cert.pem").read_text(); '
                  'print(json.dumps([json.loads((root/"var/identity/identity.json").read_text())["device_id"], '
                  'json.loads((root/"config/local.json").read_text())["role"], '
                  'hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()]))')
        proof = run(target, options, ['python3','-c',script,entry['adopt_root']])
        expected = [entry['device_id'], role, entry['fingerprint'].replace(':', '').lower()]
        if proof.returncode or json.loads(proof.stdout) != expected:
            raise ReleaseError('已停止设备的持久身份与台账不符')
    bundle = args.amd64 if role == 'trainer' else args.arm64
    if bundle is None:
        raise ReleaseError('未提供该设备对应的架构安装包')
    addon = Path(entry['addon']).resolve() if entry.get('addon') else None
    result = run(target, options, ['sh', '-c', 'umask 077; mkdir -p "$HOME/.cache" && mktemp -d "$HOME/.cache/xr-lerobot-upload.XXXXXXXX"'])
    stage = result.stdout.strip()
    if result.returncode or not STAGE.fullmatch(stage):
        raise ReleaseError('SSH 认证或远端暂存失败 ' + result.stderr.strip())
    try:
        files = [(args.installer, 'xr-install'), (args.trust_key, 'public.pem'), (bundle, 'base.tar.gz')]
        if addon:
            files.append((addon, 'addon.tar.gz'))
        for local, name in files:
            subprocess.run(['scp', '-q', *options, str(local.resolve()), f'{target}:{stage}/{name}'],
                           check=True, timeout=args.timeout)
        argv = ['python3', stage + '/xr-install', 'upgrade', stage + '/base.tar.gz',
                '--role', role, '--trust-key', stage + '/public.pem']
        for key, flag in (('adopt_root','--adopt-root'), ('prefix','--prefix')):
            if entry.get(key):
                argv.extend((flag, entry[key]))
        if addon:
            argv.extend(('--addon', stage + '/addon.tar.gz'))
        result = run(target, options, argv, args.timeout)
        output = result.stdout if result.returncode in (0, 3) else result.stderr
        lines = output.strip().splitlines()
        try:
            parsed = json.loads(lines[-1]) if lines else None
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict) or 'result' not in parsed:
            raise ReleaseError(f'远端安装器退出 {result.returncode}: {output.strip()[-500:]}')
        return {'address': address, **parsed}
    finally:
        try:
            run(target, options, ['rm', '-rf', '--', stage])
        except (OSError, subprocess.SubprocessError):
            pass


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inventory', type=Path, required=True)
    parser.add_argument('--trust-key', type=Path, required=True)
    parser.add_argument('--installer', type=Path, default=Path(sys.argv[0]))
    parser.add_argument('--discovery-url', default='http://127.0.0.1:8092')
    parser.add_argument('--amd64', type=Path)
    parser.add_argument('--arm64', type=Path)
    parser.add_argument('--timeout', type=int, default=1800)
    args = parser.parse_args(argv)
    if not zipfile.is_zipfile(args.installer) or not args.trust_key.is_file():
        parser.error('请使用发布生成的 xr-install 和独立分发的发布公钥')
    entries = json.loads(args.inventory.read_text())
    ids = [entry['device_id'] for entry in entries]
    if not ids or len(ids) != len(set(ids)):
        parser.error('设备台账为空或包含重复设备 ID')
    try:
        found = candidates(args.discovery_url)
    except (OSError, ValueError, KeyError):
        found = {}
    reports = []
    for entry in entries:
        device = entry['device_id']
        print(f'检查并部署 {device}', file=sys.stderr, flush=True)
        try:
            result = transfer(args, entry, found)
        except (OSError, ValueError, KeyError, ReleaseError, subprocess.SubprocessError) as exc:
            result = {'result': 'failed', 'reason': str(exc)}
        reports.append({'device_id': device, **result})
    print(json.dumps(reports, ensure_ascii=False))
    if any(r['result'] == 'failed' for r in reports):
        return 1
    return 3 if any(r['result'] == 'busy' for r in reports) else 0
