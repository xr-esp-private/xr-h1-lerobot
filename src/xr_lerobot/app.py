from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field

from .core import CHUNK, VERSION, Platform, atomic_json, safe_file, safe_id, utc, validate_manifest
from .wired_teleop import direct_enabled


class Training(BaseModel):
    dataset_id: str
    preset: str = "act-smoke"
    steps: int = Field(default=5, ge=1, le=100000)
    batch_size: int = Field(default=2, ge=1, le=8)
    resume_model_id: str | None = None


class Inference(BaseModel):
    model_id: str
    task: str = Field(min_length=1, max_length=500)


def create_app(p: Platform, discovery=True):
    from .upgrade import UpgradeAdmission, blockers as upgrade_blockers, release_info
    service_instance = secrets.token_hex(16)
    release = release_info(p.root)
    wired_only = True

    @asynccontextmanager
    async def lifespan(app):
        p.recover()
        if getattr(p,'handheld_capture',None):p.handheld_capture.start_threads()
        # 采集端ROS相机worker预热:订阅默认关闭(零CPU),首个录制片段
        # 无需等待worker冷启动(2026-10-17:冷启动曾把会话begin拖超时)。
        if getattr(p,"follow_execution",None) or wired_only:
            def execution_watchdog():
                while not p.closing.wait(.05):
                    try:
                        for name in ('follow_execution','wired_execution'):
                            engine=getattr(p,name,None)
                            if engine:engine.poll()
                        feed=getattr(p,'camera_feed',None)
                        if feed:feed.expire_observation()
                    except Exception as exc:p.db.event({'type':'follow_watchdog_error','error':str(exc)[:200]})
            threading.Thread(target=execution_watchdog,daemon=True,name="follow-execution-watchdog").start()
        p.ros_transport.start()
        yield
        p.closing.set()
        if getattr(p,'handheld_capture',None):await asyncio.to_thread(p.handheld_capture.close)
        for stop in p.stops.values():
            stop.set()
        from .official_workflow import shutdown_sessions
        await asyncio.to_thread(shutdown_sessions, p)
        for proc in list(p.processes.values()):
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
        if getattr(p,"follow_execution",None):
            await asyncio.to_thread(p.follow_execution.close)
        if getattr(p,'observation_driver',None):
            await asyncio.to_thread(p.observation_driver.close)
        wired=getattr(p,'wired_execution',None)
        if wired:
            await asyncio.to_thread(wired.close)
        wired_camera=getattr(p,'wired_camera_feed',None)
        if wired_camera:
            await asyncio.to_thread(wired_camera.close)
        await asyncio.to_thread(p.ros_transport.close)
        feed = getattr(p, "camera_feed", None)
        if feed:
            await asyncio.to_thread(feed.close)
        if getattr(p, "leader", None):
            await asyncio.to_thread(p.leader.disconnect, closing=True)

    app = FastAPI(title="XR H1 具身智能", version=VERSION, lifespan=lifespan)
    app.state.platform = p
    admission_lock = os.environ.get("XR_LEROBOT_MAINTENANCE_LOCK")
    if admission_lock:
        app.add_middleware(UpgradeAdmission, path=admission_lock)
    from .ros_transport import RosTransport
    p.ros_transport=RosTransport(p)

    @app.exception_handler(ValueError)
    async def invalid(request, error):
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.exception_handler(FileNotFoundError)
    async def missing(request, error):
        return JSONResponse(status_code=404, content={"detail": "文件或数据不存在"})

    def auth(request: Request):
        server = request.scope.get("server")
        if request.scope["scheme"] != "http" or not server or server[1] != p.config["port"]:
            raise HTTPException(401, "请通过示教机网页接口访问")
        return {"role": "admin", "id": "admin"}

    def admin(who=Depends(auth)):
        if who["role"] != "admin":
            raise HTTPException(403, "需要本机管理员")
        return who


    from .leader_api import register as register_leader
    register_leader(app, p, admin)
    from .follow_execution_api import register as register_execution
    register_execution(app,p,admin)
    from .handheld_capture import register as register_handheld_capture
    register_handheld_capture(app,p,admin)
    from .wired_teleop_api import register as register_wired
    register_wired(app,p,admin)
    from .exporting import register as register_exports
    register_exports(app,p,admin)

    @app.get("/api/v1/identity")
    def identity():
        return p.identity()


    @app.get("/api/v1/health")
    def health():
        return {"ok": True, **p.identity(), **release, "service_instance": service_instance,
                "source_root": str(Path(__file__).resolve().parents[2])}

    @app.get("/api/v1/service/upgrade-readiness", dependencies=[Depends(admin)])
    def upgrade_readiness(request: Request):
        if not request.client or not ipaddress.ip_address(request.client.host).is_loopback:
            raise HTTPException(403, "仅供本机安装器使用")
        reasons = upgrade_blockers(p)
        return {"ready": not reasons, "blockers": reasons,
                "interlock": bool(admission_lock), "service_instance": service_instance}

    @app.post("/api/v1/service/restart", dependencies=[Depends(admin)])
    def service_restart(request: Request):
        if (request.headers.get("X-XR-Service-Intent") != "restart" or
                request.headers.get("Sec-Fetch-Site") not in (None, "same-origin")):
            raise HTTPException(403, "重启请求须从当前设备页面确认")
        with p.lock:
            if getattr(p,"guarded_home_request",None):
                raise HTTPException(409,"请先停止规划回 HOME 并确认整机已停止")
            if getattr(p,"service_restart_pending",False):
                return {"restarting": True, "back_in": "约3~5秒"}
            p.service_restart_pending=True
        # 界面"重启本服务"按钮:受控退出交由 systemd Restart=on-failure 3秒拉回
        # (trainer用户单元/collector系统单元同样适用;应用自身无systemctl权限,
        # 先应答再退出,给浏览器留出收包时间)。
        import os as _os, threading as _th
        _th.Timer(0.8, lambda: _os._exit(1)).start()
        return {"restarting": True, "back_in": "约3~5秒"}

    @app.get("/api/v1/capabilities", dependencies=[Depends(auth)])
    def capabilities():
        ready_file = p.var / "ml-status.json"
        ml = json.loads(ready_file.read_text()) if ready_file.exists() else {"ready": False, "state": "installing"}
        disk = shutil.disk_usage(p.var)
        from .official_training import capabilities as official_ml_capabilities
        return {**p.identity(), "wired_only":wired_only, 'official_ml': official_ml_capabilities(p), "ros_teleop":p.ros_transport.status(), "collect": True, "train": ml.get("ready", False) and ml.get("training_ready",True),
            "leader": True, "leader_execution": False, "leader_homing": True, "leader_motion_scope": "saved-zero-only", "follow_simulation": not wired_only, "follow_rehearsal": not wired_only, "follow_execution": p.config.get("allow_hardware_execution") is True, "motion": False, "motion_validation": "pending", "direct_driver_api": False, "inference_auto_execute": False, "ml": ml, "storage": {"free": disk.free, "total": disk.total},
            "capture_fps_max": 5, "capture_limit": "现有相机缓存上限约 6.7Hz，录制限定 1–5Hz；缓存接收时间，非传感器采样时间"}


    @app.get("/api/v1/datasets", dependencies=[Depends(auth)])
    def datasets():
        from .dataset_management import list_datasets
        return list_datasets(p)

    @app.get("/api/v1/datasets/{did}", dependencies=[Depends(auth)])
    def dataset(did: str):
        from .dataset_management import metadata
        return metadata(p, safe_id(did))

    @app.post("/api/v1/datasets/{did}/archive-prepare", dependencies=[Depends(auth)])
    def dataset_archive_prepare(did: str):
        # 2026-10-31 用户定稿:稳定断点续传——先在采集端把数据集打包成磁盘tar
        # (排除预览mp4),archive改FileResponse原生支持HTTP Range,接收端按
        # 字节偏移分块下载+断线重连续传+整包sha256校验。
        import tarfile, hashlib as _h
        folder = p.var / "datasets" / safe_id(did)
        manifest = json.loads((folder / "manifest.json").read_text())
        excluded = {f["path"] for f in manifest["files"] if f["path"].endswith(".mp4")}
        tmp = p.var / "tmp"; tmp.mkdir(exist_ok=True)
        tar_path = tmp / (safe_id(did) + ".tar")
        h = _h.sha256(); size = 0
        with open(tar_path, "wb") as out:
            with tarfile.open(fileobj=out, mode="w", format=tarfile.GNU_FORMAT) as tar:
                for entry in manifest["files"]:
                    if entry["path"] in excluded:continue
                    path = safe_file(folder, entry["path"])
                    if path.is_file():tar.add(path, arcname=entry["path"], recursive=False)
                tar.add(folder / "manifest.json", arcname="manifest.json", recursive=False)
            out.flush()
        with open(tar_path, "rb") as f:
            for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
                h.update(block); size += len(block)
        return {"size": size, "sha256": h.hexdigest(), "excluded": sorted(excluded)}

    @app.get("/api/v1/datasets/{did}/archive", dependencies=[Depends(auth)])
    def dataset_archive(did: str):
        folder = p.var / "datasets" / safe_id(did)
        tar_path = p.var / "tmp" / (safe_id(did) + ".tar")
        if not tar_path.is_file():
            raise HTTPException(409, "请先调用 archive-prepare 打包")
        manifest = json.loads((folder / "manifest.json").read_text())
        excluded = {f["path"] for f in manifest["files"] if f["path"].endswith(".mp4")}
        return FileResponse(tar_path, media_type="application/x-tar",
            headers={"X-Archive-Excluded": ",".join(sorted(excluded))})

    @app.post("/api/v1/datasets/batch-archive-prepare", dependencies=[Depends(auth)])
    def datasets_batch_archive_prepare(body: dict):
        # 2026-10-31 用户定稿:批量取回=整机后台打包全部选中数据集为单一tar,
        # 立即返回key,打包进度经status轮询(大包在ARM上打包需数分钟,不能
        # 让一次HTTP挂到底)。
        import uuid as _u
        ids = body.get("episode_ids")
        if not isinstance(ids, list) or not ids or len(ids) > 200:
            raise ValueError("episode_ids 需为1..200个数据集ID列表")
        key = _u.uuid4().hex[:16]
        status_path = p.var / "tmp" / f"batch-{key}.json"
        def pack():
            import tarfile, hashlib as _h, threading
            atomic_json(status_path, {"state": "packing"})
            tmp = p.var / "tmp"; tmp.mkdir(exist_ok=True)
            tar_path = tmp / f"batch-{key}.tar"
            class _Hashing:
                def __init__(self, raw):self._raw=raw;self.h=_h.sha256();self.size=0
                def write(self, data):self.h.update(data);self.size+=len(data);return self._raw.write(data)
                def flush(self):self._raw.flush()
                def tell(self):return self.size
            datasets = []
            try:
                with open(tar_path, "wb") as raw:
                    out = _Hashing(raw)
                    with tarfile.open(fileobj=out, mode="w", format=tarfile.GNU_FORMAT) as tar:
                        for did in ids:
                            safe_id(did)
                            try:
                                folder = p.var / "datasets" / safe_id(did)
                                manifest = json.loads((folder / "manifest.json").read_text())
                                excluded = {f["path"] for f in manifest["files"] if f["path"].endswith(".mp4")}
                                for entry in manifest["files"]:
                                    if entry["path"] in excluded: continue
                                    path = safe_file(folder, entry["path"])
                                    if path.is_file():
                                        tar.add(path, arcname=f"{safe_id(did)}/{entry['path']}", recursive=False)
                                tar.add(folder / "manifest.json", arcname=f"{safe_id(did)}/manifest.json", recursive=False)
                                datasets.append({"episode_id": did, "files": len(manifest["files"]) - len(excluded)})
                            except Exception as exc:
                                datasets.append({"episode_id": did, "files": 0, "skipped": str(exc)[:120]})
                        if not any(d.get("files") for d in datasets):
                            raise ValueError("所有选中数据集都无法打包（清单缺失或已删除）")
                atomic_json(status_path, {"state": "ready", "size": out.size, "sha256": out.h.hexdigest(), "datasets": datasets})
            except Exception as exc:
                tar_path.unlink(missing_ok=True)
                atomic_json(status_path, {"state": "failed", "error": str(exc)[:200]})
        import threading
        threading.Thread(target=pack, daemon=True, name=f"batch-pack-{key}").start()
        return {"key": key, "count": len(ids)}

    @app.get("/api/v1/datasets/batch-archive-status/{key}", dependencies=[Depends(auth)])
    def datasets_batch_archive_status(key: str):
        status_path = p.var / "tmp" / f"batch-{safe_id(key)}.json"
        if not status_path.is_file():
            raise HTTPException(404, "打包不存在或已清理")
        return json.loads(status_path.read_text())


    @app.get("/api/v1/datasets/batch-archive/{key}", dependencies=[Depends(auth)])
    def datasets_batch_archive(key: str):
        tar_path = p.var / "tmp" / f"batch-{safe_id(key)}.tar"
        if not tar_path.is_file():
            raise HTTPException(404, "打包不存在或已清理")
        return FileResponse(tar_path, media_type="application/x-tar")

    @app.post("/api/v1/datasets/batch-archive-cleanup/{key}", dependencies=[Depends(auth)])
    def datasets_batch_archive_cleanup(key: str):
        (p.var / "tmp" / f"batch-{safe_id(key)}.tar").unlink(missing_ok=True)
        return {"cleaned": True}

    @app.post("/api/v1/datasets/{did}/archive-cleanup", dependencies=[Depends(auth)])
    def dataset_archive_cleanup(did: str):
        tar_path = p.var / "tmp" / (safe_id(did) + ".tar")
        tar_path.unlink(missing_ok=True)
        return {"cleaned": True}

    @app.get("/api/v1/datasets/{did}/files/{name:path}", dependencies=[Depends(auth)])
    def media(did: str, name: str):
        folder = p.var / "datasets" / safe_id(did)
        manifest = json.loads((folder / "manifest.json").read_text())
        if name not in {f["path"] for f in manifest["files"]}:
            raise HTTPException(404)
        return FileResponse(safe_file(folder, name))


    @app.get("/api/v1/dataset-trash", dependencies=[Depends(admin)])
    def dataset_trash():
        from .dataset_management import trash_list
        return trash_list(p)

    @app.get("/api/v1/datasets/{did}/deletion-check", dependencies=[Depends(admin)])
    def deletion_check(did: str):
        from .dataset_management import summary
        with p.lock:
            return summary(p, safe_id(did))

    @app.post("/api/v1/datasets/{did}/trash")
    def trash_dataset(did: str, body: dict, who=Depends(admin)):
        from .dataset_management import move_to_trash
        return move_to_trash(p, did, body, who["id"])

    @app.post("/api/v1/datasets/{did}/restore")
    def restore_dataset(did: str, body: dict, who=Depends(admin)):
        from .dataset_management import restore
        return restore(p, did, body, who["id"])

    @app.post("/api/v1/datasets/{did}/purge")
    def purge_dataset(did: str, body: dict, who=Depends(admin)):
        from .dataset_management import purge
        return purge(p, did, body, who["id"])

    @app.post("/api/v1/datasets/{did}/delete-permanently")
    def delete_dataset_permanently(did: str, body: dict, who=Depends(admin)):
        from .dataset_management import delete_permanently
        return delete_permanently(p, did, body, who["id"])




    @app.get("/api/v1/jobs", dependencies=[Depends(auth)])
    def jobs():
        return [j for j in p.db.all("job") if not j.get("deleted_at")]

    @app.get("/api/v1/jobs/{jid}", dependencies=[Depends(auth)])
    def job(jid: str):
        result = p.db.get("job", jid)
        if not result or result.get("deleted_at"):
            raise HTTPException(404)
        return result

    @app.post("/api/v1/jobs/{jid}/cancel", dependencies=[Depends(admin)])
    def cancel(jid: str):
        job = p.db.get("job", jid)
        if not job or job["state"] in ("SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"):
            raise ValueError("任务已结束或不存在")
        if job and job["kind"] == "transfer" and job["state"] in ("WAITING_RECEIVER", "PULLING", "RETRYABLE"):
            if jid in p.stops:
                p.stops[jid].set()
            return p.update_job(jid, state="CANCELLED")
        if jid not in p.stops:
            raise ValueError("任务已结束或中断")
        p.stops[jid].set()
        return {"cancelling": True}

    @app.post("/api/v1/jobs/{jid}/retry", dependencies=[Depends(admin)])
    def retry(jid: str):
        with p.lock:
            prior = p.db.get("job", jid)
            if not prior or prior.get("deleted_at") or prior["state"] not in ("FAILED", "RETRYABLE", "CANCELLED", "INTERRUPTED"):
                raise ValueError("该任务不可重试")
            if wired_only and prior["kind"] in ("receive","transfer"):
                raise ValueError("有线直连的数据中心只使用本机数据和文件导入")
            if prior["kind"] == "dataset-export":
                from .exporting import export
                from .job_management import cleanup
                new, _ = p.new_job("dataset-export", prior["spec"])
                p.launch(new, lambda j: export(p, j))
                cleanup(p, jid, {"confirm": True, "job_id": jid}, "retry", record=True)
                return new
            raise ValueError("此类历史任务不支持重试，请重新创建本机任务")

    @app.post("/api/v1/jobs/{jid}/clear-log")
    def clear_log(jid: str, body: dict, who=Depends(admin)):
        from .job_management import cleanup
        return cleanup(p, jid, body, who["id"])

    @app.post("/api/v1/jobs/{jid}/delete")
    def delete_job(jid: str, body: dict, who=Depends(admin)):
        from .job_management import cleanup
        return cleanup(p, jid, body, who["id"], record=True)

    @app.get("/api/v1/jobs/{jid}/log-stream", dependencies=[Depends(auth)])
    async def log_stream(jid: str, request: Request, last_event_id: str = Header("")):
        from .job_management import get_job
        from .log_stream import stream
        get_job(p, jid)
        from .job_management import job_folder
        if (job_folder(p, jid) / "output.log").is_symlink():
            raise ValueError("日志不能是符号链接")
        return StreamingResponse(stream(p, jid, request.is_disconnected, last_event_id),
            media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/v1/jobs/{jid}/log", dependencies=[Depends(auth)])
    def log(jid: str):
        from .job_management import get_job
        get_job(p, jid)
        path = p.var / "jobs" / safe_id(jid) / "output.log"
        return {"text": path.read_text(errors="replace")[-50000:] if path.exists() else ""}

    @app.get("/api/v1/jobs/{jid}/metrics", dependencies=[Depends(auth)])
    def metrics(jid: str):
        from .job_management import get_job
        get_job(p, jid)
        folder = p.var / "jobs" / safe_id(jid)
        values = []
        if (folder / "output.log").exists():
            for line in (folder / "output.log").read_text(errors="replace").splitlines():
                try:
                    item = json.loads(line)
                    if isinstance(item, dict) and "loss" in item:
                        values.append(item)
                except ValueError:
                    pass
        return values[-1000:]

    @app.get("/api/v1/events", dependencies=[Depends(auth)])
    async def events(request: Request, after: int = 0):
        async def stream():
            cursor = after
            while not await request.is_disconnected():
                rows = p.db.events(cursor)
                for event_id, item in rows:
                    cursor = event_id
                    yield f"id: {event_id}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
                if not rows:
                    yield ": heartbeat\n\n"
                await asyncio.sleep(1)
        return StreamingResponse(stream(), media_type="text/event-stream")


    from .training import create_sample, train, infer, continuation_source

    @app.post("/api/v1/datasets/sample", dependencies=[Depends(admin)])
    def sample(body: dict | None = None, x_idempotency_key: str | None = Header(None)):
        spec = body or {}
        if spec.get("preset", "act-smoke") not in ("act-smoke", "smolvla"):
            raise ValueError("未知样例类型")
        job, new = p.new_job("sample", spec, x_idempotency_key)
        if new:
            p.launch(job, lambda j: create_sample(p, j))
        return job

    @app.get("/api/v1/datasets/{did}/training-advice", dependencies=[Depends(auth)])
    def dataset_training_advice(did: str):
        from .training import advice
        return advice(p, safe_id(did))

    @app.post("/api/v1/training-jobs", dependencies=[Depends(admin)])
    def training(body: Training, x_idempotency_key: str | None = Header(None)):
        if body.preset not in ("act-smoke", "act", "smolvla"):
            raise ValueError("未知训练预设")
        folder = p.var / "datasets" / safe_id(body.dataset_id)
        data = json.loads((folder / "manifest.json").read_text())
        if data.get('engine') == 'onero-official-0.6.1':
            from .official_training import admission
            admission(p, body.model_dump(), data)
        if data["category"] != "trainable":
            raise ValueError("缺少有效动作标签，不能训练")
        if data.get("source_kind")=="h1-follow":
            raise ValueError("原始示教片段请先在示教页合并导出 LeRobot 训练集")
        with p.lock:
            if not (folder / "manifest.json").is_file():
                raise ValueError("数据已删除或移入回收站")
            from .official_workflow import reject_official_owner
            reject_official_owner(p)
            continuation_source(p, body.model_dump(), data)
            job, new = p.new_job("training", body.model_dump(), x_idempotency_key)
            if new:
                if any(j["kind"] in ("training", "inference", "follow-control") and j["id"] != job["id"] and j["state"] in ("QUEUED", "RUNNING", "VALIDATING") for j in p.db.all("job")):
                    p.update_job(job["id"], state="FAILED", error="训练设备已有任务")
                    raise ValueError("训练设备已有训练任务")
                p.launch(job, lambda j: train(p, j))
            return job

    @app.post("/api/v1/inference-jobs", dependencies=[Depends(admin)])
    def inference(body: Inference, x_idempotency_key: str | None = Header(None)):
        model = p.var / "models" / safe_id(body.model_id)
        with p.lock:
            from .official_workflow import reject_official_owner
            reject_official_owner(p)
            manifest = json.loads((model / "manifest.json").read_text())
            if manifest.get("policy") not in ('act','act-smoke','smolvla'):
                raise ValueError("请选择已训练的 ACT 或 SmolVLA 模型")
            job, new = p.new_job("inference", body.model_dump(), x_idempotency_key)
            if new:
                if any(j["kind"] in ("training", "inference", "follow-control") and j["id"] != job["id"] and j["state"] in ("QUEUED", "RUNNING", "VALIDATING") for j in p.db.all("job")):
                    p.update_job(job["id"], state="FAILED", error="训练设备已有任务")
                    raise ValueError("训练设备已有训练/推理任务")
                p.launch(job, lambda j: infer(p, j))
            return job


    @app.get("/api/v1/models", dependencies=[Depends(auth)])
    def models():
        with p.lock:
            return [json.loads(f.read_text()) for f in (p.var / "models").glob("*/manifest.json")]

    @app.post("/api/v1/models/{mid}/delete")
    def delete_model_version(mid: str, body: dict, who=Depends(admin)):
        from .model_management import delete_model
        return delete_model(p, mid, body, who["id"])

    @app.post("/api/v1/models/{mid}/environment", dependencies=[Depends(admin)])
    def register_model_environment(mid: str, body: dict):
        """2026-11-03 用户要求:旧模型补登记采集作业环境(升降/头部),登记后
        策略运行前自动body-restore。新模型由训练封存自动携带,无需此接口。"""
        folder = p.var / "models" / safe_id(mid)
        path = folder / "manifest.json"
        with p.lock:
            if not path.is_file():
                raise HTTPException(404)
            if body.get("confirm") is not True:
                raise ValueError("需要确认登记采集环境")
            manifest = json.loads(path.read_text())
            if manifest.get("kind") != "model":
                raise ValueError("不是模型包")
            # 增量合并:单独补登记轨迹(或升降/头部)不清掉已登记的其他字段
            environment = dict(manifest.get("environment") or {})
            lift = body.get("lift_position_m")
            if isinstance(lift, (int, float)) and not isinstance(lift, bool) and 0.0 <= float(lift) <= 2.5:
                environment["lift_position_m"] = float(lift)
            head = body.get("head")
            if isinstance(head, dict) and any(isinstance(head.get(k), (int, float)) for k in ("pitch_deg", "yaw_deg")):
                environment["head"] = {k: float(head[k]) for k in ("pitch_deg", "yaw_deg") if isinstance(head.get(k), (int, float))}
            position = body.get("position_rad")
            if isinstance(position, list) and len(position) == 14 and all(isinstance(v, (int, float)) for v in position):
                environment["position_rad"] = [float(v) for v in position]
            trajectory = body.get("return_trajectory")
            if isinstance(trajectory, dict):
                # 整机侧作业轨迹(途经点):与robot-return-safe同构 {left/right:{positions[[7]],times[]}}
                if set(trajectory) != {"left", "right"} or any(
                    not isinstance(trajectory[s], dict)
                    or not isinstance(trajectory[s].get("positions"), list)
                    or not isinstance(trajectory[s].get("times"), list)
                    or len(trajectory[s]["positions"]) != len(trajectory[s]["times"])
                    or len(trajectory[s]["times"]) < 2
                    or any(not isinstance(r, list) or len(r) != 7 for r in trajectory[s]["positions"])
                    for s in ("left", "right")):
                    raise ValueError("作业轨迹需要双侧各≥2个途经点且每点7关节")
                environment["return_trajectory"] = trajectory
            if not any(k in environment for k in ("lift_position_m", "head")):
                raise ValueError("至少登记升降高度或头部角度之一")
            manifest["environment"] = environment
            manifest["environment_registered_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            atomic_json(path, manifest)
            p.db.event({"type": "model_environment_registered", "model_id": mid, "actor": "admin"})
            return {"model_id": mid, "environment": environment}


    @app.get("/api/v1/settings", dependencies=[Depends(admin)])
    def settings():
        return {"config": p.config, "paths": {"root": str(p.root), "data": str(p.var)}, "motion": False}


    static = p.root / "frontend/dist"
    if static.exists():
        class WebFiles(StaticFiles):
            async def get_response(self, path, scope):
                response = await super().get_response(path, scope)
                if response.status_code == 200 and (path.endswith((".html", ".htm")) or path in ("", "/")):
                    response.headers["Cache-Control"] = "no-cache"  # SPA shell must revalidate; hashed assets stay cacheable.
                return response
        app.mount("/", WebFiles(directory=static, html=True), name="web")
    return app
