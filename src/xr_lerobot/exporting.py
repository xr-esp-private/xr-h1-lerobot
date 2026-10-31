import json
from fastapi import Depends,Header
from pydantic import BaseModel,Field
from .core import atomic_json,digest,safe_id
from .demonstrations import bundle
from .training import worker,seal
from .dataset_management import folder

class ExportSpec(BaseModel):
    dataset_ids:list[str]=Field(min_length=2,max_length=100)


def export(p,job):
    roots=[folder(p,safe_id(v)) for v in job['spec']['dataset_ids']]
    # 全量校验(哈希/对齐)在本任务内做:创建时仅轻检查,弹窗即出
    p.update_job(job['id'],note='校验数据完整性（8GB约半分钟）…')
    values=bundle(roots);meta=values[0][0];output=folder(p,job['id']);output.mkdir(exist_ok=False)
    request=p.var/'jobs'/job['id']/'export-request.json';request.parent.mkdir(exist_ok=True)
    atomic_json(request,{'folders':[str(f) for f in roots],'output':str(output/'lerobot')})
    if worker(p,job,[str(p.root/'.venv-lerobot/bin/python'),str(p.root/'tools/export_demonstrations.py'),str(request)]):
        info=json.loads((output/'lerobot/meta/info.json').read_text())
        seal(output,job['id'],{'kind':'dataset','device_id':p.device_id,'source_kind':'h1-demonstration-bundle',
            'source_episode_ids':job['spec']['dataset_ids'],'exported_windows':[{'episode_id':m['episode_id'],'window':wi+1,'samples':len(rows),'first_timestamp_s':rows[0]['timestamp_s'],'last_timestamp_s':rows[-1]['timestamp_s']} for m,runs_ in values for wi,rows in enumerate(runs_)],
            'source_manifest_hashes':[digest(f/'manifest.json') for f in roots],
            'leader_profile_version':meta['leader_profile_version'],'mapping_version':meta['mapping_version'],
            'robot_model':'xr-aih1','action_contract':meta['action_contract'],'calibration_version':meta['calibration_version'],'policy_features':meta.get('policy_features'),
            'provenance':'real H1 leader accepted actions; cache receipt timing validated','task':meta['task'],
            'fps':meta['fps'],'samples':info['total_frames'],'episodes':info['total_episodes'],'synthetic':False})
        p.update_job(job['id'],state='SUCCEEDED',progress=100,dataset_id=job['id'])


def register(app,p,trainer):
    @app.post('/api/v1/dataset-exports',dependencies=[Depends(trainer)])
    def create(body:ExportSpec,x_idempotency_key:str|None=Header(None)):
        ids=body.dataset_ids
        if len(set(ids))!=len(ids):raise ValueError('片段不可重复')
        for v in ids:folder(p,safe_id(v))
        with p.lock:
            p.free_check()
            job,new=p.new_job('dataset-export',body.model_dump(),x_idempotency_key)
            if new:p.launch(job,lambda j:export(p,j))
            return job
