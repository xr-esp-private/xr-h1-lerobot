import json
import math
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from .core import SCHEMA, atomic_json, digest, utc


def record(p, job):
    jid = job["id"]
    spec = job["spec"]
    folder = p.var / "datasets" / jid
    folder.mkdir(exist_ok=False)
    stop = p.stops[jid]
    p.update_job(jid, state="RECORDING", episode_id=jid)
    period = 1 / spec["fps"]
    began = time.monotonic()
    cameras = spec["cameras"]
    frames = {camera: [] for camera in cameras}
    sequences = {}
    samples = 0
    errors = []
    joint_names = None
    joint_space = None
    end_reason = "duration"
    try:
        with httpx.Client(base_url=p.config["console_url"], timeout=4, trust_env=False) as client, (folder / "observations.jsonl").open("w") as rows:
            atomic_json(folder / "collection.json", {"spec": spec, "started_at": utc(), "timestamp_kind": "console-cache-receipt, not sensor acquisition"})
            deadline = began
            while not stop.is_set() and time.monotonic() - began < spec["duration_s"]:
                p.free_check()
                sample = {"index": samples, "timestamp_s": time.monotonic() - began, "utc": utc(), "images": {}, "action": None}
                start = time.monotonic()
                response = client.get("/api/status")
                response.raise_for_status()
                state = response.json()["arms"]
                sample["arms"] = state
                sample["state_request_rtt_s"] = time.monotonic() - start
                state_received = time.monotonic()
                sample["state_cache_timestamp"] = state.get("received_at")
                sample["state_valid"] = bool(state.get("fresh") and state.get("available"))
                joints = [j for side in ("left", "right") for j in state.get("arms", {}).get(side, {}).get("joints", [])]
                names = [j.get("name") for j in joints]
                contract_valid = len(names) == 14 and len(set(names)) == 14 and all(isinstance(n, str) for n in names) and all(isinstance(j.get("position_rad"), (int, float)) and math.isfinite(j["position_rad"]) for j in joints) and state.get("state_space") == "raw_motor"
                if joint_names is None and contract_valid:
                    joint_names, joint_space = names, state["state_space"]
                sample["state_valid"] = sample["state_valid"] and contract_valid and names == joint_names
                sample["gripper_valid"] = {side: bool(state.get("arms", {}).get(side, {}).get("gripper", {}).get("valid")) for side in ("left", "right")}
                for camera in cameras:
                    start = time.monotonic()
                    try:
                        response = client.get(f"/api/cameras/{camera}/frame.jpg")
                        response.raise_for_status()
                        sequence = response.headers.get("X-XR-Frame-Sequence")
                        if not sequence or sequence == sequences.get(camera):
                            sample["images"][camera] = {"valid": False, "reason": "duplicate_sequence"}
                            continue
                        sequences[camera] = sequence
                        if not response.content.startswith(b"\xff\xd8"):
                            raise ValueError("非 JPEG 图像")
                        received = time.monotonic()
                        age = float(response.headers["X-XR-Frame-Age"])
                        rtt = received - start
                        state_age = state.get("age_seconds")
                        alignment = None if state_age is None else abs(age - (float(state_age) + received - state_received))
                        valid = sample["state_valid"] and age <= period and alignment is not None and alignment + rtt <= period
                        name = f"frames/{camera}/{samples:06d}.jpg"
                        target = folder / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(response.content)
                        frames[camera].append(name)
                        sample["images"][camera] = {"path": name, "sequence": sequence, "cache_age_s": age, "request_rtt_s": rtt,
                            "timestamp_kind": "estimated console cache receipt", "alignment_estimate_s": alignment, "valid": valid}
                    except Exception as exc:
                        sample["images"][camera] = {"valid": False, "reason": str(exc)[:120]}
                rows.write(json.dumps(sample, ensure_ascii=False, allow_nan=False) + "\n")
                rows.flush()
                if samples % 5 == 0:
                    import os
                    os.fsync(rows.fileno())
                samples += 1
                if samples % 5 == 0:
                    p.update_job(jid, samples=samples, progress=min(90, int(90 * (time.monotonic() - began) / spec["duration_s"])))
                deadline += period
                stop.wait(max(0, deadline - time.monotonic()))
                if time.monotonic() - deadline > period:
                    deadline = time.monotonic()
            if stop.is_set():
                end_reason = "user_stop"
    except Exception as exc:
        errors.append(str(exc))
        end_reason = "source_or_storage_error"
    p.update_job(jid, state="FINALIZING")
    if p.db.get("job", jid).get("discard"):
        atomic_json(folder / "discarded.json", {"at": utc(), "reason": "user_discard"})
        p.update_job(jid, state="CANCELLED", samples=samples)
        return
    # JPEGs are authoritative; videos are previews, never fake repeated frames.
    for camera, names in frames.items():
        if not names:
            continue
        listing = folder / f"{camera}.concat"
        listing.write_text("\n".join(f"file '{name}'\nduration {period}" for name in names) + "\n")
        preview = folder / f"{camera}.mp4"
        result = subprocess.run(["ffmpeg", "-v", "error", "-threads", "1", "-f", "concat", "-safe", "0", "-i", str(listing),
            "-vf", "scale=640:-2", "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-y", str(preview)], capture_output=True, timeout=120)
        if result.returncode:
            errors.append(f"{camera} preview: " + result.stderr.decode(errors="replace")[-200:])
    values = [json.loads(line) for line in (folder / "observations.jsonl").read_text().splitlines()]
    if not samples or not all(frames.values()):
        errors.append("无有效采样或至少一路相机无帧")
    valid = sum(bool(row["state_valid"]) and all(i.get("valid", False) for i in row["images"].values()) for row in values)
    alignments = sorted(i["alignment_estimate_s"] for row in values for i in row["images"].values() if i.get("alignment_estimate_s") is not None)
    quality = {"samples": samples, "valid_samples": valid, "invalid_samples": samples - valid, "camera_frames": {c: len(f) for c, f in frames.items()},
        "gripper_valid_samples": {side: sum(row["gripper_valid"][side] for row in values) for side in ("left", "right")},
        "alignment_p95_s": alignments[min(len(alignments)-1, int(len(alignments)*.95))] if alignments else None,
        "alignment_max_s": max(alignments) if alignments else None, "timestamp_limitation": "Only console cache receipt timing; no sensor acquisition stamp. Never trainable.", "errors": errors}
    atomic_json(folder / "quality.json", quality)
    manifest = {"schema": SCHEMA, "episode_id": jid, "state": "SEALED", "kind": "dataset", "category": "observation-only",
        "device_id": p.device_id, "task": spec["task"], "fps": spec["fps"], "created_at": job["created_at"], "ended_at": utc(),
        "end_reason": end_reason, "samples": samples, "quality": quality, "joint_space": joint_space, "joint_unit": "radian",
        "joint_names": joint_names or [], "calibration_version": "unverified",
        "files": [{"path": str(f.relative_to(folder)), "size": f.stat().st_size, "sha256": digest(f)} for f in sorted(folder.rglob("*")) if f.is_file()]}
    atomic_json(folder / "manifest.json", manifest)
    p.update_job(jid, state="SUCCEEDED" if samples and all(frames.values()) and not errors else "FAILED", progress=100, samples=samples, quality=quality, error="; ".join(errors) or None)
