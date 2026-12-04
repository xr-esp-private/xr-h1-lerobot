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
import ssl
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field

from .core import CHUNK, VERSION, Platform, atomic_json, safe_file, safe_id, utc, validate_manifest
from .wired_teleop import direct_enabled


class Collection(BaseModel):
    task: str = Field(min_length=1, max_length=500)
    cameras: list[str] = Field(default=["left"], min_length=1, max_length=3)
    fps: float = Field(default=5, ge=1, le=5)
    duration_s: float = Field(default=30, ge=1, le=3600)


class Transfer(BaseModel):
    episode_id: str
    target_device_id: str
    kind: str = "dataset"


class Training(BaseModel):
    dataset_id: str
    preset: str = "act-smoke"
    steps: int = Field(default=5, ge=1, le=100000)
    batch_size: int = Field(default=2, ge=1, le=8)
    resume_model_id: str | None = None


class Inference(BaseModel):
    model_id: str
    task: str = Field(min_length=1, max_length=500)


def endpoint(url, peer=False):
    parsed = urlparse(url)
    try:
        address = ipaddress.IPv4Address(parsed.hostname)
    except Exception:
        raise ValueError("需要设备 IPv4 地址")
    allowed = (("https", 8094),) if peer else (("http", 8092), ("https", 8094))
    if (parsed.scheme, parsed.port) not in allowed or not address.is_private or address.is_loopback or parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("需要局域网网页 HTTP 8092 或设备通道 HTTPS 8094 地址")
    return f"{parsed.scheme}://{address}:{parsed.port}"


def certificate_fingerprint(cert):
    return x509.load_pem_x509_certificate(cert.encode()).fingerprint(hashes.SHA256()).hex()


def create_app(p: Platform, discovery=True):
    from .upgrade import UpgradeAdmission, blockers as upgrade_blockers, release_info
    service_instance = secrets.token_hex(16)
    release = release_info(p.root)
    wired_only = direct_enabled(p)

    @asynccontextmanager
    async def lifespan(app):
        p.recover()
        if getattr(p,'handheld_capture',None):p.handheld_capture.start_threads()
        # 采集端ROS相机worker预热:订阅默认关闭(零CPU),首个录制片段
        # 无需等待worker冷启动(2026-10-17:冷启动曾把会话begin拖超时)。
        if p.config["role"] == "collector" and p.config.get("camera_ros_feed") is True:
            def _warm_feed():
                try:
                    from .camera_feed import ensure as _ensure_feed
                    _ensure_feed(p)
                except Exception:
                    pass
            threading.Thread(target=_warm_feed, daemon=True).start()
        if getattr(p,"follow_receiver",None):
            def follow_watchdog():
                while not p.closing.wait(.05):
                    p.follow_receiver.expire()
            threading.Thread(target=follow_watchdog,daemon=True,name="follow-simulation-watchdog").start()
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
        if discovery and not wired_only:
            from .discovery import Discovery
            p.discovery = Discovery(p)
            await asyncio.to_thread(p.discovery.start)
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
        if p.discovery:
            await asyncio.to_thread(p.discovery.close)

    app = FastAPI(title="XR H1 具身智能", version=VERSION, lifespan=lifespan)
    app.state.platform = p
    legacy = APIRouter()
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
        # The LAN web listener opens directly. Device traffic stays token-authenticated
        # on the separate TLS listener; Host/forwarded headers cannot select access.
        server = request.scope.get("server")
        if request.scope["scheme"] == "http" and server and server[1] == p.config["port"]:
            return {"role": "admin", "id": "admin"}
        if wired_only:
            raise HTTPException(401, "请通过示教端本机网页接口访问")
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        for peer in p.db.all("peer"):
            if secrets.compare_digest(peer["incoming_token"], token):
                with p.lock:
                    latest = p.db.get("peer", peer["device_id"])
                    latest.update(incoming_seen=time.time(), last_seen=time.time())
                    p.db.put("peer", peer["device_id"], latest)
                return {"role": peer["role"], "id": peer["device_id"]}
        raise HTTPException(401, "需要已配对的设备令牌")

    def admin(who=Depends(auth)):
        if who["role"] != "admin":
            raise HTTPException(403, "需要本机管理员")
        return who

    def collector(who=Depends(auth)):
        if p.config["role"] != "collector" or who["role"] not in ("admin", "trainer"):
            raise HTTPException(403, "此操作仅采集端可用")
        return who

    def installation_reader(who=Depends(auth)):
        if who['role']=='admin' or (p.config['role']=='collector' and who['role']=='trainer'):
            return who
        raise HTTPException(403,'仅本机管理员或已配对训练端可读取安装状态')

    def trainer(who=Depends(auth)):
        if p.config["role"] != "trainer" or who["role"] != "admin":
            raise HTTPException(403, "此操作仅训练端管理员可用")
        return who

    if not wired_only:
        from .collector import record
        from .transfers import commit_upload, create_upload, put_chunk, send
        from .official_api import register as register_official
        register_official(app, p, admin)
        from .follow_api import register as register_follow
        register_follow(app, p, collector, trainer)
        from .teleop_link import register as register_teleop_link
        register_teleop_link(app,p,collector,trainer)

    from .leader_api import register as register_leader
    register_leader(app, p, trainer)
    from .follow_execution_api import register as register_execution
    register_execution(app,p,collector,trainer)
    from .handheld_capture import register as register_handheld_capture
    register_handheld_capture(app,p,trainer)
    from .wired_teleop_api import register as register_wired
    register_wired(app,p,trainer)
    from .exporting import register as register_exports
    register_exports(app,p,trainer)

    @app.get("/api/v1/identity")
    def identity():
        return p.identity()

    @legacy.get("/api/v1/bootstrap")
    def bootstrap():
        return {**p.identity(), "cert": p.cert.read_text()}

    @app.get("/api/v1/health")
    def health():
        return {"ok": True, **p.identity(), **release, "service_instance": service_instance,
                "discovery_error": p.discovery.error if p.discovery else None}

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
        return {**p.identity(), "wired_only":wired_only, 'official_ml': official_ml_capabilities(p), "ros_teleop":p.ros_transport.status(), "collect": p.config["role"] == "collector", "train": p.config["role"] == "trainer" and ml.get("ready", False) and ml.get("training_ready",True),
            "leader": p.config["role"] == "trainer", "leader_execution": False, "leader_homing": p.config["role"] == "trainer", "leader_motion_scope": "saved-zero-only", "follow_simulation": not wired_only, "follow_rehearsal": not wired_only, "follow_execution": p.config.get("allow_hardware_execution") is True, "motion": False, "motion_validation": "pending", "direct_driver_api": p.config["role"] == "collector", "inference_auto_execute": False, "ml": ml, "storage": {"free": disk.free, "total": disk.total},
            "capture_fps_max": 5, "capture_limit": "现有相机缓存上限约 6.7Hz，录制限定 1–5Hz；缓存接收时间，非传感器采样时间"}

    @legacy.post("/api/v1/pairing-code", dependencies=[Depends(admin)])
    def pairing_code():
        with p.lock:
            p.pair_code = {"code": p.fingerprint[:16] + "-" + secrets.token_hex(8), "expires": time.time() + 300}
            return p.pair_code

    @legacy.post("/api/v1/pairings/accept")
    def accept(body: dict):
        with p.lock:
            if not p.pair_code or p.pair_code["expires"] < time.time() or not secrets.compare_digest(str(body.get("code", "")), p.pair_code["code"]):
                raise HTTPException(403, "配对码错误或过期")
            remote = body["identity"]
            token_in = body.get("incoming_token", "")
            if not isinstance(token_in, str) or not 32 <= len(token_in) <= 200:
                raise ValueError("配对令牌长度错误")
            if remote["role"] not in ("collector", "trainer") or remote["device_id"] == p.device_id or remote.get("protocol") != 1:
                raise ValueError("角色/身份/协议错误")
            remote["url"] = endpoint(remote["url"])
            remote["peer_url"] = endpoint(remote["peer_url"], peer=True)
            if certificate_fingerprint(body["cert"]) != remote["fingerprint"]:
                raise ValueError("证书身份错误")
            token = secrets.token_urlsafe(32)
            p.db.put("peer", remote["device_id"], {**remote, "cert": body["cert"], "incoming_token": token,
                "outgoing_token": token_in, "last_seen": time.time(), "verified": True})
            p.pair_code = None
            return {**p.identity(), "cert": p.cert.read_text(), "incoming_token": token}

    @legacy.post("/api/v1/pairings", dependencies=[Depends(admin)])
    def pair(body: dict):
        url = endpoint(body["url"])
        code = str(body["code"])
        # Bootstrap certificate is authenticated by fingerprint in the out-of-band code.
        with httpx.Client(verify=False, timeout=10, trust_env=False) as client:
            response = client.get(url + "/api/v1/bootstrap")
            response.raise_for_status()
            remote = response.json()
        if not secrets.compare_digest(certificate_fingerprint(remote["cert"])[:16], code.split("-")[0]):
            raise ValueError("配对码与远端证书不匹配")
        context = ssl.create_default_context(cadata=remote["cert"])
        context.check_hostname = False
        incoming = secrets.token_urlsafe(32)
        # The reachable bootstrap address can differ from an older peer's
        # advertised address after it has changed networks.
        address = urlparse(url).hostname
        peer_url = f"https://{address}:8094"
        local = p.identity()
        if not p.host_is_real:
            # UDP connect only selects the local route. It does not send a datagram.
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
                    route.connect((address, 8094))
                    local_host = route.getsockname()[0]
            except OSError as exc:
                raise ValueError("未找到通往目标设备的本机局域网地址") from exc
            local["url"] = endpoint(f"http://{local_host}:8092")
            local["peer_url"] = endpoint(f"https://{local_host}:8094", peer=True)
        with httpx.Client(verify=context, timeout=10, trust_env=False) as client:
            response = client.post(peer_url + "/api/v1/pairings/accept", json={"code": code, "identity": local, "cert": p.cert.read_text(), "incoming_token": incoming})
            response.raise_for_status()
            accepted = response.json()
        if accepted["device_id"] != remote["device_id"] or accepted["fingerprint"] != remote["fingerprint"]:
            raise ValueError("配对身份变化")
        now = time.time()
        with p.lock:
            p.db.put("peer", remote["device_id"], {**remote, "url": f"http://{address}:8092",
                     "peer_url": peer_url, "incoming_token": incoming, "outgoing_token": accepted["incoming_token"],
                     "last_seen": now, "address_verified_at": now, "verified": True})
        return {"device_id": remote["device_id"], "paired": True}

    @legacy.get("/api/v1/devices", dependencies=[Depends(admin)])
    def devices():
        from .discovery import ADDRESS_TTL, DISCOVERY_TTL
        with p.lock:
            valid_after = p.discovery.address_valid_after if p.discovery else 0
            discovered = p.db.all("discovered")
            peers = p.db.all("peer")
        now = time.time()
        found = {d["device_id"]: {**d, "paired": False, "address_state": "current"}
                 for d in discovered if d.get("discovered_at", 0) >= max(valid_after, now - DISCOVERY_TTL)}
        for peer in peers:
            safe = {k: v for k, v in peer.items() if k not in ("incoming_token", "outgoing_token", "cert", "identity_conflict_at")}
            last_seen = max(peer.get("last_seen", 0), peer.get("incoming_seen", 0))
            age = now - last_seen if last_seen >= valid_after else float("inf")
            address_fresh = peer.get("address_verified_at", 0) >= max(valid_after, now - ADDRESS_TTL)
            found[peer["device_id"]] = {
                **safe, "paired": True, "connection": "online" if age < 15 else "degraded" if age < 30 else "offline",
                "link": "receiver-pull" if peer.get("error") and now - peer.get("incoming_seen", 0) < 15 else "direct",
                "address_state": "current" if address_fresh else "last-known",
                "identity_conflict": peer.get("identity_conflict_at", 0) >= max(valid_after, now - DISCOVERY_TTL),
            }
        return list(found.values())

    @legacy.get("/api/v1/observations", dependencies=[Depends(collector)])
    def observations():
        with httpx.Client(base_url=p.config["console_url"], timeout=5, trust_env=False) as client:
            state = client.get("/api/status")
            state.raise_for_status()
            peripheral = client.get("/api/peripherals")
            peripheral.raise_for_status()
            return {"state": state.json(), "peripherals": peripheral.json()}

    @legacy.get("/api/v1/cameras/{name}", dependencies=[Depends(collector)])
    def camera(name: str,size: str='480x360'):
        if name not in ("left", "right", "head"):
            raise HTTPException(404)
        from .follow_driver import camera_preview
        from fastapi.responses import Response
        sizes={'480x360':(480,360),'640x480':(640,480)}
        if size not in sizes:raise ValueError('预览尺寸仅支持480x360或640x480')
        jpeg,headers=camera_preview(p,name,sizes[size])
        return Response(jpeg,media_type='image/jpeg',headers=headers)

    @legacy.get("/api/v1/cameras/{name}/stream.mjpeg", dependencies=[Depends(collector)])
    async def camera_stream(name: str):
        from .camera_stream import CAMERAS, relay
        if name not in CAMERAS:
            raise HTTPException(404)
        client = httpx.AsyncClient(base_url=p.config.get('console_url','http://127.0.0.1:8088'),
                                   timeout=httpx.Timeout(4), trust_env=False)
        try:
            return await relay(client, f'/api/cameras/{name}/stream.mjpeg', limit_fps=True)
        except httpx.HTTPError as exc:
            raise HTTPException(502, '整机相机控制台连接中断') from exc

    @legacy.post("/api/v1/collections", dependencies=[Depends(collector)])
    def start_collection(body: Collection, x_idempotency_key: str | None = Header(None)):
        if len(set(body.cameras)) != len(body.cameras) or any(c not in ("left", "right", "head") for c in body.cameras):
            raise ValueError("相机配置错误")
        p.free_check()
        with p.lock:
            job, new = p.new_job("collection", body.model_dump(), x_idempotency_key)
            if new:
                if any(j["kind"] == "collection" and j["id"] != job["id"] and j["state"] in ("QUEUED", "RECORDING", "FINALIZING") for j in p.db.all("job")):
                    p.update_job(job["id"], state="FAILED", error="已有录制任务")
                    raise ValueError("已有录制任务")
                p.launch(job, lambda j: record(p, j))
            return job

    @legacy.post("/api/v1/collections/{jid}/stop", dependencies=[Depends(collector)])
    def stop_collection(jid: str):
        job = p.db.get("job", jid)
        if not job or job["kind"] != "collection" or jid not in p.stops:
            raise HTTPException(404)
        p.stops[jid].set()
        return {"stopping": True}

    @legacy.post("/api/v1/collections/{jid}/discard", dependencies=[Depends(collector)])
    def discard_collection(jid: str):
        job = p.db.get("job", jid)
        if not job or job["kind"] != "collection" or job["state"] not in ("QUEUED", "RECORDING"):
            raise ValueError("仅正在录制的集可废弃")
        p.update_job(jid, discard=True)
        p.stops[jid].set()
        return {"discarding": True}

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

    def dataset_manager(who=Depends(auth)):
        if who["role"] != "admin" and not (who["role"] == "trainer" and p.config["role"] == "collector"):
            raise HTTPException(403, "仅本机管理员或已配对训练端可管理采集端数据")
        return who

    @app.get("/api/v1/dataset-trash", dependencies=[Depends(dataset_manager)])
    def dataset_trash():
        from .dataset_management import trash_list
        return trash_list(p)

    @app.get("/api/v1/datasets/{did}/deletion-check", dependencies=[Depends(dataset_manager)])
    def deletion_check(did: str):
        from .dataset_management import summary
        with p.lock:
            return summary(p, safe_id(did))

    @app.post("/api/v1/datasets/{did}/trash")
    def trash_dataset(did: str, body: dict, who=Depends(dataset_manager)):
        from .dataset_management import move_to_trash
        return move_to_trash(p, did, body, who["id"])

    @app.post("/api/v1/datasets/{did}/restore")
    def restore_dataset(did: str, body: dict, who=Depends(dataset_manager)):
        from .dataset_management import restore
        return restore(p, did, body, who["id"])

    @app.post("/api/v1/datasets/{did}/purge")
    def purge_dataset(did: str, body: dict, who=Depends(dataset_manager)):
        from .dataset_management import purge
        return purge(p, did, body, who["id"])

    @app.post("/api/v1/datasets/{did}/delete-permanently")
    def delete_dataset_permanently(did: str, body: dict, who=Depends(dataset_manager)):
        from .dataset_management import delete_permanently
        return delete_permanently(p, did, body, who["id"])

    @legacy.post("/api/v1/transfers")
    def transfer(body: Transfer, x_idempotency_key: str | None = Header(None), who=Depends(auth)):
        if who["role"] != "admin" and not (who["role"] == "trainer" and p.config["role"] == "collector" and body.kind == "dataset" and body.target_device_id == who["id"]):
            raise HTTPException(403, "仅管理员或接收训练端可发起传输")
        safe_id(body.episode_id)
        peer = p.paired(body.target_device_id)
        if body.kind not in ("dataset", "model") or peer["role"] != ("trainer" if body.kind == "dataset" else "collector"):
            raise ValueError("目标设备角色不匹配")
        with p.lock:
            if not (p.var / ("models" if body.kind == "model" else "datasets") / body.episode_id / "manifest.json").exists():
                raise ValueError("源数据未封存或已移入回收站")
            job, new = p.new_job("transfer", body.model_dump(), x_idempotency_key)
            if new:
                p.launch(job, lambda j: send(p, j))
            return job

    @legacy.post("/api/v1/uploads")
    def uploads(body: dict, who=Depends(auth)):
        if who["role"] not in ("admin", "collector", "trainer"):
            raise HTTPException(403)
        if who["role"] != "admin" and who["role"] != ("trainer" if body.get("kind") == "model" else "collector"):
            raise HTTPException(403)
        return create_upload(p, body, who["id"])

    def receiver(who=Depends(auth)):
        if p.config["role"] != "collector" or who["role"] != "trainer":
            raise HTTPException(403, "需要已配对的接收训练端")
        return who

    @legacy.get("/api/v1/pending-transfers")
    def pending_transfers(who=Depends(receiver)):
        from .receiving import pending
        return pending(p, who["id"])

    @legacy.get("/api/v1/rsync-status", dependencies=[Depends(auth)])
    def rsync_status():
        """训练端自检:本机密钥就绪状态(实际连通在每次取回时自动探测)。"""
        key = p.var / "identity" / "rsync_id_ed25519"
        return {"keypair_ready": key.exists() and Path(str(key)+".pub").exists(),
            "hint": "采集端设备管理页点【允许免密传输】后,批量取回自动走rsync通道;未授权自动回退HTTPS,不会失败"}

    @legacy.get("/api/v1/rsync-public-key", dependencies=[Depends(auth)])
    def rsync_public_key():
        """训练端批量取传专用密钥(首次调用生成);授权给整机后rsync免密可用。"""
        import subprocess as _sp
        key = p.var / "identity" / "rsync_id_ed25519"
        if not key.exists():
            _sp.run(["ssh-keygen","-t","ed25519","-N","","-C","xr-batch-pull-"+p.device_id[:8],"-f",str(key)],check=True,capture_output=True)
            key.chmod(0o600)
        return {"public_key": Path(str(key) + ".pub").read_text().strip()}

    @legacy.post("/api/v1/devices/{did}/allow-rsync", dependencies=[Depends(auth)])
    def allow_rsync(did: str, who=Depends(auth)):
        """采集端授权训练端rsync免密:经既有TLS取对方公钥追加authorized_keys
        (幂等)。两类调用者——采集端本机管理员(授权任意did),或已配对训练端
        自助授权(did必须=自身,TLS身份即凭证,只能装自己的钥匙)。"""
        if p.config["role"] != "collector":
            raise HTTPException(403, "仅采集端可授权免密传输")
        if who["role"] == "trainer" and did != who["id"]:
            raise HTTPException(403, "训练端只能授权自己")
        peer = p.paired(did)
        if peer["role"] != "trainer":
            raise ValueError("仅可授权训练端")
        with p.peer_client(peer) as client:
            r = client.get("/api/v1/rsync-public-key")
            r.raise_for_status()
            pub = r.json().get("public_key") or ""
        if "ssh-ed25519 " not in pub:
            raise ValueError("对端公钥无效")
        import pwd as _pwd
        home = Path.home()
        ssh_dir = home / ".ssh"; ssh_dir.mkdir(mode=0o700, exist_ok=True)
        auth_file = ssh_dir / "authorized_keys"
        existing = auth_file.read_text() if auth_file.exists() else ""
        if pub in existing:
            return {"installed": True, "already": True}
        with open(auth_file, "a") as f:
            f.write(("\n" if existing and not existing.endswith("\n") else "") + pub + "\n")
        auth_file.chmod(0o600)
        return {"installed": True, "already": False, "public_key": pub[:40] + "..."}

    @legacy.post("/api/v1/batch-pull", dependencies=[Depends(auth)])
    def batch_pull(body: dict, who=Depends(auth)):
        """2026-10-31 用户定稿:批量取回单任务入口——整机一次打包全部选中,
        单流断点续传拉回+校验拆包。一条receive任务覆盖全部,传输页一个进度条。"""
        if p.config["role"] != "trainer":
            raise HTTPException(403, "仅训练端可批量取回")
        ids = body.get("episode_ids")
        source = body.get("source_device_id")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 200:
            raise ValueError("episode_ids 需为1..200个数据集ID列表")
        peer = p.paired(source)
        if not peer or peer["role"] != "collector":
            raise ValueError("请提供已配对的采集端")
        import subprocess as _sp, urllib.parse as _up
        peer = p.paired(source)
        host = _up.urlparse(peer.get("peer_url") or peer.get("url") or "").hostname or peer.get("url","").split("//")[-1].split(":")[0]
        # 2026-10-31 用户定稿:SSH免密可达→rsync(最快最稳);不可达→HTTPS批量回退,
        # 新设备未授权也不失败。授权入口=设备卡"允许免密传输"。
        ssh_ok = False
        if host:
            try:
                ssh_ok = _sp.run(["ssh","-o","BatchMode=yes","-o","ConnectTimeout=3",
                    f"wlab@{host}","true"],capture_output=True,timeout=6).returncode == 0
            except Exception:
                ssh_ok = False
        if ssh_ok:
            job, _ = p.new_job("receive", {"source_device_id": source, "episode_ids": ids, "mode": "batch-rsync","host":host})
            from .receiving import rsync_pull
            p.launch(job, lambda j: rsync_pull(p, j))
        else:
            job, _ = p.new_job("receive", {"source_device_id": source, "episode_ids": ids, "mode": "batch"})
            from .receiving import batch_receive
            p.launch(job, lambda j: batch_receive(p, j))
        return {"job_id": job["id"], "count": len(ids), "transport": "rsync" if ssh_ok else "https"}

    @legacy.post("/api/v1/transfers/batch")
    def transfer_batch(body: dict, who=Depends(auth)):
        """2026-10-31 用户定稿:批量取回一次调用登记全部任务(逐个POST走代理
        时32个=半分钟起)。逐项复用既有transfer()的全部校验,失败项带原因返回。"""
        if who["role"] != "admin" and not (who["role"] == "trainer" and p.config["role"] == "collector"):
            raise HTTPException(403, "仅管理员或接收训练端可发起传输")
        ids = body.get("episode_ids")
        if not isinstance(ids, list) or not ids or len(ids) > 200:
            raise ValueError("episode_ids 需为1..200个数据集ID列表")
        results = []
        for did in ids:
            try:
                single = transfer(Transfer(episode_id=safe_id(did), target_device_id=body.get("target_device_id"),
                    kind=body.get("kind", "dataset")), body.get("idempotency_key") or f"batch-{uuid.uuid4().hex[:12]}-{safe_id(did)}", who)
                results.append({"episode_id": did, "ok": True, "job": single.get("id")})
            except HTTPException as exc:
                results.append({"episode_id": did, "ok": False, "error": str(exc.detail)[:120]})
            except ValueError as exc:
                results.append({"episode_id": did, "ok": False, "error": str(exc)[:120]})
        return {"created": sum(1 for r in results if r["ok"]), "failed": sum(1 for r in results if not r["ok"]), "results": results}

    @legacy.post("/api/v1/transfers/{jid}/claim")
    def claim_transfer(jid: str, who=Depends(receiver)):
        from .receiving import claim
        return claim(p, safe_id(jid), who["id"])

    @legacy.post("/api/v1/transfers/{jid}/ack")
    def acknowledge_transfer(jid: str, body: dict, who=Depends(receiver)):
        from .receiving import acknowledge
        return acknowledge(p, safe_id(jid), who["id"], body)

    @legacy.put("/api/v1/uploads/{uid}/files/{fid}/chunks/{index}")
    async def chunk(uid: str, fid: int, index: int, request: Request, who=Depends(auth)):
        data = bytearray()
        async for block in request.stream():
            data.extend(block)
            if len(data) > CHUNK:
                raise HTTPException(413, "分块过大")
        return await asyncio.to_thread(put_chunk, p, uid, fid, index, bytes(data), request.headers.get("X-Chunk-SHA256", ""), who["id"])

    @legacy.post("/api/v1/uploads/{uid}/commit")
    def commit(uid: str, who=Depends(auth)):
        return commit_upload(p, uid, who["id"])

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
            if prior["kind"] == "receive":
                # 训练端接收任务续传:按spec.mode分发对应worker,rsync/batch/经典
                # 分块路径各自支持断点(临时文件/Range/分块偏移),进度不归零。
                from .receiving import receive, batch_receive, rsync_pull
                mode = (prior.get("spec") or {}).get("mode")
                worker = rsync_pull if mode == "batch-rsync" else batch_receive if mode == "batch" else receive
                new, _ = p.new_job("receive", prior["spec"])
                p.launch(new, lambda j: worker(p, j))
                # 重试即接管:旧失败记录立即软删,失败历史不再残留可重复点击的入口
                from .job_management import cleanup
                cleanup(p, jid, {"confirm": True, "job_id": jid}, "retry", record=True)
                return new
            if prior["kind"] == "dataset-export":
                from .exporting import export
                new, _ = p.new_job("dataset-export", prior["spec"])
                p.launch(new, lambda j: export(p, j))
                from .job_management import cleanup
                cleanup(p, jid, {"confirm": True, "job_id": jid}, "retry", record=True)
                return new
            if prior["kind"] != "transfer":
                raise ValueError("该任务不可重试")
            spec = prior["spec"]
            source = p.var / ("models" if spec.get("kind") == "model" else "datasets") / safe_id(spec["episode_id"])
            if not (source / "manifest.json").exists():
                raise ValueError("源数据已删除或移入回收站，不能续传")
            new, _ = p.new_job("transfer", spec)
            p.launch(new, lambda j: send(p, j))
            from .job_management import cleanup
            cleanup(p, jid, {"confirm": True, "job_id": jid}, "retry", record=True)
            return new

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

    @legacy.api_route("/api/v1/devices/{did}/proxy/{path:path}", methods=["GET", "POST"], dependencies=[Depends(admin)])
    async def proxy(did: str, path: str, request: Request):
        parts = path.split("/")
        allowed_get = ("datasets", "dataset-trash", "jobs", "capabilities", "observations", "vla/contract", "model-installations", "pending-transfers")
        allowed_post = ("collections", "transfers", "transfers/batch")
        dataset_read = len(parts) >= 2 and parts[0] == "datasets" and (
            len(parts) == 2 or (len(parts) == 3 and parts[2] == "deletion-check") or (len(parts) >= 4 and parts[2] == "files"))
        job_read = len(parts) == 3 and parts[0] == "jobs" and parts[2] in ("log", "metrics")
        lifecycle = len(parts) == 3 and parts[0] == "datasets" and parts[2] in ("trash", "restore", "purge", "delete-permanently")
        allowed_stop = path.startswith("collections/") and path.endswith(("/stop", "/discard")) and len(parts) == 3
        # 示教端单页操作整机：跟随会话内的片段录制启停 + 模型远程安装。
        recording = len(parts) == 3 and parts[0] == "follow-sessions" and parts[2] == "recording"
        session_read = len(parts) == 2 and parts[0] == "follow-sessions"
        camera_read = len(parts) == 2 and parts[0] == "cameras" and parts[1] in ("left", "right", "head")
        camera_stream = (len(parts) == 3 and parts[0] == "cameras"
                         and parts[1] in ("left", "right", "head") and parts[2] == "stream.mjpeg")
        install = parts[0] == "model-installations" and (len(parts) == 1 or (len(parts) == 2 and parts[1] == "rollback"))
        allow_rsync_post = len(parts) == 3 and parts[0] == "devices" and parts[2] == "allow-rsync"
        park = len(parts) == 1 and parts[0] == "robot-park"
        if dataset_read or lifecycle or job_read or recording or session_read or allow_rsync_post:
            safe_id(parts[1])
        if (request.method == "GET" and path not in allowed_get and not dataset_read and not job_read and not session_read and not camera_read and not camera_stream) or (request.method == "POST" and path not in allowed_post and not allowed_stop and not lifecycle and not recording and not install and not park and not allow_rsync_post):
            raise HTTPException(403, "不允许代理该接口")
        if dataset_read and len(parts) >= 4:
            safe_file(p.var / "datasets", "/".join(parts[3:]))
        peer = p.paired(did)
        body = await request.json() if request.method == "POST" else None
        if camera_stream:
            from .camera_stream import relay
            if peer['role'] != 'collector':
                raise HTTPException(403, '相机流仅由采集端提供')
            try:
                return await relay(p.peer_client(peer, timeout=6, async_client=True), '/api/v1/' + path)
            except httpx.HTTPError as exc:
                raise HTTPException(502, '整机相机流连接中断') from exc
        def call():
            client = p.peer_client(peer)
            if camera_read:
                client.timeout = httpx.Timeout(6)
            headers = {"X-Idempotency-Key": request.headers.get("X-Idempotency-Key", secrets.token_hex(12))}
            if "range" in request.headers:
                headers["Range"] = request.headers["range"]
            if request.method == "GET" and dataset_read and len(parts) >= 4:
                # Bounded streaming: preserve seeking and never buffer a full video.
                try:
                    from urllib.parse import quote
                    upstream = client.send(client.build_request("GET", "/api/v1/" + quote(path, safe="/"), headers=headers), stream=True)
                except Exception:
                    client.close()
                    raise
                def cleanup():
                    upstream.close()
                    client.close()
                return StreamingResponse(upstream.iter_raw(), status_code=upstream.status_code,
                    headers={k: v for k, v in upstream.headers.items() if k.lower() in ("content-type", "content-length", "content-range", "accept-ranges", "etag", "last-modified", "content-encoding")},
                    background=BackgroundTask(cleanup))
            with client:
                params={'size':request.query_params.get('size','480x360')} if camera_read else None
                response = client.request(request.method, "/api/v1/" + path, json=body, headers=headers,params=params)
                if camera_read:
                    from fastapi.responses import Response
                    return Response(response.content, status_code=response.status_code,
                        media_type=response.headers.get("content-type", "application/octet-stream"),
                        headers={"Cache-Control": "no-store",**{key:value for key,value in response.headers.items()
                            if key.lower() in ('x-xr-frame-age','x-xr-frame-sequence','x-xr-preview-source')}})
                return JSONResponse(response.json(), status_code=response.status_code)
        # 2026-10-31 现场加固:代理上游中断(如整机服务重启/无线闪断)返回可读
        # JSON错误而非500纯文本——此前前端JSON解析报"Unexpected token 'I'"。
        async def call_safe():
            try:
                return await asyncio.to_thread(call)
            except Exception:
                raise HTTPException(502, "整机连接中断（可能正在重启或无线闪断），请稍候刷新重试")
        return await call_safe()

    from .training import create_sample, train, infer, install_model, continuation_source

    @app.post("/api/v1/datasets/sample", dependencies=[Depends(trainer)])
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

    @app.post("/api/v1/training-jobs", dependencies=[Depends(trainer)])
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

    @app.post("/api/v1/inference-jobs", dependencies=[Depends(trainer)])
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

    def driver_snapshot():
        result = subprocess.run(["/usr/bin/python3", str(p.root / "tools/driver_bridge.py"), "snapshot"],
            capture_output=True, text=True, timeout=8)
        if result.returncode:
            raise ValueError("Driver1 读取失败: " + result.stderr[-600:])
        return json.loads(result.stdout)

    @legacy.get("/api/v1/vla/contract", dependencies=[Depends(collector)])
    def action_contract():
        return driver_snapshot()["contract"]

    @legacy.post("/api/v1/vla/actions", dependencies=[Depends(collector)])
    def direct_actions(body: dict):
        # Explicit per-request execution; training/inference never calls this.
        if body.get("confirm") is not True:
            raise ValueError("真实动作需要 confirm=true")
        mid = safe_id(body["model_id"])
        folder = p.var / "models" / mid
        manifest = json.loads((folder / "manifest.json").read_text())
        if manifest.get('engine') == 'onero-official-0.6.1':
            raise ValueError('官方模型不能交给旧动作映射，请使用官方策略运行入口')
        from .core import digest
        from .action_adapter import move_calls
        for file in manifest["files"]:
            if digest(safe_file(folder, file["path"])) != file["sha256"]:
                raise ValueError("模型哈希错误")
        binding = manifest.get("action_contract")
        if not binding or binding.get("joint_names") != manifest.get("action_schema", {}).get("names"):
            raise ValueError("模型未绑定 H1 逻辑关节动作合同，禁止把样例动作发到真机")
        if p.config.get("allow_hardware_execution") is not True:
            raise ValueError("真机执行尚未启用")
        if getattr(p,"follow_execution",None) and p.follow_execution.live_id:
            raise ValueError("连续跟随正在占用双臂")
        snapshot = driver_snapshot()
        with httpx.Client(timeout=5, trust_env=False) as client:
            response = client.get(p.config["console_url"] + "/api/calibration/commissioning")
            response.raise_for_status()
            efforts = response.json()["commissioning"]["limits"]["rated_effort_limits_nm"]
        request_id = safe_id(body["request_id"])
        # Validate BEFORE passing the request to system Python's D-Bus bridge.
        move_calls(body["actions"], binding, snapshot["contract"], request_id=request_id,
            velocity=body.get("velocity", .0872664626), efforts=efforts, timeout_ms=body.get("timeout_ms", 8000))
        request = {**body, "action_contract": binding, "efforts": efforts}
        result = subprocess.run(["/usr/bin/python3", str(p.root / "tools/driver_bridge.py"), "move"],
            input=json.dumps(request), capture_output=True, text=True, timeout=8)
        if result.returncode:
            raise ValueError("Driver1 拒绝或执行通道失败: " + result.stderr[-600:])
        return json.loads(result.stdout)

    @legacy.post("/api/v1/vla/halt", dependencies=[Depends(collector)])
    def direct_halt(body: dict):
        result = subprocess.run(["/usr/bin/python3", str(p.root / "tools/driver_bridge.py"), "halt"],
            input=json.dumps({"request_id": safe_id(body["request_id"])}), capture_output=True, text=True, timeout=8)
        if result.returncode:
            raise ValueError("Driver1 停止失败: " + result.stderr[-600:])
        return json.loads(result.stdout)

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

    @legacy.post("/api/v1/model-installations", dependencies=[Depends(collector)])
    def installation(body: dict):
        if p.config["role"] != "collector":
            raise ValueError("仅机器人端可安装")
        with p.lock:
            return install_model(p, body)

    @legacy.get("/api/v1/model-installations", dependencies=[Depends(installation_reader)])
    def installations():
        return {"current": p.db.get("installation", "current"), "history": p.db.all("installation-history")}

    @legacy.post("/api/v1/model-installations/rollback", dependencies=[Depends(admin)])
    def rollback():
        if p.config["role"] != "collector":
            raise ValueError("仅采集端可回滚")
        with p.lock:
            prior = p.db.get("installation", "current")
            if not prior or not prior.get("previous_model_id"):
                raise ValueError("没有可回滚的版本")
            return install_model(p, {"model_id": prior["previous_model_id"]})

    @app.get("/api/v1/settings", dependencies=[Depends(admin)])
    def settings():
        return {"config": p.config, "paths": {"root": str(p.root), "data": str(p.var)}, "motion": False}

    if not wired_only:
        app.include_router(legacy)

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
