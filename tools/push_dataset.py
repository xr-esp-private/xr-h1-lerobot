#!/usr/bin/env python3
"""把本机已封存的数据集推送到另一台训练端(跨网段mDNS发现不可用时的直传通道)。

用法:
  python3 tools/push_dataset.py <episode_id> [--to http://192.168.3.27:8092]

复刻 transfers.send() 的上传协议: POST manifest -> PUT 分块(4MiB,断点续传) -> commit。
目标端 8092 明文 HTTP 即 admin 权限(app.py auth),无需配对。
"""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import httpx

CHUNK = 4 * 1024 * 1024
VAR = Path(__file__).resolve().parents[1] / "var"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("episode_id")
    ap.add_argument("--to", default="http://192.168.3.27:8092", help="目标训练端地址")
    args = ap.parse_args()

    source = VAR / "datasets" / args.episode_id
    manifest_path = source / "manifest.json"
    if not manifest_path.exists():
        sys.exit(f"数据集未封存(缺 manifest.json): {source}\n先在本机调用 /api/v1/datasets/{args.episode_id}/archive-prepare")
    manifest = json.loads(manifest_path.read_text())
    total = sum(f["size"] for f in manifest["files"])

    client = httpx.Client(base_url=args.to, timeout=httpx.Timeout(30, write=300))
    r = client.post("/api/v1/uploads", json=manifest)
    if r.status_code >= 400:
        sys.exit(f"创建上传失败 {r.status_code}: {r.text[:300]}")
    upload = r.json()
    if upload["state"] == "READY":
        print(f"[{args.episode_id}] 目标已存在同内容数据集(去重),无需传输")
        return

    uid = upload["id"]
    done = sum(upload["files"].values())
    if done:
        print(f"[{args.episode_id}] 断点续传: 已有 {done}/{total} 字节")
    started = time.time()
    for i, entry in enumerate(manifest["files"]):
        offset = upload["files"].get(str(i), 0)
        path = source / entry["path"]
        if offset >= entry["size"]:
            continue
        with path.open("rb") as f:
            f.seek(offset)
            while block := f.read(CHUNK):
                index = offset // CHUNK
                r = client.put(f"/api/v1/uploads/{uid}/files/{i}/chunks/{index}",
                               content=block, headers={"X-Chunk-SHA256": hashlib.sha256(block).hexdigest()})
                if r.status_code >= 400:
                    sys.exit(f"分块上传失败 {r.status_code}: {r.text[:300]}")
                offset += len(block)
                done += len(block)
                rate = done / max(1e-6, time.time() - started) / 1e6
                print(f"\r{args.episode_id}: {done}/{total} 字节 ({rate:.1f} MB/s)", end="", flush=True)
    print()
    r = client.post(f"/api/v1/uploads/{uid}/commit")
    if r.status_code >= 400:
        sys.exit(f"commit 失败 {r.status_code}: {r.text[:300]}")
    print(f"[{args.episode_id}] 推送完成并已入库: {args.to}")


if __name__ == "__main__":
    main()
