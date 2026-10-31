import base64
import copy
import json
import math
import threading
import os
import time
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from xr_lerobot.core import Platform,atomic_json,digest,SCHEMA
from xr_lerobot.app import create_app
from xr_lerobot.action_adapter import JOINT_NAMES
from xr_lerobot.follow_driver import FakeDriver
from xr_lerobot.follow_execution import Execution
from xr_lerobot.follow_sender import LocalTarget,run
from xr_lerobot.action_recording import ActionRecorder
from xr_lerobot.demonstrations import bundle,inspect

SPEC={'mode':'rehearsal','source':'leader','task':'测试','leader_profile_version':'leader-v1','mapping_version':'map-v1','record':False,'ttl_ms':500}
def platform(tmp_path,role='collector',**extra):return Platform(tmp_path,{'role':role,'name':'test','host':'192.168.5.47','port':8092,'min_free_bytes':0,**extra})
def body(seq=1,**extra):return {'seq':seq,'joint_names':JOINT_NAMES,'position_rad':[.02]*14,'unit':'rad','leader_profile_version':'leader-v1','mapping_version':'map-v1',**extra}


def test_execution_ownership_retries_restart(tmp_path):
    p=platform(tmp_path);clock=[10.];e=Execution(p,clock=lambda:clock[0]);s=e.begin(SPEC,'peer','key')
    assert s['execution'] is False
    assert e.begin(SPEC,'peer','key')['id']==s['id']
    with pytest.raises(ValueError):e.get(s['id'],'intruder')
    with pytest.raises(ValueError):e.begin(SPEC,'peer','other')
    ack=e.update(s['id'],body(),'peer');assert ack['seq']==1
    assert e.update(s['id'],body(),'peer')==ack
    assert len((p.var/'jobs'/s['id']/'accepted-actions.jsonl').read_text().splitlines())==1
    with pytest.raises(ValueError):e.update(s['id'],body(position_rad=[.03]*14),'peer')
    e.update(s['id'],body(2),'peer')
    with pytest.raises(ValueError):e.update(s['id'],body(),'peer')
    # 2026-10-27 用户要求：目标流中断不再判死会话，恢复帧自动重新获取流继续。
    clock[0]=10.51;e.poll();assert e.get(s['id'],'peer')['state']=='ACTIVE'
    ack=e.update(s['id'],body(3),'peer');assert ack['seq']==3 and e.driver.begins==2
    e.stop(s['id'],'peer');assert e.get(s['id'],'peer')['state']=='STOPPED'
    assert e.begin(SPEC,'peer','key')['state']=='STOPPED'
    s2=e.begin(SPEC,'peer','new');restarted=Execution(p)
    assert restarted.get(s2['id'],'peer')['state']=='INTERRUPTED'
    e.close()


def test_stream_gap_keeps_session_and_resumes_without_operator(tmp_path):
    p=platform(tmp_path);clock=[10.];e=Execution(p,clock=lambda:clock[0]);s=e.begin(SPEC,'admin','key')
    assert e.update(s['id'],body(),'admin')['seq']==1
    clock[0]+=3.  # 网络中断3秒：watchdog不再判死，机械臂保持
    e.poll();assert e.get(s['id'],'admin')['state']=='ACTIVE'
    assert e.update(s['id'],body(2),'admin')['seq']==2  # 恢复后自动继续
    assert e.driver.begins==2
    e.poll();assert e.get(s['id'],'admin')['state']=='ACTIVE'
    e.close()

@pytest.mark.parametrize('change',[{'unit':'degree'},{'position_rad':[True]*14},{'position_rad':[math.nan]*14},
    {'joint_names':['x']*14},{'seq':True},{'leader_profile_version':'changed'},{'mapping_version':'changed'},{'position_rad':[.5]*14}])
def test_invalid_targets_do_not_reach_driver(tmp_path,change):
    p=platform(tmp_path);e=Execution(p);s=e.begin(SPEC,'admin','key')
    with pytest.raises(ValueError):e.update(s['id'],body(**change),'admin')
    assert e.get(s['id'],'admin')['received_count']==0;e.close()


def test_hardware_defaults_off_and_model_contract(tmp_path):
    p=platform(tmp_path);e=Execution(p,factory=lambda:pytest.fail('no hardware reads'))
    with pytest.raises(ValueError,match='尚未启用'):e.begin({**SPEC,'mode':'hardware','confirm':True},'admin','key')
    p.config['allow_hardware_execution']=True;e=Execution(p,factory=FakeDriver)
    with pytest.raises(ValueError,match='合同不匹配'):e.begin({**SPEC,'mode':'hardware','confirm':True},'admin','key')


def test_driver_reject_and_audit_disk_failure_stop_session(tmp_path,monkeypatch):
    p=platform(tmp_path);e=Execution(p);s=e.begin(SPEC,'admin','key')
    monkeypatch.setattr(e.driver,'update',lambda *a:(_ for _ in ()).throw(ValueError('right rejected')))
    with pytest.raises(ValueError):e.update(s['id'],body(),'admin')
    assert e.get(s['id'],'admin')['state']=='FAILED' and e.live_id is None
    s=e.begin(SPEC,'admin','next')
    from pathlib import Path
    original=Path.open
    def full(path,*a,**kw):
        if path.name=='accepted-actions.jsonl':raise OSError('ENOSPC')
        return original(path,*a,**kw)
    monkeypatch.setattr(Path,'open',full)
    with pytest.raises(OSError):e.update(s['id'],body(),'admin')
    assert e.get(s['id'],'admin')['state']=='FAILED' and e.live_id is None


def test_rehearsal_sender_and_api_roles(tmp_path):
    p=platform(tmp_path,'trainer')
    spec={'mode':'rehearsal','source':'synthetic','task':'test','duration_s':.2,'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':500}
    j,_=p.new_job('follow-control',spec);run(p,j)
    result=p.db.get('job',j['id']);assert result['state']=='SUCCEEDED' and result['result']['sent']>=2 and not result['result']['execution']
    assert not list((p.var/'datasets').iterdir())
    c=TestClient(create_app(p,False),base_url='http://testserver:8092')
    assert c.post('/api/v1/follow-sessions',json=SPEC).status_code==403
    assert c.post('/api/v1/follow-jobs',json={**spec,'duration_s':1,'mode':'hardware'}).status_code==409
    collector=platform(tmp_path/'collector');c=TestClient(create_app(collector,False),base_url='http://testserver:8092')
    assert c.post('/api/v1/follow-jobs',json={}).status_code==403
    assert c.post('/api/v1/follow-sessions',json=SPEC,headers={'X-Idempotency-Key':'k'}).status_code==200
    collector.follow_execution.close()


def test_policy_sender_uses_same_stream(tmp_path):
    p=platform(tmp_path,'trainer');mid='model';m=p.var/'models'/mid;m.mkdir();(m/'manifest.json').write_text(json.dumps({'policy':'smolvla','files':[]}))
    class Policy:
        def __init__(self,*a):pass
        def predict(self,obs,task):assert obs['valid'] and task=='test';return [[.01]*14,[.02]*14]
        def close(self):pass
    spec={'mode':'rehearsal','source':'policy','model_id':mid,'task':'test','duration_s':.3,'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':1000}
    j,_=p.new_job('follow-control',spec);run(p,j,policy_factory=Policy)
    assert p.db.get('job',j['id'])['result']['sent']==2


def test_recording_marks_simulation_observation_only(tmp_path):
    p=platform(tmp_path);t=LocalTarget(p);jpeg=base64.b64decode(t.observation(['left'])['images']['left']);seq=[0]
    def camera(c):seq[0]+=1;return jpeg,str(seq[0]),0.
    def make(p,s,snapshot):return ActionRecorder(p,s,snapshot,camera)
    e=Execution(p,recorder_factory=make);s=e.begin({**SPEC,'record':True},'admin','key')
    for i in range(1,6):e.update(s['id'],body(i),'admin');time.sleep(.07)
    recorder=e.recorder;e.stop(s['id'],'admin');recorder.thread.join(6)
    j=p.db.get('job',s['dataset_id']);assert j['state']=='SUCCEEDED'
    m=json.loads((p.var/'datasets'/s['dataset_id']/'manifest.json').read_text());assert m['category']=='observation-only' and m['synthetic'] is True
    assert m['samples']>=2


def expert_fixture(p,did='expert',contract=None):
    target=LocalTarget(p);jpeg=base64.b64decode(target.observation(['left'])['images']['left'])
    f=p.var/'datasets'/did;f.mkdir();rows=[]
    for i in range(4):
        path=f'frames/left/{i}.jpg';(f/path).parent.mkdir(exist_ok=True,parents=True);(f/path).write_bytes(jpeg)
        rows.append({'timestamp_s':i*.2,'joint_names':JOINT_NAMES,'position_rad':[.01]*14,'action':[.02]*14,'action_seq':i+1,'action_age_s':.01,'state_valid':True,'valid':True,
            'images':{'left':{'path':path,'valid':True,'alignment_bound_s':.03}}})
    (f/'observations.jsonl').write_text(''.join(json.dumps(v)+'\n' for v in rows))
    c={**FakeDriver().contract,'calibration_sha256':'f'*64} if contract is None else contract
    meta={'schema':SCHEMA,'episode_id':did,'kind':'dataset','state':'SEALED','category':'trainable','source_kind':'h1-follow','source':'leader','synthetic':False,
        'action_contract':c,'calibration_version':c['calibration_sha256'],'leader_profile_version':'leader-v1','mapping_version':'map-v1','fps':5,'cameras':['left'],'task':'fixture test only'}
    meta['files']=[{'path':str(v.relative_to(f)),'size':v.stat().st_size,'sha256':digest(v)} for v in f.rglob('*') if v.is_file()]
    atomic_json(f/'manifest.json',meta);return f


def test_expert_export_contract_and_corruption(tmp_path):
    p=platform(tmp_path,'trainer');a=expert_fixture(p,'a');b=expert_fixture(p,'b')
    assert len(bundle([a,b]))==2
    m=json.loads((b/'manifest.json').read_text());m['mapping_version']='changed';atomic_json(b/'manifest.json',m)
    with pytest.raises(ValueError,match='不一致'):bundle([a,b])
    m['mapping_version']='map-v1';m['synthetic']=True;atomic_json(b/'manifest.json',m)
    with pytest.raises(ValueError,match='真实H1'):inspect(b)
    (a/'frames/left/0.jpg').write_bytes(b'bad')
    with pytest.raises(ValueError,match='哈希'):inspect(a)


def test_export_alignment_matches_recorder_and_skips_bad_frame(tmp_path):
    """2026-10-31定稿:对齐界=2×周期(与录制一致),超限帧跳过不拦整段;行级valid不门禁。"""
    p=platform(tmp_path,'trainer');a=expert_fixture(p,'a')
    rows=[json.loads(l) for l in (a/'observations.jsonl').read_text().splitlines()]
    rows[2]['valid']=False                                   # 旧质量标记,字段完整→保留(处于合格连续段内)
    rows[1]['images']['left']['alignment_bound_s']=.45       # 超2×周期(5fps→0.4s)→仅跳过该帧
    (a/'observations.jsonl').write_text(''.join(json.dumps(v)+'\n' for v in rows))
    m=json.loads((a/'manifest.json').read_text())
    v=a/'observations.jsonl'
    for f in m['files']:
        if f['path']=='observations.jsonl':f.update(size=v.stat().st_size,sha256=digest(v))
    atomic_json(a/'manifest.json',m)
    mm,runs=inspect(a)
    ts=[f['timestamp_s'] for r in runs for f in r]
    assert rows[1]['timestamp_s'] not in ts and rows[2]['timestamp_s'] in ts
    assert ts==pytest.approx([.4,.6]) and all(len(r)>=2 for r in runs)


def test_sender_cancel_does_not_leave_active_session(tmp_path):
    p=platform(tmp_path,'trainer');target=LocalTarget(p)
    spec={'mode':'rehearsal','source':'synthetic','task':'test','duration_s':1,'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':500}
    j,_=p.new_job('follow-control',spec);p.stops[j['id']].set();run(p,j,target_factory=lambda:target)
    assert p.db.get('job',j['id'])['state']=='CANCELLED' and target.engine.live_id is None


def test_system_bridge_partial_rejection_halts_both_sides(monkeypatch):
    import hashlib,importlib.util
    from pathlib import Path
    root=Path(__file__).parents[1]
    module_spec=importlib.util.spec_from_file_location('bridge',root/'tools/driver_bridge.py')
    bridge=importlib.util.module_from_spec(module_spec);module_spec.loader.exec_module(bridge)
    profile=json.dumps({'applied':True,'joints':{n:{'direction':1,'motor_reference_rad':0} for n in JOINT_NAMES}}).encode()
    state={'contract_version':3,'stream_protocol':1,'calibration_sha256':hashlib.sha256(profile).hexdigest(),
        'joints':[{'side':side,'index':i,'valid':True,'feedback_age_us':0,'joint_position_rad':0,'rated_effort_nm':1} for side in ('left','right') for i in range(1,8)]}
    monkeypatch.setattr(Path,'read_bytes',lambda path:profile)
    calls=[]
    class Backend:
        def call(self,method,signature=None,values=()):
            calls.append((method,signature,values))
            if method=='GetState':return (json.dumps(state),)
            return (False,'busy','') if method=='BeginJointStream' and values[1]=='right' else (True,'ok','')
    with pytest.raises(ValueError,match='right'):
        bridge.stream_operation(Backend(),{'operation':'stream_begin','id':'test','positions':[0]*14,'velocity':.05,'ttl_ms':500})
    assert [v[2][0] for v in calls if v[0]=='Halt']==['test-left','test-right']
    assert next(v[1] for v in calls if v[0]=='BeginJointStream')=='(ssa(yddd)u)'
    state['calibration_sha256']='changed'
    with pytest.raises(ValueError,match='已加载版本不同'):bridge.stream_operation(Backend(),{'operation':'snapshot'})


def test_rehearsal_observation_never_opens_system_driver(tmp_path,monkeypatch):
    import xr_lerobot.follow_execution_api as module
    monkeypatch.setattr(module,'SystemDriver',lambda p:pytest.fail('no real driver reads'))
    p=platform(tmp_path);c=TestClient(create_app(p,False),base_url='http://testserver:8092')
    result=c.get('/api/v1/follow-observation?mode=rehearsal')
    assert result.status_code==200 and result.json()['synthetic'] is True


def test_sender_policy_cancel_and_rejection_states(tmp_path):
    p=platform(tmp_path,'trainer');m=p.var/'models'/'m';m.mkdir();(m/'manifest.json').write_text(json.dumps({'policy':'smolvla','files':[]}))
    class SlowPolicy:
        def __init__(self,*a):pass
        def predict(self,*a):p.stops[j['id']].set();raise ValueError('cancelled')
        def close(self):pass
    spec={'mode':'rehearsal','source':'policy','model_id':'m','task':'test','duration_s':1,'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':500}
    j,_=p.new_job('follow-control',spec);run(p,j,policy_factory=SlowPolicy)
    assert p.db.get('job',j['id'])['state']=='CANCELLED'


def test_follow_configuration_locked_until_finish(tmp_path):
    from xr_lerobot.leader.reader import Leader
    leader=Leader(platform(tmp_path,'trainer'));leader.following='job'
    with pytest.raises(ValueError,match='跟随中'):leader.busy()
    leader.following=None;leader.busy()


def test_audit_directory_failure_and_stop_failure(tmp_path,monkeypatch):
    from pathlib import Path
    p=platform(tmp_path);driver=FakeDriver();e=Execution(p,factory=lambda:driver);s=e.begin(SPEC,'admin','key')
    original=Path.mkdir
    def full(path,*a,**kw):
        if path.name==s['id']:raise OSError('ENOSPC mkdir')
        return original(path,*a,**kw)
    monkeypatch.setattr(Path,'mkdir',full)
    with pytest.raises(OSError):e.update(s['id'],body(),'admin')
    assert driver.active is None and e.live_id is None and e.get(s['id'],'admin')['state']=='FAILED'
    monkeypatch.setattr(Path,'mkdir',original)
    s=e.begin(SPEC,'admin','next')
    monkeypatch.setattr(driver,'finish',lambda *a:(_ for _ in ()).throw(ValueError('finish refused')))
    assert e.stop(s['id'],'admin')['state']=='FAILED'


def test_stop_does_not_wait_for_video_finalization(tmp_path):
    p=platform(tmp_path);release=threading.Event()
    class Recorder:
        def __init__(self,*a):
            self.errors=[];self.job={'id':'record'};self.failed=threading.Event()
            self.thread=threading.Thread(target=lambda:release.wait(5),daemon=True);self.thread.start()
        def finish(self,wait=False):
            if wait:self.thread.join(6)
    driver=FakeDriver();e=Execution(p,factory=lambda:driver,recorder_factory=Recorder)
    s=e.begin({**SPEC,'record':True},'admin','key');started=time.monotonic()
    assert e.stop(s['id'],'admin')['state']=='STOPPED'
    assert time.monotonic()-started<.5 and driver.active is None
    with pytest.raises(ValueError,match='封存'):e.begin(SPEC,'admin','next')
    release.set();e.recorder.thread.join(1);e.close()


def test_begin_persistence_failure_stops_started_recorder(tmp_path,monkeypatch):
    p=platform(tmp_path);driver=FakeDriver();recorders=[]
    class Recorder:
        def __init__(self,*a):self.errors=[];self.job={'id':'record'};self.stopped=False;recorders.append(self)
        def finish(self,wait=False):self.stopped=True
    e=Execution(p,factory=lambda:driver,recorder_factory=Recorder);save=e.save
    def fail(s):
        if s['state']=='ACTIVE':raise OSError('disk full')
        return save(s)
    monkeypatch.setattr(e,'save',fail)
    with pytest.raises(OSError):e.begin({**SPEC,'record':True},'admin','key')
    assert recorders[0].stopped and driver.active is None and e.live_id is None


def test_finish_bridge_attempts_both_even_when_left_fails():
    import importlib.util
    from pathlib import Path
    spec=importlib.util.spec_from_file_location('bridge',Path(__file__).parents[1]/'tools/driver_bridge.py')
    bridge=importlib.util.module_from_spec(spec);spec.loader.exec_module(bridge);calls=[]
    class Backend:
        def call(self,method,signature=None,values=()):
            calls.append(values[0])
            if values[0].endswith('left'):raise ValueError('bus timeout')
            return (True,'ok','')
    with pytest.raises(ValueError,match='left'):bridge.stream_operation(Backend(),{'operation':'stream_finish','id':'test'})
    assert calls==['test-left','test-right']


@pytest.mark.parametrize('fault',['stale','version'])
def test_sender_stale_or_changed_leader_stops_session(tmp_path,fault):
    p=platform(tmp_path,'trainer');target=LocalTarget(p)
    class Leader:
        lock=threading.RLock();following=None
        mapping={'id':'map-v1','joints':[{'source':n,'target':n} for n in JOINT_NAMES]}
        count=0
        def busy(self):pass
        def state(self):
            self.count+=1
            return {'joint_names':JOINT_NAMES,'position_rad':[0.]*14,'valid':not(fault=='stale' and self.count>2),
                'seq':self.count,'leader_profile_version':'leader-v1' if self.count<=2 or fault=='stale' else 'changed'}
    p.leader=Leader()
    spec={'mode':'rehearsal','source':'leader','task':'test','duration_s':1,'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':500}
    j,_=p.new_job('follow-control',spec);run(p,j,target_factory=lambda:target)
    assert p.db.get('job',j['id'])['state']=='FAILED' and target.engine.live_id is None and p.leader.following is None


def test_policy_interval_must_fit_receiver_lease(tmp_path):
    p=platform(tmp_path,'trainer');c=TestClient(create_app(p,False),base_url='http://testserver:8092')
    r=c.post('/api/v1/follow-jobs',json={'source':'policy','model_id':'m','fps':1,'ttl_ms':1000},headers={'X-Idempotency-Key':'key'})
    assert r.status_code==409 and 'TTL' in r.json()['detail']


def test_hardware_leader_requires_raw_and_logical_source_trace(tmp_path):
    p=platform(tmp_path,allow_hardware_execution=True);driver=FakeDriver()
    e=Execution(p,factory=lambda:driver)
    s=e.begin({**SPEC,'mode':'hardware','confirm':True,'action_contract':driver.contract},'admin','key')
    with pytest.raises(ValueError,match='原始反馈'):e.update(s['id'],body(),'admin')
    trace={'seq':1,'joint_names':JOINT_NAMES,'position_rad':[.01]*14,'raw_motor_rad':[.2]*14,'feedback_age_max_s':.01,'frame_span_s':.02}
    ack=e.update(s['id'],body(leader_observation=trace),'admin')
    assert ack['leader_observation']==trace and ack['position_rad']==[.02]*14
    assert e.update(s['id'],body(leader_observation=trace),'admin')==ack
    e.stop(s['id'],'admin')


def test_audit_latency_does_not_extend_driver_lease(tmp_path,monkeypatch):
    p=platform(tmp_path);clock=[10.];e=Execution(p,clock=lambda:clock[0]);s=e.begin(SPEC,'admin','key');save=e.save
    def slow(s):
        if s.get('seq')==1 and s['state']=='ACTIVE':clock[0]+=.4
        return save(s)
    monkeypatch.setattr(e,'save',slow)
    e.update(s['id'],body(),'admin');clock[0]=10.51;e.poll()
    # 断流不判死；审计慢也不能把死会话救活——恢复需重新获取流
    assert e.get(s['id'],'admin')['state']=='ACTIVE'
    assert e.update(s['id'],body(2),'admin')['seq']==2 and e.driver.begins==2
    e.close()


def test_driver_state_endpoint_only_reads_and_closes_without_images(tmp_path,monkeypatch):
    calls=[]
    class Driver:
        def __init__(self,p):calls.append('construct')
        def snapshot(self):calls.append('snapshot');return {'valid':True,'contract':{'fixture':True}}
        def close(self):calls.append('close')
    monkeypatch.setattr('xr_lerobot.follow_execution_api.SystemDriver',Driver)
    p=platform(tmp_path)
    with TestClient(create_app(p,False),base_url='http://testserver:8092') as c:
        r=c.get('/api/v1/follow-driver-state');assert r.status_code==200 and r.json()['valid']
    assert calls==['construct','snapshot','close'] and p.db.all('job')==[]
    p=platform(tmp_path/'trainer','trainer')
    with TestClient(create_app(p,False),base_url='http://testserver:8092') as c:assert c.get('/api/v1/follow-driver-state').status_code==403


def test_dynamic_recording_segments_within_session(tmp_path):
    p=platform(tmp_path);t=LocalTarget(p);jpeg=base64.b64decode(t.observation(['left'])['images']['left']);seq=[0]
    def camera(c):seq[0]+=1;return jpeg,str(seq[0]),0.
    def make(p,s,snapshot):return ActionRecorder(p,s,snapshot,camera)
    e=Execution(p,recorder_factory=make);s=e.begin(SPEC,'admin','key')
    with pytest.raises(ValueError,match='没有正在录制'):e.recording(s['id'],{'action':'stop'},'admin')
    r=e.recording(s['id'],{'action':'start','task':'抓起杯子放到盒子里','cameras':['left'],'fps':5},'admin')
    assert r['recording']['task']=='抓起杯子放到盒子里' and r['recording']['dataset_id'] in r['segments']
    with pytest.raises(ValueError,match='正在录制'):e.recording(s['id'],{'action':'start'},'admin')
    for i in range(1,6):e.update(s['id'],body(i,gripper_position=[0.,1.]),'admin');time.sleep(.07)
    r2=e.recording(s['id'],{'action':'stop'},'admin')
    assert r2['sealing']['dataset_id']==r['recording']['dataset_id'] and 'recording' not in r2
    with pytest.raises(ValueError,match='封存'):e.recording(s['id'],{'action':'start'},'admin')
    e.last_recorder.thread.join(6)
    m=json.loads((p.var/'datasets'/r['recording']['dataset_id']/'manifest.json').read_text())
    assert m['task']=='抓起杯子放到盒子里' and m['samples']>=2
    rows=[json.loads(l) for l in (p.var/'datasets'/r['recording']['dataset_id']/'observations.jsonl').read_text().splitlines()]
    assert rows and rows[0]['gripper_position']==[0.,1.] and 'gripper_opening' in rows[0]
    # 会话仍在：可以继续录第二段
    r3=e.recording(s['id'],{'action':'start','task':'第二段'},'admin')
    e.recording(s['id'],{'action':'stop'},'admin');e.last_recorder.thread.join(6)
    assert len(r3['segments'])==2
    e.stop(s['id'],'admin')


def test_dynamic_recording_guards(tmp_path):
    p=platform(tmp_path);e=Execution(p)
    s=e.begin({**SPEC,'record':True},'admin','key')  # 会话级录制与动态启动互斥
    with pytest.raises(ValueError,match='正在录制'):e.recording(s['id'],{'action':'start'},'admin')
    e.stop(s['id'],'admin');e.recorder and e.recorder.thread.join(6)
    s2=e.begin({**SPEC},'peer2','k2')
    with pytest.raises(ValueError,match='无权'):e.recording(s2['id'],{'action':'start'},'peer1')
    with pytest.raises(ValueError,match='录制指令'):e.recording(s2['id'],{'action':'pause'},'peer2')
    with pytest.raises(ValueError,match='任务文本'):e.recording(s2['id'],{'action':'start','task':''},'peer2')
    with pytest.raises(ValueError,match='相机'):e.recording(s2['id'],{'action':'start','cameras':['front']},'peer2')
    e.stop(s2['id'],'peer2')


def test_debug_purpose_session_rejects_recording(tmp_path):
    p=platform(tmp_path);t=LocalTarget(p);jpeg=base64.b64decode(t.observation(['left'])['images']['left']);seq=[0]
    def camera(c):seq[0]+=1;return jpeg,str(seq[0]),0.
    def make(p,s,snapshot):return ActionRecorder(p,s,snapshot,camera)
    e=Execution(p,recorder_factory=make)
    s=e.begin({**SPEC,'purpose':'debug'},'admin','key')
    with pytest.raises(ValueError,match='调试模式'):e.recording(s['id'],{'action':'start'},'admin')
    e.update(s['id'],body(1),'admin')
    e.stop(s['id'],'admin')
    s2=e.begin({**SPEC,'purpose':'record'},'admin','k2')  # 默认即录制用途
    assert s2['spec']['purpose']=='record'
    r=e.recording(s2['id'],{'action':'start','task':'t'},'admin');e.recording(s2['id'],{'action':'stop'},'admin')
    e.last_recorder.thread.join(6);e.stop(s2['id'],'admin')
    with pytest.raises(ValueError):e.begin({**SPEC,'purpose':'other'},'admin','k3')


def test_seal_skips_ffmpeg_and_trainer_generates_previews(tmp_path):
    import shutil
    p=platform(tmp_path);t=LocalTarget(p);jpeg=base64.b64decode(t.observation(['left'])['images']['left']);seq=[0]
    def camera(c):seq[0]+=1;return jpeg,str(seq[0]),0.
    def make(pp,s,snapshot):return ActionRecorder(pp,s,snapshot,camera)
    e=Execution(p,recorder_factory=make);s=e.begin({**SPEC,'record':True},'admin','key')
    for i in range(1,6):e.update(s['id'],body(i),'admin');time.sleep(.07)
    recorder=e.recorder;e.stop(s['id'],'admin');recorder.thread.join(6)
    folder=p.var/'datasets'/s['dataset_id']
    m=json.loads((folder/'manifest.json').read_text())
    assert m['quality']['previews']=='deferred-to-trainer'
    assert not any(f.endswith('.mp4') for f in os.listdir(folder))  # 整机不再合成视频
    if shutil.which('ffmpeg'):
        from xr_lerobot.action_recording import generate_previews
        assert not generate_previews(folder)
        assert (folder/'left.mp4').is_file()  # 训练端补生成


def test_ros_feed_frames_use_acquisition_alignment(tmp_path):
    """ROS直订阅路径:对齐预算=|状态采样-采集时刻|+管线估计,远小于HTTP路径。"""
    p=platform(tmp_path);t=LocalTarget(p);jpeg=base64.b64decode(t.observation(['left'])['images']['left'])
    class FakeFeed:
        def __init__(self):self.n=0
        def set_subscription(self,on):pass
        def frame(self,c,timeout=1.):
            self.n+=1
            now=time.monotonic()
            return {'jpeg':jpeg,'seq':self.n,'stamp_ns':0,'recv_mono':now,'pipeline_s':.012}
    feed=FakeFeed()
    def make(pp,s,snapshot):return ActionRecorder(pp,s,snapshot,ros_feed=feed)
    e=Execution(p,recorder_factory=make);s=e.begin({**SPEC,'record':True},'admin','key')
    for i in range(1,6):e.update(s['id'],body(i),'admin');time.sleep(.07)
    e.stop(s['id'],'admin');e.recorder.thread.join(6)
    folder=p.var/'datasets'/s['dataset_id']
    rows=[json.loads(l) for l in (folder/'observations.jsonl').read_text().splitlines()]
    assert rows
    for r in rows[:3]:
        v=r['images']['left']
        assert v['timestamp_kind']=='ros-acquisition-estimate'
        assert v['alignment_bound_s']<.18  # 采集对齐:远小于0.2s周期（负载余量）
        assert v['valid'] is True or r['action_age_s']>1/5
    m=json.loads((folder/'manifest.json').read_text())
    assert m['quality']['alignment_bound_max_s']<.18  # 帧对齐上限远小于周期（负载余量）


def test_stream_gap_resume_finishes_dead_stream_and_rebegins(tmp_path,monkeypatch):
    # 2026-10-27 用户要求：断流恢复时若旧流占用（begin被拒），先finish再重开，自动续跟
    p=platform(tmp_path);clock=[10.];e=Execution(p,clock=lambda:clock[0]);s=e.begin(SPEC,'admin','key')
    assert e.update(s['id'],body(),'admin')['seq']==1
    real_begin=e.driver.begin;failed=[False]
    def flaky_begin(*a,**k):
        if not failed[0]:
            failed[0]=True;raise ValueError('Driver1拒绝 right: (False, driver_busy)')
        return real_begin(*a,**k)
    monkeypatch.setattr(e.driver,'begin',flaky_begin)
    clock[0]+=3.
    assert e.update(s['id'],body(2),'admin')['seq']==2  # finish+重试begin后恢复
    assert failed[0] and e.driver.begins==2  # 会话1次+重试1次；失败那次未达驱动
    e.close()


def test_lift_state_reads_console_with_cache(tmp_path,monkeypatch):
    # 2026-10-27 用户要求：整机控制台读取升降高度，1秒缓存，失败时缺省
    from xr_lerobot import follow_execution_api
    p=platform(tmp_path);calls=[]
    class Reply:
        def json(self):return {'position_m':1.29,'fresh':True,'received':True}
    class Client:
        def __init__(self,**k):pass
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def get(self,path):calls.append(path);return Reply()
    monkeypatch.setattr(follow_execution_api.httpx,'Client',Client)
    assert follow_execution_api.lift_state(p)=={'lift_position_m':1.29,'lift_fresh':True}
    follow_execution_api.lift_state(p)
    assert len(calls)==1  # 缓存生效
    class Broken(Client):
        def get(self,path):raise OSError('console down')
    monkeypatch.setattr(follow_execution_api.httpx,'Client',Broken)
    p._lift_cache=(0.,None)  # 过期缓存强制重取
    assert follow_execution_api.lift_state(p)=={}


def test_stream_gap_resume_begins_at_actual_position_after_drift(tmp_path):
    # 2026-10-27 用户要求：断流期间臂漂移>0.05rad时，恢复开流必须用当前实际位置，
    # 不能用过期的最后目标（否则被stream_start_misaligned拒绝）
    p=platform(tmp_path);clock=[10.];e=Execution(p,clock=lambda:clock[0]);s=e.begin(SPEC,'admin','key')
    assert e.update(s['id'],body(),'admin')['seq']==1
    begins=[]
    real_begin=e.driver.begin
    def spy_begin(sid,positions,*a,**k):
        begins.append(positions[:]);return real_begin(sid,positions,*a,**k)
    e.driver.begin=spy_begin
    e.driver.q[0]+=0.2  # 断流期间臂漂移0.2rad
    clock[0]+=3.
    assert e.update(s['id'],body(2),'admin')['seq']==2
    assert abs(begins[-1][0]-e.driver.q[0])<1e-6  # 以漂移后的实际位置开流
    e.close()


def test_recording_waits_for_fresh_action_and_frames(tmp_path):
    # 2026-10-27 用户要求提高达标率：采样等新动作+新帧，age分量压到下界，全帧有效
    p=platform(tmp_path);seq=[0];jpeg=b'\xff\xd8\xff\xe0fake'
    class Feed:
        def frame(self,camera,timeout=1.5):
            seq[0]+=1
            return {'jpeg':jpeg,'seq':seq[0],'recv_mono':time.monotonic(),'pipeline_s':.01,'stamp_ns':0}
        def set_subscription(self,on,timeout=3.0):pass
    def make(p,s,snapshot):return ActionRecorder(p,s,snapshot,ros_feed=Feed())
    e=Execution(p,recorder_factory=make);s=e.begin({**SPEC,'record':True},'admin','key')
    for i in range(1,7):e.update(s['id'],body(i),'admin');time.sleep(.12)
    recorder=e.recorder;e.stop(s['id'],'admin');recorder.thread.join(6)
    quality=json.loads((p.var/'datasets'/s['dataset_id']/'quality.json').read_text())
    assert quality['samples']>=3 and quality['valid_fraction']>=.8  # 满载机器上余量


def test_robot_return_deadline_stops_in_place_without_killing_session(tmp_path):
    # 2026-10-27 用户要求：整机返回起点超时就地停止保持，不杀会话
    p=platform(tmp_path);clock=[10.];p.ros_transport=SimpleNamespace(ready=True)
    e=Execution(p,clock=lambda:clock[0])
    s=e.begin({**SPEC,'handheld_capture':True,'continuous':True,'speed_mode':'source','transport':'ros2','velocity_mode':'adaptive'},'peer','r1');sid=s['id']
    goal=[0.]*14;goal[6]=.729;goal[13]=-.391
    assert e.update(sid,body(1,position_rad=goal,capture_generation=0,velocity_rad_s=[0.]*14),'peer',origin='ros2')['seq']==1
    e.capture_control(sid,{'action':'hold','event_id':'h1'},'peer')
    e.capture_control(sid,{'action':'return','event_id':'r1','pose_id':'pid','position_rad':[.2]*14},'peer')
    clock[0]+=600.  # 远超返回deadline
    ack=e.update(sid,body(2,position_rad=goal,capture_generation=2,velocity_rad_s=[0.]*14),'peer',origin='ros2')
    assert ack['seq']==2 and e.get(sid,'peer')['state']=='ACTIVE'      # 会话未死
    assert 'capture_return' not in e.get(sid,'peer')                    # 返回已就地停止
    e.close()


def test_body_restore_lift_skip_head_restore(tmp_path,monkeypatch):
    # 2026-10-29 用户要求:启用已存起点自动恢复初始环境(先升降后头部)。
    # 升降404(能力不支持)按skipped放行;头部移动后轮询到位。
    import xr_lerobot.follow_execution_api as fea
    collector=platform(tmp_path/'collector')
    class Reply:
        def __init__(self,status_code,json_data):self.status_code=status_code;self._j=json_data;self.text=str(json_data)
        def json(self):return self._j
    class Client:
        head_calls=[]
        def __init__(self,**k):pass
        def __enter__(self):return self
        def __exit__(self,*a):return False
        def get(self,path):
            if path=='/api/lift/status':return Reply(200,{'position_m':1.20,'fresh':True,'received':True,'busy':False,'session':{'status':'idle','message':''}})
            if path=='/api/body/head/status':
                Client.head_calls.append(path)
                n=len(Client.head_calls)
                return Reply(200,{'pitch_deg':20. if n<2 else 10.,'yaw_deg':-9. if n<2 else -5.,'fresh':True,'commands_enabled':True})
            raise AssertionError(path)
        def post(self,path,json=None,headers=None):
            if path=='/api/lift/move':return Reply(404,{'code':'unsupported_product'})
            if path=='/api/body/head/move':
                assert headers=={'X-XR-Body-Intent':'head-motion'} and json['mode']=='absolute' and json['confirm'] is True
                return Reply(200,{'ok':True})
            raise AssertionError(path)
    monkeypatch.setattr(fea.httpx,'Client',Client)
    c=TestClient(create_app(collector,False),base_url='http://testserver:8092')
    assert c.post('/api/v1/body-restore',json={'confirm':False}).status_code==409
    r=c.post('/api/v1/body-restore',json={'confirm':True,'lift':{'position_m':1.2},'head':{'pitch_deg':10.,'yaw_deg':-5.}})
    assert r.status_code==200
    body=r.json()
    assert body['lift']=={'skipped':True,'message':'整机不支持升降控制'}
    assert body['head']['pitch_deg']==10. and body['head']['yaw_deg']==-5.
    collector.follow_execution.close()


def test_inspect_fast_path_skips_hash(tmp_path):
    """子进程快校验:文件被改也不重算sha256(调用方已全量校验),结构检查照常。"""
    p=platform(tmp_path,'trainer');a=expert_fixture(p,'a');b=expert_fixture(p,'b')
    (a/'frames/left/0.jpg').write_bytes(b'corrupted')
    with pytest.raises(ValueError,match='哈希'):bundle([a,b])
    assert len(bundle([a,b],verify_files=False))==2
