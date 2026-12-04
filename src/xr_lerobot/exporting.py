import json
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi import Depends,Header
from pydantic import BaseModel,Field
from .core import atomic_json,digest,safe_id
from .demonstrations import bundle
from .runtime_env import official_python
from .training import worker,seal
from .dataset_management import folder

class ExportSpec(BaseModel):
    dataset_ids:list[str]=Field(min_length=2,max_length=100)
    # 2026-11-02 用户定稿:导出降采样下拉。'none'=原始分辨率;'WxH'仅允许缩小
    #(如'640x480')。图像缩放属显式选择,记录进封存清单,绝不静默改。
    downsample:str='none'


def export(p,job):
    roots=[folder(p,safe_id(v)) for v in job['spec']['dataset_ids']]
    # 全量校验(哈希/对齐)在本任务内做:创建时仅轻检查,弹窗即出
    p.update_job(job['id'],note='校验数据完整性（8GB约半分钟）…')
    values=bundle(roots);meta=values[0][0];destination=folder(p,job['id'])
    request=p.var/'jobs'/job['id']/'export-request.json';request.parent.mkdir(exist_ok=True)
    ds_spec=job['spec'].get('downsample') or 'none'
    if ds_spec!='none':
        try:
            w,hh=(int(v) for v in ds_spec.lower().split('x'))
            assert w>0 and hh>0
        except Exception:
            raise ValueError('降采样参数需为 none 或 WxH(如 640x480)')
    # 2026-11-03 用户要求:作业环境随训练集透传——取源片段一致的环境
    # (同一起点绑定采集,不一致时拒绝,避免混合环境被误当同一分布)。
    environments=[]
    for f in roots:
        em=json.loads((f/'manifest.json').read_text()).get('environment')
        if isinstance(em,dict) and any(k in em for k in ('lift_position_m','head','position_rad')):
            environments.append({k:em[k] for k in ('id','saved_at','lift_position_m','head','position_rad','gripper_opening','return_trajectory','robot_return_trajectory') if em.get(k) is not None})
    environment=environments[0] if environments else None
    if meta.get('active_side','both')!='both':
        from .capture_scope import apply_scope
        apply_scope({'active_side':meta['active_side'],'work_pose':environment},[0.]*14)
        if len({e.get('id') for e in environments})>1:raise ValueError('单臂片段作业姿态版本不同，请分开导出')
    if len(environments)>1:
        lifts={round(e.get('lift_position_m',0),3) for e in environments}
        heads={json.dumps(e.get('head'),sort_keys=True) for e in environments}
        if len(lifts)>1 or len(heads)>1:
            raise ValueError('所选片段的采集环境不一致（升降/头部不同），请分开导出与训练')
    # Failed or cancelled exports never enter the dataset library. Staging in
    # the job folder also lets terminal job cleanup remove interrupted output.
    with TemporaryDirectory(prefix='export-', dir=request.parent) as staging:
        output=Path(staging)
        atomic_json(request,{'folders':[str(f) for f in roots],'output':str(output/'lerobot'),'downsample':ds_spec})
        if not worker(p,job,[str(official_python()),str(p.root/'tools/export_demonstrations.py'),str(request)]):
            return
        info=json.loads((output/'lerobot/meta/info.json').read_text())
        seal(output,job['id'],{'kind':'dataset','device_id':p.device_id,'source_kind':'h1-demonstration-bundle',
            'source_episode_ids':job['spec']['dataset_ids'],'exported_windows':[{'episode_id':m['episode_id'],'window':wi+1,'samples':len(rows),'first_timestamp_s':rows[0]['timestamp_s'],'last_timestamp_s':rows[-1]['timestamp_s']} for m,runs_ in values for wi,rows in enumerate(runs_)],
            'source_manifest_hashes':[digest(f/'manifest.json') for f in roots],
            'leader_profile_version':meta['leader_profile_version'],'mapping_version':meta['mapping_version'],
            'downsample':ds_spec,'environment':environment,'active_side':meta.get('active_side','both'),
            'robot_model':'xr-aih1','action_contract':meta['action_contract'],'calibration_version':meta['calibration_version'],'policy_features':meta.get('policy_features'),
            'provenance':'real H1 leader accepted actions; cache receipt timing validated','task':meta['task'],
            'fps':meta['fps'],'samples':info['total_frames'],'episodes':info['total_episodes'],'synthetic':False})
        with p.lock:
            if destination.exists():
                raise FileExistsError(destination)
            output.rename(destination)
            p.update_job(job['id'],state='SUCCEEDED',progress=100,dataset_id=job['id'])


def register(app,p,trainer):
    @app.post('/api/v1/dataset-exports',dependencies=[Depends(trainer)])
    def create(body:ExportSpec,x_idempotency_key:str|None=Header(None)):
        ids=body.dataset_ids
        if len(set(ids))!=len(ids):raise ValueError('片段不可重复')
        spec=body.downsample
        if spec!='none':
            try:
                w,h=(int(v) for v in spec.lower().split('x'));assert w>0 and h>0
            except Exception:raise ValueError('降采样参数需为 none 或 WxH(如 640x480)')
        with p.lock:
            for v in ids:
                if not (folder(p,safe_id(v))/'manifest.json').is_file():
                    raise FileNotFoundError(v)
            p.free_check()
            job,new=p.new_job('dataset-export',body.model_dump(),x_idempotency_key)
            if new:p.launch(job,lambda j:export(p,j))
            return job
