import threading
from fastapi import Depends, Header
from pydantic import BaseModel
from .core import safe_id
from .follow_simulation import Receiver, run_test

class TestSpec(BaseModel):
    target_device_id:str|None=None

def register(app,p,collector,trainer):
    receiver=Receiver(p.db,p.lock) if p.config['role']=='collector' else None
    p.follow_receiver=receiver

    @app.post('/api/v1/follow-simulation')
    def begin(body:dict,who=Depends(collector),x_idempotency_key:str|None=Header(None)):
        return receiver.begin(body,who['id'],x_idempotency_key)

    @app.get('/api/v1/follow-simulation/{sid}')
    def state(sid:str,who=Depends(collector)):return receiver.get(sid,who['id'])

    @app.post('/api/v1/follow-simulation/{sid}/targets')
    def update(sid:str,body:dict,who=Depends(collector)):return receiver.update(sid,body,who['id'])

    @app.post('/api/v1/follow-simulation/{sid}/stop')
    def stop(sid:str,who=Depends(collector)):return receiver.stop(sid,who['id'])

    @app.post('/api/v1/follow-tests',dependencies=[Depends(trainer)])
    def test(body:TestSpec,x_idempotency_key:str|None=Header(None)):
        if body.target_device_id:
            peer=p.paired(safe_id(body.target_device_id))
            if peer['role']!='collector':raise ValueError('目标需为已配对采集端')
        with p.lock:
            p.free_check()
            job,new=p.new_job('follow-test',body.model_dump(),x_idempotency_key)
            if new:
                if any(j['id']!=job['id'] and j['kind']=='follow-test' and j['state'] in ('QUEUED','RUNNING') for j in p.db.all('job')):
                    p.update_job(job['id'],state='FAILED',error='已有模拟联调任务');raise ValueError('已有模拟联调任务')
                p.launch(job,lambda j:run_test(p,j))
            return job
