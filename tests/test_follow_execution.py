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


def test_policy_trace_retains_accepted_gripper_targets_with_async_audit(tmp_path):
    p=platform(tmp_path);e=Execution(p);s=e.begin(SPEC|{'source':'policy'},'admin','policy-trace')
    assert e.audit is not None
    for sequence,opening in enumerate(([1.,1.],[.2,1.],[0.,1.]),1):
        ack=e.update(s['id'],body(sequence,gripper_position=opening),'admin')
        assert ack['gripper_position']==opening
    e.stop(s['id'],'admin')
    rows=[json.loads(line) for line in (p.var/'jobs'/s['id']/'accepted-actions.jsonl').read_text().splitlines()]
    assert [r['gripper_position'][0] for r in rows]==[1.,.2,0.]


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
        def predict(self,obs,task,obs_id=None):assert obs['valid'] and task=='test';return [[.01]*14,[.02]*14]
        def close(self):pass
    spec={'mode':'rehearsal','source':'policy','model_id':mid,'task':'test','duration_s':2.,'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':1000}
    j,_=p.new_job('follow-control',spec);target=LocalTarget(p);original_update=target.update
    def update(sid,payload):
        ack=original_update(sid,payload)
        if payload['position_rad']==[.02]*14:p.stops[j['id']].set()
        return ack
    target.update=update
    run(p,j,target_factory=lambda:target,policy_factory=Policy)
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


@pytest.mark.parametrize('times,expected', [([0,.2,4,4.2],[[0,.2],[4,4.2]]),
    ([0,.2,.6000000001,.8],[[0,.2,.6000000001,.8]])])
def test_export_never_compresses_missing_snapshot_time_gap(tmp_path,times,expected):
    p=platform(tmp_path,'trainer');a=expert_fixture(p,'a')
    rows=[json.loads(l) for l in (a/'observations.jsonl').read_text().splitlines()]
    for row,t in zip(rows,times):row['timestamp_s']=t
    (a/'observations.jsonl').write_text(''.join(json.dumps(v)+'\n' for v in rows))
    _,runs=inspect(a,verify_files=False)
    assert [[r['timestamp_s'] for r in run] for run in runs]==expected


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
    state={'backend':'vendor_ros','coordinate_space':'logical_joint','execution_limits':{'maximum_effort_nm':1},'calibration':{'command_ready':True},'contract_version':3,'stream_protocol':1,'calibration_sha256':hashlib.sha256(profile).hexdigest(),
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
    assert bridge.stream_operation(Backend(),{'operation':'snapshot'})['contract']['calibration_sha256']=='changed'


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
        def set_subscription(self,on,cameras=None):pass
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
        def set_subscription(self,on,timeout=3.0,cameras=None):pass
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


def test_hardware_observation_prefers_ros_feed(tmp_path,monkeypatch):
    # 2026-11-03 用户要求:策略观测优先ROS直订阅(与录制同一条feed);未订阅时
    # 先补开订阅再取帧,帧龄用采集时刻估计,不再走HTTP。
    from xr_lerobot import follow_driver,camera_feed
    import base64 as _b64
    p=platform(tmp_path);jpeg=b'\xff\xd8ros-frame'
    class Driver:
        def __init__(self,p):pass
        def snapshot(self):return {'valid':True,'feedback_age_s':.01,'position_rad':[0.]*14,
            'gripper_feedback_age_s':[.05,.05],'gripper_valid':[True,True],'gripper_opening':[.2,.8]}
        def close(self):pass
    monkeypatch.setattr(follow_driver,'SystemDriver',Driver)
    class Feed:
        def __init__(self):self.subscribed=0
        def set_subscription(self,on,timeout=3.0,cameras=None):
            if on:self.subscribed+=1
        def frame(self,camera,timeout=1.5):
            if self.subscribed==0:return None  # 未订阅:首次取帧失败,触发补开
            return {'jpeg':jpeg,'seq':1,'stamp_ns':0,'recv_mono':time.monotonic()-.01,'pipeline_s':.02}
    feed=Feed();monkeypatch.setattr(camera_feed,'ensure',lambda p:feed)
    obs=follow_driver.hardware_observation(p,['left'])
    assert obs['observation_transport']=='ros' and feed.subscribed==1
    assert _b64.b64decode(obs['images']['left'])==jpeg
    assert 0.<=obs['image_age_s']['left']<=.2
    assert obs['gripper_feedback_age_s'][0]>=.05  # elapsed计入夹爪龄


def test_hardware_observation_falls_back_to_http_without_feed(tmp_path,monkeypatch):
    # feed不可用时回退HTTP控制台缓存,行为与旧路径一致
    from xr_lerobot import follow_driver,camera_feed
    import xr_lerobot.follow_execution_api as fea
    p=platform(tmp_path,console_url='http://127.0.0.1:8088')
    monkeypatch.setattr(camera_feed,'ensure',lambda p:None)
    class Driver:
        def __init__(self,p):pass
        def snapshot(self):return {'valid':True,'feedback_age_s':.01,'position_rad':[0.]*14}
        def close(self):pass
    monkeypatch.setattr(follow_driver,'SystemDriver',Driver)
    class Reply:
        headers={'X-XR-Frame-Age':'0'}
        content=b'\xff\xd8httpjpeg'
        def raise_for_status(self):pass
    class Client:
        def __init__(self,**k):pass
        def __enter__(self):return self
        def __exit__(self,*a):return False
        def get(self,path):return Reply()
    monkeypatch.setattr(fea.httpx,'Client',Client)  # 全局同一httpx模块,惰性导入同样生效
    obs=follow_driver.hardware_observation(p,['left'])
    assert obs['observation_transport']=='http' and obs['images']['left']


@pytest.mark.parametrize('age,valid,passes',[(.01,True,True),(.3,True,False),(.01,False,False)])
def test_processed_images_keep_fresh_state_and_reject_bad_gripper(tmp_path,monkeypatch,age,valid,passes):
    from xr_lerobot import follow_driver
    from xr_lerobot.policy_schema import feedback
    clock=[10.]
    monkeypatch.setattr(follow_driver,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    def resize(jpeg,size):clock[0]+=.1;return jpeg
    monkeypatch.setattr(follow_driver,'_resize_jpeg',resize)
    class Driver:
        def __init__(self,p):pass
        def snapshot(self):
            assert clock[0]==pytest.approx(10.3)
            clock[0]+=.01
            return {'valid':True,'feedback_age_s':.01,'gripper_valid':[valid,valid],
                'gripper_feedback_age_s':[age,age],'gripper_opening':[.2,.8]}
        def close(self):clock[0]+=.01
    monkeypatch.setattr(follow_driver,'SystemDriver',Driver)
    obs=follow_driver._finish_observation(platform(tmp_path),{n:b'jpeg' for n in ['left','right','head']},
        {n:.02 for n in ['left','right','head']},10.,10.,'ros',(640,480))
    assert obs['image_age_s']['left']==pytest.approx(.33)
    assert obs['gripper_feedback_age_s']==pytest.approx([age+.01,age+.01])
    if passes:assert feedback(obs)==[.2,.8]
    else:
        with pytest.raises(ValueError,match='夹爪反馈'):feedback(obs)


@pytest.mark.parametrize('transient',[False,True,'image'])
def test_policy_observe_only_never_restores_or_creates_execution(tmp_path,monkeypatch,transient):
    from xr_lerobot.policy_schema import feedback
    from xr_lerobot import follow_sender
    monkeypatch.setattr(follow_sender,'validate_model',lambda *args:16)
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir()
    contract=FakeDriver().contract
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[],
        'action_schema':{'shape':[16]},'action_contract':contract,'environment':{'lift_position_m':1.2}}))
    calls=[]
    class Target:
        def observation(self,*a):
            calls.append('observe')
            return {'valid':True,'contract':contract,'position_rad':[0.]*14,
                'gripper_valid':[True,True],'gripper_source_feedback_age_s':[.01,.01],
                'image_age_s':{'left':1.2 if transient=='image' and calls.count('observe')==1 else .01},
                'gripper_feedback_age_s':([1.2,1.2] if transient is True and calls.count('observe')==1 else [.01,.01]),'gripper_opening':[.2,.8]}
        def close(self):calls.append('close')
        def __getattr__(self,name):raise AssertionError('Must not call '+name)
    class Policy:
        def __init__(self,*a):pass
        def predict(self,obs,task,obs_id=None):return [[.01]*14+feedback(obs)]
        def close(self):calls.append('policy-close')
    spec={'source':'policy','mode':'hardware','observe_only':True,'model_id':'m','record':False,
        'task':'test','cameras':['left'],'fps':5,'duration_s':.01}
    job,_=p.new_job('follow-control',spec);run(p,job,target_factory=Target,policy_factory=Policy)
    done=p.db.get('job',job['id'])
    assert done['state']=='SUCCEEDED' and done['result']['execution'] is False
    assert done['result']['sent']==0 and done['result']['inference_chunks']==1
    assert calls==['observe']*(2 if transient else 1)+['policy-close','close']


def test_policy_preflight_failure_prevents_restoring_pose(tmp_path):
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir()
    contract=FakeDriver().contract
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[],
        'action_contract':contract,'environment':{'lift_position_m':1.2}}))
    class Target:
        def observation(self,*a):return {'valid':True,'contract':contract}
        def close(self):pass
        def __getattr__(self,name):raise AssertionError('Must not call '+name)
    class Policy:
        def __init__(self,*a):pass
        def predict(self,*a):raise ValueError('推理未反归一化或失败: bad model')
        def close(self):pass
    spec={'source':'policy','mode':'hardware','model_id':'m','task':'test','cameras':['left'],'fps':5}
    job,_=p.new_job('follow-control',spec);run(p,job,target_factory=Target,policy_factory=Policy)
    done=p.db.get('job',job['id'])
    assert done['state']=='FAILED' and 'bad model' in done['error']


def test_first_slow_chunk_reports_timing_without_unbound_variable(tmp_path,monkeypatch):
    from xr_lerobot import follow_sender
    real_monotonic=time.monotonic;offset=[0.]
    monkeypatch.setattr(follow_sender,'time',SimpleNamespace(monotonic=lambda:real_monotonic()+offset[0]))
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir()
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[]}))
    class Policy:
        def __init__(self,*a):self.n=0
        def predict(self,*a):
            self.n+=1
            if self.n==1:offset[0]+=2.1
            return [[.01]*14]
        def close(self):pass
    spec={'mode':'rehearsal','source':'policy','local':True,'model_id':'m','task':'test',
        'duration_s':.05,'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':1000}
    job,_=p.new_job('follow-control',spec);run(p,job,policy_factory=Policy)
    done=p.db.get('job',job['id'])
    assert done['state']=='SUCCEEDED',done.get('error')
    assert '推理 2.10s' in (p.var/'jobs'/job['id']/'output.log').read_text()



def test_peer_observation_counts_transit_without_cross_machine_clocks(monkeypatch):
    from xr_lerobot import follow_sender
    clock=iter([10.,10.15]);monkeypatch.setattr(follow_sender,'time',SimpleNamespace(monotonic=lambda:next(clock)))
    target=follow_sender.PeerTarget.__new__(follow_sender.PeerTarget)
    target.mode='hardware';target.session_id=None
    target.call=lambda query:{'observation_elapsed_s':.1,'gripper_feedback_age_s':[.01,.02],
        'feedback_age_s':.01,'image_age_s':{'left':.1}}
    obs=target.observation(['left'])
    assert obs['gripper_feedback_age_s']==pytest.approx([.06,.07])
    assert obs['image_age_s']['left']==pytest.approx(.15)


def test_observation_feed_idle_expiry_keeps_active_recording(monkeypatch):
    from xr_lerobot import camera_feed
    from pathlib import Path
    p=SimpleNamespace(root=Path('/tmp'),follow_execution=SimpleNamespace(live_id='recording'))
    feed=camera_feed.CameraFeed(p);calls=[];feed.set_subscription=lambda on:calls.append(on)
    feed.last_observation_at=10.;monkeypatch.setattr(camera_feed,'time',SimpleNamespace(monotonic=lambda:21.))
    feed.expire_observation();assert calls==[]
    p.follow_execution.live_id=None;feed.expire_observation()
    assert calls==[False] and feed.last_observation_at is None
    feed.expire_observation();assert calls==[False]


@pytest.mark.parametrize('source,received,valid,passes',[(.02,.35,True,True),(.25,.35,True,False),(.02,1.1,True,False),(.02,.35,False,False)])
def test_inference_checks_source_and_pipeline_ages_independently(source,received,valid,passes):
    from xr_lerobot.policy_schema import inference_feedback,feedback
    obs={'gripper_source_feedback_age_s':[source,source],'gripper_feedback_age_s':[received,received],
        'gripper_valid':[valid,valid],'gripper_opening':[.2,.8]}
    if passes:assert inference_feedback(obs)==[.2,.8]
    else:
        with pytest.raises(ValueError):inference_feedback(obs)
    # Training remains on the stricter sample alignment contract.
    with pytest.raises(ValueError):feedback(obs)



def test_camera_reopens_subscription_with_old_cached_frames_after_return(tmp_path,monkeypatch):
    from xr_lerobot import follow_driver,camera_feed
    p=platform(tmp_path)
    class Feed:
        subscribed=False
        def set_subscription(self,on,timeout=3.,cameras=None):self.subscribed=on
        def frame(self,name,timeout=.4):
            return {'jpeg':b'\xff\xd8ros-frame','recv_mono':time.monotonic()-(.01 if self.subscribed else 30.),'pipeline_s':.02}
    feed=Feed();monkeypatch.setattr(camera_feed,'ensure',lambda p:feed)
    class Driver:
        def __init__(self,p):pass
        def snapshot(self):return {'valid':True,'feedback_age_s':.01,'position_rad':[0.]*14}
        def close(self):pass
    monkeypatch.setattr(follow_driver,'SystemDriver',Driver)
    import httpx
    def no_http(*a,**kw):raise AssertionError('Old ROS cache must resubscribe instead of using HTTP')
    monkeypatch.setattr(httpx,'Client',no_http)
    obs=follow_driver.hardware_observation(p,['left','right','head'])
    assert feed.subscribed and obs['observation_transport']=='ros'
    assert max(obs['image_age_s'].values())<.2


@pytest.mark.parametrize('begin_delay,infer_s,duration',[(2.3,.65,1.6),(0.,2.1,4.4),(58.,.05,2.)])
def test_hardware_policy_samples_after_begin_and_refreshes_lease_while_computing(tmp_path,monkeypatch,begin_delay,infer_s,duration):
    from xr_lerobot import follow_sender
    real_monotonic=time.monotonic;offset=[0.]
    monkeypatch.setattr(follow_sender,'time',SimpleNamespace(monotonic=lambda:real_monotonic()+offset[0]))
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir();contract=FakeDriver().contract
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[],'action_contract':contract}))
    events=[];accepted=[]
    class Target:
        began=False
        def home(self,rid):raise AssertionError('Policy must never call direct zero')
        def driver_state(self):events.append('home-verified');return {'valid':True,'position_rad':[0.]*14}
        def observation(self,*args):
            events.append('observation_after_begin' if self.began else 'preflight')
            return {'valid':True,'contract':contract,'position_rad':[0.]*14}
        def begin(self,*args):
            self.requested=real_monotonic()+offset[0]
            events.append('begin');offset[0]+=begin_delay;self.began=True;self.last=real_monotonic()
            return {'id':'session','last_target_rad':[0.]*14}
        def update(self,sid,body):
            assert real_monotonic()-self.last<1.,'native TTL expired while waiting/playing'
            self.last=real_monotonic();accepted.append(body)
            return {'seq':body['seq']}
        def stop(self,sid):
            if begin_delay>50:
                assert real_monotonic()+offset[0]-self.requested<60.,'collector duration limit reached'
            return {'state':'STOPPED'}
        def close(self):pass
    target=Target()
    class Policy:
        def __init__(self,*args):pass
        def predict(self,*args):
            if target.began:time.sleep(infer_s)
            return [[.01]*14+[.4,.6]]
        def close(self):pass
    spec={'mode':'hardware','source':'policy','model_id':'m','task':'test','duration_s':duration,
        'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':1000}
    job,_=p.new_job('follow-control',spec)
    run(p,job,target_factory=lambda:target,policy_factory=Policy)
    done=p.db.get('job',job['id'])
    assert done['state']=='SUCCEEDED',done.get('error')
    assert done['result']['sent']>=1 and done['result']['held_updates']>=2
    assert events[:4]==['preflight','home-verified','begin','observation_after_begin']
    assert any(body.get('phase')=='aligning' for body in accepted)
    assert any(body['position_rad']==[.01]*14 for body in accepted)
    first_action=next(i for i,body in enumerate(accepted) if body['position_rad']==[.01]*14)
    assert all(body.get('gripper_position')==[.4,.6] for body in accepted[first_action:])


@pytest.mark.parametrize('values,expected',[([-.50390625,.61],[0.,.61]),([1.51,-.51],[1.,0.]),([0.,1.],[0.,1.])])
def test_policy_regression_grippers_project_to_physical_interval(values,expected):
    from xr_lerobot.policy_schema import project_policy_grippers
    assert project_policy_grippers(values)==expected

@pytest.mark.parametrize('values',[[float('nan'),.5],[float('inf'),.5],[.5]])
def test_policy_regression_grippers_reject_nonfinite_or_wrong_shape(values):
    from xr_lerobot.policy_schema import project_policy_grippers
    with pytest.raises(ValueError):project_policy_grippers(values)


@pytest.mark.parametrize('home_ok,valid_origin,reaches_work',[(True,True,True),(False,True,True),(True,False,True),(True,True,False)])
def test_policy_requires_home_before_environment_trajectory_and_execution(tmp_path,home_ok,valid_origin,reaches_work):
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir();contract=FakeDriver().contract
    traj={side:{'positions':[[0. if valid_origin else .3]*6+[0.],[.2]*7],'times':[0.,1.]} for side in ('left','right')}
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[],'action_contract':contract,
        'environment':{'lift_position_m':1.2,'return_trajectory':traj}}))
    events=[]
    class Target:
        at_home=False;at_work=False
        def observation(self,*args):return {'valid':True,'contract':contract}
        def home(self,rid):raise AssertionError('Policy must never call direct zero')
        def driver_state(self):
            events.append('state')
            return {'valid':True,'position_rad':[.2 if self.at_work else 0. if self.at_home else .2]*14}
        def body_restore(self,body):assert self.at_home;events.append('environment')
        def return_safe(self,sides,rid):
            if rid.startswith('ret-home-'):
                events.append('home');self.at_home=home_ok
                assert all(sides[side]['positions'][-1]==[0.]*7 for side in sides)
                return {'accepted':True}
            assert self.at_home and rid.startswith('ret-');events.append('trajectory');self.at_work=reaches_work
            assert all(sides[side]['positions'][0]==[0.]*7 for side in sides)
            return {'accepted':True}
        def begin(self,*args):
            assert self.at_work;events.append('begin');return {'id':'session','last_target_rad':[.2]*14}
        def update(self,sid,body):return {'seq':body['seq']}
        def stop(self,sid):return {'state':'STOPPED'}
        def close(self):pass
    class Policy:
        def __init__(self,*args):pass
        def predict(self,*args):return [[.21]*14]
        def close(self):pass
    spec={'mode':'hardware','source':'policy','model_id':'m','task':'test','duration_s':.05,
        'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':1000}
    job,_=p.new_job('follow-control',spec);run(p,job,target_factory=Target,policy_factory=Policy)
    done=p.db.get('job',job['id'])
    if home_ok and valid_origin and reaches_work:
        assert done['state']=='SUCCEEDED',done.get('error')
        assert events.index('home')<events.index('environment')<events.index('trajectory')<events.index('begin')
        assert done['home_verified'] is True
        assert done['work_pose_verified'] is True
    elif home_ok and valid_origin and not reaches_work:
        assert done['state']=='FAILED' and '尚未到达模型作业姿态' in done['error']
        assert 'begin' not in events and done['work_pose_verified'] is False
    else:
        assert done['state']=='FAILED' and 'HOME' in done['error']
        assert 'trajectory' not in events and 'begin' not in events
        if not home_ok:assert 'environment' not in events


@pytest.mark.parametrize('stop_confirmed',[True,False])
def test_cancelling_policy_home_reaches_preparation_stop(tmp_path,stop_confirmed):
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir();contract=FakeDriver().contract
    trajectory={side:{'positions':[[0.]*7,[.2]*7],'times':[0.,1.]} for side in ('left','right')}
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[],'action_contract':contract,'environment':{'position_rad':[.2]*14,'robot_return_trajectory':trajectory}}))
    cancel=threading.Event();events=[]
    class Target:
        def observation(self,*args):return {'valid':True,'contract':contract}
        def driver_state(self):return {'valid':True,'position_rad':[.2]*14}
        def return_safe(self,sides,rid):
            events.append(('home',rid))
            p.stops[job['id']].set()
            assert cancel.wait(5),'cancel did not reach hardware preparation'
            raise ValueError('回零已取消')
        def cancel_preparation(self,rid):
            events.append(('stop',rid));cancel.set();return {'accepted':True,'stopped':stop_confirmed}
        def close(self):pass
        def __getattr__(self,name):raise AssertionError('Must not call '+name)
    class Policy:
        def __init__(self,*args):pass
        def predict(self,*args):return [[0.]*14]
        def close(self):pass
    spec={'mode':'hardware','source':'policy','model_id':'m','task':'test','cameras':['left'],'fps':5}
    job,_=p.new_job('follow-control',spec)
    run(p,job,target_factory=Target,policy_factory=Policy)
    assert p.db.get('job',job['id'])['state']==('CANCELLED' if stop_confirmed else 'FAILED')
    assert events==[('home','ret-home-'+job['id'][:16]),('stop','ret-home-'+job['id'][:16])]



def test_stop_during_home_verification_prevents_peripheral_restore(tmp_path):
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir();contract=FakeDriver().contract
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[],'action_contract':contract,'environment':{'lift_position_m':1.2}}))
    class Target:
        def observation(self,*args):return {'valid':True,'contract':contract}
        def home(self,rid):return {'accepted':True}
        def driver_state(self):p.stops[job['id']].set();return {'valid':True,'position_rad':[0.]*14}
        def close(self):pass
        def __getattr__(self,name):raise AssertionError('Must not start '+name)
    class Policy:
        def __init__(self,*args):pass
        def predict(self,*args):return [[0.]*14]
        def close(self):pass
    job,_=p.new_job('follow-control',{'mode':'hardware','source':'policy','model_id':'m','task':'test','cameras':['left'],'fps':5})
    run(p,job,target_factory=Target,policy_factory=Policy)
    assert p.db.get('job',job['id'])['state']=='CANCELLED'



def test_preparation_stop_keeps_slot_until_original_call_has_finished(tmp_path,monkeypatch):
    from xr_lerobot import follow_execution_api as api
    p=platform(tmp_path);engine=Execution(p);p.follow_execution=engine
    p.park_active=('ret-test','owner');p.preparation_running={'ret-test'}
    class Driver:
        def __init__(self,p):pass
        def call(self,*a,**kw):return {'accepted':True,'stopped':True}
        def snapshot(self):return {'state':{'active_commands':{}}}
        def close(self):pass
    monkeypatch.setattr(api,'SystemDriver',Driver)
    assert api.stop_preparation(p,{'request_id':'ret-test'},'owner')['stopped'] is True
    assert p.park_active==('ret-test','owner')
    api.release_preparation(p,engine,Driver(p),'ret-test')
    assert p.park_active is None and not p.preparation_running


def test_unconfirmed_preparation_release_keeps_execution_blocked(tmp_path):
    from xr_lerobot.follow_execution_api import release_preparation
    p=platform(tmp_path);engine=Execution(p)
    p.park_active=('ret-test','owner');p.preparation_running={'ret-test'}
    class Driver:
        def snapshot(self):return {'state':{'active_commands':{'left':{'request_id':'ret-test-left'}}}}
        def close(self):pass
    with pytest.raises(ValueError,match='停止未确认'):release_preparation(p,engine,Driver(),'ret-test')
    assert p.park_active==('ret-test','owner') and not p.preparation_running


def test_capture_control_work_pose_merges_over_session_scope(tmp_path):
    # 2026-11-04 旧姿态复用:control()携带的work_pose缺夹爪初态(旧姿态)时按
    # 字段合并进会话scope,不再整份替换导致apply_scope以"需要左右夹爪开度"
    # 拒绝整个capture-control——会话开始时已带夹爪,增量更新保留兜底。
    p=platform(tmp_path);e=Execution(p)
    p.ros_transport=SimpleNamespace(ready=True)
    spec=SPEC|{'handheld_capture':True,'continuous':True,'speed_mode':'source','transport':'ros2','velocity_mode':'adaptive',
        'active_side':'left','work_pose':{'position_rad':[.1]*14,'gripper_opening':[.3,.6]}}
    s=e.begin(spec,'peer','scope');sid=s['id']
    goal=[0.]*14;goal[6]=.5;goal[13]=.5
    e.capture_control(sid,{'action':'resume','event_id':'legacy','position_rad':goal,
        'work_pose':{'position_rad':[.12]*14}},'peer')  # 旧姿态:无gripper_opening
    wp=e.get(sid,'peer')['spec']['work_pose']
    assert wp['gripper_opening']==[.3,.6] and wp['position_rad']==[.12]*14  # 合并:夹爪保留,新字段生效
    e.stop(sid,'peer','capture_fault: Driver1 left stream_not_active')
    with pytest.raises(ValueError,match='手柄采集会话已结束.*Driver1 left stream_not_active'):
        e.capture_control(sid,{'action':'hold','event_id':'after-stop'},'peer')
    e.close()


def test_policy_playback_respects_selected_velocity_without_changing_goals():
    from xr_lerobot.follow_sender import policy_action_intervals
    goals=[[.05]*14+[0.,1.],[.1]*14+[1.,0.]]
    original=copy.deepcopy(goals)
    assert policy_action_intervals(goals,[0.]*14,.2,.05)==pytest.approx([1.,1.])
    assert goals==original
    assert policy_action_intervals([[0.]*14+[1.,0.]],[0.]*14,.2,.05)==[.2]
    assert policy_action_intervals([[.01]*14],[0.]*14,.4,.05)==[.4]
    for invalid in [0.,-1.,float('nan')]:
        with pytest.raises(ValueError):policy_action_intervals(goals,[0.]*14,.2,invalid)


def test_retimed_policy_wait_renews_ttl_and_cancel_skips_next_waypoint(tmp_path):
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir()
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[]}))
    target=LocalTarget(p);accepted=[]
    original=target.update
    def update(sid,b):
        result=original(sid,b);accepted.append(b)
        if len(accepted)==6:p.stops[job['id']].set()
        return result
    target.update=update
    class Policy:
        def __init__(self,*a):pass
        def predict(self,*a):return [[.05]*14,[.1]*14,[.15]*14]
        def close(self):pass
    spec={'mode':'rehearsal','source':'policy','local':True,'model_id':'m','task':'test','duration_s':4.,'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':100}
    job,_=p.new_job('follow-control',spec);run(p,job,target_factory=lambda:target,policy_factory=Policy)
    done=p.db.get('job',job['id'])
    assert done['state']=='CANCELLED',done.get('error')
    assert done['result']['sent']==1 and done['result']['held_updates']>=5
    assert done['policy_playback_points']==2 and done['policy_predicted_points']==3
    assert len(accepted)==6 and all(b['position_rad']==[.05]*14 for b in accepted)
    assert done['result']['session_state']=='STOPPED' and target.engine.driver is None


@pytest.mark.parametrize("stale,slow", [(False,False), (True,False), (False,True)])
def test_async_policy_observes_during_slow_motion_and_replaces_before_arrival(tmp_path,stale,slow):
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir()
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[]}))
    target=LocalTarget(p);observed=[];accepted=[]
    original_obs=target.observation;original_update=target.update
    def observation(*args):
        observed.append((time.monotonic(),len(accepted)))
        obs=original_obs(*args)
        if stale:obs['image_age_s']={'left':.99}
        return obs
    def update(sid,body):
        result=original_update(sid,body)
        accepted.append((time.monotonic(),body))
        return result
    target.observation=observation;target.update=update
    class Policy:
        def __init__(self,*a):self.calls=0
        def predict(self,*a):
            self.calls+=1
            time.sleep(1.4 if slow and self.calls>2 else .04)
            return [[.05]*14,[.1]*14,[.15]*14]
        def close(self):pass
    spec={'mode':'rehearsal','source':'policy','model_id':'m','task':'async test','duration_s':1.3 if slow else .85,
        'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':1000,'async_replan':True}
    job,_=p.new_job('follow-control',spec)
    run(p,job,target_factory=lambda:target,policy_factory=Policy)
    done=p.db.get('job',job['id'])
    assert done['state']=='SUCCEEDED',done.get('error')
    actions=[t for t,b in accepted if b.get('phase')!='aligning']
    if stale:
        assert not actions
        assert done['result']['sent']==0
        return
    if slow:
        assert done['result']['sent']==1  # Keepalives may repeat the first target; no second waypoint.
        assert all(b['position_rad']==[.05]*14 for _,b in accepted)
        return
    assert done['result']['sent']>=3
    assert len(actions)>=3  # Serial playback would spend one second on the first point.
    assert max(b-a for a,b in zip(actions,actions[1:]))<.6
    assert any(actions[0]<t<actions[-1] for t,count in observed if count>0)
    assert all(b['position_rad']==[.05]*14 for _,b in accepted)
    assert target.engine.live_id is None


def test_explicit_nearest_entry_skips_home_and_verifies_work_before_policy(tmp_path):
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir();contract=FakeDriver().contract
    traj={s:{'positions':[[0.]*7,[.2]*7],'times':[0.,1.]} for s in ('left','right')}
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[],'action_contract':contract,
        'environment':{'return_trajectory':traj}}))
    events=[];goal=[.2]*14;goal[6]=.007;goal[13]=.0145
    class Target:
        q=[0.,0.,.99,0.,-.65,0.,.99]+[0.]*7
        def observation(self,*args):return {'valid':True,'contract':contract,'position_rad':self.q[:]}
        def driver_state(self):return {'valid':True,'position_rad':self.q[:]}
        def return_safe(self,sides,rid):
            assert not rid.startswith('ret-home-')
            assert sides['left']['positions'][0]==self.q[:7]
            self.q=sides['left']['positions'][-1]+sides['right']['positions'][-1]
            events.append('work')
        def begin(self,*args):
            assert self.q==goal
            events.append('begin');return {'id':'s','last_target_rad':self.q[:]}
        def update(self,sid,b):return {'seq':b['seq']}
        def stop(self,sid):return {'state':'STOPPED'}
        def close(self):pass
    class Policy:
        info={'fixed_wrist_targets':{'left':.007,'right':.0145}}
        def __init__(self,*a):pass
        def predict(self,*a):return [goal[:]]
        def close(self):pass
    spec={'mode':'hardware','source':'policy','model_id':'m','task':'nearest','work_entry':'nearest',
        'duration_s':.05,'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':1000}
    j,_=p.new_job('follow-control',spec);run(p,j,target_factory=Target,policy_factory=Policy)
    done=p.db.get('job',j['id'])
    assert done['state']=='SUCCEEDED',done.get('error')
    assert events==['work','begin'] and done['work_pose_verified']
    assert done['home_verified'] is False
    assert done['preparation_fixed_wrists']=={'left':.007,'right':.0145}


@pytest.mark.parametrize("parallel,stall",[(False,False),(True,False),(True,True)])
def test_full_chunk_diagnostic_executes_late_grip_without_skipping_waypoints(tmp_path,parallel,stall):
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir()
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[]}))
    target=LocalTarget(p);original=target.update;actions=[]
    def update(sid,body):
        result=original(sid,body)
        if body.get('phase')!='aligning':actions.append(body)
        return result
    target.update=update
    class Policy:
        def __init__(self,*a):self.calls=0
        def predict(self,*a):
            self.calls+=1
            if stall and self.calls>2:time.sleep(1.3)
            return [[.05]*14+[1.-i/7,1.] for i in range(8)]
        def close(self):pass
    spec={'mode':'rehearsal','source':'policy','model_id':'m','task':'full chunk','duration_s':2.5,
        'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':1000,'policy_chunk_points':8,'async_replan':parallel}
    job,_=p.new_job('follow-control',spec)
    run(p,job,target_factory=lambda:target,policy_factory=Policy)
    done=p.db.get('job',job['id'])
    if stall:
        assert done['state']=='FAILED' and '并行闭环观测超过1秒' in done['error']
        assert target.engine.live_id is None
        assert all(b['gripper_position'][0]>0 for b in actions)
        return
    assert done['state']=='SUCCEEDED',done.get('error')
    # Keepalive copies preserve the current claw; the sequence must visit every predicted opening.
    openings=[r['gripper_position'][0] for r in actions]
    unique=[v for i,v in enumerate(openings) if i==0 or v!=openings[i-1]]
    assert unique[:8]==pytest.approx([1.-i/7 for i in range(8)])
    assert done['policy_playback_points']==8 and done['result']['sent']>=8

@pytest.mark.parametrize('stall,cancel,read_delay',[(False,False,0),(True,False,0),(False,True,0),(False,False,.3),(False,True,.3)])
def test_hardware_policy_defers_claw_until_actual_feedback_settles(tmp_path,stall,cancel,read_delay):
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir()
    contract=FakeDriver().contract
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[],'action_contract':contract}))
    profiles=p.var/'policy-tracking';profiles.mkdir()
    (profiles/'m.json').write_text(json.dumps({'model_id':'m','calibration_sha256':contract['calibration_sha256'],
        'tolerance_rad':[.01]*14}))
    events=[]
    class Target:
        q=[0.]*14;opening=[1.,1.];approach_at=None;closed_at=None;stopped=False;last_update=None
        def observation(self,*a):return {'valid':True,'contract':contract,'position_rad':self.q[:],
                                        'gripper_opening':self.opening[:],'feedback_age_s':0.}
        def driver_state(self):
            if self.approach_at is not None:
                if cancel:p.stops[job['id']].set()
                if not stall and time.monotonic()-self.approach_at>.3:self.q=[.03]*7+[0.]*7
            return {'valid':True,'feedback_age_s':.01,'position_rad':self.q[:],'gripper_opening':self.opening[:]}
        def motion_state(self):
            time.sleep(read_delay)
            return self.driver_state()
        def begin(self,*a):return {'id':'s','last_target_rad':self.q[:]}
        def update(self,sid,b):
            now=time.monotonic()
            if self.last_update is not None and read_delay:assert now-self.last_update<.15,'watchdog'
            self.last_update=now
            g=b.get('gripper_position',[1.,1.]);events.append((now,b))
            if b['position_rad'][0]==.03 and g[0]>=.9 and self.approach_at is None:self.approach_at=time.monotonic()
            if g[0]<.9:self.closed_at=time.monotonic();self.opening=g[:]
            return {'seq':b['seq']}
        def stop(self,sid):self.stopped=True;return {'state':'STOPPED'}
        def close(self):pass
    target=Target()
    class Policy:
        def __init__(self,*a):pass
        def predict(self,*a):return [[.03]*7+[0.]*7+[.5,1.]]
        def close(self):pass
    spec={'mode':'hardware','source':'policy','model_id':'m','task':'feedback','duration_s':3.,
          'fps':5,'velocity':.05,'ttl_ms':150 if read_delay else 1000,'cameras':['left'],'async_replan':True,'policy_chunk_points':1}
    job,_=p.new_job('follow-control',spec)
    run(p,job,target_factory=lambda:target,policy_factory=Policy)
    done=p.db.get('job',job['id'])
    if stall:
        assert done['state']=='FAILED' and '实际姿态未稳定' in done['error'],done
        assert target.closed_at is None
    elif cancel:
        assert done['state']=='CANCELLED',done
        assert target.closed_at is None
    else:
        assert done['state']=='SUCCEEDED',done
        assert target.closed_at-target.approach_at>=.5
        assert done['grasp_sync_wait_ms']>=500
    assert target.stopped

def test_motion_only_state_does_not_read_lift_or_head(tmp_path,monkeypatch):
    import xr_lerobot.follow_execution_api as module
    p=platform(tmp_path)
    fake=FakeDriver();fake.close=lambda:None
    monkeypatch.setattr(module,'SystemDriver',lambda p:fake)
    def unexpected(*a):raise AssertionError('slow body query on motion-only path')
    monkeypatch.setattr(module,'lift_state',unexpected);monkeypatch.setattr(module,'head_state',unexpected)
    with TestClient(create_app(p,False),base_url='http://testserver:8092') as client:
        r=client.get('/api/v1/follow-driver-state?motion_only=true')
        assert r.status_code==200,r.text
        assert r.json()['position_rad']==[0.]*14

def test_motion_only_reuses_session_bridge(tmp_path,monkeypatch):
    import xr_lerobot.follow_execution_api as module
    p=platform(tmp_path);app=create_app(p,False)
    fake=FakeDriver();p.follow_execution.driver=fake
    def unexpected(*a):raise AssertionError('starting another driver bridge')
    monkeypatch.setattr(module,'SystemDriver',unexpected)
    with TestClient(app,base_url='http://testserver:8092') as client:
        r=client.get('/api/v1/follow-driver-state?motion_only=true')
        assert r.status_code==200,r.text
        assert r.json()['position_rad']==[0.]*14
    p.follow_execution.driver=None

@pytest.mark.parametrize('cancel',[False,True])
def test_policy_restores_recorded_gripper_before_post_begin_inference(tmp_path,cancel):
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir();contract=FakeDriver().contract
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[],'action_contract':contract,
                                                 'environment':{'gripper_opening':[.97,1.]}}))
    accepted=[];observed=[]
    class Target:
        opening=[.27,1.];requested=None;started=None;begun=False;stopped=False
        def observation(self,*a):
            observed.append(self.opening[:])
            return {'valid':True,'contract':contract,'position_rad':[0.]*14,'feedback_age_s':0.}
        def driver_state(self):return {'valid':True,'position_rad':[0.]*14}
        def motion_state(self):
            if cancel:p.stops[job['id']].set()
            if self.started is not None and time.monotonic()-self.started>.2:self.opening=self.requested[:]
            return {'valid':True,'position_rad':[0.]*14,'feedback_age_s':0.,'gripper_opening':self.opening[:],
                    'gripper_valid':[True,True],'gripper_feedback_age_s':[0.,0.]}
        def begin(self,*a):self.begun=True;return {'id':'s','last_target_rad':[0.]*14}
        def update(self,sid,b):
            accepted.append(b)
            if b.get('gripper_position') is not None:
                self.requested=b['gripper_position'][:]
                if self.started is None:self.started=time.monotonic()
            return {'seq':b['seq']}
        def stop(self,sid):self.stopped=True;return {'state':'STOPPED'}
        def close(self):pass
    target=Target()
    class Policy:
        def __init__(self,*a):pass
        def predict(self,*a):return [[0.]*14+[.97,1.]]
        def close(self):pass
    spec={'mode':'hardware','source':'policy','model_id':'m','task':'reset grip','duration_s':.8,
          'fps':5,'velocity':.05,'ttl_ms':1000,'cameras':['left'],'async_replan':True,'policy_chunk_points':1}
    job,_=p.new_job('follow-control',spec);run(p,job,target_factory=lambda:target,policy_factory=Policy)
    done=p.db.get('job',job['id'])
    assert accepted[0]['gripper_position']==[.97,1.]
    assert target.stopped
    if cancel:
        assert done['state']=='CANCELLED',done
        assert len(observed)==1
    else:
        assert done['state']=='SUCCEEDED',done
        assert done['start_gripper_verified'] is True
        assert observed[0][0]==.27 and all(o[0]>.9 for o in observed[1:])


@pytest.mark.parametrize('persistent',[False,True])
def test_leader_sample_skew_skips_bad_frames_and_recovers(tmp_path,persistent):
    p=platform(tmp_path,'trainer');accepted=[];state_calls=0;started=None
    class Target:
        def begin(self,*args):
            nonlocal started
            started=time.monotonic()
            return {'id':'session','last_target_rad':[0.]*14}
        def update(self,sid,payload):
            accepted.append((time.monotonic()-started,payload))
            return {'seq':payload['seq']}
        def stop(self,sid):return {'state':'STOPPED'}
        def close(self):pass
    def state():
        nonlocal state_calls
        state_calls+=1
        elapsed=0. if started is None else time.monotonic()-started
        skew=elapsed>.08 and (persistent or elapsed<.32)
        q=.01 if elapsed>.08 and not skew else .0
        return {'valid':not skew,'leader_profile_version':'profile','mapping_version':'map','seq':state_calls,
                'joint_names':JOINT_NAMES,'position_rad':[q]*14,'control_frame_span_s':.125 if skew else .005,
                'frame_span_s':.125 if skew else .005,'controlled_joint_names':JOINT_NAMES,
                'joints':[{'name':name,'valid':True,'raw_valid':True,'raw_rad':q,'position_rad':q,'feedback_age_s':.15 if skew else .01} for name in JOINT_NAMES]}
    p.leader=SimpleNamespace(lock=threading.RLock(),following=None,recording=None,
        home=SimpleNamespace(active=False),state=state,mapping={'id':'map','joints':[{'source':n,'target':n} for n in JOINT_NAMES]})
    spec={'mode':'rehearsal','source':'leader','task':'skew','duration_s':.8,
          'fps':5,'velocity':.05,'ttl_ms':1000,'cameras':['left']}
    job,_=p.new_job('follow-control',spec)
    run(p,job,target_factory=Target)
    done=p.db.get('job',job['id'])
    assert accepted and all(elapsed<.09 or elapsed>=.32 for elapsed,_ in accepted)
    assert all(x['leader_observation']['frame_span_s']<=.1 for _,x in accepted)
    if persistent:
        assert done['state']=='FAILED' and '未恢复' in done['error']
        assert all(x['position_rad']==[0.]*14 for _,x in accepted)
    else:
        assert done['state']=='SUCCEEDED',done.get('error')
        assert any(x['position_rad']==[.01]*14 for _,x in accepted)


@pytest.mark.parametrize('payload',[
    {'confirm':True,'workspace_clear':True},
    {'confirm':True,'workspace_clear':True,'plan_from_current':True},
])
def test_home_rejects_planning_when_no_recorded_path(tmp_path,monkeypatch,payload):
    import xr_lerobot.follow_execution_api as module
    from xr_lerobot import guarded_home
    p=platform(tmp_path,'collector')
    class Driver:
        def __init__(self,p):pass
        def snapshot(self):return {'valid':True,'position_rad':[.7]+[0.]*13}
        def close(self):pass
    monkeypatch.setattr(module,'SystemDriver',Driver)
    monkeypatch.setattr(guarded_home,'run_guarded_home',lambda *args:pytest.fail('must use recorded paths'))
    monkeypatch.setattr(module,'robot_return_safe',lambda *args:pytest.fail('missing path must not move'))
    c=TestClient(create_app(p,False),base_url='http://testserver:8092')
    result=c.post('/api/v1/robot-home',json=payload)
    assert result.status_code==409
    assert '轨迹' in result.text
    assert not getattr(p,'park_active',None)


def test_execution_reuses_warm_observation_driver_without_cold_restart(tmp_path,monkeypatch):
    import xr_lerobot.follow_execution as fe_mod
    p=platform(tmp_path,'collector')
    p.config['allow_hardware_execution']=True
    created=[];closed=[]
    class WarmDriver(FakeDriver):
        def __init__(self,plat):
            super().__init__()
            self.proc=None;self.closed=False
            created.append(self)
        def close(self):
            self.closed=True;closed.append(self)
    monkeypatch.setattr(fe_mod,'SystemDriver',WarmDriver)
    warm=WarmDriver(p);p.observation_driver=warm
    engine=Execution(p)
    spec={'mode':'hardware','source':'leader','task':'warm-test','fps':5,'velocity':.05,'ttl_ms':1000,
          'cameras':['left'],'record':False,'confirm':True,'leader_profile_version':'p1','mapping_version':'m1',
          'action_contract':warm.contract}
    s1=engine.begin(spec,'admin','k1')
    assert engine.driver is warm and len(created)==1
    engine.stop(s1['id'],'admin')
    assert warm.closed is False and p.observation_driver is warm and len(closed)==0
    s2=engine.begin(spec,'admin','k2')
    assert engine.driver is warm and len(created)==1
    engine.close()
    assert warm.closed is True and p.observation_driver is None


def test_execution_auto_resumes_when_driver_reports_stream_not_active_before_local_deadline(tmp_path):
    clock=[10.0]
    class SkewDriver(FakeDriver):
        def __init__(self):
            super().__init__(clock=lambda: clock[0])
            self.dropped_once=False
        def update(self,sid,seq,positions,velocities=None,gripper=None):
            if seq==2 and not self.dropped_once:
                self.dropped_once=True
                self.active=None
                raise ValueError("官方网关拒绝 right: (False, 'stream_not_active', '')")
            return super().update(sid,seq,positions,velocities=velocities,gripper=gripper)
    p=platform(tmp_path,'collector')
    p.config['allow_hardware_execution']=True
    drv=SkewDriver()
    engine=Execution(p,factory=lambda: drv,clock=lambda: clock[0])
    spec={'mode':'hardware','source':'leader','task':'skew-resume','fps':5,'velocity':.05,'ttl_ms':1000,
          'cameras':['left'],'record':False,'confirm':True,'leader_profile_version':'p1','mapping_version':'m1',
          'action_contract':drv.contract}
    s=engine.begin(spec,'admin','k-skew')
    frame=lambda seq:{'seq':seq,'joint_names':JOINT_NAMES,'position_rad':[0.]*14,'unit':'rad',
        'leader_profile_version':'p1','mapping_version':'m1','phase':'aligning'}
    assert engine.update(s['id'],frame(1),'admin')['seq']==1
    clock[0]=10.5  # still before local deadline (11.0), but backend dropped right side
    ack=engine.update(s['id'],frame(2),'admin')
    assert ack['seq']==2 and drv.begins==2 and engine.get(s['id'],'admin')['state']=='ACTIVE'
    engine.stop(s['id'],'admin')
