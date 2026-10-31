"""Explicit terminal task cleanup; generated datasets/models are separate bundles."""
import shutil

from .core import safe_id, utc
from .dataset_management import TERMINAL


def get_job(p, jid, include_deleted=False):
    job = p.db.get("job", safe_id(jid))
    if not job or (job.get("deleted_at") and not include_deleted):
        raise FileNotFoundError(jid)
    return job


def job_folder(p, jid):
    base = p.var / "jobs"
    path = base / safe_id(jid)
    if base.is_symlink() or path.is_symlink() or not path.resolve().is_relative_to(p.var.resolve()):
        raise ValueError("任务目录不能是符号链接或越界路径")
    return path


def cleanup(p, jid, body, actor, record=False):
    with p.lock:
        job = get_job(p, jid, include_deleted=True)
        if body.get("confirm") is not True or body.get("job_id") != jid:
            raise ValueError("请确认完整任务 ID")
        if job["kind"] not in ("training", "sample", "inference", "leader-recording", "follow-test", "follow-control", "follow-recording", "dataset-export", "transfer", "receive"):
            raise ValueError("仅支持训练、样例、推理和示教任务清理")
        process = p.processes.get(jid)
        # 传输/接收任务的RETRYABLE=已失败待续传(rsync退出码非0等),属终态可清理
        terminal = job["state"] in TERMINAL or (job["state"] == "RETRYABLE" and job["kind"] in ("transfer", "receive"))
        if not terminal or (process and process.poll() is None):
            raise ValueError("任务仍在运行，请先取消并等待结束")
        folder = job_folder(p, jid)
        log = folder / "output.log"
        if log.is_symlink():
            raise ValueError("日志不能是符号链接")
        if job.get("deleted_at"):
            if record and folder.exists():
                shutil.rmtree(folder)
            job["cleanup_pending"] = False
            p.db.put("job", jid, job)
            p.db.scrub_job_events(jid, True)
            return {"id": jid, "deleted": True}
        if record:
            # Preserve the idempotency key/spec so a retried create cannot rerun it.
            job = {k: v for k, v in job.items() if k not in ("result", "error", "pid")}
            job.update(deleted_at=utc(), cleanup_pending=True)
            p.db.put("job", jid, job)
            if folder.exists():
                shutil.rmtree(folder)
            job["cleanup_pending"] = False
            p.stops.pop(jid, None)
            p.processes.pop(jid, None)
        else:
            log.unlink(missing_ok=True)
            job.pop("error", None)
            job.update(log_cleared_at=utc(), log_generation=job.get("log_generation", 0) + 1)
        p.db.put("job", jid, job)
        p.db.scrub_job_events(jid, record)
        p.db.event({"type": "job_deleted" if record else "job_log_cleared", "job_id": jid, "actor": actor})
        return {"id": jid, "deleted": record, "log_cleared": not record}
