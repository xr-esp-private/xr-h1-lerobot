import json
import math
import threading
import time
import httpx
from fastapi import APIRouter,Depends,Header,Body
from pydantic import BaseModel,Field
from typing import Literal
from .core import safe_id
from .follow_execution import Execution
from .follow_sender import run,LocalTarget


class FollowJob(BaseModel):
    target_device_id:str|None=None
    mode:str='rehearsal'
    source:str='synthetic'
    task:str=Field(default='双臂跟随软件演练',min_length=1,max_length=500)
    duration_s:float=Field(default=10,ge=1,le=60)
    open_ended:bool=False
    observe_only:bool=False
    async_replan:bool=False
    policy_chunk_points:int|None=Field(default=None,ge=1,le=50)
    work_entry:str="auto"
    fps:float=Field(default=5,ge=1,le=5)
    velocity:float=Field(default=.1745329252,ge=.01745329252,le=.1745329252,strict=True,allow_inf_nan=False)
    ttl_ms:int=Field(default=1000,ge=100,le=1000)
    cameras:list[str]=Field(default=['left'],min_length=1,max_length=3)
    record:bool=False
    model_id:str|None=None
    confirm:bool=False
    start_mode:str='absolute'
    purpose:str='record'
    velocity_mode:str='constant'
    backend:Literal['auto','torch','onnx_cpu']='auto'
    transport:str='wired'
    continuous:bool=False
    speed_mode:str='limited'
    handheld_capture:bool=False
    active_side:str='both'
    work_pose:dict|None=None




def register(app,p,admin):
    from .wired_teleop import validate_target
    wired = True
    @app.post('/api/v1/follow-jobs', dependencies=[Depends(admin)])
    def start(body:FollowJob,x_idempotency_key:str|None=Header(None)):
        spec=body.model_dump()
        if spec['transport']=='wired' and spec['source']=='leader':
            # The OEM seven-angle topic does not consume a velocity vector.
            spec['velocity_mode']='position'
        # 2026-11-03 用户定稿:策略试跑与整机本地运行一致——开放时长,由用户停止
        if spec.get('open_ended'):
            if spec['source']=='leader':raise ValueError('示教会话时长由采集流程管理')
            spec['duration_s']=60.  # 占位:run()按open_ended取inf
        if spec['handheld_capture']:
            capture=getattr(p,'handheld_capture',None)
            if not capture or not capture.enabled or capture.state!='PREPARING' or capture.token!=x_idempotency_key:raise ValueError('请通过本轮手柄采集准备启动会话')
        if spec['mode'] not in ('rehearsal','hardware') or spec['source'] not in ('synthetic','leader','policy'):raise ValueError('模式或来源错误')
        if spec['work_entry']=='auto':spec['work_entry']='nearest' if spec['source']=='policy' and spec['mode']=='hardware' else 'home'
        if spec['work_entry'] not in ('home','nearest'):raise ValueError('作业位接入方式错误')
        if spec['work_entry']=='nearest' and (spec['source']!='policy' or spec['mode']!='hardware'):raise ValueError('就近接入仅支持整机策略任务')
        if spec['policy_chunk_points'] is not None and spec['source']!='policy':raise ValueError('动作块点数仅支持策略任务')
        if spec['async_replan'] and (spec['source']!='policy' or spec['record']):raise ValueError('并行重规划仅支持非录制策略任务')
        if spec['observe_only'] and (spec['source']!='policy' or spec['mode']!='hardware' or spec['record']):raise ValueError('真实观测只推理仅支持不录制的策略任务')
        if spec['mode']=='hardware' and (not body.target_device_id or body.source=='synthetic' or not spec['observe_only'] and body.confirm is not True):raise ValueError('真机需显式目标、真实来源和确认')
        if spec['transport'] not in ('wired',) or spec['velocity_mode'] not in ('constant','adaptive','position'):raise ValueError('通信或速度模式错误')
        wired_policy=(wired and spec['transport']=='wired' and spec['source']=='policy' and spec['mode']=='hardware'
                      and not spec['record'] and not spec['handheld_capture'])
        local_rehearsal=wired and spec['source']=='policy' and spec['mode']=='rehearsal' and not body.target_device_id
        if spec['transport'] in ('ros2','wired') and (spec['source']!='leader' or spec['mode']!='hardware') and not (wired_policy or local_rehearsal):
            raise ValueError('ROS2随动目前使用示教真机')
        if spec['transport']=='wired' and not (wired and (spec['handheld_capture'] or wired_policy or local_rehearsal)):
            raise ValueError('请从网页的手柄跟随采集入口启动原厂有线会话')
        if wired and spec['transport']!='wired' and not local_rehearsal:
            raise ValueError('原厂有线模式仅接受手柄跟随或本机策略')
        if spec['speed_mode'] not in ('limited','source'):raise ValueError('速度模式错误')
        if spec['continuous'] and spec['speed_mode']!='source':raise ValueError('持续模式需原速随动接口')
        if (spec['continuous'] or spec['speed_mode']=='source') and (spec['source']!='leader' or spec['velocity_mode'] not in ('adaptive','position')):raise ValueError('持续原速模式需ROS2示教动态跟随')
        if spec['velocity_mode']=='adaptive' and spec['source']!='leader':raise ValueError('自动跟速仅用于示教')
        if spec['start_mode'] not in ('absolute','relative') or spec['start_mode']=='relative' and spec['source']!='leader':raise ValueError('当前位置起步仅支持示教来源')
        if spec['source']=='policy':
            safe_id(spec['model_id'])
            if spec['ttl_ms']<=1000/spec['fps']+100:raise ValueError('策略发送间隔需小于TTL并留出网络余量，请提高频率或TTL')
        if len(set(spec['cameras']))!=len(spec['cameras']) or any(c not in ('left','right','head') for c in spec['cameras']):raise ValueError('相机错误')
        if body.target_device_id:
            validate_target(p,body.target_device_id)
        elif spec['record']:raise ValueError('本机演练不录制真实数据，请选择采集端')
        with p.lock:
            from .official_workflow import reject_official_owner
            reject_official_owner(p)
            if spec['source']=='policy' and not (p.var/'models'/spec['model_id']/'manifest.json').is_file():
                raise ValueError('本机未找到该模型')
            if spec['source']=='policy' and json.loads((p.var/'models'/spec['model_id']/'manifest.json').read_text()).get('engine') == 'onero-official-0.6.1':
                raise ValueError('官方模型请使用官方策略运行入口')
            job,new=p.new_job('follow-control',spec,x_idempotency_key)
            if new:
                kinds=('training','inference','follow-control')
                if any(j['kind'] in kinds and j['id']!=job['id'] and j['state'] in ('QUEUED','RUNNING','VALIDATING') for j in p.db.all('job')):
                    p.update_job(job['id'],state='FAILED',error='训练/推理/跟随任务冲突');raise ValueError('请先结束训练/推理/跟随任务')
                if spec['handheld_capture']:p.handheld_capture.job_id=job['id']
                p.launch(job,lambda j:run(p,j))
            return job

    p.start_follow_job=lambda spec,key:start(FollowJob(**spec),key)
