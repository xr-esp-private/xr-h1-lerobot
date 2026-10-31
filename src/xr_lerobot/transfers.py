import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid

from .core import CHUNK, atomic_json, digest, safe_file, safe_id, utc, validate_manifest


def create_upload(p, manifest, owner):
    total = validate_manifest(manifest)
    kind = manifest.get("kind", "dataset")
    if kind not in ("dataset", "model"):
        raise ValueError("未知包类型")
    if kind == "dataset" and p.config["role"] != "trainer":
        raise ValueError("仅训练端接收数据集")
    if kind == "model" and p.config["role"] != "collector":
        raise ValueError("仅采集端接收模型包")
    collection = "models" if kind == "model" else "datasets"
    target = p.var / collection / manifest["episode_id"]
    mh = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    with p.lock:
        from .dataset_management import deleted
        if kind == "dataset" and deleted(p, manifest["episode_id"]):
            raise ValueError("数据 ID 已删除；请先从回收站恢复，或使用新的采集 ID")
        if (target / "manifest.json").exists():
            existing = json.loads((target / "manifest.json").read_text())
            if existing != manifest:
                raise ValueError("相同 ID 内容不同，禁止覆盖")
            return {"state": "READY", "id": None, "episode_id": manifest["episode_id"], "files": {}}
        prior = next((u for u in p.db.all("upload") if u["manifest_hash"] == mh and u["owner"] == owner and u["state"] != "READY"), None)
        if prior:
            return prior
        reserved = sum(u["total"] for u in p.db.all("upload") if u["state"] not in ("READY", "FAILED"))
        p.free_check(total + reserved)
        upload = {"id": uuid.uuid4().hex, "owner": owner, "manifest": manifest, "manifest_hash": mh, "total": total,
            "state": "TRANSFERRING", "files": {str(i): 0 for i in range(len(manifest["files"]))}, "created_at": utc()}
        (p.var / "uploads" / upload["id"]).mkdir()
        for entry in manifest["files"]:
            if entry["size"] == 0:
                empty = safe_file(p.var / "uploads" / upload["id"], entry["path"])
                empty.parent.mkdir(parents=True, exist_ok=True)
                empty.touch()
        p.db.put("upload", upload["id"], upload)
        return upload


def put_chunk(p, uid, fid, index, block, expected, owner):
    if len(block) > CHUNK or hashlib.sha256(block).hexdigest() != expected:
        raise ValueError("分块大小或哈希错误")
    with p.lock:
        upload = p.db.get("upload", safe_id(uid))
        if not upload or upload["owner"] != owner or upload["state"] not in ("TRANSFERRING", "VERIFYING"):
            raise ValueError("上传不存在、身份不符或已结束")
        if fid < 0 or fid >= len(upload["manifest"]["files"]) or index < 0:
            raise ValueError("分块索引非法")
        entry = upload["manifest"]["files"][fid]
        offset = index * CHUNK
        remaining = entry["size"] - offset
        if remaining <= 0 or len(block) != min(CHUNK, remaining):
            raise ValueError("分块长度与声明不同")
        path = safe_file(p.var / "uploads" / uid, entry["path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        written = upload["files"][str(fid)]
        if offset < written:
            with path.open("rb") as f:
                f.seek(offset)
                if f.read(len(block)) != block:
                    raise ValueError("重复分块内容不同")
            return upload
        if offset != written:
            raise ValueError("分块顺序错误")
        p.free_check(len(block))
        with path.open("r+b" if path.exists() else "wb") as f:
            # Recovery: discard bytes written before interrupted DB commit.
            f.truncate(written)
            f.seek(written)
            f.write(block)
            f.flush()
            os.fsync(f.fileno())
        upload["files"][str(fid)] += len(block)
        p.db.put("upload", uid, upload)
        return upload


def commit_upload(p, uid, owner):
    with p.lock:
        upload = p.db.get("upload", safe_id(uid))
        if not upload or upload["owner"] != owner:
            raise ValueError("上传不存在")
        if upload["state"] == "READY":
            return upload
        manifest = upload["manifest"]
        from .dataset_management import deleted
        if manifest.get("kind", "dataset") == "dataset" and deleted(p, manifest["episode_id"]):
            raise ValueError("数据 ID 已删除，拒绝重新入库")
        folder = p.var / "uploads" / uid
        for i, entry in enumerate(manifest["files"]):
            path = safe_file(folder, entry["path"])
            if upload["files"][str(i)] != entry["size"] or not path.exists() or path.stat().st_size != entry["size"] or digest(path) != entry["sha256"]:
                raise ValueError("文件不完整或完整哈希错误")
        # 2026-10-30 现场修正:仅当数据集自带lerobot目录(成品训练集)才强制校验
        # LeRobot结构;原始示教片段(observations.jsonl+frames,无lerobot/)是PC端
        # "取回→质检导出"流程的输入,放行——此前一律按成品校验,原始片段全部被拒
        # ("可训练数据缺少LeRobot结构或来源"),批量取回8连败。
        is_lerobot_set = any(entry["path"] == "lerobot/meta/info.json" for entry in manifest["files"])
        if manifest.get("category") == "trainable" and manifest.get("kind", "dataset") == "dataset" and is_lerobot_set:
            if not (folder / "lerobot/meta/info.json").is_file() or not manifest.get("provenance"):
                raise ValueError("可训练数据缺少 LeRobot 结构或来源")
            info = json.loads((folder / "lerobot/meta/info.json").read_text())
            action = info.get("features", {}).get("action", {})
            if action.get("dtype") != "float32" or not action.get("shape") or not info.get("total_episodes"):
                raise ValueError("可训练数据缺少有效动作结构/episode")
        for entry in manifest["files"]:
            if entry["path"].endswith(".mp4"):
                check = subprocess.run(["ffmpeg", "-v", "error", "-threads", "1", "-i", str(safe_file(folder, entry["path"])), "-frames:v", "1", "-f", "null", "-"], capture_output=True, timeout=30)
                if check.returncode:
                    raise ValueError("视频抽查解码失败")
        atomic_json(folder / "manifest.json", manifest)
        target = p.var / ("models" if manifest.get("kind") == "model" else "datasets") / manifest["episode_id"]
        if target.exists():
            if json.loads((target / "manifest.json").read_text()) != manifest:
                raise ValueError("目标已存在且内容不同")
        else:
            os.replace(folder, target)
        upload["state"] = "READY"
        upload["completed_at"] = utc()
        p.db.put("upload", uid, upload)
        p.db.event({"type": "import", "episode_id": manifest["episode_id"], "kind": manifest.get("kind", "dataset")})
        return upload


def send(p, job):
    jid, spec = job["id"], job["spec"]
    peer = p.paired(spec["target_device_id"])
    kind = spec.get("kind", "dataset")
    source = p.var / ("models" if kind == "model" else "datasets") / safe_id(spec["episode_id"])
    manifest = json.loads((source / "manifest.json").read_text())
    validate_manifest(manifest)
    # 2026-10-31 用户定稿:批量取回要秒级创建——pull模式跳过创建时的全量源
    # 哈希(此前每个数据集在ARM上哈希~数秒,32个=数分钟)。完整性由接收端
    # 双重校验保证(整包sha256+逐文件哈希),源端在prepare时若文件缺失会报错。
    pull_mode = kind == "dataset" and p.config["role"] == "collector"
    if not pull_mode:
        for f in manifest["files"]:
            if digest(safe_file(source, f["path"])) != f["sha256"]:
                raise ValueError("源文件哈希变化")
    if p.stops[jid].is_set():
        p.update_job(jid, state="CANCELLED")
        return
    # Receiver initiates dataset connections: works with the WSL inbound firewall.
    # The source remains authoritative and retains every original file.
    if kind == "dataset" and p.config["role"] == "collector":
        p.update_job(jid, state="WAITING_RECEIVER", transfer_mode="pull", total_bytes=sum(f["size"] for f in manifest["files"]))
        return
    p.update_job(jid, state="TRANSFERRING", total_bytes=sum(f["size"] for f in manifest["files"]))
    with p.peer_client(peer) as client:
        result = client.post("/api/v1/uploads", json=manifest)
        result.raise_for_status()
        upload = result.json()
        if upload["state"] == "READY":
            p.update_job(jid, state="SUCCEEDED", progress=100, deduplicated=True)
            return
        p.update_job(jid, upload_id=upload["id"])
        total = sum(f["size"] for f in manifest["files"])
        done = sum(upload["files"].values())
        for i, entry in enumerate(manifest["files"]):
            offset = upload["files"][str(i)]
            with safe_file(source, entry["path"]).open("rb") as f:
                f.seek(offset)
                while block := f.read(CHUNK):
                    if p.stops[jid].is_set():
                        p.update_job(jid, state="CANCELLED")
                        return
                    response = client.put(f"/api/v1/uploads/{upload['id']}/files/{i}/chunks/{offset // CHUNK}",
                        content=block, headers={"X-Chunk-SHA256": hashlib.sha256(block).hexdigest()})
                    response.raise_for_status()
                    offset += len(block)
                    done += len(block)
                    p.update_job(jid, progress=round(95 * done / max(1, total)), bytes_sent=done, total_bytes=total)
        p.update_job(jid, state="VERIFYING")
        result = client.post(f"/api/v1/uploads/{upload['id']}/commit")
        result.raise_for_status()
    p.update_job(jid, state="SUCCEEDED", progress=100)
