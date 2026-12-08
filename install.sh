#!/usr/bin/env bash
# Install into the official H1 environment; existing installations upgrade in place.
set -euo pipefail
REPO="xr-esp-private/xr-h1-lerobot"
INSTALLER_VERSION="v0.2.2"
ASSET="xr-h1-lerobot-trainer.tar.gz"
PY="${H1_LEROBOT_VENV:-$HOME/.venvs/h1-lerobot}/bin/python"
DEST="${XR_H1_ROOT:-$HOME/xr-h1-lerobot}"
DEST_SET=0
[[ -n "${XR_H1_ROOT:-}" ]] && DEST_SET=1
TAG=""
LOCAL=0
NO_SERVICE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag) TAG="${2:?缺少标签}"; shift 2 ;;
    --dest) DEST="${2:?缺少目录}"; DEST_SET=1; shift 2 ;;
    --local) LOCAL=1; shift ;;
    --no-service) NO_SERVICE=1; shift ;;
    -h|--help)
      echo '用法：install.sh [--tag TAG] [--dest DIR] [--local] [--no-service]'
      echo '默认安装最新正式版本；已有安装原目录升级，先停服，保留数据配置，失败回滚。'
      echo '--no-service：安装后不配置或启动服务；共享环境更新前仍会停已有服务。'
      exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done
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
  if [[ -z "$TAG" ]]; then
    curl -fsSL --retry 3 -o "$tmp/latest.json" "https://api.github.com/repos/$REPO/releases/latest"
    TAG="$("$PY" -c 'import json,sys;v=json.load(open(sys.argv[1]));assert not v["draft"] and not v["prerelease"];print(v["tag_name"])' "$tmp/latest.json")"
  fi
  base="https://github.com/$REPO/releases/download"
  curl -fL --retry 3 -o "$tmp/install_release.py" "$base/$INSTALLER_VERSION/install_release.py"
  curl -fsSL --retry 3 -o "$tmp/engine-sums" "$base/$INSTALLER_VERSION/SHA256SUMS"
  curl -fL --retry 3 -o "$tmp/$ASSET" "$base/$TAG/$ASSET"
  curl -fsSL --retry 3 -o "$tmp/package-sums" "$base/$TAG/SHA256SUMS"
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
