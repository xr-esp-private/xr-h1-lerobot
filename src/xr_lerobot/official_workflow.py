"""Recovery guards for historical official CLI jobs; no new sessions are launched."""
ACTIVE={'QUEUED','RUNNING','CONNECTING','TELEOP','STOPPING'}
KINDS={'official-session','official-policy'}

def active_session(p):
    return next((j for j in p.db.all('job') if j['kind'] in KINDS and j['state'] in ACTIVE),None)

def reject_official_owner(p):
    if active_session(p):raise ValueError('历史官方会话尚未结束，请先重启服务完成任务恢复')

def recover_session(p,job):
    p.update_job(job['id'],state='INTERRUPTED',error='旧官方CLI会话已退役，服务不会重新启动机械臂或录制')

def shutdown_sessions(p):
    for job in p.db.all('job'):
        if job['kind'] in KINDS and job['state'] in ACTIVE:recover_session(p,job)
