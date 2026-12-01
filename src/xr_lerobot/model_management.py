"""Local model bundle deletion and reference checks."""
import json
import shutil

from .core import safe_id
from .dataset_management import TERMINAL


def delete_model(p, mid, body, actor):
    mid = safe_id(mid)
    if body.get("confirm") is not True or body.get("model_id") != mid:
        raise ValueError("请确认要删除的模型版本")
    models = p.var / "models"
    deleting = p.var / "model-deleting"
    folder = models / mid
    pending = deleting / mid
    with p.lock:
        if any(path.is_symlink() for path in (models, deleting, folder, pending)):
            raise ValueError("模型目录不能是符号链接")
        if folder.exists():
            current = p.db.get("installation", "current") or {}
            if mid == current.get("model_id"):
                raise ValueError("此模型是整机当前安装版本，请先切换安装版本")
            if mid == current.get("previous_model_id"):
                raise ValueError("此模型仍用于整机回滚，暂不能删除")
            for job in p.db.all("job"):
                if job.get("deleted_at"):
                    continue
                spec = job.get("spec") or {}
                referenced = (
                    (job["kind"] == "training" and mid in (job["id"], spec.get("resume_model_id")))
                    or (job["kind"] in ("inference", "follow-control") and spec.get("model_id") == mid)
                    or (job['kind'] == 'official-policy' and spec.get('policy', {}).get('model_id') == mid)
                    or (job["kind"] in ("transfer", "receive") and spec.get("kind") == "model"
                        and spec.get("episode_id") == mid)
                )
                if referenced and job["state"] not in TERMINAL:
                    raise ValueError("训练、推理、运行或传输任务仍在使用此模型")
            for upload in p.db.all("upload"):
                meta = upload.get("manifest") or {}
                if meta.get("kind") == "model" and meta.get("episode_id") == mid and upload["state"] not in ("READY", "FAILED"):
                    raise ValueError("此模型的接收尚未完成")
            manifest = folder / "manifest.json"
            if manifest.is_symlink():
                raise ValueError("模型清单不能是符号链接")
            model = json.loads(manifest.read_text())
            if model.get("episode_id") != mid or model.get("kind", "model") != "model":
                raise ValueError("模型清单与所选版本不一致")
            if pending.exists():
                raise ValueError("同名模型仍有待清理文件")
            deleting.mkdir(exist_ok=True)
            folder.rename(pending)
        elif not pending.exists():
            return {"model_id": mid, "deleted": True}
        _finish_delete(p, pending, actor)
        return {"model_id": mid, "deleted": True}


def _finish_delete(p, pending, actor):
    safe_id(pending.name)
    if pending.parent.is_symlink() or pending.is_symlink() or not pending.is_dir():
        raise ValueError("待清理模型目录无效")
    shutil.rmtree(pending)
    p.db.event({"type": "model_deleted", "model_id": pending.name, "actor": actor})


def recover_model_deletions(p):
    """Only resume model bundles already moved out of the active directory."""
    deleting = p.var / "model-deleting"
    if deleting.is_symlink() or not deleting.is_dir():
        return
    with p.lock:
        for pending in deleting.iterdir():
            try:
                _finish_delete(p, pending, "recovery")
            except (OSError, ValueError) as exc:
                p.db.event({"type": "model_cleanup_failed", "model_id": pending.name, "error": str(exc)})
