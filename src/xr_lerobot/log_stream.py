"""Bounded SSE log tail with byte cursors and reconnect/reset support."""
import asyncio
import codecs
import json
import time

from .dataset_management import TERMINAL
from .job_management import get_job, job_folder

LIMIT = 128 * 1024


def event(kind, data, cursor=None):
    return (f"id: {cursor}\n" if cursor is not None else "") + f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def read_chunk(path, offset, final=False):
    if path.is_symlink():
        raise ValueError("日志不能是符号链接")
    if not path.exists():
        return "", 0
    try:
        with path.open("rb") as file:
            file.seek(offset)
            raw = file.read(LIMIT)
    except FileNotFoundError:
        return "", 0
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    text = decoder.decode(raw, final=final and len(raw) < LIMIT)
    pending = decoder.getstate()[0]
    return text, offset + len(raw) - len(pending)


async def stream(p, jid, disconnected, cursor=""):
    job = get_job(p, jid)
    path = job_folder(p, jid) / "output.log"
    generation = job.get("log_generation", 0)
    offset, reset = 0, True
    try:
        gen, value = cursor.split(":")
        offset = int(value)
        reset = int(gen) != generation or offset < 0 or offset > (path.stat().st_size if path.exists() else 0)
    except (ValueError, AttributeError):
        pass
    last_state, heartbeat = None, time.monotonic()
    while not await disconnected():
        job = p.db.get("job", jid)
        if not job or job.get("deleted_at"):
            yield event("end", {"deleted": True})
            return
        new_generation = job.get("log_generation", 0)
        length = path.stat().st_size if path.exists() else 0
        if reset or new_generation != generation or offset > length:
            generation, offset, reset = new_generation, max(0, length - LIMIT), False
            text, offset = read_chunk(path, offset, job["state"] in TERMINAL)
            yield event("snapshot", {"text": text[-50000:]}, f"{generation}:{offset}")
        elif offset < length:
            text, offset = read_chunk(path, offset, job["state"] in TERMINAL)
            if text:
                yield event("log", {"text": text}, f"{generation}:{offset}")
        status = {k: job.get(k) for k in ("id", "kind", "state", "progress", "spec", "error", "updated_at")}
        if status != last_state:
            last_state = status
            yield event("state", status)
        if job["state"] in TERMINAL and offset >= length:
            yield event("end", {"state": job["state"]})
            return
        if time.monotonic() - heartbeat >= 10:
            heartbeat = time.monotonic()
            yield ": heartbeat\n\n"
        await asyncio.sleep(.25)
