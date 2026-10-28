import copy
import json
import threading
import time
from types import SimpleNamespace
import pytest
from xr_lerobot.handheld_capture import ButtonEdges,HandheldCapture
from xr_lerobot.leader.capture_hold import CaptureHold
from xr_lerobot.policy_schema import feedback,grippers,split_action,POLICY_NAMES
from test_leader_homing import controller,step,spec
from test_follow_execution import platform,SPEC,body
from xr_lerobot.follow_execution import Execution


def test_button_baseline_debounce_and_fresh_frames():
    b=ButtonEdges()
    assert not b.feed('start',True,1,0,1)
    assert not b.feed('start',True,2,2,1)  # held at enable is not a start
    assert not b.feed('start',False,3,3,1)
    assert not b.feed('start',True,4,4,1)
    assert not b.feed('start',True,4,6,1)  # stale sequence cannot trigger
    assert b.feed('start',True,5,6,1)
    assert not b.feed('start',True,6,8,1)
    assert not b.feed('start',False,7,9,1)
    assert not b.feed('start',True,8,9.1,1)
    assert not b.feed('start',False,9,9.12,1)


def test_fixed_hold_release_and_no_j7(controller):
    home,l,t=controller;l.capture_hold=CaptureHold(l,lambda:t[0])
    h=l.capture_hold;h.hold()
    assert not any(a['transport'].calls for a in l.arms.values())
    for _ in range(60):
        t[0]+=.02
        for j in l.samples.values():j['received_monotonic']=t[0]
        for side in ('left','right'):h.tick(side)
    assert h.public()['state']=='HELD'
    h.release()
    for _ in range(60):
        t[0]+=.02
        for j in l.samples.values():j['received_monotonic']=t[0]
        for side in ('left','right'):h.tick(side)
    assert h.public()['state']=='RELEASED'
    assert all(c[1]<=6 for a in l.arms.values() for c in a['transport'].calls)


def test_home_transfers_to_hold_without_disable(controller):
    m,l,t=controller;l.capture_hold=CaptureHold(l,lambda:t[0])
    m.start(spec(m)|{'after_return':'hold'})
    for _ in range(250):
        step(m,l,t)
        for side in ('left','right'):l.capture_hold.tick(side)
        if not m.active:break
    assert m.public()['state']=='SUCCEEDED'
    assert m.public()['progress']==100
    assert all(a['progress']==100 for a in m.public()['arms'].values())
    assert l.capture_hold.public()['state']=='HELD'
    assert not any(c[0]=='disable' for a in l.arms.values() for c in a['transport'].calls)


def test_hold_fault_does_not_blindly_disable(controller):
    _,l,t=controller;h=CaptureHold(l,lambda:t[0]);l.capture_hold=h;h.hold()
    h.tick('left');calls=len(l.arms['left']['transport'].calls)
    l.samples['left_joint_1']['received_monotonic']=t[0]-1
    h.tick('left')
    assert h.public()['state']=='FAULT'
    assert len(l.arms['left']['transport'].calls)==calls


def test_same_session_hold_generation_and_resume(tmp_path):
    p=platform(tmp_path);e=Execution(p)
    s=e.begin(SPEC|{'record':False,'handheld_capture':True},'peer','capture');sid=s['id']
    ack=e.update(sid,body(1,capture_generation=0),'peer')
    assert ack['phase']=='aligning' and e.driver.q==[0.]*14
    resumed=e.capture_control(sid,{'action':'resume','event_id':'resume1','position_rad':[0.]*14},'peer')
    assert resumed['id']==sid and resumed['capture_generation']==1
    ignored=e.update(sid,body(2,capture_generation=0),'peer');assert ignored['ignored']
    ack=e.update(sid,body(3,capture_generation=1),'peer');assert ack['phase']=='following'
    held=e.capture_control(sid,{'action':'hold','event_id':'hold1'},'peer')
    assert held['id']==sid and held['capture_generation']==2
    assert e.capture_control(sid,{'action':'hold','event_id':'hold1'},'peer')['capture_generation']==2
    ack=e.update(sid,body(4,position_rad=[.1]*14,capture_generation=2),'peer')
    assert ack['phase']=='aligning' and ack['position_rad']==held['capture_hold']['position_rad']
    with pytest.raises(ValueError):e.recording(sid,{'action':'start','event_id':'bad'},'peer')
    e.close()


@pytest.mark.parametrize('v',[None,[-1,1],[False,1],[float('nan'),1],[0,2]])
def test_gripper_sentinels_and_invalid_feedback_rejected(v):
    with pytest.raises(ValueError):grippers(v)
    with pytest.raises(ValueError):feedback({'gripper_opening':[.2,.8],'gripper_valid':[True,False],'gripper_feedback_age_s':[0,0]})


def test_split_act_grippers_without_changing_j7():
    joints,grips=split_action(list(range(14))+[.2,.8])
    assert joints==list(range(14)) and grips==[.2,.8]
    assert POLICY_NAMES[6]=='left_joint_7' and POLICY_NAMES[13]=='right_joint_7'


def test_fault_cancels_sender_before_audio(tmp_path):
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(capture_hold=SimpleNamespace(public=lambda:{'state':'RELEASED'}))
    cancelled=threading.Event();called=threading.Event()
    class Voice:
        def interrupt(self):assert cancelled.is_set()
        def say(self,prompt):assert cancelled.is_set();called.set()
    c=HandheldCapture(p,voice=Voice());c.enabled=True;c.job_id='j';p.stops['j']=cancelled
    c.fault('左串口掉线','left_disconnect')
    assert called.wait(1) and c.state=='FAULT' and not c.enabled


def test_json_routes_accept_body_and_restart_is_disarmed(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    p=platform(tmp_path,'trainer');client=TestClient(create_app(p,False),base_url='http://testserver:8092')
    monkeypatch.setattr(p,'paired',lambda target:{'role':'collector'})
    config={'task':'apples','target_device_id':'robot','cameras':['left'],'start':{'side':'left','bit':0},'stop':{'side':'right','bit':1}}
    assert client.post('/api/v1/leader/handheld-capture/configure',json=config).status_code==200
    assert client.post('/api/v1/leader/handheld-capture/enable',json={'confirm':False}).status_code==409
    assert client.post('/api/v1/leader/handheld-capture/disable',json={'supported':False}).status_code==409
    assert not HandheldCapture(p).enabled


def test_cancelled_pose_read_cannot_start_hold(tmp_path):
    p=platform(tmp_path,'trainer');called=[]
    class Voice:
        def say(self,*a):pass
        def interrupt(self):pass
    home=SimpleNamespace(active=False,start=lambda *a:called.append('home'))
    p.leader=SimpleNamespace(home=home,capture_hold=SimpleNamespace(hold=lambda:called.append('hold')))
    class Target:
        def __init__(self,*a):pass
        def driver_state(self):
            c.fault('disconnected','feedback');return {}
    c=HandheldCapture(p,voice=Voice(),target_factory=Target);c.enabled=True;c.token='token';c.config={'target_device_id':'robot'}
    with pytest.raises(ValueError,match='已取消'):c.prepare('token')
    assert called==[] and not c.enabled


def test_supported_disconnect_recovery_clears_dead_lease(controller):
    _,l,t=controller;h=CaptureHold(l,lambda:t[0]);l.capture_hold=h;h.hold()
    h.tick('left');h.tick('right');h.closed('left');l.arms['left']['connected']=False
    h.supported_release()
    assert 'left' not in h.arms and h.arms['right']['phase']=='RELEASING'


def test_fault_stop_marks_recording_errors(tmp_path):
    p=platform(tmp_path);e=Execution(p);s=e.begin(SPEC|{'record':False},'peer','fault-stop')
    errors=[]
    recorder=SimpleNamespace(errors=errors,finish=lambda:None,thread=SimpleNamespace(is_alive=lambda:True))
    e.recorder=recorder
    result=e.stop(s['id'],'peer','capture_fault:left serial disconnected')
    assert result['state']=='FAILED' and errors==['capture_fault:left serial disconnected']


def test_ros_fault_stop_cannot_be_sealed_as_normal(tmp_path,monkeypatch):
    from test_ros_adaptive import setup
    p,r,e,s=setup(tmp_path);errors=[]
    e.recorder=SimpleNamespace(errors=errors,finish=lambda:None,thread=SimpleNamespace(is_alive=lambda:True))
    monkeypatch.setattr(r,'send',lambda packet:None)
    r._receive(s,{'seq':10,'stop':True,'fault':'left serial disconnected'})
    assert e.get(s['id'],'admin')['state']=='FAILED' and errors==['capture_fault:left serial disconnected']


def test_waiting_for_first_frame_stop_suppresses_ready_voice(tmp_path,monkeypatch):
    p=platform(tmp_path,'trainer');spoken=[]
    class Voice:
        def say(self,name,*a):spoken.append(name)
    p.leader=SimpleNamespace(capture_hold=SimpleNamespace(release=lambda:None,public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=Voice());c.enabled=True;c.token='token';c.state='STARTING';c.config={'task':'test','cameras':['left']};c.sid='sid'
    monkeypatch.setattr(c,'resume_goal',lambda:[0.]*14)
    c.target=SimpleNamespace(get=lambda sid:{'last_ack':{'phase':'following'}})
    monkeypatch.setattr(c,'control',lambda action,token=None:None)
    def call(*args):
        c.state='STOPPING'
        return {'recording':{'dataset_id':'segment'}}
    monkeypatch.setattr(c,'call',call)
    # Simulate stop arriving at the first-frame check, after recording starts.
    def wait(predicate,token,timeout=8):
        if timeout==15:c.state='STOPPING'
        return predicate()
    monkeypatch.setattr(c,'wait',wait)
    with pytest.raises(ValueError,match='结束'):c.record_start('token')
    assert spoken==['support']


def test_act_policy_splits_grippers_through_existing_stream(tmp_path):
    import json
    from xr_lerobot.follow_sender import run,LocalTarget
    p=platform(tmp_path,'trainer');model=p.var/'models'/'act-model';model.mkdir()
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[]}))
    class Policy:
        def __init__(self,*args):pass
        def predict(self,*args):return [[.01]*14+[.2,.8]]
        def close(self):pass
    spec={'mode':'rehearsal','source':'policy','model_id':'act-model','task':'test','duration_s':.2,'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':1000}
    job,_=p.new_job('follow-control',spec);run(p,job,policy_factory=Policy)
    result=p.db.get('job',job['id']);assert result['state']=='SUCCEEDED',result
    sid=result['result']['session_id']
    rows=[json.loads(line) for line in (p.var/'jobs'/sid/'accepted-actions.jsonl').read_text().splitlines()]
    assert rows[-1]['gripper_position']==[.2,.8] and rows[-1]['velocity_rad_s']==[0.]*14


def test_snapshot_advances_cached_gripper_age(tmp_path):
    clock=[10.];p=platform(tmp_path);e=Execution(p,clock=lambda:clock[0]);e.begin(SPEC,'peer','ages')
    e.snapshot();clock[0]+=.06
    state=e.snapshot(max_age=.1)
    assert state['gripper_feedback_age_s']==pytest.approx([.06,.06]);e.close()


def test_slow_camera_advances_gripper_age_before_policy(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    import xr_lerobot.follow_execution_api as module
    clock=[10.];p=platform(tmp_path,console_url='http://127.0.0.1:8088');client=TestClient(create_app(p,False),base_url='http://testserver:8092')
    class Driver:
        def __init__(self,p):pass
        def snapshot(self):return {'valid':True,'feedback_age_s':.01,'position_rad':[0.]*14,'gripper_opening':[.2,.8],'gripper_valid':[True,True],'gripper_feedback_age_s':[.19,.19]}
        def close(self):pass
    class HTTP:
        def __init__(self,*a,**kw):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def get(self,path):
            clock[0]+=.05
            return SimpleNamespace(headers={'X-XR-Frame-Age':'0'},content=b'\xff\xd8jpeg',raise_for_status=lambda:None)
    monkeypatch.setattr(module,'SystemDriver',Driver)
    monkeypatch.setattr(module,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    monkeypatch.setattr(module.httpx,'Client',HTTP)
    result=client.get('/api/v1/follow-observation?cameras=left')
    assert result.status_code==200
    assert result.json()['gripper_feedback_age_s']==pytest.approx([.24,.24])
    with pytest.raises(ValueError):feedback(result.json())


@pytest.mark.parametrize('failure',['cancel_after_left','right_rejected'])
def test_park_partial_start_always_halts_both(tmp_path,monkeypatch,failure):
    import hashlib,importlib.util,json
    from pathlib import Path
    from xr_lerobot.action_adapter import JOINT_NAMES
    location=Path(__file__).parents[1]/'tools/driver_bridge.py'
    spec_module=importlib.util.spec_from_file_location('capture_bridge_test',location)
    bridge=importlib.util.module_from_spec(spec_module);spec_module.loader.exec_module(bridge)
    profile=json.dumps({'applied':True,'joints':{n:{'direction':1,'motor_reference_rad':0} for n in JOINT_NAMES}}).encode()
    state={'contract_version':3,'stream_protocol':1,'calibration_sha256':hashlib.sha256(profile).hexdigest(),
        'joints':[{'side':s,'index':i,'valid':True,'feedback_age_us':0,'joint_position_rad':0,'rated_effort_nm':1} for s in ('left','right') for i in range(1,8)]}
    original=Path.read_bytes
    monkeypatch.setattr(Path,'read_bytes',lambda path:profile if str(path)=='/etc/xr-arm/arm-calibration.json' else original(path))
    cancel=tmp_path/'park.cancel';calls=[]
    class Backend:
        def call(self,method,signature=None,values=()):
            calls.append((method,values))
            if method=='GetState':return (json.dumps(state),)
            if method=='MoveJoints':
                if values[1]=='left' and failure=='cancel_after_left':cancel.touch()
                if values[1]=='right':return (False,'rejected','')
            return (True,'ok','')
    with pytest.raises(ValueError):bridge.stream_operation(Backend(),{'operation':'move_zero','id':'park-test','cancel_file':str(cancel)})
    assert {'park-test-left','park-test-right'}<=set(v[0] for m,v in calls if m=='Halt')
    if failure=='cancel_after_left':assert not any(m=='MoveJoints' and v[1]=='right' for m,v in calls)


def test_prepare_accepts_passive_roller_but_keeps_motor_guard():
    from xr_lerobot.leader.mapping import capture_pose_errors
    robot=[0.]*14;leader=[.02]*14;leader[6]=.729;leader[13]=-.391
    assert capture_pose_errors(leader,robot)==[]
    leader[0]=.2
    assert len(capture_pose_errors(leader,robot))==1 and 'left_joint_1' in capture_pose_errors(leader,robot)[0]


def test_saved_pose_prepare_hold_record_and_return_same_session(tmp_path,monkeypatch):
    p=platform(tmp_path,'trainer');events=[];hold={'state':'HELD'};remote={'holding':True,'generation':0};count=[0]
    def release():events.append('release');hold['state']='RELEASED'
    def retain():events.append('hold');hold['state']='HELD'
    home=SimpleNamespace(active=False,preview=lambda *a:{'available':True,'side':'both','speed_deg_s':5,'profile_version':'v','device_ids':{}},
        start=lambda *a:events.append('home'),public=lambda:{'state':'SUCCEEDED'})
    p.leader=SimpleNamespace(home=home,capture_hold=SimpleNamespace(public=lambda:hold.copy(),release=release,hold=retain,return_to=lambda pose:events.append('return-local')))
    p.leader.lock=threading.RLock();p.leader.calibration=SimpleNamespace(active={'id':'profile'});p.leader.mapping={'id':'map'};p.leader.arms={s:{'device_id':s} for s in ('left','right')}
    robot={'valid':True,'contract':{'id':'robot'},'joint_limits':[{'minimum_rad':-1,'maximum_rad':1}]*14}
    class Target:
        def __init__(self,*a):pass
        def driver_state(self):return robot
        def get(self,sid):return {'state':'ACTIVE','capture_hold':{'position_rad':[.2]*14} if remote['holding'] else None,'last_ack':{'phase':'aligning' if remote['holding'] else 'following'}}
        def call(self,path,body=None,**kw):
            events.append(path)
            if path.endswith('/capture-control'):
                remote['holding']=body['action']!='resume';remote['generation']+=1
                return {'last_target_rad':[.2]*14,'capture_hold':{'position_rad':[.2]*14},'capture_generation':remote['generation']}
            if path.endswith('/recording'):
                if body['action']=='start':count[0]+=1;return {'recording':{'dataset_id':'segment'+str(count[0])}}
                return {'sealing':{'dataset_id':'segment'+str(count[0])}}
            if path.startswith('jobs/'):return {'state':'SUCCEEDED','recording_ready':True}
            if path.startswith('datasets/'):return {'category':'trainable'}
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda name,current:events.append('voice:'+name),status=lambda:{}),target_factory=Target)
    c.round_pose={'id':'pose','leader_profile_version':'profile','mapping_version':'map','target_device_id':'robot','device_ids':{'left':'left','right':'right'},'position_rad':[.2]*14,'action_contract':{'id':'robot'}}
    c.enabled=True;c.token='token';c.state='PREPARING';c.config={'task':'apples','target_device_id':'robot','cameras':['left']}
    def follow(*a):
        events.append('follow');c.job_id='job';p.db.put('job','job',{'state':'RUNNING','ack_seq':1})
        c.attach({'id':'same-session','last_target_rad':[0.]*14})
    monkeypatch.setattr(p,'start_follow_job',follow,raising=False)
    goal=[.02]*14;goal[6]=.729;goal[13]=-.391
    monkeypatch.setattr(c,'resume_goal',lambda:goal)
    c.prepare('token')
    assert c.state=='HOLDING' and hold['state']=='HELD' and c.channel()['holding']
    assert c.last_segment is None and count[0]==0
    assert 'home' not in events and 'release' not in events
    assert events.index('follow')<events.index('voice:returning')<events.index('return-local')<events.index('voice:at_start')
    assert c.command('start')['state']=='STARTING'
    c.record_start('token')
    assert c.state=='RECORDING' and events.count('release')==1 and count[0]==1
    c.record_stop('token')
    assert c.state=='HOLDING' and hold['state']=='HELD' and c.channel()['holding'] and c.count==1
    c.command('start');c.record_start('token')
    assert c.state=='RECORDING' and c.sid=='same-session' and count[0]==2
    assert events.count('home')==0 and events.count('follow')==1 and events.count('release')==2
    assert events.count('return-local')==2 and events.count('voice:at_start')==2


def test_resume_source_capture_does_not_require_pose_alignment(tmp_path):
    p=platform(tmp_path);e=Execution(p)
    p.ros_transport=SimpleNamespace(ready=True)
    s=e.begin(SPEC|{'handheld_capture':True,'continuous':True,'speed_mode':'source','transport':'ros2','velocity_mode':'adaptive'},'peer','adjust');sid=s['id']
    goal=[0.]*14;goal[6]=.729;goal[13]=-.391
    result=e.capture_control(sid,{'action':'resume','event_id':'free-adjust','position_rad':goal},'peer')
    assert 'capture_hold' not in result and result['capture_generation']==1
    ack=e.update(sid,body(1,position_rad=goal,capture_generation=1,velocity_rad_s=[0.]*14),'peer',origin='ros2')
    assert ack['phase']=='following' and ack['position_rad']==goal
    e.close()


def test_resume_still_requires_fresh_feedback_and_active_lease(tmp_path,monkeypatch):
    p=platform(tmp_path);clock=[10.];e=Execution(p,clock=lambda:clock[0])
    p.ros_transport=SimpleNamespace(ready=True)
    s=e.begin(SPEC|{'handheld_capture':True,'continuous':True,'speed_mode':'source','transport':'ros2','velocity_mode':'adaptive'},'peer','guard');sid=s['id']
    command={'action':'resume','event_id':'resume','position_rad':[0.]*14}
    monkeypatch.setattr(e.driver,'snapshot',lambda:{'valid':False})
    with pytest.raises(ValueError,match='反馈'):e.capture_control(sid,command,'peer')
    assert 'capture_hold' in e.get(sid,'peer')
    clock[0]=11.
    with pytest.raises(ValueError,match='过期'):e.capture_control(sid,command,'peer')
    e.close()



def test_button_long_press_triggers_and_rejection_is_audible(tmp_path):
    # 2026-10-27 用户确认：记录姿态/开始保持长按1秒触发；被拒绝时网页错误+语音提示，不再静默。
    import time as _time
    p=platform(tmp_path,'trainer')
    spoken=[]
    class Voice:
        def interrupt(self):pass
        def say(self,prompt,current=None):spoken.append(prompt)
    left={'buttons':[False]*5,'seq':0,'received_monotonic':_time.monotonic()}
    right={'buttons':[False]*5,'seq':0,'received_monotonic':_time.monotonic()}
    joints={f'{s}_joint_{i}':{'received_monotonic':_time.monotonic()} for s in ('left','right') for i in range(1,7)}
    p.leader=SimpleNamespace(lock=threading.RLock(),handheld={'left':left,'right':right},samples=joints,
        arms={s:{'connected':True} for s in ('left','right')},
        capture_hold=SimpleNamespace(error=None,public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=Voice());c.enabled=True;c.state='ADJUSTING';c.setting_pose=True
    c.config={'task':'t','target_device_id':'robot','cameras':['left'],'start':{'side':'left','bit':1,'active_high':True},
        'stop':{'side':'right','bit':1,'active_high':True},'save':{'side':'left','bit':2,'active_high':True}}
    def frame(pressed):
        left['seq']+=1;left['buttons'][2]=pressed;left['received_monotonic']=_time.monotonic()
        right['seq']+=1;right['received_monotonic']=_time.monotonic()
        for j in joints.values():j['received_monotonic']=_time.monotonic()
    thread=threading.Thread(target=c.monitor,daemon=True);thread.start()
    press_started=[None]
    def hold_until_fired(deadline_s):
        end=_time.monotonic()+deadline_s
        while _time.monotonic()<end:
            frame(press_started[0] is not None)
            if press_started[0] is None and left['seq']>=3:press_started[0]=_time.monotonic()
            with c.lock:
                if c.error:return True
            if press_started[0] is not None and _time.monotonic()-press_started[0]<.6:
                with c.lock:assert not c.error  # 短按阶段不触发
            _time.sleep(.02)
        return False
    fired=hold_until_fired(4.)
    left['buttons'][2]=False;c.shutdown.set();thread.join(2)
    assert fired and press_started[0] is not None and _time.monotonic()-press_started[0]>=1.
    assert 'save键未生效' in c.error and '未配对' in c.error
    for _ in range(50):
        if 'failed' in spoken:break
        _time.sleep(.02)
    assert 'failed' in spoken and c.state=='ADJUSTING'  # 拒绝不结束本轮


def test_setting_pose_homes_leader_before_following(tmp_path,monkeypatch):
    # 2026-10-27 用户要求：进入跟随调姿前示教臂先回记录零位并保持，再开始整机跟随
    p=platform(tmp_path,'trainer')
    events=[];state={'capture':'RELEASED'}
    hold=SimpleNamespace(active=False,error=None,
        hold=lambda:state.__setitem__('capture','HELD'),
        release=lambda:state.__setitem__('capture','RELEASED'),
        public=lambda:{'state':state['capture']})
    home_state={'home':'IDLE'}
    class Home:
        @property
        def active(self):return home_state['home'] not in ('IDLE','SUCCEEDED','FAILED','CANCELLED','INTERRUPTED')
        def preview(self,side='both'):
            return {'available':True,'side':side,'speed_deg_s':10.,'profile_version':'p','device_ids':{'left':'l','right':'r'}}
        def start(self,spec):
            events.append(('home',spec['after_return'],spec['side']));home_state['home']='SUCCEEDED';state['capture']='HELD'  # 回零完成后交接到保持
        def public(self):return {'state':home_state['home'],'message':''}
    p.leader=SimpleNamespace(home=Home(),capture_hold=hold,lock=threading.RLock(),
        arms={s:{'connected':True,'confirmed':True} for s in ('left','right')})
    monkeypatch.setattr(p,'paired',lambda t:{'role':'collector'})
    class Target:
        def __init__(self,*a):pass
        def driver_state(self):return {'valid':True,'position_rad':[0.]*14,'contract':{'id':'robot'}}
        def call(self,path,body=None):events.append('call:'+path.split('/')[-1]);return {'capture_generation':1,'last_target_rad':[0.]*14,'capture_hold':{'position_rad':[0.]*14}}
        def get(self,sid):return {'last_ack':{'phase':'following'},'state':'ACTIVE'}
        def close(self):pass
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda name,current=None:events.append('voice:'+name),status=lambda:{},interrupt=lambda:None),target_factory=Target)
    c.enabled=True;c.token='token';c.state='PREPARING';c.setting_pose=True
    c.config={'task':'t','target_device_id':'robot','cameras':['left']}
    def follow(*a):
        events.append('follow');c.job_id='job';p.db.put('job','job',{'state':'RUNNING','ack_seq':1})
        c.attach({'id':'sid','last_target_rad':[0.]*14})
    monkeypatch.setattr(p,'start_follow_job',follow,raising=False)
    goal=[0.]*14;goal[6]=.729;goal[13]=-.391
    monkeypatch.setattr(c,'resume_goal',lambda:goal)
    c.prepare('token')
    assert c.state=='ADJUSTING'
    assert events.index(('home','hold','both'))<events.index('follow')  # 先回零保持，再进入跟随
    assert events.count(('home','hold','both'))==1


def test_setting_pose_releases_stale_hold_before_homing(tmp_path,monkeypatch):
    # 2026-10-27 用户要求：上一轮保持仍占用电机时，先卸力再回零，不再整墙报错
    p=platform(tmp_path,'trainer')
    events=[];state={'capture':'HELD'}  # 上一轮保持未释放
    hold=SimpleNamespace(active=True,
        supported_release=lambda:events.append('release') or state.__setitem__('capture','RELEASED'),
        public=lambda:{'state':state['capture'],'error':None})
    class Home:
        active=False
        def preview(self,side='both'):
            return {'available':True,'side':side,'speed_deg_s':10.,'profile_version':'p','device_ids':{'left':'l','right':'r'}}
        def start(self,spec):
            events.append('home');state['capture']='HELD'  # 回零完成交接到保持
        def public(self):return {'state':'SUCCEEDED','message':''}
    p.leader=SimpleNamespace(home=Home(),capture_hold=hold,lock=threading.RLock(),
        arms={s:{'connected':True,'confirmed':True} for s in ('left','right')})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda name,current=None:events.append('voice:'+name),status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token'
    c.home_leader_to_zero('token')
    assert events.index('release')<events.index('home')  # 先卸力再回零


def test_setting_pose_reports_single_cause_when_arms_not_connected(tmp_path):
    # 未连接时一句话说明，不再逐关节刷屏
    p=platform(tmp_path,'trainer')
    class Home:
        active=False
        def preview(self,side='both'):return {'available':False,'blockers':['x：需连接已确认的可查询USB-CAN']+[f'{s}_joint_{i}：需新鲜卸力反馈' for s in ('left','right') for i in range(1,7)]}
        def start(self,spec):raise AssertionError('不应开始回零')
        def public(self):return {'state':'IDLE'}
    p.leader=SimpleNamespace(home=Home(),capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED','error':None}),lock=threading.RLock(),
        arms={s:{'connected':False,'confirmed':False} for s in ('left','right')})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    with pytest.raises(ValueError,match='left示教臂未连接'):
        c.home_leader_to_zero('token')
    p.leader.arms={s:{'connected':True,'confirmed':True} for s in ('left','right')}
    with pytest.raises(ValueError) as exc:
        c.home_leader_to_zero('token')
    assert str(exc.value).count('需新鲜卸力反馈')==1  # 压缩去重


def test_wait_timeout_carries_step_specific_message(tmp_path):
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(capture_hold=SimpleNamespace(public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token'
    with pytest.raises(ValueError,match='整机15秒内未跟到示教姿态'):
        c.wait(lambda:False,'token',timeout=.1,message='整机15秒内未跟到示教姿态（可能有关节被限位卡住）：请把示教臂移到整机可达的位置，再重按记录键')


def test_capture_hold_per_side_release_and_rehold(controller):
    # 单条示教：仅卸力一侧、另一侧保持；再单独重新保持该侧
    from xr_lerobot.action_adapter import JOINT_NAMES
    home,l,t=controller;l.capture_hold=CaptureHold(l,lambda:t[0]);h=l.capture_hold
    def tick(count=1):
        for _ in range(count):
            t[0]+=.02
            for j in l.samples.values():j['received_monotonic']=t[0]
            h.tick('left');h.tick('right')
    h.hold();tick(80)
    assert h.public()['state']=='HELD' and h.owns('left') and h.owns('right')
    h.release_side('left');tick(80)
    assert not h.owns('left') and h.owns('right') and h.public()['state']=='HELD'
    h.hold_side('left');tick(80)
    assert h.owns('left') and h.public()['state']=='HELD'


def test_single_side_configure_validation_and_toggle(tmp_path,monkeypatch):
    from xr_lerobot.action_adapter import JOINT_NAMES
    p=platform(tmp_path,'trainer');p.leader=SimpleNamespace(capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}))
    monkeypatch.setattr(p,'paired',lambda t:{'role':'collector'})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None))
    base={'task':'t','target_device_id':'robot','cameras':['left'],'start':{'side':'left','bit':1},'stop':{'side':'right','bit':1},'save':{'side':'left','bit':2}}
    with pytest.raises(ValueError,match='相同'):c.configure({**base,'single_side':True,'toggle':{'bit':1}})
    s=c.configure({**base,'single_side':True,'toggle':{'bit':3}})
    assert s['config']['single_side'] and s['config']['toggle']=={'bit':3,'active_high':True}
    sides={'left':True,'right':True}
    class Hold:
        def owns(self,side):return sides[side]
        def release_side(self,side):sides[side]=False
        def hold_side(self,side):sides[side]=True
        def public(self):return {'state':'HELD' if all(sides.values()) else 'TRANSITION','sides':{k:('HELD' if v else 'RELEASED') for k,v in sides.items()}}
    p.leader=SimpleNamespace(capture_hold=Hold(),lock=threading.RLock(),mapping={'id':'m','joints':[{'source':n,'target':n} for n in JOINT_NAMES]},
        state=lambda:{'valid':True,'leader_profile_version':'x','mapping_version':'m','arms':{},'joint_names':JOINT_NAMES,'position_rad':[.1]*14,
            'joints':[{'name':n,'raw_rad':.3,'raw_valid':True,'status':0,'feedback_age_s':.01,'velocity_rad_s':0.} for n in JOINT_NAMES]})
    c.leader=p.leader  # 替换夹具后同步引用
    c.enabled=True;c.token='token';c.state='ADJUSTING';c._channel={'holding':False,'generation':1,'position_rad':[0.]*14}
    c.toggle_side('left')
    assert sides['left'] is False and c.channel()['sides_held']['left'] is False
    c.toggle_side('left')
    assert sides['left'] is True and c.channel()['sides_held']['left'] is True
    assert c.channel()['side_parked']['left']==[.1]*7


def test_button_map_standalone_configuration(tmp_path,monkeypatch):
    # 2026-10-27 用户要求：按键映射独立配置界面——一次配好，采集直接绑定
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    p=platform(tmp_path,'trainer');p.leader=SimpleNamespace(capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}))
    monkeypatch.setattr(p,'paired',lambda t:{'role':'collector'})
    client=TestClient(create_app(p,False),base_url='http://testserver:8092')
    base={'task':'apples','target_device_id':'robot','cameras':['left'],'start':{'side':'left','bit':0},'stop':{'side':'right','bit':1},'save':{'side':'left','bit':2}}
    assert client.post('/api/v1/leader/handheld-capture/configure',json=base).status_code==200
    assert client.get('/api/v1/leader/handheld-capture/button-map').json()=={'start':{'side':'left','bit':0,'active_high':True},'stop':{'side':'right','bit':1,'active_high':True},'save':{'side':'left','bit':2,'active_high':True},'toggle':None,'single_side':False}
    r=client.post('/api/v1/leader/handheld-capture/button-map',json={'start':{'side':'right','bit':4},'stop':{'side':'right','bit':1},'save':{'side':'left','bit':2},'toggle':{'bit':3}})
    assert r.status_code==200
    mapping=client.get('/api/v1/leader/handheld-capture/button-map').json()
    assert mapping['start']=={'side':'right','bit':4,'active_high':True} and mapping['toggle']=={'bit':3,'active_high':True}
    assert mapping['single_side'] is False
    assert client.post('/api/v1/leader/handheld-capture/button-map',json={'start':{'side':'right','bit':3},'stop':{'side':'right','bit':1},'save':{'side':'left','bit':2},'toggle':{'bit':3}}).status_code==409
    cfg=client.get('/api/v1/leader/handheld-capture').json()['config']
    assert cfg['task']=='apples' and cfg['cameras']==['left']


def test_button_calibration_persist_and_validate(tmp_path,monkeypatch):
    # 2026-10-28 用户要求：手柄按键标定——上/下/左/右/中 -> bit 持久化，前端据此落位
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    p=platform(tmp_path,'trainer');p.leader=SimpleNamespace(capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}))
    monkeypatch.setattr(p,'paired',lambda t:{'role':'collector'})
    client=TestClient(create_app(p,False),base_url='http://testserver:8092')
    assert client.get('/api/v1/leader/handheld-capture/button-calibration').json()=={'calibration':None}
    good={'up':4,'down':0,'left':1,'right':2,'center':3}
    r=client.post('/api/v1/leader/handheld-capture/button-calibration',json={'left':good,'right':good})
    assert r.status_code==200 and r.json()['calibration']['left']==good
    assert client.get('/api/v1/leader/handheld-capture').json()['button_calibration']['right']==good
    assert client.post('/api/v1/leader/handheld-capture/button-calibration',json={'left':dict(good,center=4),'right':good}).status_code==409
    assert client.post('/api/v1/leader/handheld-capture/button-calibration',json={'right':good}).status_code==409
    assert client.post('/api/v1/leader/handheld-capture/button-calibration',json={'left':dict(good,center=9),'right':good}).status_code==409
    c2=HandheldCapture(p)
    assert c2.button_calibration and c2.button_calibration['left']==good
    (p.var/'handheld-button-calibration.json').write_text('{"left":1}')
    assert HandheldCapture(p).button_calibration is None


def test_return_timeout_keeps_round_alive(tmp_path,monkeypatch):
    # 2026-10-27 用户要求：段后返回起点超时不得中断本轮——就地保持+提示，可继续
    from xr_lerobot import capture_pose
    p=platform(tmp_path,'trainer');events=[]
    state={'capture':'TRANSITION'}  # 永远到不了HELD → 超时
    class Hold:
        active=True
        def return_to(self,pose):events.append('return-local')
        def cancel_return(self,clear_error=False):events.append('cancel');state['capture']='HELD'
        def public(self):return {'state':state['capture'],'error':None,'sides':{}}
    p.leader=SimpleNamespace(capture_hold=Hold(),lock=threading.RLock())
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda name,current=None:events.append('voice:'+name),status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token';c.round_pose={'id':'pid','leader_profile_version':'p','mapping_version':'m','target_device_id':'robot','device_ids':{'left':'l','right':'r'},'position_rad':[.1]*14,'action_contract':{'id':'r'}}
    c.config={'target_device_id':'robot'}
    class Target:
        def driver_state(self):return {'valid':True,'contract':{'id':'r'},'position_rad':[.1]*14}
        def call(self,path,body=None):return {'capture_generation':2,'last_target_rad':[.1]*14}
    c.target=Target();c.sid='sid'
    real_wait=c.wait
    monkeypatch.setattr(c,'wait',lambda pred,token,timeout=8,message=None:(_ for _ in ()).throw(ValueError(message or '等待状态确认超时或采集已取消')))
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.validate',lambda *a,**k:None)
    c.return_to_start('token')
    assert 'cancel' in events and 'return-local' in events       # 取消返回并就地保持
    assert c.state=='HOLDING' and c.enabled                      # 本轮未中断
    assert '返回起点未完成' in (c.error or '') and '本轮不中断' in c.error
    assert 'voice:returning' in events and 'voice:at_start' not in events


def test_zombie_enabled_motors_released_before_round(tmp_path,monkeypatch):
    # 2026-10-27 用户反馈：反馈明明有数据却报"电机状态异常"——上轮故障/重启后
    # 电机仍使能但无保持会话拥有；开轮前应自动失能而不是报错。
    p=platform(tmp_path,'trainer');events=[]
    samples={'left_joint_1':{'status':1,'received_monotonic':0.},'right_joint_1':{'status':0,'received_monotonic':0.}}
    class Hold:
        def owns(self,side):return False
    p.leader=SimpleNamespace(capture_hold=Hold(),samples=samples,lock=threading.RLock(),
        arms={'left':{'connected':True,'confirmed':True,'passive_only':False},'right':{'connected':True,'confirmed':True,'passive_only':False}},
        release=lambda side=None:events.append(('release',side)))
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda name,current=None:events.append('voice:'+name),status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token'
    real_wait=c.wait
    monkeypatch.setattr(c,'wait',lambda pred,token,timeout=8,message=None:None)
    # 直接调用：left为僵尸使能(status=1,无主)→release；wait被跳过后不影响判定
    c.release_zombie_motors('token')
    assert ('release','left') in events and 'voice:support' in events  # 只失能左侧


def _gesture_env(p,events):
    """构造monitor手势测试环境：返回 (left, right, joints, sides)。"""
    import time as _t
    from xr_lerobot.action_adapter import JOINT_NAMES
    left={'buttons':[False]*5,'seq':0,'received_monotonic':_t.monotonic()}
    right={'buttons':[False]*5,'seq':0,'received_monotonic':_t.monotonic()}
    joints={f'{s}_joint_{i}':{'received_monotonic':_t.monotonic()} for s in ('left','right') for i in range(1,7)}
    sides={'left':True,'right':True}
    class Hold:
        error=None
        def owns(self,side):return sides[side]
        def release_side(self,side):sides[side]=False;events.append('free:'+side)
        def hold_side(self,side):sides[side]=True;events.append('lock:'+side)
        def public(self):return {'state':'HELD' if all(sides.values()) else 'TRANSITION','error':None,'sides':{}}
    p.leader=SimpleNamespace(capture_hold=Hold(),lock=threading.RLock(),
        mapping={'id':'m','joints':[{'source':n,'target':n} for n in JOINT_NAMES]},
        arms={s:{'connected':True} for s in ('left','right')},samples=joints,handheld={'left':left,'right':right},
        state=lambda:{'valid':True,'leader_profile_version':'x','mapping_version':'m','arms':{},'joint_names':JOINT_NAMES,'position_rad':[.1]*14,
            'joints':[{'name':n,'raw_rad':.3,'raw_valid':True,'status':0,'feedback_age_s':.01,'velocity_rad_s':0.} for n in JOINT_NAMES]})
    return left,right,joints,sides


def test_toggle_is_independent_per_side(tmp_path):
    p=platform(tmp_path,'trainer');events=[]
    left,right,joints,sides=_gesture_env(p,events)
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token';c.state='ADJUSTING'
    c._channel={'holding':False,'generation':1,'position_rad':[0.]*14}
    c.toggle_side('left')
    assert sides['left'] is False and sides['right'] is True
    sides['right']=False
    c.toggle_side('left')
    assert sides['left'] is True and sides['right'] is False


def test_toggle_allowed_in_traj_guide(tmp_path):
    # 2026-10-28 现场修复：轨迹引导状态漏在切换白名单外，保存起点后按切换键
    # 被"当前状态不支持切换"拒绝，轨迹演示无法进行。
    p=platform(tmp_path,'trainer');events=[]
    left,right,joints,sides=_gesture_env(p,events)
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token';c.state='TRAJ_GUIDE'
    c._channel={'holding':False,'generation':1,'position_rad':[0.]*14}
    c.toggle_side('left')
    assert sides['left'] is False and sides['right'] is True
    c.toggle_side('left')
    assert sides['left'] is True


def _run_dual(tmp_path,press_cycles,hold_cycles):
    import time as _t
    p=platform(tmp_path,'trainer');events=[]
    left,right,joints,sides=_gesture_env(p,events)
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token';c.state='HOLDING'
    c.config={'task':'t','target_device_id':'robot','cameras':['left'],'start':{'side':'left','bit':0,'active_high':True},'stop':{'side':'right','bit':1,'active_high':True},
        'save':{'side':'left','bit':2,'active_high':True},'single_side':True,'toggle':{'bit':3,'active_high':True}}
    started=[]
    c.command=lambda action:started.append(action)
    thread=threading.Thread(target=c.monitor,daemon=True);thread.start()
    def frame(pl,pr):
        left['seq']+=1;right['seq']+=1;left['buttons'][3]=pl;right['buttons'][3]=pr
        left['received_monotonic']=right['received_monotonic']=_t.monotonic()
        for j in joints.values():j['received_monotonic']=_t.monotonic()
    for _ in range(press_cycles):frame(False,False);_t.sleep(.03)
    for _ in range(hold_cycles):frame(True,True);_t.sleep(.02)
    frame(False,False);_t.sleep(.15);c.shutdown.set();thread.join(2)
    return c,started,events


def test_dual_press_fires_next_step_and_suppresses_single(tmp_path):
    c,started,events=_run_dual(tmp_path,3,40)   # 同按≈0.8s
    assert started==['start']
    assert not any(e.startswith(('free:','lock:')) for e in events)


def test_dual_press_below_threshold_does_not_fire(tmp_path):
    c,started,events=_run_dual(tmp_path,3,20)   # ≈0.4s < 0.5s
    assert started==[] and not any(e.startswith(('free:','lock:')) for e in events)


def test_dual_action_dispatch_by_state(tmp_path,monkeypatch):
    p=platform(tmp_path,'trainer');p.leader=SimpleNamespace(capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    called=[]
    monkeypatch.setattr(c,'save_pose',lambda b:called.append('save'))
    monkeypatch.setattr(c,'finish_trajectory',lambda:called.append('traj'))
    monkeypatch.setattr(c,'command',lambda a:called.append(a))
    c.setting_pose=True;c.state='ADJUSTING';c.dual_action()
    c.setting_pose=False;c.state='TRAJ_GUIDE'
    with pytest.raises(ValueError,match='保存键'):c.dual_action()  # 2026-10-28 简化:轨迹完成改走保存键
    c.state='HOLDING';c.dual_action()
    c.state='RECORDING';c.dual_action()
    assert called==['save','start','stop']
    c.state='SEALING'
    with pytest.raises(ValueError,match='不支持'):c.dual_action()


def test_save_key_finishes_trajectory_in_guide(tmp_path):
    # 2026-10-28 简化方案：轨迹引导中保存键=完成（有样本写入轨迹/无样本=跳过）
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token';c.state='TRAJ_GUIDE'
    p.leader.calibration=SimpleNamespace(active={'joints':{f'{sd}_joint_{i}':{'motor_reference_rad':0.,'direction':1,'joint_reference_rad':0,'joint_rad_per_motor_rad':1} for sd in ('left','right') for i in range(1,8)}})
    c.start_pose={'id':'pid-save','target_device_id':'robot'}
    c._traj={'left':[[0.01*i,0.,0.,0.,0.,0.] for i in range(1,11)],'right':[],'started':time.monotonic()}
    c.save_key_press()
    assert c.state=='HOLDING'
    assert c.start_pose['return_trajectory']['mirrored'] is True
    c.state='TRAJ_GUIDE';c._traj={'left':[],'right':[],'started':time.monotonic()}
    c.start_pose={'id':'pid-skip','target_device_id':'robot'}
    c.save_key_press()
    assert c.state=='HOLDING' and 'return_trajectory' not in c.start_pose


def test_trajectory_test_releases_zombie_motors(tmp_path):
    # 2026-10-28 现场:上次测试留下的受力电机在再次测试时不再报"电机状态异常",
    # 与开轮一致先自动失能
    import threading as _th
    import time as _t
    p=platform(tmp_path,'trainer');events=[]
    class Hold:
        active=False;error=None
        def public(self):return {'state':'HELD','sides':{}}
        def hold(self):events.append('hold')
        def return_to_waypoints(self,paths,period=None):events.append('wp')
    p.leader=SimpleNamespace(following=False,recording=False,home=SimpleNamespace(active=False),
        calibration=SimpleNamespace(active={'joints':{}}),capture_hold=Hold(),
        arms={'left':{'connected':True},'right':{'connected':True}},
        samples={'left_joint_1':{'status':1},'right_joint_1':{'status':0}},
        release=lambda side:events.append(('release',side)))
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda n,*a:events.append('voice:'+n),status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    c.start_pose={'id':'pid','return_trajectory':{'left':[[.0]*6,[.1]*6],'right':[[.0]*6,[.1]*6]}}
    def flip():
        for _ in range(300):
            if any(isinstance(e,tuple) and e[0]=='release' for e in events):
                p.leader.samples['left_joint_1']['status']=0;return
            _t.sleep(.01)
    _th.Thread(target=flip,daemon=True).start()
    c.trajectory_test({})
    assert ('release','left') in events and 'hold' in events and 'voice:support' in events


def test_trajectory_test_replays_leader_only(tmp_path):
    # 2026-10-28 用户要求:网页按钮仅示教臂回放已录轨迹,不联动整机
    p=platform(tmp_path,'trainer')
    events=[]
    class Hold:
        active=False;error=None
        def public(self):return {'state':'HELD','sides':{'left':'HELD','right':'HELD'}}
        def hold(self):events.append('hold')
        def return_to_waypoints(self,paths,period=None):events.append(('waypoints',{k:[w[:] for w in v] for k,v in paths.items()}))
    p.leader=SimpleNamespace(following=False,recording=False,home=SimpleNamespace(active=False),
        calibration=SimpleNamespace(active={'joints':{}}),capture_hold=Hold())
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    path=[[.1*i,0.,0.,0.,0.,0.] for i in range(5)]
    c.start_pose={'id':'pid','target_device_id':'robot','return_trajectory':{'left':path,'right':[w[:] for w in path],'mirrored':True,'duration_s':1.}}
    import time as _t
    c.trajectory_test({})
    for _ in range(100):
        if any(isinstance(e,tuple) for e in events):break
        _t.sleep(.02)
    hold=[e for e in events if e=='hold'];wp=[e for e in events if isinstance(e,tuple)]
    assert hold and wp
    assert wp[0][1]['left'][0]==path[-1] and wp[0][1]['left'][-1]==path[0]  # 反向回放
    c2_start_pose={'id':'pid2'};c.start_pose=c2_start_pose
    with pytest.raises(ValueError,match='没有已录制'):c.trajectory_test({})


def test_trajectory_mirror_uses_calibration_conversion(tmp_path):
    # 2026-10-28 现场推导:镜像=经两侧标定(零位+方向)的逻辑角换算,不再用符号表
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(following=False,recording=False,home=SimpleNamespace(active=False),
        calibration=SimpleNamespace(active={'joints':{f'{sd}_joint_{i}':{'motor_reference_rad':.1 if sd=='left' else -.05,'direction':1 if sd=='left' else -1,'joint_reference_rad':0,'joint_rad_per_motor_rad':1} for sd in ('left','right') for i in range(1,8)}}),
        capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token';c.state='TRAJ_GUIDE'
    c.start_pose={'id':'pid','target_device_id':'robot'}
    # 仅演示左侧 → 右侧= -.05 - (raw-.1) (右零位-0.05/方向-1)
    left_path=[[0.01*i,0.,0.,0.,0.,0.] for i in range(1,21)]
    c._traj={'left':[list(w) for w in left_path],'right':[],'started':__import__('time').monotonic()-1.}
    c.finish_trajectory()
    traj=p.db.get('leader','capture-start-pose')['return_trajectory']
    assert traj['mirrored'] is True and c.state=='HOLDING'
    assert traj['right']==[[round(-.05-(v-.1),6) for v in wp] for wp in left_path]
    assert traj['duration_s']>0
    # 跳过：无样本 → 不写轨迹
    c.state='TRAJ_GUIDE';c.start_pose={'id':'pid2','target_device_id':'robot'}
    p.db.put('leader','capture-start-pose',c.start_pose)
    c._traj={'left':[],'right':[],'started':__import__('time').monotonic()}
    c.finish_trajectory(skipped=True)
    assert 'return_trajectory' not in p.db.get('leader','capture-start-pose') and c.state=='HOLDING'


def test_waypoints_playback_at_recorded_cadence(controller):
    # 2026-10-28 用户要求:回放=按录制节拍倒带播放(目标随时间推进),非逐点匀速护送
    home,l,t=controller;l.capture_hold=CaptureHold(l,lambda:t[0]);h=l.capture_hold
    h.hold();tick=lambda n:[(t.__setitem__(0,t[0]+.02),[j.__setitem__('received_monotonic',t[0]) for j in l.samples.values()],h.tick('left'),h.tick('right')) for _ in range(n)]
    tick(80);assert h.public()['state']=='HELD'
    wp=[[.02*i,0.,0.,0.,0.,0.] for i in range(11)]
    h.return_to_waypoints({'left':wp,'right':wp},period=.2)
    tick(6);assert h.arms['left']['wp']==0            # 0.12s:仍在第0点
    tick(6);assert h.arms['left']['wp']==1 and h.arms['left']['goal']==wp[1]  # 0.24s:节拍推进
    vals=[]
    for _ in range(10):
        tick(1);vals.append(h.arms['left']['target'][0])
    assert all(b>a for a,b in zip(vals,vals[1:]))  # 相邻点插值:每拍连续推进,不跳台阶
    for _ in range(2000):
        tick(1)
        if h.public()['state']=='HELD':break
    assert h.public()['state']=='HELD'
    assert h.arms['left']['target'][0]==pytest.approx(.2,abs=1e-6)  # 播完末点


def test_return_advances_despite_feedback_error(controller):
    # 2026-10-28 用户要求:回放允许执行偏差——目标照常推进,不暂停等执行,
    # 也不触发漂移FAULT(不能因偏差卡死整个流程);恢复跟随后仍能完成整定。
    home,l,t=controller;l.capture_hold=CaptureHold(l,lambda:t[0]);h=l.capture_hold
    h.hold();tick=lambda n:[(t.__setitem__(0,t[0]+.02),[j.__setitem__('received_monotonic',t[0]) for j in l.samples.values()],h.tick('left'),h.tick('right')) for _ in range(n)]
    tick(80);assert h.public()['state']=='HELD'
    l.arms['left']['transport'].follows=False  # 左臂反馈不再跟随命令(模拟跟不上)
    h.return_to({'raw_motor_rad':{'left':[.5]*6,'right':[.5]*6}})
    tick(150)
    first=h.arms['left']['target'][0]
    assert first>.15  # 执行偏差已超旧漂移阈值:不再FAULT、目标也未冻结
    assert h.arms['left']['phase']=='RETURNING' and h.error is None
    tick(150)
    assert h.arms['left']['target'][0]>first  # 目标持续推进直到末点
    assert h.error is None
    l.arms['left']['transport'].follows=True  # 恢复跟随后可完成
    for _ in range(2000):
        tick(1)
        if h.public()['state']=='HELD':break
    assert h.public()['state']=='HELD'


def test_return_to_waypoints_advances_and_settles(controller):
    home,l,t=controller;l.capture_hold=CaptureHold(l,lambda:t[0]);h=l.capture_hold
    h.hold();tick=lambda n:[(t.__setitem__(0,t[0]+.02),[j.__setitem__('received_monotonic',t[0]) for j in l.samples.values()],h.tick('left'),h.tick('right')) for _ in range(n)]
    tick(80);assert h.public()['state']=='HELD'
    wp=[[0.,0.,0.,0.,0.,0.],[.2,0.,0.,0.,0.,0.]]
    h.return_to_waypoints({'left':wp,'right':wp})
    for _ in range(2000):
        tick(1)
        if h.public()['state']=='HELD':break
    assert h.public()['state']=='HELD'                                  # 途经点走完并稳定
    target=h.arms['left']['target'];assert abs(target[0]-.2)<1e-6 and all(abs(v)<1e-6 for v in target[1:])  # 末点为起点


def test_forward_to_safe_and_command_gate(tmp_path,monkeypatch):
    # 2026-10-28 用户需求：正向沿轨迹前往安全位置（整机跟随），起点保持状态触发
    import time as _t
    p=platform(tmp_path,'trainer');events=[]
    class Hold:
        error=None
        def return_to_waypoints(self,paths,period=None):events.append(('waypoints',{k:[w[:] for w in v] for k,v in paths.items()}))
        def public(self):return {'state':'HELD','error':None,'sides':{}}
    p.leader=SimpleNamespace(capture_hold=Hold(),lock=threading.RLock())
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token'
    path=[[.0]*6,[.1]*6,[.2]*6]
    c.round_pose={'id':'pid','leader_profile_version':'p','mapping_version':'m','target_device_id':'robot','device_ids':{'left':'l','right':'r'},'position_rad':[.1]*14,'action_contract':{'id':'r'},
        'return_trajectory':{'left':[w[:] for w in path],'right':[],'mirrored':False,'duration_s':1.}}
    c.config={'target_device_id':'robot','single_side':True}
    class Target:
        def driver_state(self):return {'valid':True,'contract':{'id':'r'},'position_rad':[.1]*14}
        def get(self,sid):return {'state':'ACTIVE','last_ack':{'phase':'aligning'}}
    calls=[]
    monkeypatch.setattr(c,'control',lambda action,token=None:calls.append(action))
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.validate',lambda *a,**k:None)
    c.target=Target();c.sid='sid';c._channel={'holding':True,'generation':1,'position_rad':[.1]*14}
    c.state='HOLDING'
    c.forward_to_safe('token')
    assert c.state=='HOLDING' and c._replay is False
    wp=[e for e in events if e[0]=='waypoints'][0]
    assert wp[1]['left']==path  # 正向：起点→安全位原序
    assert calls==['resume','hold']
    # 命令门：仅 HOLDING 可触发
    c.state='RECORDING'
    with pytest.raises(ValueError,match='不接受'):c.command('traj_forward')
    c.state='HOLDING';status=c.command('traj_forward')
    assert status['state']=='GOING_SAFE'


def test_replay_return_flow(tmp_path,monkeypatch):
    import time as _t
    p=platform(tmp_path,'trainer');events=[]
    class Hold:
        error=None
        def return_to_waypoints(self,paths,period=None):events.append(('waypoints',sorted(paths.keys())))
        def public(self):return {'state':'HELD','error':None,'sides':{}}
    p.leader=SimpleNamespace(capture_hold=Hold(),lock=threading.RLock())
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:events.append('voice:'+str(a)) if False else None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token';c.round_pose={'id':'pid','leader_profile_version':'p','mapping_version':'m','target_device_id':'robot','device_ids':{'left':'l','right':'r'},'position_rad':[.1]*14,'action_contract':{'id':'r'},
        'return_trajectory':{'left':[[.0]*6,[.1]*6],'right':[],'mirrored':False,'duration_s':1.}}
    c.config={'target_device_id':'robot','single_side':True}
    class Target:
        def driver_state(self):return {'valid':True,'contract':{'id':'r'},'position_rad':[.1]*14}
        def get(self,sid):return {'state':'ACTIVE','last_ack':{'phase':'aligning'}}
    calls=[]
    monkeypatch.setattr(c,'control',lambda action,token=None:calls.append(action))
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.validate',lambda *a,**k:None)
    c.target=Target();c.sid='sid';c._channel={'holding':True,'generation':1,'position_rad':[.1]*14}
    c.replay_return('token',{k:v for k,v in [('left',[[.0]*6,[.1]*6])]})
    assert c.state=='HOLDING' and c._replay is False
    assert ('waypoints',['left']) in events          # 仅左侧有轨迹则只回放左侧
    assert calls==['resume','hold']                  # 解除整体保持→跟随回放→到位后保持
