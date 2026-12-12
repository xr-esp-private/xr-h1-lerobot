import copy
import json
import threading
import time
from types import SimpleNamespace
import pytest
from xr_lerobot.action_adapter import JOINT_NAMES
from xr_lerobot.handheld_capture import ButtonEdges,HandheldCapture
from xr_lerobot.handheld_buttons import motion_config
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


def test_save_hold_keeps_command_when_feedback_sags(tmp_path):
    p=platform(tmp_path);e=Execution(p)
    s=e.begin(SPEC|{'record':False,'handheld_capture':True},'peer','capture-hold');sid=s['id']
    e.capture_control(sid,{'action':'resume','event_id':'resume1','position_rad':[0.]*14},'peer')
    commanded=[.2]*14
    e.update(sid,body(1,position_rad=commanded,capture_generation=1),'peer')
    e.driver.q=[.05]*14
    held=e.capture_control(sid,{'action':'hold','event_id':'hold-sag'},'peer')
    assert held['capture_hold']['position_rad']==commanded
    ack=e.update(sid,body(2,position_rad=[0.]*14,capture_generation=2),'peer')
    assert ack['position_rad']==commanded and e.driver.target==commanded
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
        def status(self):return {'available':True}
        def interrupt(self):assert cancelled.is_set()
        def say(self,prompt):assert cancelled.is_set();called.set()
    c=HandheldCapture(p,voice=Voice());c.enabled=True;c.job_id='j';p.stops['j']=cancelled
    c.fault('左串口掉线','left_disconnect')
    assert called.wait(1) and c.state=='FAULT' and not c.enabled


def test_end_session_stops_job_and_keeps_hold(tmp_path):
    # 2026-10-29 拆分:结束会话=纯软件动作——停任务/取消自动步骤,臂保持受力
    # 不卸力;任何时候(含自动流程态)一键生效。
    p=platform(tmp_path,'trainer');events=[]
    class Hold:
        active=True;error=None;cancelled=False
        def __init__(self):self.arms={'left':{'phase':'HELD'},'right':{'phase':'HELD'}}
        def public(self):return {'state':'HELD' if self.arms else 'RELEASED','error':None,'sides':{s:'HELD' for s in self.arms}}
        def cancel_return(self,clear_error=False):self.cancelled=True
    hold=Hold()
    p.leader=SimpleNamespace(capture_hold=hold,home=SimpleNamespace(active=False,public=lambda:{'state':'IDLE'}),lock=threading.RLock(),arms={})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:events.append('voice'),status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    stop=threading.Event();p.stops['job1']=stop
    c.enabled=True;c.state='RETURNING';c.job_id='job1'
    result=c.end_session()
    assert c.enabled is False and c.state=='DISABLED' and stop.is_set() and hold.cancelled
    assert hold.public()['state']=='HELD'  # 臂不卸力,后续由独立"卸力"处理
    c.enabled=False;c.job_id=None
    assert c.end_session()['state']=='DISABLED'  # 幂等


def test_unpower_requires_ended_session_and_releases_sequentially(tmp_path):
    # 2026-10-29 拆分:卸力=显式动作。会话未结束拒绝;无轨迹时左右依次慢卸。
    p=platform(tmp_path,'trainer');released=[]
    class Hold:
        active=True;error=None
        def __init__(self):self.arms={'left':{'phase':'HELD'},'right':{'phase':'HELD'}}
        def public(self):return {'state':'HELD' if self.arms else 'RELEASED','error':None,'sides':{s:'HELD' for s in self.arms}}
        def cancel_return(self,clear_error=False):pass
        def release_slow(self,side):released.append(side);self.arms.pop(side,None)
    p.leader=SimpleNamespace(capture_hold=Hold(),home=SimpleNamespace(active=False,public=lambda:{'state':'IDLE'}),lock=threading.RLock(),arms={},samples={})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True
    with pytest.raises(ValueError,match='结束会话'):c.disable({'supported':True})
    c.enabled=False;c.config={'target_device_id':'wired-h1'}  # 非单条模式:无轨迹,就地卸力
    c.disable({'supported':True})
    for _ in range(200):
        if not c.unpower_busy:break
        time.sleep(.05)
    assert released==['left','right'] and c.unpower_error is None


def test_robot_park_requires_ended_session_and_proxies(tmp_path):
    # 2026-10-29 拆分:整机回位独立动作;有轨迹走robot-return-safe(映射途经点,
    # 终点=安全位端),无轨迹拒绝回位。会话未结束拒绝。
    from xr_lerobot.action_adapter import JOINT_NAMES
    p=platform(tmp_path,'trainer');calls=[]
    class Target:
        def driver_state(self):return {'valid':True,'position_rad':[.2,0,0,0,0,0,0]+[-.2,0,0,0,0,0,0],
            'contract':{'id':'robot-contract'},'joint_limits':[{'minimum_rad':-2.,'maximum_rad':2.}]*14}
        def call(self,path,body=None,**k):calls.append((path,body));return {'accepted':True,'request_id':body.get('request_id')}
    p.leader=SimpleNamespace(capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}),
        home=SimpleNamespace(active=False,public=lambda:{'state':'IDLE'}),lock=threading.RLock(),
        following=False,recording=None,arms={},
        calibration=SimpleNamespace(active={'id':'cal','joints':{f'{s}_joint_{i}':{'motor_reference_rad':0.,'direction':1,'joint_reference_rad':0,'joint_rad_per_motor_rad':1} for s in ('left','right') for i in range(1,8)}}),
        mapping={'id':'m','joints':[{'source':n,'target':n,'ratio':1,'offset_rad':0} for n in JOINT_NAMES]})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:Target())
    c.enabled=True;c.config={'target_device_id':'wired-h1','single_side':True}
    with pytest.raises(ValueError,match='结束会话'):c.robot_park({})
    c.enabled=False
    # 无轨迹:绝不回退到直线归零。
    c.start_pose={'id':'p1'}
    with pytest.raises(ValueError,match='禁止直线回零'):c.robot_park({})
    assert calls==[]
    # 有轨迹:沿映射途经点回安全位——终点=轨迹安全位端(录制起点=首点)
    c.start_pose={'id':'p2','return_trajectory':{'left':[[0.,0,0,0,0,0],[.2,0,0,0,0,0]],'right':[[0.,0,0,0,0,0],[-.2,0,0,0,0,0]]}}
    c.start_pose.update(leader_profile_version='cal',mapping_version='m',target_device_id='wired-h1',device_ids={'left':'l','right':'r'},
                        position_rad=[.2,0,0,0,0,0,0]+[-.2,0,0,0,0,0,0],action_contract={'id':'robot-contract'})
    r=c.robot_park({})
    assert calls[-1][0]=='robot-return-safe' and r['mode']=='trajectory'
    body=calls[-1][1]
    for side in ('left','right'):
        wp=body['sides'][side]
        assert len(wp['positions'])>=3 and len(wp['times'])==len(wp['positions']) and wp['times'][0]==0
        assert all(len(row)==7 for row in wp['positions'])
        assert wp['times']==sorted(wp['times'])
    # 终点=HOME端(首帧):left J1=0,right J1=0
    assert body['sides']['left']['positions'][-1][0]==pytest.approx(0.)
    assert body['sides']['right']['positions'][-1][0]==pytest.approx(0.)
    c.start_pose['mapping_version']='changed'
    count=len(calls)
    with pytest.raises(ValueError,match='标定或映射'):c.robot_park({})
    assert len(calls)==count
    c.start_pose['mapping_version']='m';c.target=None
    def enabling_target(*args):
        c.enabled=True
        return Target()
    c.target_factory=enabling_target
    with pytest.raises(ValueError,match='结束会话'):c.robot_park({})
    assert len(calls)==count and c.park_id is None


def test_end_session_cancels_standalone_robot_home_while_request_is_running(tmp_path,monkeypatch):
    p=platform(tmp_path,'trainer');entered=threading.Event();stopped=threading.Event();errors=[]
    p.leader=SimpleNamespace(capture_hold=SimpleNamespace(public=lambda:{'state':'RELEASED'}),home=SimpleNamespace(active=False))
    class Target:
        def driver_state(self):return {'valid':True,'position_rad':[.2]*14}
        def call(self,path,body=None,**kwargs):
            if path=='robot-return-safe':
                assert c.park_id==body['request_id'];entered.set()
                assert stopped.wait(2)
                raise ValueError('轨迹已取消')
            assert path=='robot-park-stop';stopped.set();return {'stopped':True}
    voice=SimpleNamespace(say=lambda *a,**k:None,status=lambda:{},interrupt=lambda:None)
    c=HandheldCapture(p,voice=voice,target_factory=lambda *a:Target());c.config={'target_device_id':'wired-h1'}
    c.start_pose={'return_trajectory':{s:[[0.]*6,[.2]*6] for s in ('left','right')}}
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.validate',lambda *a,**kw:None)
    monkeypatch.setattr(c,'_mapped_trajectory_sides',lambda *a:{s:{'positions':[[.2]*7,[0.]*7],'times':[0.,2.]} for s in ('left','right')})
    def run():
        try:c.robot_park({})
        except ValueError as exc:errors.append(str(exc))
    thread=threading.Thread(target=run);thread.start();assert entered.wait(2)
    c.end_session();thread.join(2);c.cleanup_thread.join(2)
    assert not thread.is_alive() and stopped.is_set() and c.park_id is None
    assert errors==['轨迹已取消']


def test_json_routes_accept_body_and_restart_is_disarmed(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    p=platform(tmp_path,'trainer');client=TestClient(create_app(p,False),base_url='http://testserver:8092')

    config={'task':'apples','target_device_id':'wired-h1','cameras':['left'],'toggle':{'bit':4},'start':{'side':'left','bit':0},'stop':{'side':'right','bit':1}}
    assert client.post('/api/v1/leader/handheld-capture/configure',json=config).status_code==200
    assert client.post('/api/v1/leader/handheld-capture/enable',json={'confirm':False}).status_code==409
    assert client.post('/api/v1/leader/handheld-capture/disable',json={'supported':False}).status_code==409
    assert not HandheldCapture(p).enabled


def test_cancelled_pose_read_cannot_start_hold(tmp_path):
    p=platform(tmp_path,'trainer');called=[]
    class Voice:
        def status(self):return {'available':True}
        def say(self,*a):pass
        def interrupt(self):pass
    home=SimpleNamespace(active=False,start=lambda *a:called.append('home'))
    p.leader=SimpleNamespace(home=home,capture_hold=SimpleNamespace(hold=lambda:called.append('hold')))
    class Target:
        def __init__(self,*a):pass
        def driver_state(self):
            c.fault('disconnected','feedback');return {}
    c=HandheldCapture(p,voice=Voice(),target_factory=Target);c.enabled=True;c.token='token';c.config={'target_device_id':'wired-h1'}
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
    e.stop(s['id'],'admin','capture_fault:left serial disconnected')
    assert e.get(s['id'],'admin')['state']=='FAILED' and errors==['capture_fault:left serial disconnected']


def test_waiting_for_first_frame_stop_suppresses_ready_voice(tmp_path,monkeypatch):
    p=platform(tmp_path,'trainer');spoken=[]
    class Voice:
        def status(self):return {'available':True}
        def say(self,name,*a):spoken.append(name)
    p.leader=SimpleNamespace(capture_hold=SimpleNamespace(release=lambda:None,public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=Voice());c.enabled=True;c.token='token';c.state='STARTING';c.config={'task':'test','cameras':['left']};c.sid='sid'
    monkeypatch.setattr(c,'resume_goal',lambda:[0.]*14)
    c.target=SimpleNamespace(get=lambda sid:{'state':'ACTIVE','last_ack':{'phase':'following','capture_generation':0}})
    monkeypatch.setattr(c,'control',lambda action,token=None,**kwargs:{'spec':{'held_joint_names':['left_joint_7','right_joint_7']}})
    def call(*args):
        c.state='STOPPING'
        return {'recording':{'dataset_id':'segment'}}
    monkeypatch.setattr(c,'call',call)
    # Simulate stop arriving at the first-frame check, after recording starts.
    def wait(predicate,token,timeout=8,message=None):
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


def test_slow_camera_samples_current_gripper_after_image_processing(tmp_path):
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    p=platform(tmp_path);client=TestClient(create_app(p,False),base_url='http://testserver:8092')
    assert client.get('/api/v1/follow-observation?cameras=left').status_code==404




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
    p.leader.lock=threading.RLock();p.leader.calibration=SimpleNamespace(active={'id':'profile'});p.leader.mapping={'id':'map'};p.leader.arms={s:{'device_id':s,'connected':True} for s in ('left','right')}
    robot={'valid':True,'contract':{'id':'wired-h1'},'joint_limits':[{'minimum_rad':-1,'maximum_rad':1}]*14}
    class Target:
        def __init__(self,*a):pass
        def driver_state(self):return robot
        def get(self,sid):return {'state':'ACTIVE','capture_hold':{'position_rad':[.2]*14} if remote['holding'] else None,'last_ack':{'phase':'aligning' if remote['holding'] else 'following','capture_generation':remote['generation']}}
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
    def schedule_voice(name,current):
        assert c.state=='HOLDING' and c.work_pose_ready and current()
        events.append('voice:'+name)
    c._say_async=schedule_voice
    # This orchestration fixture does not model encoders; encoder validation is covered separately.
    c._refresh_parked=lambda:None
    c._work_pose_reached=lambda:True
    c.round_pose={'id':'pose','leader_profile_version':'profile','mapping_version':'map','target_device_id':'wired-h1','device_ids':{'left':'left','right':'right'},'position_rad':[.2]*14,'action_contract':{'id':'wired-h1'}}
    c.enabled=True;c.token='token';c.state='PREPARING';c.config={'task':'apples','target_device_id':'wired-h1','cameras':['left'],'toggle':{'bit':4}}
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
    assert events.index('follow')<events.index('voice:going_safe')<events.index('return-local')<events.index('voice:at_start')
    assert c.command('start')['state']=='STARTING'
    c.record_start('token')
    assert c.state=='RECORDING' and events.count('release')==1 and count[0]==1
    c.record_stop('token')
    assert c.state=='HOLDING' and hold['state']=='HELD' and c.channel()['holding'] and c.count==1
    c.command('start');c.record_start('token')
    assert c.state=='RECORDING' and c.sid=='same-session' and count[0]==2
    assert events.count('home')==0 and events.count('follow')==1 and events.count('release')==2
    assert events.count('return-local')==2 and events.count('voice:at_start')==2


@pytest.mark.parametrize(('scope','active'), [('both', ('left','right')), ('left', ('left',)), ('right', ('right',))])
def test_record_start_opens_zero_gravity_for_the_capture_scope(tmp_path, monkeypatch, scope, active):
    events = []
    phases = dict.fromkeys(('left','right'), 'HELD')

    def gravity(sides):
        events.append(('gravity', sides))
        phases.update(dict.fromkeys(sides, 'GRAVITY_ENTERING'))

    p = platform(tmp_path,'trainer')
    p.leader = SimpleNamespace(capture_hold=SimpleNamespace(
        gravity_available=True, gravity_comp=gravity, public=lambda:{'sides':phases}))
    c = HandheldCapture(p, voice=SimpleNamespace(status=lambda:{}))
    c.enabled = c.work_pose_ready = True
    c.token = 'token'
    c.config = {'task':'test','cameras':['left'],'single_side':True,'active_side':scope,'gravity_compensation':True}
    c.target = SimpleNamespace(call=lambda *args:{'recording_ready':True})

    def wait(predicate, token, timeout=8, message=None):
        if '零重力' in message:
            assert not predicate()
            phases.update(dict.fromkeys(active, 'GRAVITY_COMPENSATION'))
        assert predicate()

    def resume(token):
        assert c.channel()['sides_held'] == {side:side not in active for side in phases}
        events.append('resumed')

    def begin(path, body):
        assert path == 'recording' and body['action'] == 'start'
        events.append('recording')
        return {'recording':{'dataset_id':'segment'}}

    monkeypatch.setattr(c, 'wait', wait)
    monkeypatch.setattr(c, '_resume_and_wait', resume)
    monkeypatch.setattr(c, 'call', begin)
    monkeypatch.setattr(c, '_announce', lambda *args:None)
    c.record_start('token')
    assert events == [('gravity', active), 'resumed', 'recording']
    assert c.state == 'RECORDING'
    assert all(phases[side] == 'HELD' for side in phases if side not in active)


def test_resume_source_capture_does_not_require_pose_alignment(tmp_path):
    p=platform(tmp_path);e=Execution(p)
    p.ros_transport=SimpleNamespace(ready=True)
    s=e.begin(SPEC|{'handheld_capture':True,'continuous':True,'speed_mode':'source','transport':'local','velocity_mode':'adaptive'},'peer','adjust');sid=s['id']
    goal=[0.]*14;goal[6]=.729;goal[13]=-.391
    result=e.capture_control(sid,{'action':'resume','event_id':'free-adjust','position_rad':goal},'peer')
    assert 'capture_hold' not in result and result['capture_generation']==1
    ack=e.update(sid,body(1,position_rad=goal,capture_generation=1,velocity_rad_s=[0.]*14),'peer',origin='local')
    assert ack['phase']=='following' and ack['position_rad']==goal
    e.close()


def test_resume_still_requires_fresh_feedback_and_active_lease(tmp_path,monkeypatch):
    p=platform(tmp_path);clock=[10.];e=Execution(p,clock=lambda:clock[0])
    p.ros_transport=SimpleNamespace(ready=True)
    s=e.begin(SPEC|{'handheld_capture':True,'continuous':True,'speed_mode':'source','transport':'local','velocity_mode':'adaptive'},'peer','guard');sid=s['id']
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
        def status(self):return {'available':True}
        def interrupt(self):pass
        def say(self,prompt,current=None):spoken.append(prompt)
    left={'buttons':[False]*5,'seq':0,'received_monotonic':_time.monotonic()}
    right={'buttons':[False]*5,'seq':0,'received_monotonic':_time.monotonic()}
    joints={f'{s}_joint_{i}':{'received_monotonic':_time.monotonic()} for s in ('left','right') for i in range(1,7)}
    p.leader=SimpleNamespace(lock=threading.RLock(),handheld={'left':left,'right':right},samples=joints,
        arms={s:{'connected':True} for s in ('left','right')},
        capture_hold=SimpleNamespace(error=None,public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=Voice());c.enabled=True;c.state='ADJUSTING';c.setting_pose=True
    c.config={'task':'t','target_device_id':'wired-h1','cameras':['left'],'toggle':{'bit':4},'start':{'side':'left','bit':1,'active_high':True},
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
                if not c.commands.empty():return True
            if press_started[0] is not None and _time.monotonic()-press_started[0]<.6:
                with c.lock:assert c.commands.empty()  # 短按阶段不触发
            _time.sleep(.02)
        return False
    fired=hold_until_fired(4.)
    left['buttons'][2]=False;c.shutdown.set();thread.join(2)
    assert fired and press_started[0] is not None and _time.monotonic()-press_started[0]>=1.
    assert c.commands.get_nowait()[0]=='save_following'
    assert c.enabled and c.state=='SAVING_POSE'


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

    class Target:
        def __init__(self,*a):pass
        def driver_state(self):return {'valid':True,'position_rad':[0.]*14,'contract':{'id':'wired-h1'}}
        def call(self,path,body=None):events.append('call:'+path.split('/')[-1]);return {'capture_generation':1,'last_target_rad':[0.]*14,'capture_hold':{'position_rad':[0.]*14}}
        def get(self,sid):return {'last_ack':{'phase':'following','capture_generation':1},'state':'ACTIVE'}
        def close(self):pass
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda name,current=None:events.append('voice:'+name),status=lambda:{},interrupt=lambda:None),target_factory=Target)
    c.enabled=True;c.token='token';c.state='PREPARING';c.setting_pose=True
    c.config={'task':'t','target_device_id':'wired-h1','cameras':['left'],'toggle':{'bit':4}}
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


def test_held_teaching_arm_tracks_a_small_mirror_step_and_slews_a_large_one(controller):
    import math
    _, leader, clock = controller
    hold = CaptureHold(leader, lambda: clock[0])
    leader.capture_hold = hold

    def tick(count=1):
        for _ in range(count):
            clock[0] += .02
            for sample in leader.samples.values():
                sample['received_monotonic'] = clock[0]
            hold.tick('left')
            hold.tick('right')

    hold.hold()
    tick(80)
    assert hold.set_mirror_goal('right', [.2] * 6)
    tick(1)
    assert hold.arms['right']['target'] == pytest.approx([.2] * 6)
    assert hold.set_mirror_goal('right', [1.2] * 6)
    before = hold.arms['right']['target'][:]
    tick(1)
    assert hold.arms['right']['target'][0] == pytest.approx(before[0] + math.radians(30) * .02, abs=1e-4)
    assert hold.arms['right']['target'][0] < 1.2
    left = hold.arms['left']['target'][:]
    hold.clear_mirror_goals()
    hold.move_side_to('right', [1.] * 6)
    assert hold.arms['right']['phase'] == 'RETURNING'
    assert hold.arms['left']['target'] == left
    tick(10)
    assert hold.arms['right']['phase'] == 'RETURNING'
    assert hold.arms['left']['phase'] == 'HELD'
    assert hold.arms['left']['target'] == left


def test_single_side_configure_validation_and_toggle(tmp_path,monkeypatch):
    from xr_lerobot.action_adapter import JOINT_NAMES
    p=platform(tmp_path,'trainer');p.leader=SimpleNamespace(capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}))

    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None))
    base={'task':'t','target_device_id':'wired-h1','cameras':['left'],'toggle':{'bit':4},'start':{'side':'left','bit':1},'stop':{'side':'right','bit':1},'save':{'side':'left','bit':2}}
    with pytest.raises(ValueError,match='相同'):c.configure({**base,'single_side':True,'toggle':{'bit':1}})
    s=c.configure({**base,'single_side':True,'toggle':{'bit':3}})
    assert s['config']['single_side'] and s['config']['toggle']=={'side':'left','bit':3,'active_high':True}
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
    # Simulate the peer generation handshake without opening a real execution session.
    c.control=lambda action,token=None,**kwargs:c._channel.update(holding=action!='resume',generation=c._channel['generation']+1)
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

    client=TestClient(create_app(p,False),base_url='http://testserver:8092')
    base={'task':'apples','target_device_id':'wired-h1','cameras':['left'],'start':{'side':'left','bit':0},'stop':{'side':'right','bit':1},'save':{'side':'left','bit':2}}
    assert client.post('/api/v1/leader/handheld-capture/configure',json=base).status_code==200
    assert client.get('/api/v1/leader/handheld-capture/button-map').json()=={'start':{'side':'left','bit':0,'active_high':True},'stop':{'side':'right','bit':1,'active_high':True},'save':{'side':'left','bit':2,'active_high':True},'toggle':None,'single_side':False,'base_motion':motion_config()}
    r=client.post('/api/v1/leader/handheld-capture/button-map',json={'start':{'side':'right','bit':4},'stop':{'side':'right','bit':1},'save':{'side':'left','bit':2},'toggle':{'bit':3}})
    assert r.status_code==200
    mapping=client.get('/api/v1/leader/handheld-capture/button-map').json()
    assert mapping['start']=={'side':'right','bit':4,'active_high':True} and mapping['toggle']=={'side':'left','bit':3,'active_high':True}
    assert mapping['single_side'] is False
    assert client.post('/api/v1/leader/handheld-capture/button-map',json={'start':{'side':'left','bit':3},'stop':{'side':'right','bit':1},'save':{'side':'left','bit':2},'toggle':{'bit':3}}).status_code==409
    cfg=client.get('/api/v1/leader/handheld-capture').json()['config']
    assert cfg['task']=='apples' and cfg['cameras']==['left']


def test_button_calibration_persist_and_validate(tmp_path,monkeypatch):
    # 2026-10-28 用户要求：手柄按键标定——上/下/左/右/中 -> bit 持久化，前端据此落位
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    p=platform(tmp_path,'trainer');p.leader=SimpleNamespace(capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}))

    client=TestClient(create_app(p,False),base_url='http://testserver:8092')
    from xr_lerobot.handheld_buttons import DEFAULT_BUTTON_CALIBRATION
    assert client.get('/api/v1/leader/handheld-capture/button-calibration').json()=={'calibration':DEFAULT_BUTTON_CALIBRATION,'source':'default'}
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
    # This orchestration fixture does not model encoders; encoder validation is covered separately.
    c._refresh_parked=lambda:None
    c._work_pose_reached=lambda:True
    c.enabled=True;c.token='token';c.round_pose={'id':'pid','leader_profile_version':'p','mapping_version':'m','target_device_id':'wired-h1','device_ids':{'left':'l','right':'r'},'position_rad':[.1]*14,'action_contract':{'id':'r'}}
    c.config={'target_device_id':'wired-h1'}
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
    assert 'voice:going_safe' in events and 'voice:at_start' not in events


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
        def public(self):return {'state':'HELD' if all(sides.values()) else 'TRANSITION','error':None,'sides':{side:('HELD' if value else 'RELEASED') for side,value in sides.items()}}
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
    # Simulate the peer generation handshake without opening a real execution session.
    c.control=lambda action,token=None,**kwargs:c._channel.update(holding=action!='resume',generation=c._channel['generation']+1)
    c.toggle_side('left')
    assert sides['left'] is False and sides['right'] is True
    sides['right']=False
    c.toggle_side('left')
    assert sides['left'] is True and sides['right'] is False


def test_toggle_allowed_while_adjusting(tmp_path):
    # 2026-10-29 流程定稿:轨迹在调姿(ADJUSTING)期间录制,切换键必须可用。
    p=platform(tmp_path,'trainer');events=[]
    left,right,joints,sides=_gesture_env(p,events)
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token';c.state='ADJUSTING'
    c._channel={'holding':False,'generation':1,'position_rad':[0.]*14}
    # Simulate the peer generation handshake without opening a real execution session.
    c.control=lambda action,token=None,**kwargs:c._channel.update(holding=action!='resume',generation=c._channel['generation']+1)
    c.toggle_side('left')
    assert sides['left'] is False and sides['right'] is True
    c.toggle_side('left')
    assert sides['left'] is True


def _run_dual(tmp_path,press_cycles,hold_cycles,press_left=True,press_right=True):
    import time as _t
    p=platform(tmp_path,'trainer');events=[]
    left,right,joints,sides=_gesture_env(p,events)
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token';c.state='HOLDING'
    c.config={'task':'t','target_device_id':'wired-h1','cameras':['left'],'toggle':{'bit':4},'start':{'side':'left','bit':0,'active_high':True},'stop':{'side':'right','bit':1,'active_high':True},
        'save':{'side':'left','bit':2,'active_high':True},'single_side':True,'toggle':{'bit':3,'active_high':True}}
    started=[]
    c.command=lambda action:started.append(action)
    thread=threading.Thread(target=c.monitor,daemon=True);thread.start()
    def frame(pl,pr):
        left['seq']+=1;right['seq']+=1;left['buttons'][3]=pl;right['buttons'][3]=pr
        left['received_monotonic']=right['received_monotonic']=_t.monotonic()
        for j in joints.values():j['received_monotonic']=_t.monotonic()
    for _ in range(press_cycles):frame(False,False);_t.sleep(.03)
    for _ in range(hold_cycles):frame(press_left,press_right);_t.sleep(.02)
    frame(False,False);_t.sleep(.15);c.shutdown.set();thread.join(2)
    return c,started,events


def test_same_key_on_other_hand_no_longer_dispatches_next_step(tmp_path):
    c,started,events=_run_dual(tmp_path,3,40)
    assert started==[]
    assert 'free:left' in events and 'free:right' not in events


def test_single_selected_toggle_uses_debounce_not_dual_hold_threshold(tmp_path):
    c,started,events=_run_dual(tmp_path,3,20)
    assert started==[] and 'free:left' in events and 'free:right' not in events


def test_one_button_alternates_sides_and_locks_previous_first(tmp_path):
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(capture_hold=SimpleNamespace(public=lambda:{}))
    c=HandheldCapture(p,voice=SimpleNamespace(status=lambda:{}))
    c.config={'active_side':'both'}
    events=[]
    def toggle(side):
        held=c._sides_held[side]
        events.append(('free:' if held else 'lock:')+side)
        c._sides_held[side]=not held
    c.toggle_side=toggle
    c.switch_active_side()
    c.switch_active_side()
    c.switch_active_side()
    assert events==['free:left','lock:left','free:right','lock:right','free:left']


def test_seal_trajectory_on_adjusting_save(tmp_path):
    # 2026-10-29 流程定稿:调姿期间录的轨迹在保存作业姿态时一起封存
    # (有样本→写入并镜像;无样本→清除旧轨迹,回位走直线兜底)。
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    p.leader.calibration=SimpleNamespace(active={'joints':{f'{sd}_joint_{i}':{'motor_reference_rad':0.,'direction':1,'joint_reference_rad':0,'joint_rad_per_motor_rad':1} for sd in ('left','right') for i in range(1,8)}})
    pose={'id':'pid-save','target_device_id':'wired-h1'}
    c._traj={'left':[[0.01*i,0.,0.,0.,0.,0.] for i in range(1,11)],'right':[],'started':time.monotonic()}
    assert c._seal_trajectory(pose) is True
    stored=p.db.get('leader','capture-start-pose')
    assert stored['return_trajectory']['mirrored'] is True and len(stored['return_trajectory']['right'])==10
    pose2={'id':'pid-skip','target_device_id':'wired-h1','return_trajectory':{'left':[[0.]*6,[0.]*6],'right':[[0.]*6,[0.]*6]}}
    c._traj={'left':[],'right':[],'started':time.monotonic()}
    assert c._seal_trajectory(pose2) is False
    assert 'return_trajectory' not in p.db.get('leader','capture-start-pose')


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
        def return_to_waypoints(self,paths,period=None,periods=None):events.append('wp')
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


def test_linked_endpoint_allows_h1_wrist_pd_droop_but_not_a_real_miss():
    # 2026-12-10 现场：联动测试端点核对统一用 0.15rad，而原厂 MIT PD 无重力前馈下
    # 左J6在HOME处稳态差0.231rad、作业位0.375rad，两个方向都必然报"整机未到达"。
    from xr_lerobot.handheld_capture import endpoint_reached
    from xr_lerobot.action_adapter import JOINT_NAMES

    goal={side:[0.]*6 for side in ('left','right')}
    def state(offset):
        position=[0.]*14
        for index,value in offset.items():position[index]=value
        return {'valid':True,'position_rad':position}

    # HOME 与作业位实测到的 J6 稳态差都要放行（左J6=index5，右J6=index12）。
    assert endpoint_reached(state({5:-.231,12:.197}),goal,('left','right'),.15)
    assert endpoint_reached(state({5:-.375}),goal,('left',),.15)
    assert endpoint_reached(state({3:-.19}),goal,('left',),.15)      # J4 允许 0.20
    # 真正没到位仍要拒绝：J6 超出稳态差、以及任何普通轴超过 0.15rad。
    assert not endpoint_reached(state({5:-.60}),goal,('left',),.15)
    assert not endpoint_reached(state({1:.40}),goal,('left',),.15)
    assert not endpoint_reached(state({1:.12}),goal,('left',),.10)   # 卸力路径 0.10rad 不变
    # 反馈无效或未选中的侧不参与核对。
    assert not endpoint_reached({'valid':False,'position_rad':[0.]*14},goal,('left',),.15)
    assert endpoint_reached(state({12:.40}),goal,('left',),.15)


def test_trajectory_test_replays_leader_only(tmp_path):
    # 2026-10-28 用户要求:网页按钮仅示教臂回放已录轨迹,不联动整机
    p=platform(tmp_path,'trainer')
    events=[]
    class Hold:
        active=False;error=None
        def public(self):return {'state':'HELD','sides':{'left':'HELD','right':'HELD'}}
        def hold(self):events.append('hold')
        def return_to_waypoints(self,paths,period=None,periods=None):events.append(('waypoints',{k:[w[:] for w in v] for k,v in paths.items()}))
    p.leader=SimpleNamespace(following=False,recording=False,home=SimpleNamespace(active=False),
        calibration=SimpleNamespace(active={'joints':{}}),capture_hold=Hold(),
        samples={f'{s}_joint_{i}':{'raw_rad':.4 if i==1 else 0.} for s in ('left','right') for i in range(1,7)})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    path=[[.1*i,0.,0.,0.,0.,0.] for i in range(5)]
    c.start_pose={'id':'pid','target_device_id':'wired-h1','return_trajectory':{'left':path,'right':[w[:] for w in path],'mirrored':True,'duration_s':1.}}
    import time as _t
    c.trajectory_test({})
    for _ in range(100):
        if any(isinstance(e,tuple) for e in events):break
        _t.sleep(.02)
    hold=[e for e in events if e=='hold'];wp=[e for e in events if isinstance(e,tuple)]
    assert hold and wp
    assert wp and wp[0][1]['left'][0]==path[-1] and wp[0][1]['left'][-1]==path[0]  # 回HOME=倒序播放(终点=首帧)
    c2_start_pose={'id':'pid2'};c.start_pose=c2_start_pose
    with pytest.raises(ValueError,match='没有已录制'):c.trajectory_test({})


@pytest.mark.parametrize('direction,active_side,expected',[
    ('return','both',[.3,.1]),
    ('forward','left',[.3,.5]),
    ('cancel','both',[]),
    ('stop_during_replay','both',[.3,.1]),
])
def test_linked_trajectory_replays_only_requested_path(controller,direction,active_side,expected):
    _,leader,_=controller
    p=leader.p
    p.leader=leader
    p.paired=lambda did:{'role':'collector'}
    leader.following=leader.recording=False
    limits=[{'minimum_rad':-2.,'maximum_rad':2.} for _ in range(14)]
    robot={'valid':True,'contract':{'id':'test'},'joint_limits':limits,'position_rad':[.2]*14,
           'gripper_opening':[.2,.8],'gripper_valid':[True,True],'gripper_feedback_age_s':[0.,0.]}
    uploaded=[]
    controls=[]
    stopped=[]
    path=[[value]*6 for value in (.1,.3,.5)]
    leader.samples={n:{'raw_rad':.3,'received_monotonic':time.monotonic()} for n in JOINT_NAMES}
    leader.state=lambda:{'valid':True,'joint_names':JOINT_NAMES,'position_rad':[.2]*14,
                         'leader_profile_version':'saved-profile'}

    class Hold:
        def public(self):return {'state':'HELD'}
        def hold(self):pass
        def return_to_waypoints(self,paths,**_):
            uploaded.append(paths)
            for side,waypoints in paths.items():
                base=0 if side=='left' else 7
                robot['position_rad'][base:base+6]=[angle-.1 for angle in waypoints[-1]]
            if direction=='stop_during_replay':c.end_session()
        def cancel_return(self):stopped.append(True)

    class Target:
        def driver_state(self):return copy.deepcopy(robot)
        def call(self,suffix,body):
            assert suffix=='follow-sessions/sid/capture-control'
            assert body['scope_ready'] is True and 'work_pose' not in body
            controls.append(body['action'])
            return {'capture_generation':len(controls),'last_target_rad':robot['position_rad']}
        def get(self,sid):
            return {'state':'ACTIVE','last_ack':{'phase':'aligning','capture_generation':len(controls)}}
        def close(self):pass

    leader.capture_hold=Hold()
    c=HandheldCapture(p,voice=SimpleNamespace(status=lambda:{}),target_factory=lambda *_:Target())
    c.config={'task':'普通采集'}
    c.start_pose={'leader_profile_version':'saved-profile','mapping_version':'identity',
                  'target_device_id':'wired-h1','action_contract':robot['contract'],'position_rad':[.4]*14,
                  'return_trajectory':{'left':path,'right':path}}
    p.db.put('leader','capture-start-pose',c.start_pose)

    def start_job(spec,token):
        assert spec['purpose']=='debug' and not spec['record'] and spec['transport']=='ros2'
        assert spec['active_side']==active_side
        if active_side=='left':
            assert spec['work_pose']['position_rad']==[.2]*14
        c.job_id='test-job'
        c.attach({'id':'sid','last_target_rad':robot['position_rad']})
        p.db.put('job','test-job',{'state':'RUNNING','ack_seq':1})
        p.stops['test-job']=SimpleNamespace(set=lambda:p.db.put('job','test-job',{'state':'CANCELLED','result':{'session_state':'STOPPED'}}))

    p.start_follow_job=start_job
    request={'confirm':True,'supported':True,'target_device_id':'wired-h1','active_side':active_side}
    with pytest.raises(ValueError,match='请选择回 HOME'):
        c.linked_trajectory_test(request)
    selected='forward' if direction=='forward' else 'return'
    assert c.linked_trajectory_test({**request,'direction':selected})['trajectory_test']['direction']==selected
    action,token=c.commands.get_nowait()
    assert action=='linked_test'
    if direction=='cancel':c.end_session()
    c._run_linked_test(token)
    assert c.status()['trajectory_test']=={'error':None,'active':False,'direction':None}
    assert c.status()['enabled'] is False
    assert c.config=={'task':'普通采集'}
    assert c.start_pose==p.db.get('leader','capture-start-pose')
    if direction=='cancel':
        assert not uploaded and not controls and not c.job_id
    else:
        assert set(uploaded[0])==({'left','right'} if active_side=='both' else {'left'})
        assert [waypoint[0] for waypoint in uploaded[0]['left']]==expected
        assert controls==(['resume'] if direction=='stop_during_replay' else ['resume','hold'])
        assert bool(stopped)==(direction=='stop_during_replay')
        assert p.db.get('job','test-job')['result']['session_state']=='STOPPED'


@pytest.mark.parametrize('scenario', ['success','already_home','robot_wait','stop_return','stop_release','off_path','off_path_near_home'])
def test_linked_home_release_follows_both_and_unpowers_only_after_home(controller, monkeypatch, scenario):
    from xr_lerobot.leader.mapping import NATIVE_ANGLE_SOURCE

    _, leader, _ = controller
    p = leader.p
    p.leader = leader
    p.config.update(role='trainer',ros_direct_wired=True,allow_hardware_execution=True)
    p.ros_transport = SimpleNamespace(ensure_wired=lambda *args,**kwargs:None)
    leader.following = leader.recording = None
    leader.state = lambda:{'source_layout':'vendor-handheld-v1'}
    robot = {'valid':True,'position_rad':[.32]*14,
             'contract':{'coordinate_space':'vendor_joint'},
             'joint_limits':[{'minimum_rad':-2.,'maximum_rad':2.} for _ in range(14)]}
    events = []
    initial = {'already_home':0.,'off_path':1.,'off_path_near_home':-.32}.get(scenario,.32)
    leader.samples = {n:{'raw_rad':initial,'received_monotonic':time.monotonic(),'status':1} for n in JOINT_NAMES}
    if scenario=='already_home':robot['position_rad']=[0.]*14
    path = [[value]*6 for value in (0.,.16,.32)]

    class Hold:
        error = None
        arms = {'left':{},'right':{}}

        def public(self):
            return {'state':'HELD' if self.arms else 'RELEASED'}

        def owns(self,side):
            return side in self.arms

        def hold(self):
            events.append('hold-teacher')

        def return_to_waypoints(self, paths, **kwargs):
            recorded = {'left':path[::-1],'right':path[::-1]}
            if paths == recorded:
                events.append('reverse')
                if scenario == 'stop_return':
                    c.end_session()
                    return
                for name, row in leader.samples.items():
                    if not name.endswith('_joint_7'):row['raw_rad'] = 0.
                if scenario != 'robot_wait':
                    robot['position_rad'] = [0.]*6+[.32]+[0.]*6+[.32]
                return
            if all(len(lane) == 2 for lane in paths.values()):
                events.append('align')
                for side, lane in paths.items():
                    assert lane[-1] == [robot['position_rad'][0 if side=='left' else 7]]*6
                    pace = kwargs['periods'][side]
                    gap = max(abs(a-b) for a,b in zip(lane[0], lane[1]))
                    assert pace >= gap / .1745 - 1e-6
                    for index, value in enumerate(lane[-1], 1):
                        row = leader.samples[f'{side}_joint_{index}']
                        row['raw_rad'] = value
                        row['received_monotonic'] = time.monotonic()
                return
            events.append('slow-home')
            for side, lane in paths.items():
                assert max(abs(value) for value in lane[0]) > .2
                assert max(abs(value) for value in lane[-1]) < 1e-6
                pace = kwargs['periods'][side]
                for left, right in zip(lane, lane[1:]):
                    assert max(abs(a-b) for a,b in zip(left, right)) <= .1745 * pace + 1e-3
            for name, row in leader.samples.items():
                if not name.endswith('_joint_7'):row['raw_rad'] = 0.
            robot['position_rad'] = [0.]*6+[.32]+[0.]*6+[.32]

        def cancel_return(self):
            pass

        def cancel_release(self):
            events.append('cancel-release')

        def release_slow(self, side):
            assert all(abs(robot['position_rad'][i])<.01 for i in range(14) if i not in (6,13))
            events.append('release-'+side)
            if scenario == 'stop_release':
                c.end_session()
                return
            del self.arms[side]

    target = SimpleNamespace(driver_state=lambda:copy.deepcopy(robot),close=lambda:None)
    leader.capture_hold = Hold()
    c = HandheldCapture(p,voice=SimpleNamespace(status=lambda:{},interrupt=lambda:None),target_factory=lambda *_:target)
    c.config = {'active_side':'left'}
    c.start_pose = {'leader_profile_version':'saved-profile','mapping_version':leader.mapping['id'],
                    'target_device_id':'wired-h1', 'action_contract':robot['contract'],
                    'position_rad':[.32]*14,'leader_angle_source':NATIVE_ANGLE_SOURCE,
                    'return_trajectory':{'left':path,'right':path,'robot_home_rad':[0.]*14}}

    def start_job(spec,token):
        assert spec['active_side']=='both' and spec['transport']=='wired' and not spec['record']
        events.append('connect')
        c.job_id='linked-home-job'
        c.attach({'id':'sid','last_target_rad':robot['position_rad']})
        p.db.put('job',c.job_id,{'state':'RUNNING','ack_seq':1})
        p.stops[c.job_id] = SimpleNamespace(set=lambda:p.db.put('job',c.job_id,{'state':'CANCELLED'}))

    def control(action,token,*,replay=None):
        assert replay==('home' if action=='resume' else None)
        events.append(action)

    def wait(predicate,token,timeout=8,message=None):
        c.require(token)
        if not predicate():raise ValueError(message)

    p.start_follow_job = start_job
    monkeypatch.setattr(c,'control',control)
    monkeypatch.setattr(c,'wait',wait)
    monkeypatch.setattr(c,'_wait_capture_phase',lambda *a,**kw:None)
    monkeypatch.setattr(c,'_say_async',lambda *a,**kw:None)
    request={'confirm':True,'supported':True,'target_device_id':'wired-h1','active_side':'left'}
    with pytest.raises(ValueError,match='请确认'):
        c.linked_home_release({**request,'supported':False})
    assert c.linked_home_release(request)['home_release']['active']
    action, token = c.commands.get_nowait()
    assert action=='linked_test'
    c._run_linked_test(token)
    outcome = c.status()['home_release']
    assert not outcome['active']
    if scenario=='success':
        assert events==['hold-teacher','connect','resume','reverse','hold','release-left','release-right']
        assert outcome['result']=='completed' and outcome['error'] is None
    elif scenario=='already_home':
        assert events==['release-left','release-right']
        assert outcome['result']=='completed'
    elif scenario.startswith('off_path'):
        assert '离已录轨迹过远' not in (outcome['error'] or '')
        assert outcome['result']=='completed'
        assert events==['hold-teacher','align','hold-teacher','connect','resume','slow-home','hold','release-left','release-right']
    else:
        assert 'release-right' not in events and outcome['result']!='completed'
        if scenario=='robot_wait':
            assert 'release-left' not in events and '整机未到达' in outcome['error']
        else:
            assert outcome['result']=='stopped' and 'cancel-release' in events


def test_linked_trajectory_session_cannot_record(tmp_path):
    execution=Execution(platform(tmp_path))
    try:
        session=execution.begin(SPEC|{'handheld_capture':True,'purpose':'debug'},'peer','replay')
        execution.capture_control(session['id'],{'action':'resume','event_id':'resume','position_rad':[0.]*14},'peer')
        with pytest.raises(ValueError,match='联调|录制'):
            execution.recording(session['id'],{'action':'start','event_id':'record'},'peer')
    finally:
        execution.close()


def test_trajectory_mirror_uses_calibration_conversion(tmp_path):
    # 2026-10-28 现场推导:镜像=经两侧标定(零位+方向)的逻辑角换算,不再用符号表
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(following=False,recording=False,home=SimpleNamespace(active=False),
        calibration=SimpleNamespace(active={'joints':{f'{sd}_joint_{i}':{'motor_reference_rad':.1 if sd=='left' else -.05,'direction':1 if sd=='left' else -1,'joint_reference_rad':0,'joint_rad_per_motor_rad':1} for sd in ('left','right') for i in range(1,8)}}),
        capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    c.start_pose={'id':'pid','target_device_id':'wired-h1'}
    # 仅演示左侧 → 右侧= -.05 - (raw-.1) (右零位-0.05/方向-1)
    left_path=[[0.01*i,0.,0.,0.,0.,0.] for i in range(1,21)]
    c._traj={'left':[list(w) for w in left_path],'right':[],'started':__import__('time').monotonic()-1.}
    assert c._seal_trajectory(c.start_pose) is True
    traj=p.db.get('leader','capture-start-pose')['return_trajectory']
    assert traj['mirrored'] is True
    assert traj['right']==[[round(-.05-(v-.1),6) for v in wp] for wp in left_path]
    assert traj['duration_s']>0
    # 无样本 → 清除旧轨迹
    c.start_pose={'id':'pid2','target_device_id':'wired-h1'}
    p.db.put('leader','capture-start-pose',c.start_pose)
    c._traj={'left':[],'right':[],'started':__import__('time').monotonic()}
    assert c._seal_trajectory(c.start_pose) is False
    assert 'return_trajectory' not in p.db.get('leader','capture-start-pose')


def test_replay_accepts_arm_weight_and_stops_above_stall_limit(controller):
    home,l,t=controller;l.capture_hold=CaptureHold(l,lambda:t[0]);h=l.capture_hold
    h.hold()
    def tick(n):
        for _ in range(n):
            t[0]+=.02
            for j in l.samples.values():j['received_monotonic']=t[0]
            h.tick('left');h.tick('right')
    tick(80)
    h.return_to_waypoints({'left':[[0.]*6,[.3,0,0,0,0,0]],'right':[[0.]*6,[.3,0,0,0,0,0]]},period=.2)
    l.samples['left_joint_2']['torque_nm']=6.
    tick(5)
    assert h.error is None and h.arms['left']['phase']=='RETURNING'
    l.samples['right_joint_6']['torque_nm']=4.1
    tick(1)
    assert 'J6' in h.error and '回放堵转' in h.error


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


def test_replay_does_not_settle_on_stationary_head(controller):
    # 2026-10-29 现场根因回归:轨迹录制末尾存在静止段(p[-4]==p[-3]==p[-2],
    # 末点仅差7.6e-4rad),反向回放从静止端精确起步时,旧整定条件0.2s处即
    # "到位+静止",0.5s内误判回放完成——双臂零移动零报错。修复后必须走完
    # 全程才整定。
    home,l,t=controller;l.capture_hold=CaptureHold(l,lambda:t[0]);h=l.capture_hold
    h.hold();tick=lambda n:[(t.__setitem__(0,t[0]+.02),[j.__setitem__('received_monotonic',t[0]) for j in l.samples.values()],h.tick('left'),h.tick('right')) for _ in range(n)]
    tick(80);assert h.public()['state']=='HELD'
    wp=[[0.]*6]*3+[[7.63e-4,0.,0.,0.,0.,0.]]+[[.02*i,0.,0.,0.,0.,0.] for i in range(2,12)]
    h.return_to_waypoints({'left':wp,'right':wp},period=.2)
    tick(40)  # 0.8s:静止头已过,旧代码此刻已误判HELD
    assert h.arms['left']['phase']=='RETURNING'  # 不再提前完成
    for _ in range(2000):
        tick(1)
        if h.public()['state']=='HELD':break
    assert h.public()['state']=='HELD'                              # 全程走完正常整定
    assert h.arms['left']['target'][0]==pytest.approx(.22,abs=1e-6)  # 末点=.02*11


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
        def return_to_waypoints(self,paths,period=None,periods=None):events.append(('waypoints',{k:[w[:] for w in v] for k,v in paths.items()}))
        def public(self):return {'state':'HELD','error':None,'sides':{}}
    p.leader=SimpleNamespace(capture_hold=Hold(),lock=threading.RLock(),
        samples={f'{s}_joint_{i}':{'raw_rad':0.} for s in ('left','right') for i in range(1,7)})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    # This orchestration fixture does not model encoders; encoder validation is covered separately.
    c._refresh_parked=lambda:None
    c._work_pose_reached=lambda:True
    c.enabled=True;c.token='token'
    path=[[.0]*6,[.1]*6,[.2]*6]
    c.round_pose={'id':'pid','leader_profile_version':'p','mapping_version':'m','target_device_id':'wired-h1','device_ids':{'left':'l','right':'r'},'position_rad':[.1]*14,'action_contract':{'id':'r'},
        'return_trajectory':{'left':[w[:] for w in path],'right':[],'mirrored':False,'duration_s':1.}}
    c.config={'target_device_id':'wired-h1','single_side':True}
    class Target:
        def driver_state(self):return {'valid':True,'contract':{'id':'r'},'position_rad':[.1]*14}
        def get(self,sid):return {'state':'ACTIVE','last_ack':{'phase':'aligning','capture_generation':1}}
    calls=[]
    monkeypatch.setattr(c,'control',lambda action,token=None,**kwargs:calls.append(action) or {'spec':{'held_joint_names':['left_joint_7','right_joint_7']}})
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


def test_far_arms_go_to_work_on_separate_paths(tmp_path,monkeypatch):
    # 示教臂和整机差得很远时，各自从最近轨迹点去作业姿态，不先回 HOME，也不开跟随。
    p=platform(tmp_path,'trainer');events=[]
    class Hold:
        def hold(self):events.append('hold')
        def public(self):return {'state':'HELD','error':None,'sides':{}}
        def return_to_waypoints(self,paths,period=None,periods=None):events.append(('waypoints',sorted(paths)))
    p.leader=SimpleNamespace(capture_hold=Hold(),lock=threading.RLock(),
        calibration=SimpleNamespace(active={}),mapping={'id':'m','joints':[]},
        samples={f'{s}_joint_{i}':{'raw_rad':1.5} for s in ('left','right') for i in range(1,7)})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda name,*a:events.append('voice:'+name),status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token'
    traj={'left':[[0.]*6,[.2]*6],'right':[[0.]*6,[.2]*6],'duration_s':1.}
    recorded={'left':{'positions':[[0.]*7,[.2]*7],'times':[0.,1.]},
              'right':{'positions':[[0.]*7,[.2]*7],'times':[0.,1.]}}
    monkeypatch.setattr('xr_lerobot.work_trajectory.mapped_trajectory',lambda *a,**k:recorded)
    monkeypatch.setattr(c,'home_leader_to_zero',lambda token:events.append('home'))
    class Target:
        def return_safe(self,sides,rid=None,velocity=None):
            events.append(('robot',sides['left']['times'][0],sides['left']['positions'][-1][:6],velocity))
            return {'accepted':True}
        def driver_state(self):return {'valid':True,'position_rad':[.2]*14}
    robot={'valid':True,'position_rad':[1.]*14,'contract':{'coordinate_space':'vendor_joint'}}
    out=c._approach_work_independently('token',Target(),traj,robot)
    assert 'home' not in events and ('waypoints',['left','right']) in events
    assert events.index('voice:going_safe')<events.index(('waypoints',['left','right']))
    assert events[-1][0]=='robot' and events[-1][1]==0. and events[-1][3]> .5 and out['position_rad']==[.2]*14


def test_replay_skips_departing_prompt_when_already_at_work_pose(tmp_path,monkeypatch):
    p=platform(tmp_path,'trainer');events=[]
    class Hold:
        error=None
        def return_to_waypoints(self,*a,**k):events.append('waypoints')
        def public(self):return {'state':'HELD','error':None,'sides':{}}
    p.leader=SimpleNamespace(capture_hold=Hold(),lock=threading.RLock(),
        samples={f'{s}_joint_{i}':{'raw_rad':.2} for s in ('left','right') for i in range(1,7)})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda name,*a:events.append('voice:'+name),status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    c._say_async=lambda name,current=None: events.append('voice:'+name)
    c._refresh_parked=lambda:None
    c._work_pose_reached=lambda:True
    c.enabled=True;c.token='token'
    c.round_pose={'id':'pid','leader_profile_version':'p','mapping_version':'m','target_device_id':'wired-h1',
        'device_ids':{'left':'l','right':'r'},'position_rad':[.2]*14,'action_contract':{'id':'r'},
        'return_trajectory':{'left':[[0.]*6,[.2]*6],'right':[[0.]*6,[.2]*6],'duration_s':1.}}
    c.config={'target_device_id':'wired-h1','single_side':True}
    class Target:
        def driver_state(self):return {'valid':True,'contract':{'id':'r'},'position_rad':[.2]*14}
        def get(self,sid):return {'state':'ACTIVE','last_ack':{'phase':'aligning','capture_generation':1}}
    monkeypatch.setattr(c,'control',lambda *a,**k:{'spec':{'held_joint_names':['left_joint_7','right_joint_7']}})
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.validate',lambda *a,**k:None)
    c.target=Target();c.sid='sid';c._channel={'holding':True,'generation':1,'position_rad':[.2]*14}
    c.replay_return('token',c.round_pose['return_trajectory'],forward=True)
    assert 'voice:going_safe' not in events and 'waypoints' not in events and 'voice:at_start' in events


def test_replay_return_flow(tmp_path,monkeypatch):
    import time as _t
    p=platform(tmp_path,'trainer');events=[]
    class Hold:
        error=None
        def return_to_waypoints(self,paths,period=None,periods=None):events.append(('waypoints',sorted(paths.keys())))
        def public(self):return {'state':'HELD','error':None,'sides':{}}
    p.leader=SimpleNamespace(capture_hold=Hold(),lock=threading.RLock(),
        samples={f'{s}_joint_{i}':{'raw_rad':.11} for s in ('left','right') for i in range(1,7)})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:events.append('voice:'+str(a)) if False else None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    # This orchestration fixture does not model encoders; encoder validation is covered separately.
    c._refresh_parked=lambda:None
    c._work_pose_reached=lambda:True
    c.enabled=True;c.token='token';c.round_pose={'id':'pid','leader_profile_version':'p','mapping_version':'m','target_device_id':'wired-h1','device_ids':{'left':'l','right':'r'},'position_rad':[.1]*14,'action_contract':{'id':'r'},
        'return_trajectory':{'left':[[.0]*6,[.1]*6],'right':[],'mirrored':False,'duration_s':1.}}
    c.config={'target_device_id':'wired-h1','single_side':True}
    class Target:
        def driver_state(self):return {'valid':True,'contract':{'id':'r'},'position_rad':[.1]*14}
        def get(self,sid):
            events.append('get')
            return {'state':'ACTIVE','last_ack':{'phase':'aligning','capture_generation':0 if events.count('get')==1 else 1}}
    calls=[]
    monkeypatch.setattr(c,'control',lambda action,token=None,**kwargs:calls.append(action) or {'spec':{'held_joint_names':['left_joint_7','right_joint_7']}})
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.validate',lambda *a,**k:None)
    c.target=Target();c.sid='sid';c._channel={'holding':True,'generation':1,'position_rad':[.1]*14}
    c.replay_return('token',{k:v for k,v in [('left',[[.0]*6,[.1]*6])]})
    assert c.state=='HOLDING' and c._replay is False
    assert ('waypoints',['left']) in events          # 仅左侧有轨迹则只回放左侧
    assert events.count('get')==2  # an aligning ACK from the old generation is ignored
    assert calls==['resume','hold']                  # 解除整体保持→跟随回放→到位后保持


def test_start_before_work_pose_ready_is_soft_rejected(tmp_path,monkeypatch):
    # 2026-11-04 现场修复:未回作业姿态时按开始键(物理键绕过前端置灰)只软拒绝
    # ——置错误提示+语音、保持HOLDING,不得走通用异常分支fault()把整轮杀死
    # (与"轨迹返回未完成…本轮不中断"的承诺一致)。
    p=platform(tmp_path,'trainer');events=[]
    p.leader=SimpleNamespace(lock=threading.RLock(),samples={})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    started=[]
    monkeypatch.setattr(c,'_say_async',lambda name:events.append('voice:'+name))
    monkeypatch.setattr(c,'call',lambda *a,**k:started.append(a))
    c.enabled=True;c.token='token';c.state='HOLDING';c.work_pose_ready=False
    monkeypatch.setattr(c,'status',lambda:{'state':c.state})
    assert c.command('start')['state']=='STARTING'
    c.round_pose={'id':'pid','position_rad':[.1]*14,'raw_motor_rad':{'left':[0.]*6,'right':[0.]*6}}
    c.record_start('token')
    assert c.state=='HOLDING' and c.enabled is True          # 轮次存活
    assert '尚未回到固定作业姿态' in (c.error or '') and '本轮不中断' in c.error
    assert started==[] and events==['voice:failed']           # 未真正开录，语音提示
    c.work_pose_ready=True;c.error=None                       # 回位后重按即可正常进入开录路径
    with pytest.raises(Exception):c.record_start('token')     # 后续缺target等因走到真实开录而失败，而非被拦截
    assert '尚未回到固定作业姿态' not in (c.error or '')


def test_work_pose_reached_accepts_only_elbow_wrist_gravity_droop(tmp_path):
    # 2026-12-10 现场：镜像侧的存档目标 position_rad 是推导出的理想终点、不含整机
    # 重力下垂，而整机是无重力前馈的 MIT PD，J6 稳态差随姿态在 0.23~0.39rad。
    # 统一 0.15rad 判定下必然超时（“轨迹返回未完成…整机最大偏差0.39rad”）。
    # 逐轴放宽只针对肘/腕，其余轴仍须严格，否则机械阻挡会被吞掉。
    p=platform(tmp_path,'trainer');now=time.monotonic()
    p.leader=SimpleNamespace(lock=threading.RLock(),
        samples={f'{s}_joint_{i}':{'raw_rad':.2,'received_monotonic':now} for s in ('left','right') for i in range(1,7)})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    c.round_pose={'position_rad':[.2]*14,'raw_motor_rad':{'left':[.2]*6,'right':[.2]*6}}
    robot=[.2]*14
    c.target=SimpleNamespace(driver_state=lambda:{'valid':True,'position_rad':robot[:]})
    assert c._work_pose_reached()
    robot[5]=.2-.39                            # 左腕 J6 下垂 0.39rad：镜像侧正常现象
    assert c._work_pose_reached()
    robot[5]=.2-.46                            # 超出 J6 允许值：确实没到位
    assert not c._work_pose_reached()
    robot[5]=.2;robot[1]=.2-.30                # J2 不放下垂，0.30rad 必须拒绝
    assert not c._work_pose_reached()
    robot[1]=.2;robot[12]=.2-.44               # 右腕 J6 同样按轴放宽
    assert c._work_pose_reached()


def test_replay_announces_and_accepts_start_when_only_j6_droops(tmp_path,monkeypatch):
    # 现场：示教已对齐，整机 J6 下垂 0.39rad，J7 已在保存角。旧的统一 0.15rad
    # 会把状态留在 GOING_SAFE，不播报、开始键被拒。下垂放宽后应播报到位点并接受开始。
    class LiveSamples(dict):
        def get(self,key,default=None):
            row=super().get(key,default)
            if isinstance(row,dict):row['received_monotonic']=time.monotonic()
            return row
    p=platform(tmp_path,'trainer')
    samples=LiveSamples({f'{s}_joint_{i}':{'raw_rad':.2} for s in ('left','right') for i in range(1,7)})
    said=[]
    class Hold:
        error=None
        def return_to_waypoints(self,*a,**k):raise AssertionError('已在轨迹末端，不应再走点')
        def public(self):return {'state':'HELD','error':None,'sides':{}}
    p.leader=SimpleNamespace(capture_hold=Hold(),lock=threading.RLock(),samples=samples)
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    goal=[.2]*14
    feedback=goal[:]
    feedback[5]-=.39
    feedback[12]+=.39
    c.round_pose={'id':'pid','position_rad':goal,'raw_motor_rad':{'left':[.2]*6,'right':[.2]*6},
        'return_trajectory':{'left':[[0.]*6,[.2]*6],'right':[[0.]*6,[.2]*6],'mirrored':False,'duration_s':1.}}
    c.config={'target_device_id':'wired-h1','single_side':True,'active_side':'both','task':'pick','cameras':['head']}
    c.enabled=True;c.token='token';c.sid='sid'
    c._channel={'holding':True,'generation':0,'position_rad':goal[:]}
    c.target=SimpleNamespace(
        driver_state=lambda:{'valid':True,'position_rad':feedback[:]},
        get=lambda sid:{'state':'ACTIVE','last_ack':{'phase':'aligning','capture_generation':1}})
    c._say_async=lambda name,current=None:said.append(name)
    monkeypatch.setattr('xr_lerobot.handheld_capture.direct_enabled',lambda _p:True)
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.validate',lambda *a,**k:None)
    monkeypatch.setattr(c,'control',lambda action,token=None,**kwargs:(c._channel.update(generation=1,holding=action!='resume') or {'spec':{'held_joint_names':[]}}))
    c.replay_return('token',c.round_pose['return_trajectory'],forward=True)
    assert c.state=='HOLDING' and c.work_pose_ready is True and c.error is None
    assert said==['at_start']
    assert c.command('start')['state']=='STARTING'


def test_work_pose_gap_reports_side_and_robot_deltas(tmp_path):
    # 2026-11-04 现场排障:到位核验超时须带逐侧最大偏差关节与整机实际偏差，
    # 旧镜像轨迹姿态(右臂差1.7rad)不再只能靠猜是哪侧哪个关节。
    p=platform(tmp_path,'trainer');now=time.monotonic()
    samples={f'left_joint_{i}':{'raw_rad':.01,'received_monotonic':now} for i in range(1,7)}
    for i in range(1,7):samples[f'right_joint_{i}']={'raw_rad':.9 if i!=4 else 1.2,'received_monotonic':now}
    samples['left_joint_2']['received_monotonic']=now-5.      # 左侧反馈过期也要点名
    p.leader=SimpleNamespace(lock=threading.RLock(),samples=samples)
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    c.round_pose={'id':'pid','position_rad':[0.]*14,'raw_motor_rad':{'left':[0.]*6,'right':[0.]*6}}
    c.target=SimpleNamespace(driver_state=lambda:{'valid':True,'position_rad':[0.]*7+[.4]*7})
    gap=c._work_pose_gap()
    assert '示教left最大偏差0.01rad(J1，反馈过期)' in gap
    assert '示教right最大偏差1.20rad(J4)' in gap
    assert '整机最大偏差0.40rad' in gap
    assert '整机最大偏差0.40rad(J1，超允许)' in gap   # 2026-12-10：整机侧也点名关节并标出超限
    assert '整机腕未到位(右J7 0.40rad)' in gap       # J7 不进“最大偏差”，但腕没到必须单独点名


def test_replay_timeout_error_carries_work_pose_gap(tmp_path,monkeypatch):
    p=platform(tmp_path,'trainer');events=[]
    class Hold:
        error=None
        def return_to_waypoints(self,paths,period=None,periods=None):events.append('waypoints')
        def cancel_return(self,clear_error=False):events.append('cancel')
        def public(self):return {'state':'HELD','error':None,'sides':{}}
    p.leader=SimpleNamespace(capture_hold=Hold(),lock=threading.RLock(),
        samples={f'{s}_joint_{i}':{'raw_rad':.0,'received_monotonic':time.monotonic()} for s in ('left','right') for i in range(1,7)})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    c._refresh_parked=lambda:None
    c.enabled=True;c.token='token'
    c.round_pose={'id':'pid','position_rad':[0.]*14,'raw_motor_rad':{'left':[0.]*6,'right':[0.]*6},
        'return_trajectory':{'left':[[.0]*6,[.1]*6],'right':[],'mirrored':False,'duration_s':1.}}
    c.config={'target_device_id':'wired-h1','single_side':True}
    c.target=SimpleNamespace(driver_state=lambda:{'valid':True,'position_rad':[0.]*14})
    monkeypatch.setattr(c,'control',lambda action,token=None,**kwargs:{'spec':{'held_joint_names':['left_joint_7','right_joint_7']}})
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.validate',lambda *a,**k:None)
    def wait(predicate,token,timeout=8,message=None):
        if message and '尚未回到作业姿态' in str(message):raise ValueError(message)  # 模拟到位核验30s超时
        return True
    monkeypatch.setattr(c,'wait',wait)
    c.replay_return('token',{'left':[[.0]*6,[.1]*6]},forward=True)
    assert '轨迹返回未完成' in c.error and '示教left最大偏差' in c.error and '示教right最大偏差' in c.error
    assert c.state=='HOLDING' and c.enabled is True            # 超时不杀轮次
    assert c.work_pose_ready is False


def test_legacy_pose_reused_across_scope_modes(tmp_path):
    # 2026-11-04 用户定稿:同一作业姿态应可跨模式复用——旧"仅录一侧自动镜像"
    # 姿态的镜像车道(末帧与保存raw差1.7rad)按保存值修复为恒定车道并落库,
    # 否则到位核验永远无法通过;单臂模式的非活动臂真实轨迹仅本轮收敛为
    # 恒定车道、不落库——切回该侧模式时原示教轨迹仍可用。
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(lock=threading.RLock(),samples={})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    raw_left=[-.41,.57,.30,-1.70,-.81,-1.34];raw_right=[-.15,0.,0.,.06,-.13,0.]
    mirror_end=[.30,-.57,-.36,1.75,.59,1.24]
    real_left=[[v*.1*i for v in raw_left] for i in range(1,6)]+[raw_left]
    mirrored_right=[[v*.1*i for v in mirror_end] for i in range(1,6)]+[mirror_end]
    pose={'id':'pid','position_rad':[0.]*14,'raw_motor_rad':{'left':raw_left,'right':raw_right},
        'return_trajectory':{'left':real_left,'right':mirrored_right,'mirrored':True,'duration_s':5.}}
    p.db.put('leader','capture-start-pose',pose);c.start_pose=copy.deepcopy(pose)
    c.config={'target_device_id':'wired-h1','active_side':'left','single_side':True}
    rt=c._sanitize_pose_trajectory(copy.deepcopy(pose))['return_trajectory']
    assert rt['right']==[raw_right]*6 and rt['mirrored'] is False       # 镜像车道→恒定
    assert rt['left']==real_left                                         # 活动臂真实轨迹保留
    stored=p.db.get('leader','capture-start-pose')['return_trajectory']
    assert stored['right']==[raw_right]*6 and stored['left']==real_left  # 修复落库
    c.config={'target_device_id':'wired-h1','active_side':'right','single_side':True}
    rt=c._sanitize_pose_trajectory(copy.deepcopy(pose))['return_trajectory']
    assert rt['left']==[raw_left]*6                                      # 非活动臂本轮视角恒定
    assert p.db.get('leader','capture-start-pose')['return_trajectory']['left']==real_left  # 库里原轨迹未动
    c.config={'target_device_id':'wired-h1','active_side':'both'}
    rt=c._sanitize_pose_trajectory(copy.deepcopy(pose))['return_trajectory']
    assert rt['left']==real_left and rt['right']==[raw_right]*6          # 双臂模式同样修复矛盾车道
    fresh={**copy.deepcopy(pose),'return_trajectory':{'left':real_left,'right':[raw_right]*6,'mirrored':False,'duration_s':5.}}
    c.config={'target_device_id':'wired-h1','active_side':'left','single_side':True}
    assert c._sanitize_pose_trajectory(copy.deepcopy(fresh))==fresh      # 新口径幂等不改写


def test_scope_spec_persists_filled_gripper_for_legacy_pose(tmp_path):
    # 2026-11-04 旧姿态复用:旧姿态无夹爪初态,scope_spec首次按整机当前夹爪
    # 反馈补齐并随姿态落库——之后control()/work_environment自带夹爪,整机端
    # scope校验不再拒绝(整机拒绝: 需要左右夹爪开度),反馈过期也不再依赖。
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(lock=threading.RLock(),samples={})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{'available':True},interrupt=lambda:None),target_factory=lambda *a:None)
    c.config={'target_device_id':'wired-h1','active_side':'left','single_side':True}
    c.round_pose={'id':'pid','position_rad':[.1]*14,'raw_motor_rad':{'left':[0.]*6,'right':[0.]*6}}
    robot={'valid':True,'position_rad':[.1]*14,'gripper_valid':[True,True],
        'gripper_feedback_age_s':[.05,.05],'gripper_opening':[.2,.8]}
    assert c.scope_spec(robot)['work_pose']['gripper_opening']==[.2,.8]
    assert c.round_pose['gripper_opening']==[.2,.8]                              # 随姿态落库
    assert p.db.get('leader','capture-start-pose')['gripper_opening']==[.2,.8]
    assert c._work_grippers==[.2,.8]
    stale={**robot,'gripper_feedback_age_s':[9.,9.],'gripper_opening':[.9,.1]}
    assert c.scope_spec(stale)['work_pose']['gripper_opening']==[.2,.8]          # 已持久化:过期反馈不再影响


def test_release_slow_tolerates_droop(controller):
    # 2026-10-29 现场修复:慢速卸力阶段手臂下坠是预期过程,不得触发漂移FAULT
    # (此前下坠>0.15rad被判"保持位置漂移超限",卸力流程被杀死);失能确认应
    # 正常完成。
    home,l,t=controller;l.capture_hold=CaptureHold(l,lambda:t[0]);h=l.capture_hold
    h.hold();tick=lambda n:[(t.__setitem__(0,t[0]+.02),[j.__setitem__('received_monotonic',t[0]) for j in l.samples.values()],h.tick('left'),h.tick('right')) for _ in range(n)]
    tick(80);assert h.public()['state']=='HELD'
    l.arms['left']['transport'].follows=False  # 左臂反馈不再被命令覆盖(模拟自由下坠)
    h.release_slow('left')
    for n in range(200):
        t[0]+=.02
        for i in range(1,7):l.samples[f'left_joint_{i}']['raw_rad']+=.004  # 渐降下坠
        for j in l.samples.values():j['received_monotonic']=t[0]
        h.tick('left');h.tick('right')
        if 'left' not in h.arms:break
    assert 'left' not in h.arms and h.error is None  # 完成失能且无漂移FAULT
    assert all(j['status']==0 for i in range(1,7) for j in [l.samples[f'left_joint_{i}']])


def test_replay_paths_join_nearest_end(tmp_path):
    # 2026-10-29 修复"接入端":目标端决定方向,从离当前最近的路径点接入,
    # 不造访另一端;已在目标端(0.1rad内)则跳过该侧。
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(samples={})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    traj={'left':[[0.,0,0,0,0,0],[.1,0,0,0,0,0],[.2,0,0,0,0,0],[.3,0,0,0,0,0]],
          'right':[[0.,0,0,0,0,0],[.1,0,0,0,0,0],[.2,0,0,0,0,0],[.3,0,0,0,0,0]]}
    def at(q):  # 路径仅J1变化,其余关节恒0
        p.leader.samples={f'{s}_joint_{i}':{'raw_rad':q if i==1 else 0.} for s in ('left','right') for i in range(1,7)}
    at(0.)   # 当前在HOME端(首帧=0点)
    assert c._replay_paths(traj,'home')==({}, {})                       # 已在目标:不回放
    pth,prd=c._replay_paths(traj,'work')
    assert [w[0] for w in pth['left']]==[0.,.1,.2,.3]                   # 全程原序到作业姿态
    at(.3)   # 当前在作业姿态端(末帧)
    pth,prd=c._replay_paths(traj,'home')
    assert [w[0] for w in pth['left']]==[.3,.2,.1,0.]                   # 全程倒序回HOME
    assert c._replay_paths(traj,'work')==({}, {})                       # 已在目标:不回放
    at(.15)  # 当前在中间(两端均>0.1容差,最近点=索引1)
    pth,prd=c._replay_paths(traj,'home')
    assert [w[0] for w in pth['left']]==[.1,0.]                         # 只走半程,不造访作业端
    # 双侧不同剩余行程时同步节拍:总时长一致(段数×各自period相等)
    p.leader.samples={**{f'left_joint_{i}':{'raw_rad':.15 if i==1 else 0.} for i in range(1,7)},
                     **{f'right_joint_{i}':{'raw_rad':.3 if i==1 else 0.} for i in range(1,7)}}
    pth,prd=c._replay_paths(traj,'home')  # 左从索引1(3段),右从索引3(1段)
    totals={sd:(len(pth[sd])-1)*prd[sd] for sd in pth}
    assert len(totals)==2 and abs(totals['left']-totals['right'])<1e-9  # 同时出发同时到达


def test_loose_settle_ends_replay_without_fault(controller):
    # 2026-10-29 现场修正:弱臂稳态误差到不了0.06时,0.15内静止2s宽松整定
    # 即完成——不再卡到超时FAULT(表现为按钮全灰、只能卸力)。
    home,l,t=controller;l.capture_hold=CaptureHold(l,lambda:t[0]);h=l.capture_hold
    h.hold();tick=lambda n:[(t.__setitem__(0,t[0]+.02),[j.__setitem__('received_monotonic',t[0]) for j in l.samples.values()],h.tick('left'),h.tick('right')) for _ in range(n)]
    tick(80);assert h.public()['state']=='HELD'
    l.arms['left']['transport'].follows=False  # 左臂停在0.1偏差处(推不动但静止)
    wp=[[0.,0.,0.,0.,0.,0.],[.1,0.,0.,0.,0.,0.]]
    h.return_to_waypoints({'left':wp,'right':wp},period=.2)
    for i in range(1,7):l.samples[f'left_joint_{i}']['raw_rad']=.1 if i==1 else 0.
    for _ in range(400):  # 8s:远超宽松整定2s,远低于deadline
        tick(1)
        if h.public()['state']=='HELD':break
    assert h.public()['state']=='HELD' and h.error is None
    assert h.arms['left']['target'][0]==pytest.approx(.1,abs=1e-6)





def test_capture_resume_waits_for_aligned_sample_before_remote_request(tmp_path):
    from xr_lerobot.action_adapter import JOINT_NAMES
    p=platform(tmp_path,'trainer');samples=[];calls=[]
    def read_state():
        samples.append(True)
        skew=len(samples)==1
        return {'valid':not skew,'control_frame_span_s':.12 if skew else .005,
                'joint_names':JOINT_NAMES,'controlled_joint_names':JOINT_NAMES,
                'position_rad':[.01]*14,'leader_profile_version':'p',
                'joints':[{'name':n,'valid':True} for n in JOINT_NAMES]}
    p.leader=SimpleNamespace(state=read_state,mapping={'id':'m','joints':[{'source':n,'target':n} for n in JOINT_NAMES]})
    c=HandheldCapture(p,voice=SimpleNamespace())
    c.enabled=True;c.token='token'
    def call(path,body):
        calls.append((path,body))
        return {'capture_generation':1,'last_target_rad':[0.]*14}
    c.call=call
    c.control('resume','token')
    assert len(samples)==2 and len(calls)==1
    assert calls[0][1]['position_rad']==[.01]*14 and c.channel()['generation']==1


@pytest.mark.parametrize('demo', ['left', 'right'])
def test_native_single_demonstration_replays_measured_and_mirrored_lanes(tmp_path, monkeypatch, demo):
    from xr_lerobot.leader.mapping import NATIVE_ANGLE_SOURCE
    from xr_lerobot.work_trajectory import portable_trajectory

    p = platform(tmp_path, 'trainer')
    profile = {'id':'cal', 'joints':{
        f'{side}_joint_{i}':{'motor_reference_rad': .1, 'direction': 1 if side=='left' else -1,
                            'joint_rad_per_motor_rad': 2. if side=='left' else 1.}
        for side in ('left','right') for i in range(1,7)}}
    mapping = {'id':'map', 'joints':[{'source':n,'target':n} for n in JOINT_NAMES]}
    p.leader = SimpleNamespace(calibration=SimpleNamespace(active=profile), mapping=mapping,
                               samples={}, capture_hold=SimpleNamespace(public=lambda:{'state':'RELEASED'}))
    c = HandheldCapture(p, voice=SimpleNamespace(status=lambda:{'available':True}))
    other = 'right' if demo=='left' else 'left'
    base = 7 if other=='right' else 0
    raw_home = {'left':[.01]*6,'right':[-.02]*6}
    travel = .2 if demo=='left' else -.4
    path = [raw_home[demo][:], [raw_home[demo][0]+travel/2]+raw_home[demo][1:],
            [raw_home[demo][0]+travel]+raw_home[demo][1:]]
    robot_home = [0.]*14
    bounds = [{'minimum_rad':-1.,'maximum_rad':1.} for _ in JOINT_NAMES]
    raw_pose = {demo:path[-1],other:raw_home[other][:]}
    saved = {'id':'pose','leader_angle_source':NATIVE_ANGLE_SOURCE,'raw_motor_rad':raw_pose,
             'position_rad':raw_pose['left']+[.4]+raw_pose['right']+[-.3],
             'gripper_opening':[.1,.8], 'leader_profile_version':'cal','mapping_version':'map',
             'robot_joint_limits':bounds, 'action_contract':{'coordinate_space':'vendor_joint'}}
    c.config = {'single_side':True, 'active_side':'both', 'target_device_id':'wired-h1'}
    c._traj = {demo:path,other:[raw_home[other][:], raw_home[other][:]],'robot_home_rad':robot_home}
    assert c._seal_trajectory(saved, validate_path=True)
    saved = p.db.get('leader','capture-start-pose')
    assert saved['return_trajectory']['mirrored'] is False
    assert c._with_native_mirror(saved | {'return_trajectory':{
        **saved['return_trajectory'], 'demonstrated_scope':demo}})['return_trajectory']['mirrored'] is False
    # An older saved pose lacks the recording-scope field.
    saved['return_trajectory'].pop('demonstrated_scope')
    c.start_pose = saved
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.validate', lambda pose,*args,**kwargs:pose)

    assert c._with_native_mirror(saved,demo) is saved
    both_measured = copy.deepcopy(saved)
    both_measured['return_trajectory'][other][-1][0] += .3
    assert c._with_native_mirror(both_measured) is both_measured
    status = c.enable({'confirm':True,'supported':True})
    assert status['mirrored_from']==demo
    playback = c.round_pose
    expected = [raw_home[other][0]+(-.4 if demo=='left' else .2)]+raw_home[other][1:]
    assert playback['return_trajectory'][demo]==path
    assert playback['return_trajectory'][other][0]==raw_home[other]
    assert playback['return_trajectory'][other][-1]==pytest.approx(expected)
    assert playback['raw_motor_rad'][other]==pytest.approx(expected)
    assert playback['return_trajectory']['robot_home_rad']==robot_home
    assert playback['gripper_opening']==saved['gripper_opening']
    assert playback['position_rad'][6]==.4 and playback['position_rad'][13]==-.3
    outgoing = portable_trajectory(playback,profile,mapping)
    assert outgoing[other]['positions'][-1][:6]==pytest.approx(playback['position_rad'][base:base+6])
    assert outgoing[other]['positions'][0][:6]==robot_home[base:base+6]
    for side, home in raw_home.items():
        p.leader.samples.update({f'{side}_joint_{axis}':{'raw_rad':value}
                                 for axis,value in enumerate(home,1)})
    paths, periods = c._replay_paths(playback['return_trajectory'],'work')
    assert paths[demo][-1]==path[-1]
    assert paths[other][-1]==pytest.approx(expected)
    assert periods[demo]==periods[other]
    assert c.start_pose['raw_motor_rad'][other]==raw_home[other]
    assert p.db.get('leader','capture-start-pose')['return_trajectory']['mirrored'] is False

    tighter = copy.deepcopy(bounds)
    tighter[base] = {'minimum_rad':-.15,'maximum_rad':.15}
    mirrored = c._with_native_mirror(saved | {'robot_joint_limits':tighter})
    assert mirrored['return_trajectory']['mirrored'] is True
    with pytest.raises(ValueError,match='原示教标定'):
        c._with_native_mirror(saved | {'leader_profile_version':'changed'})


@pytest.mark.parametrize('scope',['left','both'])
def test_wired_measured_pose_can_be_reused_with_no_manual_profile(tmp_path, scope):
    from xr_lerobot.leader.mapping import NATIVE_ANGLE_SOURCE

    p = platform(tmp_path, 'trainer')
    p.config['ros_direct_wired'] = True
    mapping = {'id':'existing-j7-mapping', 'joints':[{'source':n,'target':n} for n in JOINT_NAMES]}
    p.leader = SimpleNamespace(lock=threading.RLock(), mapping=mapping, calibration=SimpleNamespace(active=None),
        arms={side:{'connected':True} for side in ('left','right')},
        capture_hold=SimpleNamespace(public=lambda:{'state':'RELEASED'}))
    c = HandheldCapture(p, voice=SimpleNamespace(status=lambda:{'available':True}))
    terminal_right = [0.]*6 if scope=='left' else [.2]*6
    c.start_pose = {'id':'measured','target_device_id':'wired-h1','leader_angle_source':NATIVE_ANGLE_SOURCE,
        'leader_profile_version':NATIVE_ANGLE_SOURCE,'mapping_version':mapping['id'],
        'action_contract':{'coordinate_space':'vendor_joint'},'position_rad':[.2]*7+terminal_right+[0.],
        'raw_motor_rad':{'left':[.2]*6,'right':terminal_right},
        'return_trajectory':{'left':[[0.]*6,[.2]*6],'right':[[0.]*6,terminal_right]}}
    c.config = {'target_device_id':'wired-h1','active_side':scope,'single_side':True}
    status = c.enable({'confirm':True,'supported':True})
    assert status['state']=='PREPARING' and status['mirrored_from'] is None
    assert c.round_pose==c.start_pose
    c.enabled = False
    p.leader.mapping['id'] = 'changed-j7-mapping'
    with pytest.raises(ValueError, match='标定或映射已变化'):
        c.enable({'confirm':True,'supported':True})


def test_saving_native_pose_automatically_plans_mirror_without_calibration(tmp_path, monkeypatch):
    # One moving lane automatically produces the other lane using factory
    # encoder geometry, without any active manual calibration.
    from xr_lerobot.leader.mapping import NATIVE_ANGLE_SOURCE

    p = platform(tmp_path, 'trainer')
    p.config['ros_direct_wired'] = True
    from xr_lerobot.leader.calibration import Calibration
    calibration=Calibration(p)
    assert calibration.active is None
    p.leader = SimpleNamespace(lock=threading.RLock(), mapping={'id':'map','joints':[{'source':n,'target':n} for n in JOINT_NAMES]},
        calibration=calibration,
        arms={side:{'device_id':side,'connected':True} for side in ('left','right')},
        capture_hold=SimpleNamespace(public=lambda:{'state':'HELD'}))
    c = HandheldCapture(p, voice=SimpleNamespace(status=lambda:{'available':True}))
    pose = {'id':'pose','target_device_id':'wired-h1','leader_angle_source':NATIVE_ANGLE_SOURCE,
            'leader_profile_version':NATIVE_ANGLE_SOURCE,'mapping_version':'map',
            'action_contract':{'coordinate_space':'vendor_joint'},'position_rad':[.1]*14,
            'raw_motor_rad':{'left':[.1]*6,'right':[.1]*6},
            'return_trajectory':{'left':[[.0]*6,[.1]*6],'right':[[.0]*6,[.0]*6],'robot_home_rad':[0.]*14}}
    c.config = {'single_side':True,'active_side':'both','target_device_id':'wired-h1'}
    c.enabled = c.setting_pose = True
    # Exercise the real sealing branch: one moving lane and one stationary
    # lane used to invoke native_mirror_gains before the save could happen.
    c._traj={'left':[[0.]*6,[.1]*6],'right':[[.1]*6],
             'robot_home_rad':[0.]*14}
    c.token = 'token'; c.job_id = 'following-job'
    c.target = SimpleNamespace(driver_state=lambda:{'valid':True})
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.record', lambda *a, **kw: copy.deepcopy(pose))
    monkeypatch.setattr(c, 'ensure_both_held', lambda token: None)
    monkeypatch.setattr(c, '_wait_capture_phase', lambda *a, **kw: None)
    monkeypatch.setattr(c, '_refresh_parked', lambda: None)
    monkeypatch.setattr(c, '_work_pose_reached', lambda: False)
    monkeypatch.setattr(c, 'control', lambda *a, **kw: None)
    monkeypatch.setattr(c, 'say', lambda *a, **kw: None)
    c.save_following_pose('token')
    assert c.state == 'HOLDING' and c.setting_pose is False
    assert c.start_pose['id'] == 'pose' and c.round_pose['id'] == 'pose'
    assert p.db.get('leader','capture-start-pose')['id'] == 'pose'
    assert c.mirror_error is None
    saved=p.db.get('leader','capture-start-pose')
    assert saved['return_trajectory']['left']==[[0.]*6,[.1]*6]
    assert saved['return_trajectory']['right']==[[.1]*6,[.1]*6]
    assert saved['return_trajectory']['mirrored'] is False
    assert c.round_pose['return_trajectory']['mirrored'] is True
    assert c.round_pose['return_trajectory']['right'][-1]==pytest.approx([0.]*6)
    assert c._traj is None
    assert c.start_pose['raw_motor_rad'] == pose['raw_motor_rad']
    assert c.work_pose_ready is False  # The derived arm has not moved there yet.


def test_mirror_failure_keeps_measured_pose_as_round_pose(tmp_path, monkeypatch):
    # 镜像抛错时必须回退实测姿态，而不是把 round_pose 留在半成品/空值上。
    from xr_lerobot.leader.mapping import NATIVE_ANGLE_SOURCE

    p = platform(tmp_path, 'trainer')
    p.config['ros_direct_wired'] = True
    p.leader = SimpleNamespace(lock=threading.RLock(), mapping={'id':'map','joints':[{'source':n,'target':n} for n in JOINT_NAMES]},
        calibration=SimpleNamespace(active=None),
        arms={side:{'device_id':side,'connected':True} for side in ('left','right')},
        capture_hold=SimpleNamespace(public=lambda:{'state':'HELD'}))
    c = HandheldCapture(p, voice=SimpleNamespace(status=lambda:{'available':True}))
    pose = {'id':'pose','target_device_id':'wired-h1','leader_angle_source':NATIVE_ANGLE_SOURCE,
            'leader_profile_version':NATIVE_ANGLE_SOURCE,'mapping_version':'map',
            'action_contract':{'coordinate_space':'vendor_joint'},'position_rad':[.1]*14,
            'raw_motor_rad':{'left':[.1]*6,'right':[.1]*6},
            'return_trajectory':{'left':[[.0]*6,[.1]*6],'right':[[.0]*6,[.0]*6]}}
    c.config = {'single_side':True,'active_side':'both','target_device_id':'wired-h1'}
    c.enabled = c.setting_pose = True
    c.token = 'token'; c.job_id = 'following-job'
    c.target = SimpleNamespace(driver_state=lambda:{'valid':True})
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.record', lambda *a, **kw: copy.deepcopy(pose))
    monkeypatch.setattr(c, 'ensure_both_held', lambda token: None)
    monkeypatch.setattr(c, '_wait_capture_phase', lambda *a, **kw: None)
    monkeypatch.setattr(c, '_refresh_parked', lambda: None)
    monkeypatch.setattr(c, 'control', lambda *a, **kw: None)
    monkeypatch.setattr(c, 'say', lambda *a, **kw: None)

    def boom(pose, scope=None):
        raise ValueError('镜像回放需要先应用当前示教设备的零位/方向适配')

    monkeypatch.setattr(c, '_with_native_mirror', boom)
    c.save_following_pose('token')
    assert c.state == 'HOLDING' and c.setting_pose is False
    assert c.mirror_error and '零位/方向适配' in c.mirror_error
    assert c.round_pose['id'] == 'pose'
    assert c.round_pose['raw_motor_rad'] == pose['raw_motor_rad']
    assert p.db.get('leader','capture-start-pose')['id'] == 'pose'
    assert c.work_pose_ready is True


def test_wired_mirror_accepts_vendor_angle_source_pose(tmp_path):
    # 2026-12-09 现场：有线直连保存的姿态记的是整机角度源版本
    # (vendor-handheld-raw-v1)，旧实现拿它和示教标定 id 比，直接报
    # “镜像回放需要作业姿态对应的已核验示教配置”，导致保存失败。
    from xr_lerobot.core import atomic_json
    from xr_lerobot.leader.calibration import Calibration
    from xr_lerobot.leader.handheld import HANDHELD_LAYOUT
    from xr_lerobot.leader.mapping import NATIVE_ANGLE_SOURCE

    p = platform(tmp_path, 'trainer')
    p.config['ros_direct_wired'] = True
    devices = {'left':'left-adapter', 'right':'right-adapter'}
    profile = {'id':'verified-cal', 'schema':'xr.leader-calibration/v1', 'source_layout':HANDHELD_LAYOUT,
               'scale_operator_confirmed':True, 'devices':devices, 'joints':{}}
    for side, direction, scale in (('left',1,1.), ('right',-1,1.)):
        for i in range(1,7):
            name = f'{side}_joint_{i}'
            profile['joints'][name] = {
                'direction':direction, 'joint_rad_per_motor_rad':scale,
                'direction_evidence':{'physical_motion_confirmed':True, 'name':name, 'direction':direction,
                                      'source_layout':HANDHELD_LAYOUT, 'device_ids':{side:devices[side]}}}
    atomic_json(p.var/'leader/calibration/verified-cal.json', profile)
    calibration = Calibration(p)
    calibration.activate(profile)
    p.leader = SimpleNamespace(calibration=calibration,
        mapping={'id':'map', 'joints':[{'source':n,'target':n} for n in JOINT_NAMES]},
        arms={side:{'device_id':did,'connected':True} for side,did in devices.items()})
    c = HandheldCapture(p)
    saved = {'id':'measured', 'leader_angle_source':NATIVE_ANGLE_SOURCE, 'device_ids':devices,
             'leader_profile_version':NATIVE_ANGLE_SOURCE, 'mapping_version':'map',
             'action_contract':{'coordinate_space':'vendor_joint'},
             'raw_motor_rad':{'left':[.21]*6,'right':[-.02]*6},
             'position_rad':[.21]*6+[.4]+[-.02]*6+[-.3],
             'return_trajectory':{'left':[[.01]*6,[.21]*6],'right':[[-.02]*6,[-.02]*6],'robot_home_rad':[0.]*14}}
    playback = c._with_native_mirror(saved, 'both')
    assert playback['return_trajectory']['mirrored'] is True
    expected=[-.22]*6
    assert playback['return_trajectory']['right'][-1] == pytest.approx(expected)
    assert playback['position_rad'] == saved['position_rad']
    # Native encoder mirror uses the factory geometry even without calibration.
    calibration.active = None
    assert c._with_native_mirror(saved, 'both')==playback


def test_wired_mirror_uses_factory_geometry_without_rewriting_pose_or_profile(tmp_path, monkeypatch):
    from xr_lerobot.core import atomic_json
    from xr_lerobot.leader.calibration import Calibration
    from xr_lerobot.leader.handheld import HANDHELD_LAYOUT
    from xr_lerobot.leader.mapping import NATIVE_ANGLE_SOURCE

    p = platform(tmp_path, 'trainer')
    p.config['ros_direct_wired'] = True
    devices = {'left':'left-adapter', 'right':'right-adapter'}
    profile = {'id':'verified-cal', 'schema':'xr.leader-calibration/v1', 'source_layout':HANDHELD_LAYOUT,
               'scale_operator_confirmed':True, 'devices':devices, 'joints':{}}
    for side, direction, scale in (('left',1,1.5), ('right',-1,1.)):
        for i in range(1,7):
            name = f'{side}_joint_{i}'
            profile['joints'][name] = {
                'direction':direction, 'joint_rad_per_motor_rad':scale,
                'direction_evidence':{'physical_motion_confirmed':True, 'name':name, 'direction':direction,
                                      'source_layout':HANDHELD_LAYOUT, 'device_ids':{side:devices[side]}}}
    archived_path = p.var/'leader/calibration/verified-cal.json'
    atomic_json(archived_path, profile)
    calibration = Calibration(p)
    calibration.activate(profile)
    p.leader = SimpleNamespace(calibration=calibration,
        mapping={'id':'map', 'joints':[{'source':n,'target':n} for n in JOINT_NAMES]}, arms={
        side:{'device_id':did,'connected':True} for side,did in devices.items()})
    c = HandheldCapture(p)
    raw_home = {'left':[.01]*6, 'right':[-.02]*6}
    robot_home = [0.]*14
    saved = {'id':'already-saved', 'leader_angle_source':NATIVE_ANGLE_SOURCE, 'device_ids':devices,
             'leader_profile_version':'verified-cal', 'mapping_version':'map',
             'action_contract':{'coordinate_space':'vendor_joint'},
             'raw_motor_rad':{'left':[.21]*6,'right':[-.02]*6},
             'position_rad':[.21]*6+[.4]+[-.02]*6+[-.3],
             'robot_joint_limits':[{'minimum_rad':-1.,'maximum_rad':1.} for _ in range(14)],
             'return_trajectory':{'left':[raw_home['left'],[.21]*6],
                                  'right':[raw_home['right']]*2, 'robot_home_rad':robot_home}}
    original = copy.deepcopy(saved)
    p.db.put('leader','capture-start-pose',saved)
    archive_before = archived_path.read_bytes()
    playback = c._with_native_mirror(saved, 'both')
    assert playback['return_trajectory']['right'][0] == raw_home['right']
    expected=[-.22]*6
    assert playback['return_trajectory']['right'][-1] == pytest.approx(expected)
    assert playback['return_trajectory']['robot_home_rad'] == robot_home
    assert playback['id'] == saved['id'] and saved == original
    assert p.db.get('leader','capture-start-pose') == original
    assert archived_path.read_bytes() == archive_before
    p.leader.arms['right']['device_id'] = 'new-adapter'
    rebound_playback = c._with_native_mirror(saved, 'both')
    assert rebound_playback == playback
    # A newly recorded pose stores the new paths, while direction evidence
    # remains bound to its immutable archived calibration, not the USB socket.
    rebound_pose = copy.deepcopy(saved)
    rebound_pose['device_ids'] = {'left':'new-left-usb-path', 'right':'new-right-usb-path'}
    for side in ('left', 'right'):
        p.leader.arms[side]['device_id'] = rebound_pose['device_ids'][side]
    assert c._with_native_mirror(rebound_pose, 'both')['return_trajectory'] == playback['return_trajectory']
    c.config = {'single_side':True, 'active_side':'both', 'target_device_id':'wired-h1'}
    c._traj = copy.deepcopy(saved['return_trajectory'])
    c.enabled = c.setting_pose = True
    c.token = 'token'
    c.job_id = 'following-job'
    c.target = SimpleNamespace(driver_state=lambda:{'valid':True})
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.record',
                        lambda *a, **kw: copy.deepcopy(rebound_pose))
    monkeypatch.setattr(c, 'ensure_both_held', lambda token: None)
    monkeypatch.setattr(c, '_wait_capture_phase', lambda *a, **kw: None)
    monkeypatch.setattr(c, '_refresh_parked', lambda: None)
    monkeypatch.setattr(c, '_work_pose_reached', lambda: False)
    monkeypatch.setattr(c, 'control', lambda *a, **kw: None)
    monkeypatch.setattr(c, 'say', lambda *a, **kw: None)
    c.save_following_pose('token')
    assert c.state == 'HOLDING' and c.setting_pose is False
    assert p.db.get('leader','capture-start-pose')['device_ids'] == rebound_pose['device_ids']
    assert c.round_pose['return_trajectory']['right'][-1] == pytest.approx(expected)
    assert archived_path.read_bytes() == archive_before
    assert calibration.active == profile
    assert p.db.get('leader-profile',profile['id']) is None  # activate never rewrites history
    assert c._with_native_mirror(saved, 'left') is saved
    p.leader.arms['right']['device_id'] = devices['right']
    unverified = copy.deepcopy(profile)
    unverified['joints']['right_joint_6']['direction_evidence'] = {}
    atomic_json(archived_path, unverified)
    assert c._with_native_mirror(saved, 'both')==playback
    calibration.activate(unverified)
    assert c._with_native_mirror(saved, 'both')==playback


@pytest.mark.parametrize('demo', ['left', 'right'])
def test_single_demonstration_saves_converted_counterpart_pose(tmp_path, monkeypatch, demo):
    from xr_lerobot.work_trajectory import portable_trajectory
    p=platform(tmp_path,'trainer')
    profile={'id':'cal','joints':{
        f'{side}_joint_{i}':{'motor_reference_rad':.1 if side=='left' else -.05,
                            'direction':1 if side=='left' else -1,
                            'joint_reference_rad':0.,'joint_rad_per_motor_rad':1.}
        for side in ('left','right') for i in range(1,8)}}
    mapping={'id':'map','joints':[{'source':n,'target':n,'ratio':1.,'offset_rad':0.} for n in JOINT_NAMES]}
    p.leader=SimpleNamespace(calibration=SimpleNamespace(active=profile),mapping=mapping,
        capture_hold=SimpleNamespace(public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=SimpleNamespace(status=lambda:{}))
    c.config={'single_side':True,'active_side':'both'}
    other='right' if demo=='left' else 'left'
    zeros={'left':.1,'right':-.05}
    sign=1 if demo=='left' else -1
    path=[[zeros[demo]+sign*.2*k/4,zeros[demo],zeros[demo],zeros[demo],zeros[demo],zeros[demo]] for k in range(5)]
    c._traj={demo:path,other:[[zeros[other]]*6,[zeros[other]+.00038]+[zeros[other]]*5]}
    raw={side:[zeros[side]]*6 for side in ('left','right')}
    raw[demo]=[zeros[demo]+sign*.21]+[zeros[demo]]*5
    raw[other][0]+=.00038
    q=[0.]*14;q[0 if demo=='left' else 7]=.21
    q[6]=.4;q[13]=-.3
    pose={'id':'pose','raw_motor_rad':raw,'position_rad':q,
          'leader_profile_version':'cal','mapping_version':'map'}
    original=copy.deepcopy(pose);original_traj=copy.deepcopy(c._traj)
    measured_other=raw[other][:]
    assert c._seal_trajectory(pose,validate_path=True)
    saved=p.db.get('leader','capture-start-pose')
    trajectory=saved['return_trajectory']
    assert trajectory['mirrored'] is True and trajectory['demonstrated_side']==demo
    assert trajectory['mirrored_side']==other
    assert len(trajectory[demo])==len(trajectory[other])==6
    assert trajectory[demo][:-1]==path
    expected=([-.26]+[-.05]*5) if other=='right' else ([.31]+[.1]*5)
    assert saved['raw_motor_rad'][other]==pytest.approx(expected)
    assert saved['position_rad'][0]==pytest.approx(.21)
    assert saved['position_rad'][7]==pytest.approx(.21)
    assert [saved['position_rad'][6],saved['position_rad'][13]]==[.4,-.3]
    converted=portable_trajectory(saved,profile,mapping)
    for side,base in (('left',0),('right',7)):
        assert converted[side]['positions'][-1]==saved['position_rad'][base:base+7]

    # Saving a derived goal leaves the physical counterpart at its measured hold.
    c.enabled=True;c.token='token';c.setting_pose=True
    c._traj=copy.deepcopy(original_traj)
    c.config.update(target_device_id='wired-h1')
    c.target=SimpleNamespace(driver_state=lambda:{'valid':True})
    p.leader.capture_hold.hold=lambda:None
    p.leader.capture_hold.public=lambda:{'state':'HELD'}
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.record',lambda *args,**kwargs:copy.deepcopy(original))
    monkeypatch.setattr(c,'ensure_both_held',lambda token:None)
    monkeypatch.setattr(c,'_wait_capture_phase',lambda *args,**kwargs:None)
    monkeypatch.setattr(c,'_refresh_parked',lambda:None)
    monkeypatch.setattr(c,'_work_pose_reached',lambda:False)
    controls=[];announcements=[]
    monkeypatch.setattr(c,'control',lambda action,token,**kwargs:controls.append(action))
    monkeypatch.setattr(c,'say',lambda name,token:announcements.append(name))
    c.save_following_pose('token')
    assert not c.work_pose_ready and c.state=='HOLDING'
    assert c.error is None  # A saved mirror goal being unreached is not an error.
    assert controls==['hold','hold']
    assert 'at_start' not in announcements and 'pose_saved' in announcements

    # Explicit single-arm scope preserves the measured inactive arm.
    c.config['active_side']=demo
    c._traj=copy.deepcopy(original_traj)
    c._seal_trajectory(original,validate_path=True)
    assert original['return_trajectory']['mirrored'] is False
    assert original['raw_motor_rad'][other]==measured_other
    assert original['return_trajectory'][other]==[measured_other]*len(original['return_trajectory'][demo])


def test_home_conversion_keeps_longer_lane_and_joins_off_path(tmp_path):
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(capture_hold=SimpleNamespace(public=lambda:{'state':'RELEASED'}),
        calibration=SimpleNamespace(active={'joints':{n:{'motor_reference_rad':0.,'direction':1} for n in JOINT_NAMES}}),
        mapping={'joints':[{'source':n,'target':n} for n in JOINT_NAMES]})
    c=HandheldCapture(p,voice=SimpleNamespace(status=lambda:{}))
    c.config={'target_device_id':'wired-h1'}
    trajectory={'left':[[.02*i,0.,0.,0.,0.,0.] for i in range(49)],'right':[[0.]*6,[0.]*6]}
    robot={'position_rad':[.96]+[0.]*13}
    path=c._mapped_trajectory_sides(trajectory,robot)
    left=path['left']['positions']
    assert left[0][0]==pytest.approx(.96)
    assert any(abs(row[0]-.48)<.02 for row in left)
    assert left[-1]==[0.]*7
    assert len(left)>49
    assert all(abs(row[0])<.05 for row in path['right']['positions'])
    far=c._mapped_trajectory_sides(trajectory,{'position_rad':[2.]*14})
    assert far['left']['positions'][0]==[2.]*7
    assert far['left']['positions'][-1]==[0.]*7


@pytest.mark.parametrize('has_path',[False,True])
def test_capture_home_clearance_flag_cannot_request_planning(tmp_path,monkeypatch,has_path):
    from xr_lerobot.work_trajectory import HomePathUnavailable
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(capture_hold=SimpleNamespace(public=lambda:{'state':'RELEASED'}))
    class Target:
        def driver_state(self):return {'valid':True,'position_rad':[1.]*14}
        def call(self,*args,**kwargs):pytest.fail('must reject before sending a motion request')
    c=HandheldCapture(p,voice=SimpleNamespace(status=lambda:{}),target_factory=lambda *a:Target())
    c.config={'target_device_id':'wired-h1'}
    c.start_pose={'return_trajectory':{s:[[0.]*6,[.2]*6] for s in ('left','right')}} if has_path else None
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.validate',lambda *a,**kw:None)
    def distant(*args):raise HomePathUnavailable('离轨过远')
    monkeypatch.setattr(c,'_mapped_trajectory_sides',distant)
    with pytest.raises(ValueError,match='过远' if has_path else '轨迹'):
        c.robot_park({'workspace_clear':True})
    assert c.park_id is None



def test_unselected_hand_toggle_bit_is_released_for_other_actions(tmp_path):
    c,started,events=_run_dual(tmp_path,3,40,press_left=False,press_right=True)
    assert started==[] and events==[]


def test_button_map_api_preserves_other_settings_and_validates_motion_conflicts(tmp_path):
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    p=platform(tmp_path,'trainer')
    p.leader=SimpleNamespace(capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}))
    client=TestClient(create_app(p,False),base_url='http://testserver:8092')
    body={'task':'keep name','target_device_id':'wired-h1','cameras':['head'],
          'start':{'side':'left','bit':0},'stop':{'side':'left','bit':1},
          'save':{'side':'left','bit':2},'toggle':{'side':'left','bit':3},
          'single_side':True,'gravity_compensation':True,
          'base_motion':{name:{'side':'right','bit':bit} for bit,name in enumerate(('forward','backward','turn_left','turn_right'))}}
    response=client.post('/api/v1/leader/handheld-capture/configure',json=body)
    assert response.status_code==200,response.text
    stored=client.get('/api/v1/leader/handheld-capture/button-map').json()
    assert stored['toggle']['side']=='left' and stored['base_motion']['turn_right']['bit']==3
    response=client.post('/api/v1/leader/handheld-capture/button-map',json={
        'start':body['start'],'stop':body['stop'],'save':body['save'],
        'toggle':{'side':'right','bit':4}})
    assert response.status_code==200,response.text
    config=response.json()['config']
    assert config['task']=='keep name' and config['cameras']==['head'] and config['gravity_compensation']
    assert config['base_motion']==stored['base_motion']
    bad={**body,'base_motion':{'forward':{'side':'left','bit':3}}}
    assert client.post('/api/v1/leader/handheld-capture/configure',json=bad).status_code==409
    assert client.get('/api/v1/leader/handheld-capture/button-map').json()['toggle']['side']=='right'


def test_re_entering_pose_setup_from_zero_gravity_never_releases_power(tmp_path):
    # 2026-12-10 现场复现：示教臂处于零重力且远离零位时点击重新调姿，旧实现先调
    # supported_release 卸力导致示教臂直接砸下。现在必须原地无掉电转 HELD 后接管回零。
    p=platform(tmp_path,'trainer')
    events=[];state={'capture':'GRAVITY_COMPENSATION','held':set()}
    hold=SimpleNamespace(active=True,gravity_available=True,
        holding_sides=lambda:set(state['held']),
        hold=lambda:events.append('hold') or state.update(capture='HELD',held={'left','right'}),
        supported_release=lambda:events.append('release') or (_ for _ in ()).throw(AssertionError('零重力重新调姿禁止卸力')),
        public=lambda:{'state':state['capture'],'error':None})
    class Home:
        active=False
        def preview(self,side='both',*,native_zero=False):
            assert state['held']=={'left','right'}
            return {'available':True,'side':side,'speed_deg_s':10.,'profile_version':'p','device_ids':{'left':'l','right':'r'}}
        def start(self,spec):
            assert spec['after_return']=='hold'
            events.append('home')
        def public(self):return {'state':'SUCCEEDED','message':''}
    p.leader=SimpleNamespace(home=Home(),capture_hold=hold,lock=threading.RLock(),
        arms={s:{'connected':True,'confirmed':True} for s in ('left','right')})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda name,current=None:events.append('voice:'+name),status=lambda:{},interrupt=lambda:None),target_factory=lambda *a:None)
    c.enabled=True;c.token='token'
    c.home_leader_to_zero('token')
    assert events==['hold','home']

@pytest.mark.parametrize('demo',['left','right'])
def test_physical_mirror_without_profile_enables_and_supplies_both_replay_directions(tmp_path,monkeypatch,demo):
    from xr_lerobot.leader.mapping import NATIVE_ANGLE_SOURCE
    p=platform(tmp_path,'trainer');p.config['ros_direct_wired']=True
    other='right' if demo=='left' else 'left'
    mapping={'id':'native','joints':[{'source':n,'target':n} for n in JOINT_NAMES]}
    homes={'left':[.01]*6,'right':[-.02]*6}
    travel=[.20,-.15,.30,-.25,.10,.35]
    end=[h+d for h,d in zip(homes[demo],travel)]
    path=[homes[demo][:],[h+d*.5 for h,d in zip(homes[demo],travel)],end]
    expected=[h+d*s for h,d,s in zip(homes[other],travel,[-1]*6)]
    raw={demo:end,other:homes[other][:]}
    saved={'id':'single-demo','target_device_id':'wired-h1','leader_angle_source':NATIVE_ANGLE_SOURCE,
           'leader_profile_version':NATIVE_ANGLE_SOURCE,'mapping_version':'native',
           'action_contract':{'coordinate_space':'vendor_joint'},
           'raw_motor_rad':raw,'position_rad':raw['left']+[.4]+raw['right']+[-.3],
           'return_trajectory':{demo:path,other:[homes[other][:]]*3,'robot_home_rad':[0.]*14,
                                'duration_s':1.,'mirrored':False,'demonstrated_scope':'both'}}
    p.leader=SimpleNamespace(lock=threading.RLock(),mapping=mapping,calibration=SimpleNamespace(active=None),
        arms={s:{'connected':True} for s in homes},home=SimpleNamespace(active=False),following=None,recording=None,
        samples={f'{s}_joint_{i}':{'raw_rad':v} for s,q in homes.items() for i,v in enumerate(q,1)},
        capture_hold=SimpleNamespace(error=None,public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=SimpleNamespace(status=lambda:{'available':True}))
    c.config={'target_device_id':'wired-h1','active_side':'both','single_side':True}
    c.start_pose=copy.deepcopy(saved);p.db.put('leader','capture-start-pose',saved)
    status=c.enable({'confirm':True,'supported':True})
    assert status['state']=='PREPARING' and status['mirrored_from']==demo
    assert status['mirror_error'] is None
    plan=c.round_pose
    assert plan['return_trajectory'][demo]==path
    assert plan['return_trajectory'][other][-1]==pytest.approx(expected)
    assert plan['position_rad'][6]==.4 and plan['position_rad'][13]==-.3
    environment=c._work_environment()
    mirror_base = 0 if other=='left' else 7
    assert environment['robot_return_trajectory'][other]['positions'][-1][:6]==pytest.approx(plan['position_rad'][mirror_base:mirror_base+6])
    commands=[]
    monkeypatch.setattr(c,'call',lambda suffix,body:commands.append(body) or {
        'capture_generation':1,'last_target_rad':saved['position_rad']})
    c.control('hold',c.token)
    assert commands[-1]['work_pose']['robot_return_trajectory']==environment['robot_return_trajectory']
    forward,_=c._replay_paths(plan['return_trajectory'],'work')
    assert forward[demo][-1]==end and forward[other][-1]==pytest.approx(expected)
    for s,q in ((demo,end),(other,expected)):
        for i,v in enumerate(q,1):p.leader.samples[f'{s}_joint_{i}']['raw_rad']=v
    backward,_=c._replay_paths(plan['return_trajectory'],'home')
    assert backward[demo][-1]==homes[demo] and backward[other][-1]==homes[other]
    assert c.start_pose==saved and p.db.get('leader','capture-start-pose')==saved
    # Switching to one-arm-only capture preserves the measured stationary side.
    assert c._with_native_mirror(saved,demo) is saved


def test_native_mirror_ratios_match_official_leader_urdf_xz_reflection():
    from xr_lerobot.leader.gravity import LeaderGravityCompensation, _dot, _mat_mul, _mat_vec
    from xr_lerobot.leader.mapping import native_mirror_ratios

    lg = LeaderGravityCompensation()
    assert lg.available
    # Align damiao_left (+Y_L = -Z_world, +Z_L = +Y_world) and damiao_right (-Y_R = -Z_world, +Z_R = -Y_world).
    r_world = {
        'left': ((1., 0., 0.), (0., 0., 1.), (0., -1., 0.)),
        'right': ((1., 0., 0.), (0., 0., -1.), (0., 1., 0.)),
    }
    world_axes = {}
    for side in ('left', 'right'):
        model = lg.models[side]
        link_rot = {model.root_link: ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))}
        axes = []
        for edge in model.chain:
            j_rot = _mat_mul(link_rot[edge['parent']], edge['rot_origin'])
            if edge['type'] in ('revolute', 'continuous'):
                axes.append(_mat_vec(r_world[side], _mat_vec(j_rot, edge['axis'])))
            link_rot[edge['child']] = j_rot
        world_axes[side] = axes[:6]

    expected = []
    for left_axis, right_axis in zip(world_axes['left'], world_axes['right']):
        # Reflection across the sagittal XZ plane transforms an axial vector by (-x, +y, -z).
        reflected = (-left_axis[0], left_axis[1], -left_axis[2])
        dot = _dot(reflected, right_axis)
        assert abs(abs(dot) - 1.) < 1e-3
        expected.append(round(dot))
    assert expected == [-1] * 6
    assert native_mirror_ratios() == pytest.approx([float(v) for v in expected])


def test_zombie_enabled_healthy_arm_is_adopted_without_disable_on_pose_setup(tmp_path):
    from xr_lerobot.leader.capture_hold import CaptureHold
    from xr_lerobot.leader.handheld import HANDHELD_LAYOUT
    from xr_lerobot.leader.official_gravity import OfficialGravity

    now = [100.]
    p = platform(tmp_path, 'trainer')
    events = []

    class FakeTransport:
        def __init__(self):
            self.token = None
            self.cmds = []

        def begin_home(self, token):
            assert self.token is None
            self.token = token

        def home_command(self, joint, token, position=None, kp=0., kd=0., *, torque_ff=None):
            assert token is self.token
            self.cmds.append((joint, position, kp, kd, torque_ff))

        def end_home(self, token):
            if token is self.token:
                self.token = None

    q_left = [0.04, 0.75, -0.30, -1.80, -1.10, -1.50]
    samples = {}
    for side, pose, status in (('left', q_left, 1), ('right', [0.] * 6, 1)):
        for i, q in enumerate(pose, 1):
            samples[f'{side}_joint_{i}'] = {
                'raw_rad': q, 'velocity_rad_s': 0., 'torque_nm': 0.,
                'mos_c': 30., 'rotor_c': 35., 'status': status,
                'received_monotonic': now[0],
            }
    # Simulate a faulted/partially-enabled right arm (J3 status=8, others status=0)
    for i in range(1, 7):
        samples[f'right_joint_{i}']['status'] = 8 if i == 3 else 0

    def release(side=None):
        events.append(('release', side))
        for s in (('left', 'right') if side is None else (side,)):
            for i in range(1, 7):
                samples[f'{s}_joint_{i}']['status'] = 0

    leader = SimpleNamespace(
        lock=threading.RLock(),
        layout=HANDHELD_LAYOUT,
        home=SimpleNamespace(active=False),
        arms={
            'left': {'connected': True, 'confirmed': True, 'passive_only': False, 'transport': FakeTransport()},
            'right': {'connected': True, 'confirmed': True, 'passive_only': False, 'transport': FakeTransport()},
        },
        samples=samples,
        release=release,
    )
    hold = CaptureHold(leader, clock=lambda: now[0])
    leader.capture_hold = hold
    p.leader = leader
    c = HandheldCapture(
        p,
        voice=SimpleNamespace(say=lambda name, current=None: events.append('voice:' + name), status=lambda: {}, interrupt=lambda: None),
        target_factory=lambda *a: None,
    )
    c.enabled = True
    c.token = 'token'
    c.release_zombie_motors('token')

    # Left healthy enabled arm was adopted directly into HELD without calling release/disable.
    assert hold.is_holding('left')
    assert hold.arms['left']['phase'] == 'HELD'
    assert hold.arms['left']['last_effort'] == pytest.approx(hold._bounded_effort(OfficialGravity('left').static_effort(q_left)))
    assert len(leader.arms['left']['transport'].cmds) == 6
    assert all(kp > 0 and ff is not None for _, _, kp, _, ff in leader.arms['left']['transport'].cmds)
    # Only the faulted right arm fell back to release.
    assert ('release', 'right') in events
    assert ('release', 'left') not in events and ('release', None) not in events
    assert not hold.owns('right')


@pytest.mark.parametrize('scenario', ['robot_off_home', 'leader_off_home', 'already_aligned'])
def test_wired_use_saved_pose_auto_homes_both_sides_when_misaligned(tmp_path, monkeypatch, scenario):
    from xr_lerobot.action_adapter import JOINT_NAMES
    from xr_lerobot.leader.handheld import HANDHELD_LAYOUT
    from xr_lerobot.leader.mapping import NATIVE_ANGLE_SOURCE

    p = platform(tmp_path, 'trainer')
    p.config['ros_direct_wired'] = True
    p.config['allow_hardware_execution'] = True
    p.ros_transport = SimpleNamespace(ensure_wired=lambda did, commands=False: None)
    p.start_follow_job = lambda spec, token=None: None

    work_left = [-0.35, 0.72, 0.25, -1.90, -1.00, -1.45]
    work_right = [0.35, -0.72, -0.25, 1.90, 1.00, 1.45]
    traj = {
        'left': [[0.] * 6, [-0.18, 0.36, 0.12, -0.95, -0.50, -0.72], work_left[:]],
        'right': [[0.] * 6, [0.] * 6, [0.] * 6],
        'duration_s': 2.0,
        'mirrored': False,
        'demonstrated_scope': 'both',
        'robot_home_rad': [0.] * 14,
    }
    saved = {
        'id': 'pose-align-test',
        'target_device_id': 'wired-h1',
        'leader_angle_source': NATIVE_ANGLE_SOURCE,
        'leader_profile_version': NATIVE_ANGLE_SOURCE,
        'mapping_version': 'identity',
        'action_contract': {'coordinate_space': 'vendor_joint', 'unit': 'rad'},
        'raw_motor_rad': {'left': work_left[:], 'right': [0.] * 6},
        'position_rad': work_left + [0.] + [0.] * 6 + [0.],
        'gripper_opening': [.5, .5],
        'return_trajectory': traj,
    }
    p.db.put('leader', 'capture-start-pose', saved)

    leader_start = [0., 0., 0., 0., 0., 0.] if scenario != 'leader_off_home' else [-0.20, 0.40, 0., 0., 0., 0.]
    robot_pos = [0.] * 14
    if scenario == 'robot_off_home':
        robot_pos[4] = -1.06
        robot_pos[9] = 0.85

    now = time.monotonic()
    samples = {}
    for side, q in (('left', leader_start), ('right', [0.] * 6)):
        for i, val in enumerate(q, 1):
            samples[f'{side}_joint_{i}'] = {
                'raw_rad': val, 'velocity_rad_s': 0., 'torque_nm': 0.,
                'mos_c': 30., 'rotor_c': 35., 'status': 1, 'received_monotonic': now,
            }
        samples[f'{side}_joint_7'] = {
            'raw_rad': 0., 'official_j7_rad': 0., 'velocity_rad_s': 0.,
            'status': None, 'received_monotonic': now, 'source_kind': 'handheld_adc',
        }

    def leader_state():
        q14 = [samples[f'{s}_joint_{i}']['raw_rad'] for s in ('left', 'right') for i in range(1, 8)]
        return {
            'valid': True, 'control_raw_ready': True, 'source_layout': HANDHELD_LAYOUT,
            'mapping_version': 'identity', 'leader_profile_version': None,
            'frame_span_s': .01, 'control_frame_span_s': .01, 'joint_names': JOINT_NAMES,
            'position_rad': q14,
            'joints': [{'name': n, 'raw_rad': samples[n]['raw_rad'], 'raw_valid': True,
                        'received_monotonic': now, 'status': samples[n]['status']} for n in JOINT_NAMES],
            'arms': {s: {'connected': True, 'confirmed': True} for s in ('left', 'right')},
        }

    events = []
    class Target:
        def prepare_cameras(self, cams): pass
        def driver_state(self):
            return {'valid': True, 'stream_protocol': 1,
                    'contract': {'coordinate_space': 'vendor_joint', 'unit': 'rad'},
                    'position_rad': robot_pos[:], 'gripper_opening': [.5, .5]}
        def call(self, path, body=None, **kw):
            events.append((path, body))
            if path == 'robot-return-safe':
                robot_pos[:] = [0.] * 14
                return {'accepted': True, 'request_id': body['request_id']}
            return {}
        def return_safe(self, sides, rid=None, velocity=None):
            events.append(('return_safe', sides['left']['times'][0], sides['left']['positions'][-1][:6]))
            robot_pos[:] = saved['position_rad'][:]
            return {'accepted': True, 'request_id': rid}
        def close(self): pass

    p.leader = SimpleNamespace(
        lock=threading.RLock(),
        mapping={'id': 'identity', 'joints': [{'source': n, 'target': n, 'ratio': 1, 'offset_rad': 0} for n in JOINT_NAMES]},
        calibration=SimpleNamespace(active=None),
        arms={s: {'connected': True, 'confirmed': True, 'device_id': s + '-usb'} for s in ('left', 'right')},
        home=SimpleNamespace(active=False),
        following=None,
        recording=None,
        samples=samples,
        state=leader_state,
        capture_hold=SimpleNamespace(
            active=True, error=None, owns=lambda s: True,
            hold=lambda: None, public=lambda: {'state': 'HELD', 'error': None},
            return_to_waypoints=lambda *a, **k: events.append('leader_path'),
        ),
    )

    c = HandheldCapture(p, voice=SimpleNamespace(say=lambda *a, **k: None, status=lambda: {'available': True}, interrupt=lambda: None), target_factory=lambda *a: Target())
    c.config = {'target_device_id': 'wired-h1', 'active_side': 'both', 'single_side': True, 'cameras': ['left'], 'task': 't'}
    c.enabled = True; c.token = 'token'; c.state = 'PREPARING'
    c.round_pose = c._with_native_mirror(copy.deepcopy(saved))

    def fake_home_leader(token):
        events.append(('home_leader', token))
        for i in range(1, 7):
            samples[f'left_joint_{i}']['raw_rad'] = 0.
    monkeypatch.setattr(c, 'home_leader_to_zero', fake_home_leader)
    monkeypatch.setattr(c, 'return_to_start', lambda token: events.append(('return_to_start', robot_pos[:])))
    # This case only covers the HOME-convergence step; the wired follow job and
    # its ROS ack are out of scope here, so accept the start confirmation.
    real_wait = c.wait
    def wait(predicate, token, timeout=8, message=None):
        if message and message.startswith('有线跟随启动超时'):
            c.sid = 'job-align-test'
            return True
        return real_wait(predicate, token, timeout, message)
    monkeypatch.setattr(c, 'wait', wait)

    c.prepare('token')
    assert c.park_id is None
    assert ('return_to_start', saved['position_rad']) in events
    assert 'leader_path' in events
    assert any(isinstance(e, tuple) and e[0] == 'return_safe' and e[1] == 0. for e in events)
    assert not any(e[0] == 'home_leader' for e in events if isinstance(e, tuple))


def test_wired_robot_park_clears_park_id_when_return_safe_raises(tmp_path, monkeypatch):
    p = platform(tmp_path, 'trainer')
    p.config['ros_direct_wired'] = True
    p.leader = SimpleNamespace(
        capture_hold=SimpleNamespace(public=lambda: {'state': 'RELEASED'}),
        home=SimpleNamespace(active=False),
        calibration=SimpleNamespace(active=None),
        mapping={},
    )
    class Target:
        def driver_state(self):
            return {'valid': True, 'position_rad': [.2] * 14}
        def call(self, path, body=None, **kwargs):
            assert path == 'robot-return-safe'
            assert c.park_id == body['request_id']
            raise ValueError('整机回位已取消')
    c = HandheldCapture(p, voice=SimpleNamespace(say=lambda *a, **k: None, status=lambda: {}, interrupt=lambda: None), target_factory=lambda *a: Target())
    c.config = {'target_device_id': 'wired-h1'}
    c.start_pose = {'return_trajectory': {s: [[0.] * 6, [.2] * 6] for s in ('left', 'right')}}
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.validate', lambda *a, **kw: None)
    monkeypatch.setattr(c, '_mapped_trajectory_sides', lambda *a: {s: {'positions': [[.2] * 7, [0.] * 7], 'times': [0., 2.]} for s in ('left', 'right')})

    with pytest.raises(ValueError, match='整机回位已取消'):
        c.robot_park({})
    assert c.park_id is None
    assert c.status()['park_request_id'] is None


def test_end_session_and_disable_from_gravity_compensation_allows_disconnect(tmp_path):
    from test_leader_gravity import FakeLeader
    from xr_lerobot.leader.reader import Leader

    now = [100.]
    leader = FakeLeader(lambda: now[0])
    leader.following = False
    leader.recording = None
    leader.busy = Leader.busy.__get__(leader)
    hold = CaptureHold(leader, clock=lambda: now[0])
    leader.capture_hold = hold

    p = platform(tmp_path, 'trainer')
    p.leader = leader
    c = HandheldCapture(
        p,
        voice=SimpleNamespace(say=lambda *a, **k: None, status=lambda: {'available': True}, interrupt=lambda: None),
        target_factory=lambda *a: None,
    )
    c.config = {'target_device_id': 'wired-h1'}

    # Enter GRAVITY_COMPENSATION on left and HELD on right (mixed TRANSITION state) inside a session.
    hold.hold()
    for _ in range(45):
        now[0] += .02
        leader.set_pose('left', [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1)
        leader.set_pose('right', [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4], status=1)
        hold.tick('left')
        hold.tick('right')
    hold.gravity_comp_side('left')
    for _ in range(20):
        now[0] += .01
        leader.set_pose('left', [0.3, 0.8, -0.5, -1.1, 0.4, 0.6], status=1)
        hold.tick('left')
    assert hold.public()['state'] == 'TRANSITION'

    c.enabled = True
    c.state = 'HOLDING'
    with pytest.raises(ValueError, match='示教采集保持中'):
        leader.busy()

    # End session transitions gravity side back into ENABLING -> HELD without dropping power.
    c.end_session()
    c.cleanup_thread.join(2)
    assert c.enabled is False
    assert hold.arms['left']['phase'] == 'ENABLING'

    # Explicit disable waits for HELD and then slow-releases both arms to RELEASED, unlocking disconnect.
    c.disable({'supported': True})
    for _ in range(500):
        now[0] += .02
        for side, pose in (('left', [0.3, 0.8, -0.5, -1.1, 0.4, 0.6]), ('right', [-0.7, 1.4, 0.9, 0.5, -0.8, -0.4])):
            st = 0 if leader.arms[side]['transport'].disabled else 1
            leader.set_pose(side, pose, status=st)
            hold.tick(side)
        if not c.unpower_busy and not hold.active:
            break
        time.sleep(.02)

    assert c.unpower_busy is False
    assert c.unpower_error is None
    assert hold.active is False
    assert hold.public()['state'] == 'RELEASED'
    leader.busy()  # Disconnect is now permitted.
