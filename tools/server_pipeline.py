#!/usr/bin/env python3
"""rsync 完成后的服务器端流水线:核对60片段 -> 导出LeRobot训练集 -> 取训练推荐 -> 启动ACT训练。

用法: python3 tools/server_pipeline.py [--server http://192.168.3.27:8092]
"""
import argparse
import json
import sys
import time
from pathlib import Path

import httpx

IDS_FILE = Path(__file__).resolve().parents[1] / "var/tmp/raw-push-ids.txt"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://192.168.3.27:8092")
    args = ap.parse_args()
    ids = IDS_FILE.read_text().split()
    c = httpx.Client(base_url=args.server, timeout=30)

    # 1. 核对 60 个片段全部在服务器上且为原始采集
    have = {x.get("episode_id") or x.get("id") for x in (lambda d: d if isinstance(d, list) else d.get("datasets", []))(c.get("/api/v1/datasets").json())}
    missing = [i for i in ids if i not in have]
    if missing:
        sys.exit(f"服务器缺 {len(missing)} 个片段: {missing[:3]}... 先等 rsync 完成")
    print(f"[1/4] 60/60 片段就位")

    # 2. 导出为单个 LeRobot 训练集
    r = c.post("/api/v1/dataset-exports", json={"dataset_ids": ids, "downsample": "640x480"})
    if r.status_code >= 400:
        sys.exit(f"导出创建失败 {r.status_code}: {r.text[:300]}")
    export_job = r.json()["id"]
    print(f"[2/4] 导出任务 {export_job} 启动(校验+打包60片段,需数分钟)...")
    export_id = wait_job(c, export_job)
    print(f"      导出完成 -> 训练集 {export_id}")

    # 3. 训练参数推荐(按数据体量+GPU显存)
    adv = c.get(f"/api/v1/datasets/{export_id}/training-advice").json()
    if not adv.get("available"):
        sys.exit(f"无推荐: {adv.get('reason')}")
    for line in adv.get("reasons", []):
        print(f"      · {line}")
    steps, batch = adv["steps"], adv["batch_size"]

    # 4. 启动 ACT 训练
    r = c.post("/api/v1/training-jobs", json={"dataset_id": export_id, "preset": "act", "steps": steps, "batch_size": batch})
    if r.status_code >= 400:
        sys.exit(f"训练创建失败 {r.status_code}: {r.text[:300]}")
    train_job = r.json()["id"]
    print(f"[4/4] 训练任务 {train_job} 启动: preset=act steps={steps} batch={batch}")
    j = wait_job(c, train_job, running_ok=True, timeout=180)
    print(f"      状态: {j['state']}")
    print(f"完成。训练集={export_id} 训练任务={train_job}")
    print(f"进度查看: {args.server} Web UI 或 GET /api/v1/jobs/{train_job}")


def wait_job(c, jid, running_ok=False, timeout=3600):
    start = time.time()
    while time.time() - start < timeout:
        j = c.get(f"/api/v1/jobs/{jid}").json()
        if j["state"] == "SUCCEEDED":
            return j.get("dataset_id") or jid if not running_ok else j
        if j["state"] in ("FAILED", "CANCELLED"):
            sys.exit(f"任务 {jid} {j['state']}: {str(j.get('error'))[:300]}")
        if running_ok and j["state"] == "RUNNING":
            return j
        time.sleep(5)
    sys.exit(f"任务 {jid} 超时")


if __name__ == "__main__":
    main()
