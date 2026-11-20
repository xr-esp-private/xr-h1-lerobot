"""Local service admission during an installer-managed release switch."""
import fcntl
import json

from starlette.responses import JSONResponse

JOB_TERMINAL = frozenset(('SUCCEEDED', 'FAILED', 'CANCELLED', 'INTERRUPTED', 'STOPPED',
                          'ARCHIVED', 'DELETED', 'EXPIRED'))


class UpgradeAdmission:
    def __init__(self, app, path):
        self.app, self.path = app, path

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] in ('GET', 'HEAD', 'OPTIONS'):
            await self.app(scope, receive, send)
            return
        with open(self.path, 'rb') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                response = JSONResponse({'detail': '平台正在切换版本，请稍后重试'}, status_code=503)
                await response(scope, receive, send)
                return
            await self.app(scope, receive, send)


def release_info(root):
    receipt = root / 'release.json'
    if not receipt.is_file():
        return {'release_version': None, 'build_id': None}
    value = json.loads(receipt.read_text())
    return {'release_version': value['version'], 'build_id': value['build_id']}


def blockers(platform):
    def active_job(job):
        return (not job.get('deleted_at') and job.get('state') not in JOB_TERMINAL
                and not (job.get('state') == 'RETRYABLE' and job.get('kind') in ('transfer', 'receive')))

    result = ['job:'+job['id'] for job in platform.db.all('job') if active_job(job)]
    if any(process.poll() is None for process in platform.processes.copy().values()):
        result.append('job-process')
    engine = getattr(platform, 'follow_execution', None)
    if engine and (engine.live_id or engine.sealing()):
        result.append('follow-execution')
    if any(getattr(platform, key, None) for key in
           ('park_active', 'preparation_running', 'guarded_home_request', 'service_restart_pending')):
        result.append('robot-preparation')
    leader = getattr(platform, 'leader', None)
    if leader is not None and (leader.following or leader.recording or leader.home.active
                               or leader.capture_hold.public()['state'] != 'RELEASED'):
        result.append('teaching-arm')
    capture = getattr(platform, 'handheld_capture', None)
    if capture is not None and (capture.enabled or capture.worker_busy or capture.park_id
                                or capture.unpower_busy or capture.linked_test is not None
                                or capture.leader_test_thread and capture.leader_test_thread.is_alive()):
        result.append('capture')
    return result
