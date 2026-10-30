"""Authenticated receiver-initiated transfer using the same durable upload store."""
import hashlib
import json
import time
from urllib.parse import quote

from .core import CHUNK, safe_id
from .transfers import commit_upload, create_upload, put_chunk


def manifest_hash(manifest):
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()


def pending(p, receiver):
    return [j for j in p.db.all("job") if j["kind"] == "transfer"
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
        if not job or job["kind"] != "transfer" or job["spec"].get("target_device_id") != receiver or job.get("transfer_mode") != "pull":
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


def poll(p, peer, client):
    response = client.get("/api/v1/pending-transfers")
    response.raise_for_status()
    for remote in response.json():
        with p.lock:
            # 2026-10-30 用户定稿:批量取回排队串行——同一时刻只拉1个,完成/
            # 失败后下轮poll自动领下一个(此前无上限并发,7路并行挤爆无线,
            # "Server disconnected"成片失败)。
            active=[j for j in p.db.all("job") if j["kind"]=="receive" and j["state"] in ("QUEUED","TRANSFERRING","VERIFYING")]
            if len(active)>=1:break
            prior = [j for j in p.db.all("job") if j["kind"] == "receive" and j["spec"].get("source_job_id") == remote["id"]]
            if any(j["state"] in ("QUEUED", "TRANSFERRING", "VERIFYING", "SUCCEEDED") for j in prior):
                continue
            if prior and time.time() - prior[0].get("finished_epoch", 0) < 15:
                continue
            response = client.post(f"/api/v1/transfers/{remote['id']}/claim")
            if response.status_code == 409:
                continue
            response.raise_for_status()
            job, _ = p.new_job("receive", {"source_device_id": peer["device_id"], "source_job_id": remote["id"], "episode_id": remote["spec"]["episode_id"]})
            p.launch(job, lambda j: receive(p, j))


def receive(p, job):
    jid, spec = job["id"], job["spec"]
    peer = p.paired(spec["source_device_id"])
    try:
        with p.peer_client(peer) as client:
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
