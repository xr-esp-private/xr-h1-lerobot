#!/usr/bin/env bash
# Install the PaliGemma tokenizer cache from the xr-h1-lerobot release.
# Layout matches ~/.cache/huggingface/hub on the teaching PC: blobs plus snapshot symlinks.
set -euo pipefail

REPO="xr-esp-private/xr-h1-lerobot"
TAG="v0.2.6"
ASSET="paligemma_tokenizer_cache.tar.gz"
SHA256="5ab7c795f0da13b8cb37d060e6d8a8c093bc74cc647d5351e8e3c88e9a492ea5"
MODEL="models--google--paligemma-3b-pt-224"
REV="35e4f46485b4d07967e7e9935bc3786aad50687c"
TOKENIZER_LINK="../../blobs/ef6773c135b77b834de1d13c75a4c98ab7a3684ffd602d1831e1f1bf5467c563"
DEST="${HOME}/.cache/huggingface/hub"
LOCAL=""
DIRECT=0
PROXY=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dest) DEST="${2:?缺少目录}"; shift 2 ;;
    --tag) TAG="${2:?缺少标签}"; shift 2 ;;
    --local) LOCAL="${2:?缺少压缩包}"; shift 2 ;;
    --direct) DIRECT=1; shift ;;
    --github-proxy) PROXY="${2:?缺少镜像地址}"; shift 2 ;;
    -h|--help)
      cat <<'EOF'
用法：install_paligemma_tokenizer.sh [--dest DIR] [--tag TAG] [--local FILE] [--direct | --github-proxy URL]

从 GitHub Release 下载 paligemma_tokenizer_cache.tar.gz，校验后解到
~/.cache/huggingface/hub。只写入 models--google--paligemma-3b-pt-224，不删除其他模型缓存。
默认标签 v0.2.6。直连失败时依次尝试 GHFast 和 GH-Proxy。
EOF
      exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

[[ "$DIRECT" -eq 0 || -z "$PROXY" ]] || { echo '--direct 不能与 --github-proxy 同用' >&2; exit 2; }
[[ -n "$DEST" && "$DEST" != "/" ]] || { echo "拒绝安装到空目录或根目录" >&2; exit 2; }
if [[ -n "$PROXY" ]]; then
  case "$PROXY" in
    https://*) ;;
    *) echo '镜像必须是 HTTPS 地址' >&2; exit 2 ;;
  esac
fi
if [[ -n "$TAG" ]]; then
  [[ "$TAG" =~ ^[A-Za-z0-9][A-Za-z0-9._+-]{0,127}$ ]] || { echo "无效版本标签：$TAG" >&2; exit 2; }
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
archive="$tmp/$ASSET"

if [[ -n "$LOCAL" ]]; then
  [[ -f "$LOCAL" ]] || { echo "找不到压缩包：$LOCAL" >&2; exit 1; }
  cp -a "$LOCAL" "$archive"
else
  url="https://github.com/${REPO}/releases/download/${TAG}/${ASSET}"
  if [[ "$DIRECT" -eq 1 ]]; then
    prefixes=("")
  elif [[ -n "$PROXY" ]]; then
    prefixes=("" "${PROXY%/}/")
  else
    prefixes=("" "https://ghfast.top/" "https://gh-proxy.org/")
  fi
  downloaded=0
  for prefix in "${prefixes[@]}"; do
    if [[ -z "$prefix" ]]; then
      echo "从 GitHub 直连下载 ${ASSET}…"
    else
      echo "从 ${prefix} 下载 ${ASSET}…"
    fi
    if curl -fL --proto '=https' --proto-redir '=https' --connect-timeout 8 --retry 2 --max-time 180 \
        -o "$archive" "${prefix}${url}"; then
      downloaded=1
      break
    fi
    rm -f "$archive"
    echo "该通道失败，尝试下一条。" >&2
  done
  [[ "$downloaded" -eq 1 ]] || { echo "tokenizer 压缩包下载失败。" >&2; exit 1; }
fi

got="$(sha256sum "$archive" | awk 'NR==1 {print $1}')"
[[ "$got" == "$SHA256" ]] || { echo "SHA256 不符：期望 ${SHA256}，实际 ${got}" >&2; exit 1; }

while IFS= read -r name; do
  [[ -n "$name" ]] || continue
  case "$name" in
    "$MODEL"|"$MODEL"/*) ;;
    *) echo "压缩包含意外路径：$name" >&2; exit 1 ;;
  esac
  case "$name" in
    /*|*../*|../*|..) echo "拒绝路径：$name" >&2; exit 1 ;;
  esac
done < <(tar -tzf "$archive")

mkdir -p "$DEST"
tar -xzf "$archive" -C "$DEST" --no-same-owner

root="$DEST/$MODEL"
ref="$(tr -d '[:space:]' < "$root/refs/main")"
[[ "$ref" == "$REV" ]] || { echo "refs/main 不是 ${REV}" >&2; exit 1; }
tok="$root/snapshots/$REV/tokenizer.json"
[[ -L "$tok" && "$(readlink "$tok")" == "$TOKENIZER_LINK" && -s "$tok" ]] || {
  echo "tokenizer.json 未按 blobs 符号链接放好：$tok" >&2
  exit 1
}
for name in config.json special_tokens_map.json tokenizer_config.json added_tokens.json; do
  [[ -L "$root/snapshots/$REV/$name" && -f "$root/snapshots/$REV/$name" ]] || {
    echo "缺少快照文件：$name" >&2
    exit 1
  }
done

echo "已安装 PaliGemma tokenizer：$root"
resolved="${HUGGINGFACE_HUB_CACHE:-}"
if [[ -z "$resolved" && -n "${HF_HOME:-}" ]]; then
  resolved="${HF_HOME}/hub"
fi
if [[ -n "$resolved" && "$resolved" != "$DEST" ]]; then
  echo "当前终端的 Hugging Face 缓存是 ${resolved}，与本次安装目录不同。推理时若设置了 HF_HOME 或 HUGGINGFACE_HUB_CACHE，请改到 ${DEST}，或用 --dest 安装到那个目录。" >&2
fi
echo "推理前执行：export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1"
