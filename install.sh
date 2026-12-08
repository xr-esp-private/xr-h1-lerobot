#!/usr/bin/env bash
# Install into the official H1 environment; existing installations upgrade in place.
set -euo pipefail
REPO="xr-esp-private/xr-h1-lerobot"
INSTALLER_VERSION="v0.2.4"
ASSET="xr-h1-lerobot-trainer.tar.gz"
PY="${H1_LEROBOT_VENV:-$HOME/.venvs/h1-lerobot}/bin/python"
DEST="${XR_H1_ROOT:-$HOME/xr-h1-lerobot}"
DEST_SET=0
[[ -n "${XR_H1_ROOT:-}" ]] && DEST_SET=1
TAG=""
LOCAL=0
NO_SERVICE=0
DIRECT=0
GITHUB_PROXY=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag) TAG="${2:?缺少标签}"; shift 2 ;;
    --dest) DEST="${2:?缺少目录}"; DEST_SET=1; shift 2 ;;
    --local) LOCAL=1; shift ;;
    --no-service) NO_SERVICE=1; shift ;;
    --direct) DIRECT=1; shift ;;
    --github-proxy) GITHUB_PROXY="${2:?缺少镜像地址}"; shift 2 ;;
    -h|--help)
      echo '用法：install.sh [--tag TAG] [--dest DIR] [--local] [--no-service] [--direct | --github-proxy URL]'
      echo '默认安装最新正式版本；已有安装原目录升级，先停服，保留数据配置，失败回滚。'
      echo '--no-service：安装后不配置或启动服务；共享环境更新前仍会停已有服务。'
      echo '默认测速直连、GHFast、GH-Proxy，下载失败或校验失败切换通道。'
      echo '--direct：只用GitHub；--github-proxy URL：指定HTTPS镜像，与直连一起测速。'
      exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done
[[ "$DIRECT" -eq 0 || -z "$GITHUB_PROXY" ]] || { echo '--direct 不能与 --github-proxy 同用' >&2; exit 2; }
[[ -x "$PY" ]] || { echo "未找到官方环境：$PY，请先完成官方H1安装。" >&2; exit 1; }
if [[ "$DEST_SET" -eq 0 ]]; then
  if [[ "$LOCAL" -eq 1 && -f "${BASH_SOURCE[0]:-}" ]]; then
    DEST="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  else
    current="$(systemctl --user show xr-lerobot -p WorkingDirectory --value 2>/dev/null || true)"
    if [[ -n "$current" && -f "$current/tools/setup.py" ]]; then DEST="$current"; fi
  fi
fi
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
if [[ "$LOCAL" -eq 1 ]]; then
  cp "$DEST/tools/install_release.py" "$tmp/install_release.py"
  "$PY" - "$DEST" "$tmp/package" <<'PY'
from pathlib import Path
import shutil,sys,json,uuid
source,target=map(Path,sys.argv[1:])
shutil.copytree(source,target,symlinks=True,ignore=shutil.ignore_patterns('var','.git','.venv*','node_modules','__pycache__','local.json'))
if not (target/'release.json').exists():
    (target/'release.json').write_text(json.dumps({'version':'local','build_id':uuid.uuid4().hex}))
PY
  package="$tmp/package"
else
  "$PY" - "$REPO" "$INSTALLER_VERSION" "$TAG" "$tmp" "$ASSET" "$DIRECT" "$GITHUB_PROXY" <<'DOWNLOAD'
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlsplit

repo, version, tag, folder, asset, direct, custom = sys.argv[1:]
root = Path(folder)
channels = [''] if direct == '1' else ['', *([custom.rstrip('/')] if custom else
                                               ['https://ghfast.top', 'https://gh-proxy.org'])]
for channel in channels[1:]:
    parsed = urlsplit(channel)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        sys.exit('镜像必须是无凭据、无查询参数的HTTPS地址')
def label(channel):
    return channel or 'GitHub直连'
def release_url(release, name):
    return f'https://github.com/{repo}/releases/download/{release}/{name}'
def get(channel, url, target, timeout=120, sample=False):
    extra = ['--range', '0-65535', '--max-filesize', '65536'] if sample else []
    subprocess.run(['curl', '-fsSL', '--proto', '=https', '--proto-redir', '=https',
                    '--connect-timeout', '4', '--max-time', str(timeout),
                    '--speed-limit', '1024', '--speed-time', '10',
                    *extra, '-o', str(target), (channel+'/' if channel else '')+url],
                   check=True, capture_output=True, timeout=timeout+5)
def valid_tag(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,127}', value):
        raise ValueError('无效版本标签')
    return value
valid_tag(version)
if tag:
    valid_tag(tag)

# Sample the same archive's first 64 KiB, including connection and transfer time.
# Range-ignoring servers are bounded by max-filesize and remain fallback options.
def probe(index, channel):
    target = root/f'probe-{index}'
    started = time.monotonic()
    get(channel, release_url(version, asset), target, timeout=8, sample=True)
    data = target.read_bytes()
    if not 2 < len(data) <= 65536 or not data.startswith(b'\x1f\x8b'):
        raise ValueError('测速文件大小异常')
    elapsed = time.monotonic()-started
    return elapsed, len(data), channel

print('并行测速下载通道（安装包前64KiB，单路最多8秒）…', flush=True)
ranked = []
with ThreadPoolExecutor(max_workers=len(channels)) as pool:
    pending = {pool.submit(probe, i, channel): channel for i, channel in enumerate(channels)}
    for future in as_completed(pending):
        channel = pending[future]
        try:
            elapsed, size, channel = future.result()
            ranked.append((elapsed/size, channel))
            print(f'  {label(channel)}：{elapsed:.2f}秒，{size/elapsed/1024:.1f} KiB/s', flush=True)
        except Exception:
            print(f'  {label(channel)}：测速失败，列为备用', flush=True)
order = [channel for _, channel in sorted(ranked)]
order.extend(channel for channel in channels if channel not in order)
print('优先下载通道：'+label(order[0]), flush=True)

# Trust metadata only from GitHub HTTPS, independently of download mirrors.
releases = {}
def official_metadata(selected):
    if selected in releases:
        return releases[selected]
    endpoint = 'latest' if not selected else 'tags/'+selected
    try:
        get('', f'https://api.github.com/repos/{repo}/releases/{endpoint}', root/'metadata.json', timeout=12)
        metadata = json.loads((root/'metadata.json').read_text())
        actual = valid_tag(metadata['tag_name'])
        if metadata.get('draft') is not False or (not selected and metadata.get('prerelease') is not False):
            raise ValueError('不是公开Release')
        if selected and actual != selected:
            raise ValueError('版本不匹配')
        releases[actual] = metadata
        return metadata
    except Exception:
        sys.exit('无法从GitHub官方API获取可信版本和校验摘要；未停止服务，请稍后重试')
if not tag:
    tag = official_metadata('')['tag_name']
def trusted_digest(release, name):
    assets = official_metadata(release)['assets']
    values = [entry.get('digest', '') for entry in assets if entry.get('name') == name]
    if len(values) != 1 or not isinstance(values[0], str) or not re.fullmatch('sha256:[0-9a-fA-F]{64}', values[0]):
        sys.exit(f'GitHub官方元数据缺少唯一SHA256摘要：{release}/{name}；未停止服务')
    return values[0][7:].lower()

checksums = {}
def verified_download(release, name, output, sums_output):
    trusted_file = trusted_digest(release, name)
    trusted_sums = trusted_digest(release, 'SHA256SUMS')
    for channel in tuple(order):
        try:
            key = channel, release
            if key not in checksums:
                temporary = root/'checksums.part'
                get(channel, release_url(release, 'SHA256SUMS'), temporary, timeout=12)
                data = temporary.read_bytes()
                if hashlib.sha256(data).hexdigest() != trusted_sums:
                    raise ValueError('SHA256校验失败')
                entries = {}
                for line in data.decode().splitlines():
                    digest, filename = line.split()
                    if not re.fullmatch('[0-9a-fA-F]{64}', digest):
                        raise ValueError('校验文件格式错误')
                    filename = filename.lstrip('*')
                    if filename in entries:
                        raise ValueError('校验文件包含重复条目')
                    entries[filename] = digest.lower()
                checksums[key] = entries, data
            entries, data = checksums[key]
            expected = entries[name]
            if expected != trusted_file:
                raise ValueError('SHA256校验失败')
            temporary = root/(name+'.part')
            get(channel, release_url(release, name), temporary)
            with temporary.open('rb') as stream:
                actual = hashlib.file_digest(stream, 'sha256').hexdigest()
            if actual != expected:
                raise ValueError('SHA256校验失败')
            temporary.replace(root/output)
            (root/sums_output).write_bytes(data)
            print(f'  {name}：{label(channel)}，SHA256校验通过', flush=True)
            return
        except Exception as exc:
            order.remove(channel)
            order.append(channel)
            reason = 'SHA256校验失败' if isinstance(exc, ValueError) and 'SHA256' in str(exc) else '下载或校验失败'
            print(f'  {label(channel)}：{name} {reason}，切换通道', flush=True)
    sys.exit(f'所有通道下载/校验失败：{name}；未停止服务')

verified_download(version, 'install_release.py', 'install_release.py', 'engine-sums')
verified_download(tag, asset, asset, 'package-sums')
DOWNLOAD
  "$PY" - "$tmp" "$ASSET" <<'PY'
from pathlib import Path
import hashlib,sys,tarfile
root=Path(sys.argv[1]);asset=sys.argv[2]
for name,sums in [('install_release.py','engine-sums'),(asset,'package-sums')]:
    entries={line.split()[1].lstrip('*'):line.split()[0] for line in (root/sums).read_text().splitlines() if line.strip()}
    with (root/name).open('rb') as stream: actual=hashlib.file_digest(stream,'sha256').hexdigest()
    if entries.get(name)!=actual: raise SystemExit('安装文件校验失败：'+name)
with tarfile.open(root/asset) as bundle:
    for item in bundle.getmembers():
        path=Path(item.name)
        if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0]!='xr-h1-lerobot' or not (item.isfile() or item.isdir()):
            raise SystemExit('安装包包含不安全路径或链接')
    bundle.extractall(root/'unpacked',filter='data')
PY
  package="$tmp/unpacked/xr-h1-lerobot"
fi
args=(--package "$package" --dest "$DEST" --python "$PY")
[[ "$NO_SERVICE" -eq 1 ]] && args+=(--no-service)
"$PY" "$tmp/install_release.py" "${args[@]}"
