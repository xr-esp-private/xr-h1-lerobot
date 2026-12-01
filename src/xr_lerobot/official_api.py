"""Local official-workflow admission and non-motion environment verification.

Session execution is added separately after process ownership and stop contracts
are verified. This module must never fall back to a remote collector.
"""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time

from fastapi import Depends, Header, HTTPException
from .official_contract import runtime_status, ros_command
from .core import atomic_json


def profile_digest(p):
    data = json.dumps(p.config.get("official_runtime", {}), sort_keys=True).encode()
    return hashlib.sha256(data).hexdigest()


def status(p):
    value = runtime_status(p)
    candidates = [j for j in p.db.all("job") if j["kind"] == "official-environment-check"
                  and j["spec"].get("profile_digest") == profile_digest(p)]
    candidates.sort(key=lambda j:j["created_at"], reverse=True)
    latest = candidates[0] if candidates else None
    value["environment_check_job"] = latest
    # A historic probe never establishes current ROS hardware connectivity.
    value["last_probe"] = (latest or {}).get("result")
    from .official_workflow import active_session
    owner = active_session(p)
    value['session'] = owner if owner and owner['kind'] == 'official-session' else None
    value['policy_job'] = owner if owner and owner['kind'] == 'official-policy' else None
    return value


def run_probe(p, job):
    current = runtime_status(p)
    if not current["configured"] or profile_digest(p) != job["spec"]["profile_digest"]:
        raise ValueError("official_runtime_profile_changed")
    folder = p.var / "jobs" / job["id"]
    folder.mkdir(exist_ok=False)
    output = folder / "probe.json"
    worker = p.root / "tools/official_runtime_probe.py"
    if not worker.is_file():
        raise ValueError("official_probe_worker_missing")
    # All request strings stay out of shell source. Setup path and python are
    # trusted local configuration, passed only as positional arguments.
    argv = ros_command(current, [current['python'], str(worker), str(output)], 'xr-official-probe')
    env = dict(os.environ, ROS_DOMAIN_ID=str(current["ros_domain_id"]),
               RMW_IMPLEMENTATION=current["rmw_implementation"], PYTHONUNBUFFERED="1")
    atomic_json(folder / "request.json", {"argv": argv, "profile_digest":job["spec"]["profile_digest"]})
    with (folder / "output.log").open("w") as log:
        proc = subprocess.Popen(argv, cwd=p.root, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        reason = None
        try:
            p.processes[job["id"]] = proc
            p.update_job(job["id"], state="RUNNING", pid=proc.pid)
            deadline = time.monotonic() + 45
            while proc.poll() is None:
                if p.stops[job["id"]].is_set() or p.closing.is_set():
                    reason = "INTERRUPTED" if p.closing.is_set() else "CANCELLED"
                    break
                if time.monotonic() > deadline:
                    reason = "FAILED"
                    break
                time.sleep(.05)
            if reason:
                try:os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:pass
                try:proc.wait(3)
                except subprocess.TimeoutExpired:
                    try:os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:pass
                    proc.wait(3)
                p.update_job(job["id"],state=reason,error="环境检查已取消" if reason!="FAILED" else "环境检查超时")
                return
            result = json.loads(output.read_text()) if output.is_file() else {"ok":False,"error":"official_probe_result_missing"}
            if profile_digest(p) != job["spec"]["profile_digest"]:
                raise ValueError("official_runtime_profile_changed")
            p.update_job(job["id"],state="SUCCEEDED" if proc.returncode==0 and result.get("ok") else "FAILED",
                         result=result,error=None if result.get("ok") else result.get("error"),progress=100)
        finally:
            if proc.poll() is None:
                try:os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:pass
                try:proc.wait(3)
                except subprocess.TimeoutExpired:
                    try:os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:pass
                    proc.wait(3)
            p.processes.pop(job["id"],None)


def register(app, p, admin):
    from .official_workflow import (create_session, supervise, request_stop,
                                    client_heartbeat, episode_command)

    @app.get("/api/v1/official/status", dependencies=[Depends(admin)])
    def official_status():
        return status(p)

    @app.post('/api/v1/official/sessions', dependencies=[Depends(admin)])
    def official_session_start(body: dict, x_idempotency_key: str | None = Header(None)):
        job, new = create_session(p, body, x_idempotency_key)
        if new:
            with p.lock:
                if not hasattr(p, 'official_threads'):
                    p.official_threads = {}
                p.official_threads[job['id']] = p.launch(job, lambda j: supervise(p, j))
        return job

    @app.post('/api/v1/official/policy-jobs', dependencies=[Depends(admin)])
    def official_policy_start(body: dict, x_idempotency_key: str | None = Header(None)):
        from .official_policy import create
        job, new = create(p, body, x_idempotency_key)
        if new:
            with p.lock:
                if not hasattr(p, 'official_threads'):
                    p.official_threads = {}
                p.official_threads[job['id']] = p.launch(job, lambda j: supervise(p, j))
        return job

    @app.get('/api/v1/official/sessions/{sid}', dependencies=[Depends(admin)])
    def official_session_detail(sid: str):
        from .core import safe_id
        job = p.db.get('job', safe_id(sid))
        if not job or job['kind'] not in ('official-session', 'official-policy'):
            raise HTTPException(404, '官方会话不存在')
        folder = p.var / 'jobs' / sid
        episodes = []
        for path in sorted((folder / 'commands').glob('*.json')):
            command = json.loads(path.read_text())
            if command['op'] != 'start':
                continue
            eid = safe_id(command['id'])
            ack_path = folder / 'acks' / (eid + '.json')
            ack = json.loads(ack_path.read_text()) if ack_path.is_file() else {'state': 'QUEUED'}
            sealed = (p.var / 'datasets' / eid / 'manifest.json').is_file()
            seal = next((j for j in p.db.all('job') if j['kind'] == 'official-seal'
                         and j['spec'].get('episode_id') == eid), None)
            episodes.append({**{k: v for k, v in ack.items() if k != 'quality'}, 'id': eid, 'sealed': sealed, 'seal_job': seal})
        policy_path = folder / 'policy-state.json'
        policy_state = json.loads(policy_path.read_text()) if policy_path.is_file() else None
        return {'job': job, 'episodes': episodes, 'policy_state': policy_state}

    @app.post('/api/v1/official/sessions/{sid}/heartbeat', dependencies=[Depends(admin)])
    def official_session_heartbeat(sid: str):
        return client_heartbeat(p, sid)

    @app.post('/api/v1/official/sessions/{sid}/stop', dependencies=[Depends(admin)])
    def official_session_stop(sid: str):
        return request_stop(p, sid)

    @app.post('/api/v1/official/sessions/{sid}/episodes', dependencies=[Depends(admin)])
    def official_episode_start(sid: str, x_idempotency_key: str | None = Header(None)):
        return episode_command(p, sid, key=x_idempotency_key)

    @app.post('/api/v1/official/sessions/{sid}/episodes/finish', dependencies=[Depends(admin)])
    def official_episode_finish(sid: str, body: dict, x_idempotency_key: str | None = Header(None)):
        return episode_command(p, sid, finish=True, episode_id=body.get('episode_id'), key=x_idempotency_key)

    @app.post('/api/v1/official/sessions/{sid}/episodes/{eid}/retry-seal', dependencies=[Depends(admin)])
    def official_episode_retry(sid: str, eid: str):
        from .core import safe_id
        from .official_dataset import sync_episodes
        job = p.db.get('job', safe_id(sid))
        safe_id(eid)
        if not job or job['kind'] != 'official-session':
            raise HTTPException(404, '官方会话不存在')
        sync_episodes(p, job, retry_eid=eid)
        return {'episode_id': eid, 'retry_requested': True}

    @app.post("/api/v1/official/environment-check", dependencies=[Depends(admin)])
    def official_environment_check(x_idempotency_key: str | None = Header(None)):
        with p.lock:
            value = runtime_status(p)
            if not value["configured"]:
                raise HTTPException(409,detail={"code":"official_runtime_unconfigured","blockers":value["blockers"]})
            existing = next((j for j in p.db.all("job") if j["kind"]=="official-environment-check"
                             and j["state"] in ("QUEUED","RUNNING")),None)
            if existing:
                return existing
            job, new = p.new_job("official-environment-check", {"profile_digest":profile_digest(p)}, x_idempotency_key)
            if new:p.launch(job,lambda j:run_probe(p,j))
            return job
