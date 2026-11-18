"""Local dataset lifecycle. Same-filesystem rename preserves recoverability."""
import hashlib
import json
import shutil
from pathlib import Path

from .core import atomic_json, safe_file, safe_id, utc

TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"}


def manifest_hash(manifest):
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()


def _legacy_inventory(payload):
    entries = []
    for item in sorted(payload.rglob('*')):
        if item == payload / 'manifest.json' or (item.is_dir() and not item.is_symlink()): continue
        stat = item.lstat()
        entries.append({'path':str(item.relative_to(payload)), 'size':stat.st_size,
            'mtime_ns':stat.st_mtime_ns, 'mode':stat.st_mode})
    return entries


def metadata(p, did):
    """Use the storage key for management URLs; never rewrite a legacy manifest."""
    manifest = json.loads((folder(p, did) / 'manifest.json').read_text())
    if not isinstance(manifest.get('files'), list):
        inventory = _legacy_inventory(folder(p, did))
        manifest = {**manifest, 'storage_bytes':sum(e['size'] for e in inventory), 'storage_files':len(inventory)}
    if manifest.get('episode_id') != did:
        return {**manifest, 'stored_episode_id': manifest.get('episode_id'), 'episode_id': did}
    return manifest


def list_datasets(p):
    with p.lock:
        return [metadata(p, f.parent.name) for f in sorted((p.var / 'datasets').glob('*/manifest.json'))]


def folder(p, did, trash=False):
    base = p.var / ("trash" if trash else "datasets")
    if base.is_symlink() or not base.resolve().is_relative_to(p.var.resolve()):
        raise ValueError("数据根目录不能是符号链接或越界路径")
    base.mkdir(exist_ok=True, mode=0o700)
    path = base / safe_id(did)
    if path.is_symlink() or not path.resolve().is_relative_to(base.resolve()):
        raise ValueError("数据目录不能是符号链接或越界路径")
    if trash:
        path = path / "dataset"
        if path.is_symlink() or not path.resolve().is_relative_to(base.resolve()):
            raise ValueError("回收站目录不能是符号链接或越界路径")
    return path


def deleted(p, did):
    # Filesystem is authoritative across a crash between rename and DB update.
    return folder(p, did, True).exists() or (p.db.get("dataset_lifecycle", did) or {}).get("state") in ("PURGING", "PURGED")


def blockers(p, did):
    with p.lock:
        result = []
        for j in p.db.all("job"):
            if j.get("deleted_at"):
                continue
            spec = j.get("spec", {})
            related = did in spec.get("dataset_ids", []) or spec.get("dataset_id") == did or (spec.get("episode_id") == did and spec.get("kind", "dataset") == "dataset") or (j["kind"] in ("sample", "collection", "leader-recording", "follow-recording", "dataset-export") and j["id"] == did)
            if j["kind"] == "inference":
                model = p.var / "models" / safe_id(spec["model_id"]) / "manifest.json"
                related = model.exists() and json.loads(model.read_text()).get("dataset_id") == did
            if related and j["state"] not in TERMINAL:
                result.append({"kind": "job", "id": j["id"], "state": j["state"], "reason": "活动或待续传任务正在使用数据"})
        for u in p.db.all("upload"):
            m = u.get("manifest", {})
            if m.get("episode_id") == did and m.get("kind", "dataset") == "dataset" and u["state"] not in ("READY", "FAILED"):
                result.append({"kind": "upload", "id": u["id"], "reason": "上传尚未结束"})
        for f in (p.var / "models").glob("*/manifest.json"):
            m = json.loads(f.read_text())
            if m.get("dataset_id") == did:
                result.append({"kind": "model", "id": m["episode_id"], "reason": "模型仍关联此数据；当前离线推理需要源数据集"})
        return result


def summary(p, did, trash=False):
    payload = folder(p, did, trash)
    record_file = payload.parent / "record.json"
    record = json.loads(record_file.read_text()) if trash and record_file.exists() else {}
    manifest_file = payload / "manifest.json"
    if manifest_file.exists():
        manifest = json.loads(manifest_file.read_text())
    elif trash and record.get("manifest"):
        manifest = record["manifest"]
    else:
        raise FileNotFoundError(did)
    legacy = not isinstance(manifest.get('files'), list)
    inventory = None
    if legacy:
        # Recovery-era manifests may omit files entirely. Bind confirmation to
        # actual directory entries without following links or changing the data.
        inventory = record.get('legacy_inventory') if record.get('state') == 'PURGING' else None
        if inventory is None:
            inventory = _legacy_inventory(payload)
    entries = inventory if legacy else manifest['files']
    version = manifest_hash({'manifest':manifest, 'inventory':inventory}) if legacy else manifest_hash(manifest)
    dependencies = blockers(p, did)
    stored_id = manifest.get('episode_id')
    if isinstance(stored_id, str) and stored_id != did:
        dependencies += [b for b in blockers(p, stored_id) if b not in dependencies]
    return {"episode_id": did, "task": manifest.get("task", did), "manifest_hash": version,
        "bytes": sum(f["size"] for f in entries), "files": len(entries),
        **({'legacy_inventory':inventory} if legacy else {}),
        "blockers": dependencies, "deleted_at": record.get("deleted_at"),
        "state": "PURGING" if record.get("state") == "PURGING" else "TRASHED" if trash else "ACTIVE",
        "manifest": manifest}


def trash_list(p):
    with p.lock:
        base = p.var / "trash"
        if base.is_symlink():
            raise ValueError("数据根目录不能是符号链接")
        if not base.exists():
            return []
        return [summary(p, f.name, True) for f in sorted(base.iterdir())
            if f.is_dir() and ((f / "dataset").exists() or ((f / "record.json").exists() and json.loads((f / "record.json").read_text()).get("state") == "PURGING"))]


def check_request(info, body):
    if body.get("confirm") is not True or body.get("manifest_hash") != info["manifest_hash"]:
        raise ValueError("请重新核对数据并确认操作；数据版本已变化或未确认")
    if info["blockers"]:
        raise ValueError("数据正在使用，不能删除：" + "；".join(b["reason"] + " / " + b["id"][:12] for b in info["blockers"]))


def move_to_trash(p, did, body, actor, permanent=False):
    safe_id(did)
    with p.lock:
        source, target = folder(p, did), folder(p, did, True)
        if not source.exists() and target.exists():
            info = summary(p, did, True)
            check_request(info, body)
            return {**info, "already_deleted": True}
        info = summary(p, did)
        check_request(info, body)
        if target.exists():
            raise ValueError("此 ID 已有回收记录，不能覆盖")
        target.parent.mkdir(mode=0o700, exist_ok=True)
        state = "PURGING" if permanent else "TRASHED"
        record = {**info, "state": state, "deleted_at": utc(), "actor": actor}
        atomic_json(target.parent / "record.json", record)
        source.rename(target)
        p.db.put("dataset_lifecycle", did, {"state": state, "manifest_hash": info["manifest_hash"]})
        p.db.event({"type": "dataset_delete_started" if permanent else "dataset_trashed", "episode_id": did, "actor": actor})
        return {**info, "state": state}


def restore(p, did, body, actor):
    safe_id(did)
    with p.lock:
        source, target = folder(p, did, True), folder(p, did)
        if not source.exists() and target.exists():
            info = summary(p, did)
            if body.get("confirm") is not True or body.get("manifest_hash") != info["manifest_hash"]:
                raise ValueError("恢复需要匹配数据版本并确认")
            record = source.parent / "record.json"
            if record.exists() and json.loads(record.read_text()).get("state") == "PURGING":
                raise ValueError("永久清理已开始，不能恢复")
            if (p.db.get("dataset_lifecycle", did) or {}).get("state") != "ACTIVE" and not record.exists():
                raise ValueError("此数据不在回收站")
            p.db.put("dataset_lifecycle", did, {"state": "ACTIVE", "manifest_hash": info["manifest_hash"]})
            record.unlink(missing_ok=True)
            if source.parent.exists():
                source.parent.rmdir()
            return {**info, "already_restored": True}
        info = summary(p, did, True)
        if body.get("confirm") is not True or body.get("manifest_hash") != info["manifest_hash"]:
            raise ValueError("恢复需要匹配数据版本并确认")
        if info["state"] == "PURGING":
            raise ValueError("永久清理已开始，不能恢复不完整数据")
        if target.exists():
            raise ValueError("同 ID 数据已存在，恢复不会覆盖")
        if not (source / "manifest.json").exists():
            raise ValueError("回收数据不完整，不能恢复")
        source.rename(target)
        # Persist ACTIVE before removing metadata: a repeat restore stays idempotent.
        p.db.put("dataset_lifecycle", did, {"state": "ACTIVE", "manifest_hash": info["manifest_hash"]})
        (source.parent / "record.json").unlink(missing_ok=True)
        source.parent.rmdir()
        p.db.event({"type": "dataset_restored", "episode_id": did, "actor": actor})
        return {**info, "state": "ACTIVE"}


def purge(p, did, body, actor):
    safe_id(did)
    with p.lock:
        source = folder(p, did, True)
        active = folder(p, did)
        prior = p.db.get("dataset_lifecycle", did) or {}
        if prior.get("state") == "PURGED" and not active.exists() and not source.exists():
            if body.get("confirm") is not True or body.get("episode_id") != did or body.get("manifest_hash") != prior.get("manifest_hash"):
                raise ValueError("永久删除需要完整 ID、版本和确认")
            if not source.exists() and source.parent.exists():
                (source.parent / "record.json").unlink(missing_ok=True)
                source.parent.rmdir()
            return {"episode_id": did, "state": "PURGED", "already_purged": True}
        info = summary(p, did, True)
        check_request(info, body)
        if body.get("episode_id") != did:
            raise ValueError("请输入完整数据 ID 确认永久删除")
        if active.exists():
            if source.exists() or info["state"] != "PURGING":
                raise ValueError("正式数据与回收记录冲突，无法继续永久删除")
            active_info = summary(p, did)
            check_request(active_info, body)
            active.rename(source)
        record = {**info, "state": "PURGING", "actor": actor}
        atomic_json(source.parent / "record.json", record)
        p.db.put("dataset_lifecycle", did, {"state": "PURGING", "manifest_hash": info["manifest_hash"]})
        if source.exists():
            shutil.rmtree(source)
        if active.exists() or source.exists():
            raise ValueError("数据目录仍存在，永久删除未完成")
        # Keep a DB tombstone so retries/uploads cannot resurrect a deleted ID.
        p.db.put("dataset_lifecycle", did, {"state": "PURGED", "manifest_hash": info["manifest_hash"]})
        (source.parent / "record.json").unlink(missing_ok=True)
        source.parent.rmdir()
        p.db.event({"type": "dataset_purged", "episode_id": did, "actor": actor, "bytes": info["bytes"]})
        return {"episode_id": did, "state": "PURGED", "bytes_removed": info["bytes"]}


def delete_permanently(p, did, body, actor):
    """Skip recoverable trash; interrupted cleanup remains PURGING for retry."""
    safe_id(did)
    with p.lock:
        if body.get("confirm") is not True or body.get("episode_id") != did:
            raise ValueError("完全删除需要完整 ID 和确认")
        source = folder(p, did)
        if source.exists():
            pending = folder(p, did, True)
            # Resume a crash after writing the intent but before the rename.
            record = pending.parent / "record.json"
            if not (record.exists() and json.loads(record.read_text()).get("state") == "PURGING"):
                move_to_trash(p, did, body, actor, permanent=True)
        return purge(p, did, body, actor)
