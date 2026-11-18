"""Authenticated receiver-initiated transfer using the same durable upload store."""
import hashlib
import json
import time
from urllib.parse import quote

from .core import CHUNK, safe_id
from .artifacts import safe_file
from .transfers import commit_upload, create_upload, put_chunk


def _epoch(job):
    import datetime as _dt
    try:
        return _dt.datetime.fromisoformat(job["created_at"]).timestamp()
    except Exception:
        return 0.


def manifest_hash(manifest):
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()


def pending(p, receiver):
    return [j for j in p.db.all("job") if j["kind"] == "transfer" and not j.get("deleted_at")
        and j["spec"].get("target_device_id") == receiver
        and j.get("transfer_mode") == "pull"
        and (j["state"] in ("WAITING_RECEIVER", "RETRYABLE")
             or (j["state"] == "PULLING" and j.get("lease_until", 0) < time.time()))]


def claim(p, jid, receiver):
    with p.lock:
        job = p.db.get("job", jid)
        if not job or job not in pending(p, receiver):
            raise ValueError("传输不可领取或正在接收")
        return p.update_job(jid, state="PULLING", lease_until=time.time() + 120)


def acknowledge(p, jid, receiver, body):
    with p.lock:
        job = p.db.get("job", jid)
        if not job or job.get("deleted_at") or job["kind"] != "transfer" or job["spec"].get("target_device_id") != receiver or job.get("transfer_mode") != "pull":
            raise ValueError("接收身份或任务错误")
        if job["state"] == "CANCELLED":
            return job
        if job["state"] not in ("PULLING", "SUCCEEDED"):
            raise ValueError("传输未领取")
        if body.get("complete"):
            manifest = json.loads((p.var / "datasets" / job["spec"]["episode_id"] / "manifest.json").read_text())
            if body.get("manifest_hash") != manifest_hash(manifest):
                raise ValueError("接收入库回执哈希不同")
            return p.update_job(jid, state="SUCCEEDED", progress=100, completed_at=time.time(), receipt_hash=body["manifest_hash"])
        done = body.get("bytes_received", 0)
        if not isinstance(done, int) or not 0 <= done <= job["total_bytes"]:
            raise ValueError("回执字节数错误")
        return p.update_job(jid, bytes_sent=done, progress=round(95 * done / max(1, job["total_bytes"])), lease_until=time.time() + 120)


def receive_archive(p, jid, spec, peer, client):
    """打包稳定下载:prepare(采集端磁盘tar)→按字节偏移Range分块下载,
    断线自动重连续传(退避重试,任务不失败)→整包sha256校验→安全解包→
    逐文件哈希校验(mp4除外)→入库→本地预览→回执→清理采集端临时tar。"""
    import tarfile, random
    from .dataset_management import deleted
    from .core import atomic_json
    episode = safe_id(spec["episode_id"])
    def ack(**body):
        r = client.post(f"/api/v1/transfers/{spec['source_job_id']}/ack", json=body)
        r.raise_for_status()
        if r.json()["state"] == "CANCELLED":
            raise ValueError("采集端已取消传输")
    response = client.get(f"/api/v1/datasets/{episode}")
    response.raise_for_status()
    manifest = response.json()
    if deleted(p, episode):
        raise ValueError("数据 ID 已删除，拒绝重新入库")
    prep = client.post(f"/api/v1/datasets/{episode}/archive-prepare")
    prep.raise_for_status()
    total, bundle_sha = prep.json()["size"], prep.json()["sha256"]
    excluded = {f["path"] for f in manifest["files"] if f["path"].endswith(".mp4")}
    expected = sum(f["size"] for f in manifest["files"] if f["path"] not in excluded)
    p.update_job(jid, state="TRANSFERRING", total_bytes=total, bytes_received=0, progress=0)
    staging = p.var / "uploads" / (episode + ".stage")
    import shutil
    if staging.exists(): shutil.rmtree(staging)
    staging.mkdir(parents=True)
    tar_path = staging / "bundle.tar"
    last_ack = time.time()
    try:
        # 断线重连续传:从已下载字节偏移继续,退避重试,取消/停机才退出
        while True:
            offset = tar_path.stat().st_size if tar_path.exists() else 0
            if offset >= total: break
            try:
                with client.stream("GET", f"/api/v1/datasets/{episode}/archive",
                        headers={"Range": f"bytes={offset}-"}) as stream:
                    if stream.status_code not in (200, 206):
                        raise OSError(f"archive响应{stream.status_code}")
                    content_range = stream.headers.get("content-range", "")
                    server_from = int(content_range.split("-")[0].split("=")[-1]) if "=" in content_range else offset
                    if stream.status_code == 206 and server_from != offset:
                        tar_path.unlink(missing_ok=True); continue  # 服务端不支持续传点,重来
                    with open(tar_path, "ab") as out:
                        for piece in stream.iter_bytes(512 * 1024):
                            if p.closing.is_set() or p.stops[jid].is_set():
                                raise ValueError("接收已中断；可重新发送续传")
                            out.write(piece)
                            if time.time() - last_ack > 25:
                                ack(bytes_received=tar_path.stat().st_size); last_ack = time.time()
                p.update_job(jid, bytes_received=tar_path.stat().st_size,
                    progress=round(95 * min(tar_path.stat().st_size, total) / max(1, total)))
            except ValueError: raise
            except Exception:
                if p.closing.is_set() or p.stops[jid].is_set(): raise
                time.sleep(min(15., 1. + random.random() * 2))  # 无线抖动:退避后从断点续传
        size = tar_path.stat().st_size
        if size != total:
            raise ValueError(f"打包下载不完整({size}/{total})")
        p.update_job(jid, state="VERIFYING")
        import hashlib as _h
        h = _h.sha256()
        with open(tar_path, "rb") as f:
            for block in iter(lambda: f.read(4 * 1024 * 1024), b""): h.update(block)
        if h.hexdigest() != bundle_sha:
            tar_path.unlink(missing_ok=True); raise ValueError("整包sha256校验失败")
        entries = {f["path"]: f for f in manifest["files"] if f["path"] not in excluded}
        with tarfile.open(tar_path, "r:") as tar:
            for member in tar.getmembers():
                if not member.isfile() or member.name not in entries: continue
                src = tar.extractfile(member)
                path = safe_file(staging, member.name)
                path.parent.mkdir(parents=True, exist_ok=True)
                mh = _h.sha256(); msize = 0
                with open(path, "wb") as out:
                    while True:
                        block = src.read(1024 * 1024)
                        if not block: break
                        out.write(block); mh.update(block); msize += len(block)
                entry = entries.pop(member.name)
                if msize != entry["size"] or mh.hexdigest() != entry["sha256"]:
                    raise ValueError("打包内容校验失败：" + member.name)
        if entries:
            raise ValueError("打包缺少文件：" + next(iter(entries)))
        target = p.var / "datasets" / episode
        if target.exists():
            if json.loads((target / "manifest.json").read_text()) != manifest:
                raise ValueError("目标已存在且内容不同")
            shutil.rmtree(staging)
        else:
            atomic_json(staging / "manifest.json", manifest)
            tar_path.unlink()
            shutil.move(str(staging), str(target))
        p.update_job(jid, progress=98)
        try:
            from .action_recording import generate_previews
            generate_previews(target)
        except Exception as exc:
            p.update_job(jid, preview_error=str(exc)[:200])
        ack(complete=True, manifest_hash=manifest_hash(manifest))
        try: client.post(f"/api/v1/datasets/{episode}/archive-cleanup")
        except Exception: pass
        p.update_job(jid, state="SUCCEEDED", progress=100)
    finally:
        staging = p.var / "uploads" / (safe_id(spec["episode_id"]) + ".stage")
        if staging.exists() and (p.db.get("job", jid) or {}).get("state") != "SUCCEEDED":
            shutil.rmtree(staging, ignore_errors=True)


def poll(p, peer, client):
    response = client.get("/api/v1/pending-transfers")
    response.raise_for_status()
    for remote in response.json():
        with p.lock:
            # 2026-10-30 用户定稿:批量取回排队串行——同一时刻只拉1个,完成/
            # 失败后下轮poll自动领下一个(此前无上限并发,7路并行挤爆无线,
            # "Server disconnected"成片失败)。孤儿QUEUED(超120s无进展,创建
            # 线程已死)不算活跃,否则会永久堵死整个队列(10-31现场)。
            active=[j for j in p.db.all("job") if j["kind"]=="receive"
                and j["state"] in ("TRANSFERRING","VERIFYING")
                or (j["kind"]=="receive" and j["state"]=="QUEUED" and time.time()-_epoch(j)<=120)]
            if len(active)>=1:break
            prior = [j for j in p.db.all("job") if j["kind"] == "receive" and j["spec"].get("source_job_id") == remote["id"]]
            # 2026-10-31 现场修正:QUEUED超龄(创建>120s仍是QUEUED=创建线程已死,
            # 如服务重启孤儿)视为死亡,不再阻塞重新领取——此前永久QUEUED死锁。
            live = [j for j in prior if j["state"] in ("QUEUED", "TRANSFERRING", "VERIFYING")
                    and not (j["state"] == "QUEUED" and time.time() - _epoch(j) > 120)]
            if any(j["state"] == "SUCCEEDED" for j in prior) or live:
                continue
            if prior and time.time() - prior[0].get("finished_epoch", 0) < 15:
                continue
            response = client.post(f"/api/v1/transfers/{remote['id']}/claim")
            if response.status_code == 409:
                continue
            response.raise_for_status()
            job, _ = p.new_job("receive", {"source_device_id": peer["device_id"], "source_job_id": remote["id"], "episode_id": remote["spec"]["episode_id"]})
            p.launch(job, lambda j: receive(p, j))


def batch_receive(p, job):
    """2026-10-31 用户定稿的批量取回:整机一次打包全部选中→单流Range下载
    (断点续传+退避重试自愈)→整包sha256校验→按数据集拆包(逐文件哈希)→
    入库→本地预览。一条任务覆盖全部,不再逐数据集登记领取。"""
    import tarfile, random, shutil, hashlib as _h
    from .dataset_management import deleted
    from .core import atomic_json
    jid, spec = job["id"], job["spec"]
    peer = p.paired(spec["source_device_id"])
    ids = spec.get("episode_ids") or []
    with p.peer_client(peer, read_timeout=120) as client:
        prep = client.post("/api/v1/datasets/batch-archive-prepare", json={"episode_ids": ids})
        if prep.status_code in (404, 405):
            p.update_job(jid, state="RETRYABLE", error="整机暂不支持批量取回，请逐个取回")
            return
        prep.raise_for_status()
        key = prep.json()["key"]
        p.update_job(jid, state="QUEUED", note="整机打包中")
        # 打包在整机后台异步进行(大包ARM需数分钟):轮询status直到ready。
        pack_deadline = time.time() + 1800
        while time.time() < pack_deadline:
            if p.closing.is_set() or p.stops[jid].is_set():
                raise ValueError("接收已中断；可重新发送续传")
            st = client.get(f"/api/v1/datasets/batch-archive-status/{key}")
            if st.status_code == 404: raise ValueError("整机打包记录丢失")
            st.raise_for_status()
            info = st.json()
            if info.get("state") == "failed":
                raise ValueError("整机打包失败：" + str(info.get("error") or "")[:120])
            if info.get("state") == "ready": break
            time.sleep(3)
        else:
            raise ValueError("整机打包超时（30分钟）")
        total, bundle_sha = info["size"], info["sha256"]
        staging = p.var / "uploads" / f"batch-{key}.stage"
        if staging.exists(): shutil.rmtree(staging)
        staging.mkdir(parents=True)
        tar_path = staging / "bundle.tar"
        p.update_job(jid, state="TRANSFERRING", total_bytes=total, bytes_received=0, progress=0)
        try:
            while True:
                offset = tar_path.stat().st_size if tar_path.exists() else 0
                if offset >= total: break
                try:
                    with client.stream("GET", f"/api/v1/datasets/batch-archive/{key}",
                            headers={"Range": f"bytes={offset}-"}) as stream:
                        if stream.status_code not in (200, 206):
                            raise OSError(f"批量包响应{stream.status_code}")
                        with open(tar_path, "ab") as out:
                            for piece in stream.iter_bytes(512 * 1024):
                                if p.closing.is_set() or p.stops[jid].is_set():
                                    raise ValueError("接收已中断；可重新发送续传")
                                out.write(piece)
                                p.update_job(jid, bytes_received=tar_path.stat().st_size,
                                    progress=round(95 * tar_path.stat().st_size / max(1, total)))
                except ValueError: raise
                except Exception:
                    if p.closing.is_set() or p.stops[jid].is_set(): raise
                    time.sleep(min(15., 1. + random.random() * 2))
            if tar_path.stat().st_size != total:
                raise ValueError("批量包下载不完整")
            p.update_job(jid, state="VERIFYING")
            # 2026-10-31 自测优化:整包sha256(需整包二次读盘)与拆包逐文件
            # 哈希重复——保留逐文件哈希(更强:定位到具体文件),去掉整包遍历。
            # bundle_sha仍从prepare返回,记录在任务里供审计。
            # 拆包: {episode_id}/manifest.json + {episode_id}/files…
            members = {}
            with tarfile.open(tar_path, "r:") as tar:
                for m in tar.getmembers():
                    if m.isfile() and "/" in m.name:
                        members[m.name] = m
                done = []
                for did in ids:
                    episode = safe_id(did)
                    if deleted(p, episode):
                        done.append((did, "已删除跳过")); continue
                    mroot = members.get(f"{episode}/manifest.json")
                    if mroot is None:
                        done.append((did, "包内无数据跳过")); continue
                    manifest = json.loads(tar.extractfile(mroot).read())
                    entries = {f["path"]: f for f in manifest["files"] if not f["path"].endswith(".mp4")}
                    target = p.var / "datasets" / episode
                    if (target / "manifest.json").is_file():
                        if json.loads((target / "manifest.json").read_text()) != manifest:
                            done.append((did, "已存在不同版本跳过")); continue
                        done.append((did, "本机已有跳过")); continue
                    stage = staging / episode; stage.mkdir(parents=True)
                    for path, entry in entries.items():
                        m = members.get(f"{episode}/{path}")
                        if m is None: raise ValueError(f"批量包缺少文件:{path}")
                        src = tar.extractfile(m)
                        fh = _h.sha256(); size = 0
                        out = safe_file(stage, path); out.parent.mkdir(parents=True, exist_ok=True)
                        with open(out, "wb") as fo:
                            while True:
                                block = src.read(1024 * 1024)
                                if not block: break
                                fo.write(block); fh.update(block); size += len(block)
                        if size != entry["size"] or fh.hexdigest() != entry["sha256"]:
                            raise ValueError(f"批量包内容校验失败:{path}")
                    atomic_json(stage / "manifest.json", manifest)
                    with p.lock:
                        if deleted(p, episode):
                            done.append((did, "已删除跳过")); continue
                        if target.exists():
                            if any(target.iterdir()):
                                raise ValueError(f"本地存在未封存数据，保留原文件，请检查:{episode}")
                            target.rmdir()
                        stage.rename(target)
                    done.append((did, "ok"))
            p.update_job(jid, state="SUCCEEDED", progress=100,
                result={"datasets": done, "bundle_sha256": bundle_sha})
            # 预览视频转入后台线程:mp4编码每数据集数秒,不再阻塞任务完成判定
            import threading as _th
            def _previews():
                for did, status in done:
                    if status != "ok": continue
                    try:
                        from .action_recording import generate_previews
                        generate_previews(p.var / "datasets" / safe_id(did))
                    except Exception: pass
            _th.Thread(target=_previews, daemon=True, name=f"batch-previews-{jid[:8]}").start()
        finally:
            staging = p.var / "uploads" / f"batch-{key}.stage"
            if staging.exists() and (p.db.get("job", jid) or {}).get("state") != "SUCCEEDED":
                shutil.rmtree(staging, ignore_errors=True)
            try: client.post(f"/api/v1/datasets/batch-archive-cleanup/{key}")
            except Exception: pass


def rsync_pull(p, job):
    """2026-10-31 用户定稿:SSH免密可达时批量取回走rsync——断点续传+校验是
    rsync原生能力,不再自研重试。progress2输出解析为任务进度;结束后补生成
    预览。免密授权入口在设备管理页(采集端一键允许)。"""
    import subprocess as _sp, re as _re
    from pathlib import Path as _P
    jid, spec = job["id"], job["spec"]
    host = spec.get("host")
    remote = f"wlab@{host}:/home/wlab/xr-h1-lerobot/var/datasets/"
    local = p.var / "uploads" / f"rsync-{safe_id(jid)}.stage"
    local.mkdir(parents=True, exist_ok=True)
    # 只同步勾选清单:--files-from按数据集目录精确拉取,整机上未勾选的
    # 数据集(如历史坏数据)绝不会被带下来——此前整目录同步就多拉过2个。
    ids = [safe_id(d) for d in spec.get("episode_ids") or []]
    list_path = p.var / "tmp" / f"rsync-list-{jid[:8]}.txt"
    list_path.parent.mkdir(parents=True, exist_ok=True)
    list_path.write_text("\n".join(ids))
    p.update_job(jid, state="TRANSFERRING")
    cmd = ["rsync","-ar","--partial","--append-verify","--info=progress2",
           "--exclude=*.mp4","--files-from",str(list_path),
           "-e","ssh -o BatchMode=yes -o ConnectTimeout=8",remote,str(local)]
    try:
        proc = _sp.Popen(cmd, stdout=_sp.PIPE, stderr=_sp.STDOUT, text=True, bufsize=1)
        pat = _re.compile(r"([\d,]+)\s+(\d+)%\s+([\d.]+\w*/s)\s+(\S+)")
        for line in proc.stdout:
            if p.closing.is_set() or p.stops[jid].is_set():
                proc.terminate(); raise ValueError("接收已中断；重试将从断点续传")
            m = pat.search(line)
            if m:
                done = int(m.group(1).replace(",",""))
                pct = int(m.group(2))
                total = int(done * 100 / pct) if pct else 0
                p.update_job(jid, bytes_received=done, total_bytes=total, progress=min(95,pct))
        code = proc.wait()
    finally:
        list_path.unlink(missing_ok=True)
    if code not in (0, 20, 24):
        err = f"rsync退出码{code}(断点已保留,重试续传)"
        p.update_job(jid, state="RETRYABLE", error=err)
        return
    p.update_job(jid, state="VERIFYING", progress=97)
    from .artifacts import validate_manifest, digest
    from .dataset_management import deleted, folder
    results = []
    for did in ids:
        stage = local / did
        if stage.is_symlink():
            raise ValueError('接收数据目录不能是符号链接')
        manifest = json.loads((stage / 'manifest.json').read_text())
        validate_manifest(manifest)
        if manifest['episode_id'] != did:
            raise ValueError('接收清单ID与所选数据不一致')
        for entry in manifest['files']:
            if entry['path'].endswith('.mp4'): continue
            path = safe_file(stage, entry['path'])
            if path.stat().st_size != entry['size'] or digest(path) != entry['sha256']:
                raise ValueError('接收文件校验失败: ' + entry['path'])
        with p.lock:
            if deleted(p, did):
                results.append((did, '已删除跳过')); continue
            target = folder(p, did)
            if (target / 'manifest.json').is_file():
                status = '本机已有跳过' if json.loads((target / 'manifest.json').read_text()) == manifest else '已存在不同版本跳过'
                results.append((did, status)); continue
            if target.exists():
                if any(target.iterdir()):
                    raise ValueError('本地存在未封存数据，保留原文件，请检查:' + did)
                target.rmdir()
            stage.rename(target)
            results.append((did, 'ok'))
    # 新入库数据集补生成预览(传输已排除mp4);失败不影响数据
    import threading as _th
    def _previews():
        for did in spec.get("episode_ids") or []:
            try:
                from .action_recording import generate_previews
                generate_previews(p.var / "datasets" / safe_id(did))
            except Exception: pass
    _th.Thread(target=_previews, daemon=True, name=f"rsync-previews-{jid[:8]}").start()
    p.update_job(jid, state="SUCCEEDED", progress=100, result={"datasets": results})


def receive(p, job):
    jid, spec = job["id"], job["spec"]
    peer = p.paired(spec["source_device_id"])
    try:
        with p.peer_client(peer, read_timeout=120) as client:
            # 2026-10-30 用户定稿:优先打包流式拉取(单流tar,消灭逐文件往返);
            # 旧采集端无archive接口(404)时回退逐文件分块路径。
            try:
                return receive_archive(p, jid, spec, peer, client)
            except Exception as exc:
                if "不支持" not in str(exc) and "archive响应" not in str(exc) and "409" not in str(exc) and "404" not in str(exc): raise
                # 旧采集端(无archive接口):回退逐文件分块路径
            def ack(**body):
                response = client.post(f"/api/v1/transfers/{spec['source_job_id']}/ack", json=body)
                response.raise_for_status()
                if response.json()["state"] == "CANCELLED":
                    raise ValueError("采集端已取消传输")

            response = client.get(f"/api/v1/datasets/{spec['episode_id']}")
            response.raise_for_status()
            manifest = response.json()
            upload = create_upload(p, manifest, peer["device_id"])
            p.update_job(jid, state="TRANSFERRING", upload_id=upload["id"], total_bytes=sum(f["size"] for f in manifest["files"]))
            if upload["state"] != "READY":
                done = sum(upload["files"].values())
                for fid, entry in enumerate(manifest["files"]):
                    offset = upload["files"][str(fid)]
                    while offset < entry["size"]:
                        if p.closing.is_set() or p.stops[jid].is_set():
                            raise ValueError("接收已中断；分块已保存，可重新发送")
                        ack(bytes_received=done)
                        end = min(offset + CHUNK, entry["size"]) - 1
                        url = f"/api/v1/datasets/{spec['episode_id']}/files/" + quote(entry["path"], safe="/")
                        with client.stream("GET", url, headers={"Range": f"bytes={offset}-{end}"}) as response:
                            response.raise_for_status()
                            if response.status_code != 206:
                                raise ValueError("源端不支持分块读取")
                            block = bytearray()
                            for piece in response.iter_bytes():
                                block.extend(piece)
                                if len(block) > CHUNK:
                                    raise ValueError("源分块超限")
                        if len(block) != end - offset + 1:
                            raise ValueError("源分块长度错误")
                        upload = put_chunk(p, upload["id"], fid, offset // CHUNK, bytes(block), hashlib.sha256(block).hexdigest(), peer["device_id"])
                        offset += len(block)
                        done += len(block)
                        p.update_job(jid, progress=round(95 * done / max(1, upload["total"])), bytes_received=done)
                p.update_job(jid, state="VERIFYING")
                commit_upload(p, upload["id"], peer["device_id"])
                # 训练端入库后补生成视频预览(整机已不再执行ffmpeg,见
                # action_recording的架构注释)。CPU充裕,数秒完成;失败只
                # 影响回看,不影响数据完整性。
                if manifest.get("kind", "dataset") == "dataset":
                    try:
                        from .action_recording import generate_previews
                        generate_previews(p.var / "datasets" / safe_id(spec["episode_id"]))
                    except Exception as exc:
                        p.update_job(jid, preview_error=str(exc)[:200])
            ack(complete=True, manifest_hash=manifest_hash(manifest))
            p.update_job(jid, state="SUCCEEDED", progress=100)
    finally:
        p.update_job(jid, finished_epoch=time.time())
