#!/usr/bin/env bash
# 官方 H1 环境装好之后，安装 xr-h1-lerobot 到同一个 Python。
# 不新建虚拟环境，不升级 torch、torchvision、lerobot。
set -euo pipefail

REPO="xr-esp-private/xr-h1-lerobot"
ASSET="xr-h1-lerobot-trainer.tar.gz"
DEST="${XR_H1_ROOT:-$HOME/xr-h1-lerobot}"
PY="${H1_LEROBOT_VENV:-$HOME/.venvs/h1-lerobot}/bin/python"
TAG=""
NO_SERVICE=0
LOCAL=0
DEST_SET=0

usage() {
  cat <<'EOF'
用法：install.sh [--tag <标签>] [--dest <目录>] [--local] [--no-service]

先完成官方安装（存在 ~/.venvs/h1-lerobot，或已 source ~/h1_env.sh）。
默认下载 GitHub 上最新正式 Release 的安装包，解到 ~/xr-h1-lerobot，装进官方环境并启动用户服务。
测试预发行版须下载对应标签的 install.sh，并传 --tag 指定该版本。
安装服务时一并配置网页 USB 绑定，按提示输入一次本机 sudo 密码即可。

  --tag v1.2.3   安装指定标签，不写则用最新正式 Release
  --dest DIR     解压目录，默认 ~/xr-h1-lerobot
  --local        安装脚本所在的这份源码，不再下载
  --no-service   只安装包，不写 systemd、不启动
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag) TAG="${2:?缺少标签}"; shift 2 ;;
    --dest) DEST="${2:?缺少目录}"; DEST_SET=1; shift 2 ;;
    --local) LOCAL=1; shift ;;
    --no-service) NO_SERVICE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数：$1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ ! -x "$PY" ]]; then
  echo "未找到官方环境：$PY" >&2
  echo "请先完成官方安装并 source ~/h1_env.sh" >&2
  exit 1
fi

versions() {
  "$PY" -c 'import importlib.metadata as m; print(m.version("torch"), m.version("torchvision"), m.version("lerobot"))'
}

BEFORE="$(versions)"
echo "安装前：$BEFORE"

if [[ "$LOCAL" -eq 1 ]]; then
  if [[ "$DEST_SET" -eq 0 && -f "${BASH_SOURCE[0]:-}" ]]; then
    DEST="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  fi
  if [[ ! -f "$DEST/tools/setup.py" ]]; then
    echo "找不到 $DEST/tools/setup.py" >&2
    exit 1
  fi
else
  DEST="$(realpath -m -- "$DEST")"
  if [[ -e "$DEST" || -L "$DEST" ]]; then
    echo "目录已存在：$DEST" >&2
    echo "换一个 --dest，或在已解压的目录里执行 install.sh --local" >&2
    exit 1
  fi
  if [[ -n "$TAG" ]]; then
    url="https://github.com/${REPO}/releases/download/${TAG}/${ASSET}"
  else
    url="https://github.com/${REPO}/releases/latest/download/${ASSET}"
  fi
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  curl -fL --retry 3 --retry-delay 2 -o "$tmp/$ASSET" "$url"
  mkdir -p "$tmp/unpacked"
  tar -xzf "$tmp/$ASSET" -C "$tmp/unpacked"
  if [[ ! -d "$tmp/unpacked/xr-h1-lerobot" ]]; then
    echo "安装包里没有 xr-h1-lerobot 目录" >&2
    exit 1
  fi
  mkdir -p "$(dirname "$DEST")"
  # Fail rather than nesting or overwriting if another install created DEST.
  mv -T -n "$tmp/unpacked/xr-h1-lerobot" "$DEST"
  if [[ -e "$tmp/unpacked/xr-h1-lerobot" ]]; then
    echo "目标目录已存在，未覆盖：$DEST" >&2
    exit 1
  fi
fi

"$PY" "$DEST/tools/setup.py" --device auto --skip-ui
AFTER="$(versions)"
echo "安装后：$AFTER"
if [[ "$BEFORE" != "$AFTER" ]]; then
  echo "torch、torchvision 或 lerobot 的版本变了，官方环境已被改动。" >&2
  exit 1
fi

if [[ "$NO_SERVICE" -eq 0 ]]; then
  "$PY" "$DEST/tools/service.py" install
  echo "服务已启动。网页端口 8092。示教臂 USB 会断开，请在页面上按只查询重新连接。"
else
  echo "包已装进 $PY。需要启动时在 $DEST 执行：python tools/service.py install"
fi
