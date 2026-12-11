import copy
import math
import threading
import time
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from xr_lerobot.app import create_app
from xr_lerobot.core import Platform
from xr_lerobot.leader.native import Core
from xr_lerobot.leader.transport import SerialTransport
from xr_lerobot.leader.homing import Homing
from xr_lerobot.leader.calibration import NAMES
from xr_lerobot.leader.handheld import HANDHELD_LAYOUT


class Transport:
    def __init__(self,side,leader,clock):self.side=side;self.leader=leader;self.clock=clock;self.calls=[];self.token=None;self.release_works=True;self.enable_works=True;self.follows=True
    def begin_home(self,token):
        self.confirmed=True;self.handheld_enabled=True
        SerialTransport.begin_home(self,token);self.token=token
    def home_command(self,i,token,position=None,kp=0,kd=0):
        assert i<=6 and token is self.token
        self.calls.append(('enable' if position is None else 'position',i,position,kp,kd))
        j=self.leader.samples[f'{self.side}_joint_{i}']
        if position is None:
            if self.enable_works:j['status']=1
        elif self.follows and kp>0:j['raw_rad']=position
    def disable(self,i):
        assert i<=6;self.calls.append(('disable',i))
        if self.release_works:self.leader.samples[f'{self.side}_joint_{i}']['status']=0
    def gravity_command(self,i,token,kd=0.,torque_ff=0.):
        assert i<=6 and token is self.token
        self.calls.append(('gravity',i,kd,torque_ff))
    def end_home(self,token):
        assert token is self.token
        self.token=None;self._home_token=None


@pytest.fixture
def controller(tmp_path):
    p=Platform(tmp_path,{'role':'trainer','name':'test','host':'127.0.0.1','port':8092,'min_free_bytes':0})
    clock=[10.]
    profile={'id':'saved-profile','source_layout':HANDHELD_LAYOUT,'devices':{'left':'left-usb','right':'right-usb'},
        'joints':{n:{'motor_reference_rad':.1,'direction':1,'joint_reference_rad':0,'joint_rad_per_motor_rad':1} for n in NAMES}}
    l=SimpleNamespace(mapping={'id':'identity','joints':[{'source':n,'target':n} for n in NAMES]},p=p,lock=threading.RLock(),layout=HANDHELD_LAYOUT,calibration=SimpleNamespace(active=profile),arms={},samples={})
    for s in ('left','right'):
        l.arms[s]={'device_id':s+'-usb','connected':True,'confirmed':True,'passive_only':False}
        l.arms[s]['transport']=Transport(s,l,clock)
        for i in range(1,7):l.samples[f'{s}_joint_{i}']=dict(raw_rad=0.,status=0,received_monotonic=clock[0],velocity_rad_s=0.,torque_nm=0.,mos_c=30,rotor_c=30)
    m=Homing(l,lambda:clock[0]);l.home=m
    from xr_lerobot.leader.reader import Leader
    l.capture_hold=SimpleNamespace(active=False,error=None,arms={})
    l.following=None;l.recording=None
    l.busy=lambda **kwargs:Leader.busy(l,**kwargs)
    return m,l,clock


def spec(m,side='both',speed=3):
    v=m.preview(side,speed);return {k:v[k] for k in ('side','speed_deg_s','profile_version','device_ids')}|{'confirm':True,'supported':True}


def test_fast_home_default_estimate_and_slew(controller):
    m,l,t=controller
    for j in l.calibration.active['joints'].values():j['motor_reference_rad']=math.pi/2
    fast=m.preview('left');slow=m.preview('left',5)
    assert fast['speed_deg_s']==10 and fast['estimated_s']==11 and slow['estimated_s']==20
    body=spec(m,'left',10);body.pop('speed_deg_s')
    assert m.start(body)['spec']['speed_deg_s']==10
    for _ in range(650):
        step(m,l,t)
        if not m.active:break
    assert m.public()['state']=='SUCCEEDED'
    positions=[c[2] for c in l.arms['left']['transport'].calls if c[0]=='position' and c[1]==1]
    assert all(abs(b-a)<=math.radians(10)*.02001 for a,b in zip(positions,positions[1:]))
    assert l.arms['right']['transport'].calls==[]


@pytest.mark.parametrize('speed',[0,10.01,20,True,float('nan')])
def test_fast_home_limit_rejects_without_tx(controller,speed):
    m,l,t=controller
    with pytest.raises(ValueError):m.preview('left',speed)
    body=spec(m,'left');body['speed_deg_s']=speed
    with pytest.raises(ValueError):m.start(body)
    assert not l.arms['left']['transport'].calls


def until_moving(m,l,t,side='left',limit=80):
    for _ in range(limit):
        if m.session['arms'][side]['phase']=='MOVING':return
        step(m,l,t)
    raise AssertionError(m.session['arms'][side]['phase'])


def step(m,l,t,n=1):
    for _ in range(n):
        t[0]+=.02
        for j in l.samples.values():j['received_monotonic']=t[0]
        for s in ('left','right'):m.tick(s,t[0])


def test_start_only_queues_no_tx_and_success_requires_disabled_feedback(controller):
    m,l,t=controller;s=m.start(spec(m),'same')
    assert s['state']=='RETURNING' and all(not a['transport'].calls for a in l.arms.values())
    assert m.start(spec(m),'same')['id']==s['id']
    for _ in range(250):
        step(m,l,t)
        if not m.active:break
    r=m.public();assert r['state']=='SUCCEEDED' and all(a['release_confirmed'] for a in r['arms'].values())
    for a in l.arms.values():
        assert sum(c[0]=='enable' for c in a['transport'].calls)==6
        assert any(c[0]=='disable' for c in a['transport'].calls)
        assert all(c[1]<=6 for c in a['transport'].calls)
    assert r['manual_j7'] is True


@pytest.mark.parametrize('change',['no_profile','disconnected','stale','enabled','torque','far','bad_layout'])
def test_invalid_preflight_sends_nothing(controller,change):
    m,l,t=controller
    if change=='no_profile':l.calibration.active=None
    elif change=='disconnected':l.arms['left']['connected']=False
    elif change=='stale':l.samples[NAMES[0]]['received_monotonic']-=1
    elif change=='enabled':l.samples[NAMES[0]]['status']=1
    elif change=='torque':l.samples[NAMES[4]]['torque_nm']=2
    elif change=='far':l.calibration.active['joints'][NAMES[0]]['motor_reference_rad']=4.
    else:l.layout='damiao-7-v1'
    assert not m.preview()['available']
    with pytest.raises(ValueError):m.start(spec(m))
    assert all(not a['transport'].calls for a in l.arms.values())


def test_home_accepts_new_port_but_rejects_pre_swap_preview(controller):
    m,l,_=controller
    before=spec(m,'left')
    l.arms['left']['device_id']='new-usb-port'
    assert m.preview('left')['available']
    with pytest.raises(ValueError,match='重新预览'):
        m.start(before)
    assert l.arms['left']['transport'].calls==[]
    assert m.start(spec(m,'left'))['device_ids']=={'left':'new-usb-port'}


@pytest.mark.parametrize('patch',[{'confirm':False},{'supported':False},{'profile_version':'old'},{'device_ids':{}},{'speed_deg_s':20},{'position_rad':[0]*6}])
def test_explicit_scope_and_frozen_reference_required(controller,patch):
    m,l,t=controller;b=spec(m);b.update(patch)
    with pytest.raises(ValueError):m.start(b)
    assert all(not a['transport'].calls for a in l.arms.values())


def test_stop_pending_never_enables_and_busy_prevents_second_session(controller):
    m,l,t=controller;s=m.start(spec(m))
    with pytest.raises(ValueError):m.start(spec(m))
    m.stop(s['id']);step(m,l,t)
    assert m.public()['state']=='CANCELLED'
    assert all(not a['transport'].calls for a in l.arms.values())


def test_stop_active_requests_disable_and_verifies_it(controller):
    m,l,t=controller;s=m.start(spec(m));step(m,l,t,4);m.stop(s['id']);step(m,l,t,3)
    assert m.public()['state']=='CANCELLED'
    assert all(a['release_confirmed'] for a in m.public()['arms'].values())


def test_disable_failure_is_never_reported_success(controller):
    m,l,t=controller;s=m.start(spec(m));step(m,l,t,4)
    l.arms['left']['transport'].release_works=False
    m.stop(s['id']);step(m,l,t,115)
    assert m.public()['state']=='FAILED' and not m.public()['arms']['left']['release_confirmed']


@pytest.mark.parametrize('change',['stale','torque','profile','position'])
def test_failure_during_motion_stops_both_sides(controller,change):
    m,l,t=controller;m.start(spec(m));until_moving(m,l,t);step(m,l,t,1)
    if change=='stale':l.samples[NAMES[0]]['received_monotonic']-=1
    elif change=='torque':l.samples[NAMES[0]]['torque_nm']=6
    elif change=='profile':l.calibration.active['id']='different'
    else:l.samples[NAMES[0]]['raw_rad']+=1.
    m.tick('left',t[0]);step(m,l,t,4)
    assert m.public()['state']=='FAILED'
    assert all(a['release_confirmed'] for a in m.public()['arms'].values())


def test_never_moves_opposite_arm_on_single_side_return(controller):
    m,l,t=controller;m.start(spec(m,'left'));step(m,l,t,250)
    assert m.public()['state']=='SUCCEEDED' and l.arms['right']['transport'].calls==[]


def test_slow_path_slew_and_lookahead_are_bounded(controller):
    m,l,t=controller;m.start(spec(m,'left'));step(m,l,t,150)
    positions=[c[2] for c in l.arms['left']['transport'].calls if c[0]=='position' and c[1]==1]
    assert all(abs(b-a)<=.05236*.02001+1e-8 for a,b in zip(positions,positions[1:]))


def test_restart_does_not_resume_motion(controller):
    m,l,t=controller;m.start(spec(m));new=Homing(l,lambda:t[0])
    assert new.public()['state']=='INTERRUPTED' and not new.active
    new.tick('left');assert l.arms['left']['transport'].calls==[]


def test_native_and_transport_never_allow_j7_or_without_lease():
    c=Core()
    for i in range(1,7):
        cid,p=c.home_payload(i);assert cid==i and p==b'\xff'*7+b'\xfc'
        cid,p=c.home_payload(i,.1,40 if i<=4 else 12,1 if i<=4 else .3);assert cid==i and len(p)==8
    for i in (0,7,8,True):
        with pytest.raises(ValueError):c.home_payload(i)
    for args in [(1,13,1,1),(1,0,41,1),(5,0,13,.3),(5,0,1,.4),(1,float('nan'),1,1)]:
        with pytest.raises(ValueError):c.home_payload(*args)
    class Serial:
        def __init__(self):self.frames=[]
        def write(self,data):self.frames.append(bytes(data));return len(data)
    t=SerialTransport.__new__(SerialTransport);t.core=c;t.confirmed=True;t.handheld_enabled=True;t.serial=Serial();t.tx_counts={}
    token=object()
    with pytest.raises(ValueError):t.home_command(1,token)
    assert t.serial.frames==[]
    t.begin_home(token);t.home_command(1,token)
    t.begin_home(token)  # Holding -> homing keeps the same exclusive lease.
    with pytest.raises(ValueError):t.begin_home(object())
    with pytest.raises(ValueError):t.begin_home(None)
    assert t._home_token is token and len(t.serial.frames)==1
    with pytest.raises(ValueError):t.home_command(7,token)
    with pytest.raises(ValueError):t.home_command(1,object())
    t.end_home(token)
    with pytest.raises(ValueError):t.home_command(1,token)
    assert len(t.serial.frames)==1


def test_collector_cannot_start_master_motion(tmp_path):
    p=Platform(tmp_path,{'role':'collector','name':'test','host':'127.0.0.1','port':8092,'min_free_bytes':0})
    with TestClient(create_app(p,False),base_url='http://test:8092') as c:
        assert c.post('/api/v1/leader/home',json={}).status_code==409
        assert c.get('/api/v1/leader/home/preview').status_code==200


def test_no_enable_ack_causes_stop_and_unload(controller):
    m,l,t=controller;l.arms['left']['transport'].enable_works=False
    m.start(spec(m));step(m,l,t,130)
    assert m.public()['state']=='FAILED' and all(a['release_confirmed'] for a in m.public()['arms'].values())


def test_stalled_motion_times_out_without_success(controller):
    m,l,t=controller;l.arms['left']['transport'].follows=False
    m.start(spec(m));step(m,l,t,850)
    assert m.public()['state']=='FAILED'


def test_drifting_position_cannot_cause_target_jump(controller):
    m,l,t=controller;m.start(spec(m,'left'));step(m,l,t,40)
    l.samples[NAMES[0]]['raw_rad']-=.2
    m.tick('left',t[0]);assert m.public()['state']=='RELEASING'
    step(m,l,t,3);assert m.public()['state']=='FAILED'


def test_owner_close_never_claims_confirmed_release(controller):
    m,l,t=controller;m.start(spec(m,'left'));step(m,l,t,4)
    m.transport_closed('left')
    assert m.public()['state']=='INTERRUPTED'
    assert not m.public()['arms']['left']['release_confirmed']


def test_partial_writer_failure_stops_without_enabling_opposite_side(controller):
    m,l,t=controller
    def fail(*args,**kwargs):raise OSError('fixture serial write failed')
    l.arms['left']['transport'].home_command=fail
    m.start(spec(m));step(m,l,t,4)
    assert m.public()['state']=='FAILED'
    assert not any(c[0]=='enable' for c in l.arms['right']['transport'].calls)


def test_fast_reader_never_sends_position_batches_faster_than_50hz(controller):
    m,l,t=controller;m.start(spec(m,'left'));m.tick('left',t[0])
    count=len(l.arms['left']['transport'].calls)
    for _ in range(10):t[0]+=.001;m.tick('left',t[0])
    assert len(l.arms['left']['transport'].calls)==count


def test_actual_reader_thread_is_the_only_homing_writer(tmp_path):
    from xr_lerobot.leader.reader import Leader
    from xr_lerobot.leader.handheld import REQUEST
    class OwnerTransport:
        def __init__(self,device,baud,core,confirmed):
            self.confirmed=True;self.q=[0.]*6;self.status=[0]*6;self.writers=[];self.token=None;self.tx_counts={};self.handheld_enabled=True
        def receive(self):
            frames=[]
            for i in range(6):
                pos=int((self.q[i]+12.5)/25*65535)
                payload=bytes([self.status[i]<<4|i+1,pos>>8,pos&255,0x7f,0xf7,0xff,30,30])
                frames.append((0x11+i,payload))
            return frames+[(8,bytes.fromhex('07d0000000000000'))]
        def query(self,i):pass
        def query_handheld(self):pass
        def begin_home(self,token):self.token=token
        def end_home(self,token):self.token=None
        def home_command(self,i,token,position=None,kp=0.,kd=0.):
            self.writers.append(threading.current_thread().name)
            if position is None:self.status[i-1]=1
            elif kp>0:self.q[i-1]=position
        def disable(self,i):self.writers.append(threading.current_thread().name);self.status[i-1]=0
        def close(self):pass
    p=Platform(tmp_path,{'role':'trainer','name':'test','host':'127.0.0.1','port':8092,'min_free_bytes':0,'leader_layout':HANDHELD_LAYOUT})
    l=Leader(p,OwnerTransport,Core)
    try:
        l.connect('left','usb',protocol_confirmed=True,query_only=True)
        end=time.monotonic()+3
        while time.monotonic()<end and not l.samples:time.sleep(.01)
        l.calibration.active={'id':'thread-profile','source_layout':HANDHELD_LAYOUT,'devices':{'left':'usb'},
            'joints':{n:{'motor_reference_rad':.01,'direction':1,'joint_reference_rad':0,'joint_rad_per_motor_rad':1} for n in NAMES}}
        l.home.start(spec(l.home,'left'))
        end=time.monotonic()+4
        while time.monotonic()<end and l.home.active:time.sleep(.01)
        assert l.home.public()['state']=='SUCCEEDED'
        assert set(l.arms['left']['transport'].writers)=={'leader-left'}
    finally:l.disconnect(closing=True)


def test_active_direction_observation_cannot_overlap_homing(controller):
    m,l,t=controller;l.alignment=SimpleNamespace(public=lambda:{'state':'OBSERVING'})
    assert not m.preview()['available']
    with pytest.raises(ValueError):m.start(spec(m))
    assert all(not a['transport'].calls for a in l.arms.values())


def test_completion_requires_full_reference_command_even_when_already_near_zero(controller):
    m,l,t=controller
    for n in NAMES:
        if n in l.samples:l.samples[n]['raw_rad']=.1-.02
    b=spec(m,'left');b['speed_deg_s']=1
    m.start(b);step(m,l,t,160)
    assert m.public()['state']=='SUCCEEDED'
    rows=m.public()['arms']['left']
    assert all(abs(q-z)<1e-6 for q,z in zip(rows['command_raw_rad'],rows['target_raw_rad']))


def test_manual_j7_reference_is_visible_but_not_an_actuated_target(controller):
    m,l,t=controller;l.handheld={'left':{'adc1_raw':0,'j7_input_rad':-2.}}
    l.calibration.active['joints']['left_joint_7'].update(motor_reference_rad=-.187,direction=-1)
    v=m.preview('left');hand=v['manual_inputs'][0]
    assert hand['current_adc1']==0 and hand['reference_adc1']==1813.
    assert hand['logical_rad']==pytest.approx(1.813) and hand['actuated'] is False
    assert all(not row['name'].endswith('_7') for row in v['rows'])


def test_startup_trajectory_accelerates_without_relaxing_feedback_guard(controller):
    m,l,t=controller
    for j in l.calibration.active['joints'].values():j['motor_reference_rad']=1.
    m.start(spec(m,'left',10));until_moving(m,l,t)
    previous=m.session['arms']['left']['command_raw_rad'][0]
    increments=[]
    for _ in range(55):
        step(m,l,t)
        command=m.session['arms']['left']['command_raw_rad'][0]
        increments.append(command-previous);previous=command
    assert 0<increments[0]<math.radians(10)*.02*.03
    assert increments[20]<increments[40]<increments[-1]
    assert increments[-1]==pytest.approx(math.radians(10)*.02)
    assert max(increments)<=math.radians(10)*.02001


def test_released_arm_is_caught_where_it_is_before_going_to_zero(controller):
    # 2026-12-09 用户现场：重新调姿时先卸力，臂在使能前下落，旧实现直接报
    # “反馈位置偏离允许跟踪范围”并再次卸力。现在先就地抓住再低速回零。
    m,l,t=controller
    for j in l.calibration.active['joints'].values():j['motor_reference_rad']=.6
    tr=l.arms['left']['transport'];original=tr.home_command
    def sagging(i,token,position=None,kp=0,kd=0):
        if position is not None and kp<(20. if i<=4 else 6.):
            l.samples[f'left_joint_{i}']['raw_rad']-=.03  # 伺服还没接管，臂继续下落
            return
        original(i,token,position,kp,kd)
    tr.home_command=sagging
    m.start(spec(m,'left',10))
    for _ in range(600):
        step(m,l,t)
        if not m.active:break
    state=m.public()
    assert state['state']=='SUCCEEDED',state.get('message')
    lane=state['arms']['left']
    assert all(abs(q-z)<1e-6 for q,z in zip(lane['command_raw_rad'],lane['target_raw_rad']))


def test_arm_that_cannot_be_held_stops_with_a_clear_message(controller):
    m,l,t=controller
    tr=l.arms['left']['transport'];original=tr.home_command
    def jamming(i,token,position=None,kp=0,kd=0):
        if position is not None:
            l.samples[f'left_joint_{i}']['raw_rad']-=.08  # 抓不住，持续下沉
            return
        original(i,token,position,kp,kd)
    tr.home_command=jamming
    m.start(spec(m,'left'))
    for _ in range(200):
        step(m,l,t)
        if not m.active:break
    state=m.public()
    assert state['state']=='FAILED' and '未能保持' in state['message']


def test_arm_already_held_goes_to_zero_without_dropping_power(controller):
    # 2026-12-09 用户要求：任意位置就近回零，不先卸力让它砸下来再重新使能。
    m,l,t=controller
    from xr_lerobot.leader.capture_hold import CaptureHold
    hold=CaptureHold(l,lambda:t[0]);l.capture_hold=hold
    tr=l.arms['left']['transport']
    for i in range(1,7):l.samples[f'left_joint_{i}']['status']=1
    hold.arms['left']={'phase':'HELD','target':[.6]*6,'token':object(),'leased':True,'began':t[0]-5}
    tr.begin_home(hold.arms['left']['token'])
    preview=m.preview('both',5)
    assert preview['available'],preview['blockers']
    assert preview['holding']==['left']
    calls_before=len(tr.calls)
    m.start(spec(m,'both',5))
    for _ in range(900):
        step(m,l,t)
        if not m.active:break
    state=m.public()
    assert state['state']=='SUCCEEDED',state.get('message')
    issued=tr.calls[calls_before:]
    assert not [c for c in issued if c[0]=='disable']       # 全程不卸力
    assert not [c for c in issued if c[0]=='enable']        # 也不再重新使能
    positions=[c[2] for c in issued if c[0]=='position' and c[1]==1]
    assert positions and all(abs(b-a)<=math.radians(5)*.02001 for a,b in zip(positions,positions[1:]))
    assert positions[-1]==pytest.approx(.1)   # 已记录的零位参考（profile=0.1）
    # 回零完成后保持通道原样交回，目标=零位。
    assert hold.is_holding('left') and hold.arms['left']['target']==pytest.approx([.1]*6)


def test_measured_overspeed_no_longer_aborts_return(controller):
    # 2026-10-27 用户要求：实测速度不作为软件否决（驱动器自身保护仍在），
    # 调姿/长按记录时手部移动天然会超20°/s，不得因此失败。
    m,l,t=controller;m.start(spec(m));step(m,l,t,3)
    l.samples['left_joint_5']['velocity_rad_s']=math.radians(-24.)
    m.tick('left',t[0])
    assert m.public().get('fault') is None and m.public()['state']=='RETURNING'
    l.samples['left_joint_5']['velocity_rad_s']=0.
    step(m,l,t,4)
    assert m.public()['state']=='RETURNING'


def test_fault_snapshot_identifies_axis_and_preserves_after_release(controller):
    m,l,t=controller;m.start(spec(m));until_moving(m,l,t);step(m,l,t,1)
    l.samples['left_joint_5']['torque_nm']=6.
    m.tick('left',t[0])
    snapshot=m.public()['fault']
    assert snapshot['joint']=='left_joint_5' and snapshot['phase']=='MOVING'
    assert snapshot['torque_nm']==6. and 'velocity_limit_deg_s' not in snapshot
    assert snapshot['velocity_deg_s']==0.
    assert 'left：J5' in m.public()['message']
    l.samples['left_joint_5']['torque_nm']=0.
    step(m,l,t,4)
    assert m.public()['state']=='FAILED' and m.public()['fault']==snapshot
    assert all(a['release_confirmed'] for a in m.public()['arms'].values())
    saved=m.p.db.get('leader-home',m.public()['id'])
    assert saved['fault']==snapshot and saved['state']=='FAILED'


def test_guard_sample_allows_hand_movement_speed_but_rejects_bad_data():
    now=100.
    base=dict(raw_rad=0.,status=0,received_monotonic=now,velocity_rad_s=math.radians(28.),torque_nm=0.,mos_c=30,rotor_c=30)
    Homing.guard_sample(base,now,initial=True,index=1)  # 手部移动速度不再被拒绝
    with pytest.raises(ValueError,match='回零参数'):Homing.guard_sample({**base,'velocity_rad_s':float('nan')},now,initial=True,index=1)
    with pytest.raises(ValueError,match='反馈过期'):Homing.guard_sample({**base,'received_monotonic':now-1},now,initial=True,index=1)


def test_temperature_no_longer_blocks_motion(controller):
    # 2026-10-27 用户要求：温度只作诊断，50°C不再软件否决（驱动器固件保护仍在）
    m,l,t=controller
    for j in l.samples.values():j['mos_c']=58;j['rotor_c']=55
    v=m.preview('both')
    assert v['available'],v['blockers']  # 高温不再出现在预检拦截里
    s=m.start(spec(m));step(m,l,t,30)
    assert m.public()['state'] in ('RETURNING','SUCCEEDED')


def test_pose_setup_homing_compensates_gravity_and_holds_in_place_on_fault(controller):
    # 2026-12-10 现场复现：抬起手臂(J2=0.66)回零时重力稳态差~0.06rad 不得触发
    # HOLDING(0.07)→MOVING(0.05)首拍卸力；且 after_return='hold' 遇故障就地保持不砸臂。
    from xr_lerobot.leader.capture_hold import CaptureHold
    m,l,t=controller
    hold=CaptureHold(l,lambda:t[0]);l.capture_hold=hold
    pose=[.04,.66,-.30,-2.04,-1.25,-1.75]
    for i,q in enumerate(pose,1):l.samples[f'left_joint_{i}']['raw_rad']=q
    for j in l.calibration.active['joints'].values():j['motor_reference_rad']=0.
    ff_seen=[]
    tr=l.arms['left']['transport']
    def lagging_with_ff(i,token,position=None,kp=0,kd=0,*,torque_ff=None):
        assert i<=6 and token is tr.token
        tr.calls.append(('enable' if position is None else 'position',i,position,kp,kd,torque_ff))
        j=l.samples[f'left_joint_{i}']
        if position is None:j['status']=1
        elif kp>0:
            ff_seen.append((i,torque_ff))
            # 模拟实机肩关节重力滞后 0.058rad（>0.05 旧门槛，<=0.07 HOLDING 门槛）
            j['raw_rad']=position-(.058 if i==2 and abs(position)>.08 else 0.)
    tr.home_command=lagging_with_ff
    body=spec(m,'both',10)|{'after_return':'hold'}
    m.start(body)
    for _ in range(1500):
        step(m,l,t)
        if not m.active:break
    assert m.public()['state']=='SUCCEEDED',m.public().get('message')
    assert any(i==2 and ff and abs(ff)>.5 for i,ff in ff_seen)
    assert not [c for c in tr.calls if c[0]=='disable']
    assert hold.public()['state']=='HELD'


def test_home_tracking_fault_returns_existing_leases_to_hold(controller):
    from xr_lerobot.leader.capture_hold import CaptureHold
    m,l,t=controller
    hold=CaptureHold(l,lambda:t[0]);l.capture_hold=hold
    for row in l.calibration.active['joints'].values():row['motor_reference_rad']=1.
    m.start(spec(m)|{'after_return':'hold'})
    until_moving(m,l,t)
    tr=l.arms['left']['transport'];calls_before=len(tr.calls)
    l.samples['left_joint_2']['raw_rad']+=.25
    m.tick('left',t[0]);step(m,l,t,3)
    assert m.public()['state']=='FAILED' and '未卸力' in m.public()['message']
    assert not [c for c in tr.calls[calls_before:] if c[0]=='disable']
    assert hold.public()['state']=='HELD'


def test_zero_gravity_to_home_preserves_real_busy_and_lease_contracts(controller):
    from xr_lerobot.leader.capture_hold import CaptureHold
    m,l,t=controller
    hold=CaptureHold(l,lambda:t[0]);l.capture_hold=hold
    for row in l.samples.values():row['raw_rad']=.6
    hold.gravity_comp()
    for _ in range(60):
        t[0]+=.02
        for row in l.samples.values():row['received_monotonic']=t[0]
        hold.tick('left');hold.tick('right')
    assert hold.public()['state']=='GRAVITY_COMPENSATION'
    tokens={side:arm['token'] for side,arm in hold.arms.items()}
    hold.hold()
    for _ in range(60):
        t[0]+=.02
        for row in l.samples.values():row['received_monotonic']=t[0]
        hold.tick('left');hold.tick('right')
    assert hold.public()['state']=='HELD'
    before={side:len(l.arms[side]['transport'].calls) for side in tokens}
    m.start(spec(m,'both',10)|{'after_return':'hold'})
    for _ in range(400):
        step(m,l,t)
        if not m.active:break
    assert m.public()['state']=='SUCCEEDED'
    assert hold.public()['state']=='HELD'
    for side,token in tokens.items():
        assert hold.arms[side]['token'] is token
        assert not [c for c in l.arms[side]['transport'].calls[before[side]:] if c[0] in ('disable','enable')]


@pytest.mark.parametrize('change',['following','recording','transition'])
def test_held_home_still_rejects_conflicting_owners(controller,change):
    from xr_lerobot.leader.capture_hold import CaptureHold
    m,l,t=controller
    hold=CaptureHold(l,lambda:t[0]);l.capture_hold=hold
    hold.hold();hold.tick('left');hold.tick('right')
    for _ in range(60):
        t[0]+=.02
        for row in l.samples.values():row['received_monotonic']=t[0]
        hold.tick('left');hold.tick('right')
    assert hold.public()['state']=='HELD'
    body=spec(m)
    if change=='transition':hold.arms['left']['phase']='ENABLING'
    else:setattr(l,change,'owner')
    with pytest.raises(ValueError):m.start(body)
    assert not m.active


@pytest.mark.parametrize('change',['torque','velocity','device','closing'])
def test_home_fault_does_not_report_unsafe_feedback_as_held(controller,change):
    from xr_lerobot.leader.capture_hold import CaptureHold
    m,l,t=controller
    hold=CaptureHold(l,lambda:t[0]);l.capture_hold=hold
    m.start(spec(m)|{'after_return':'hold'})
    until_moving(m,l,t)
    if change=='torque':l.samples['left_joint_2']['torque_nm']=20.
    elif change=='velocity':l.samples['left_joint_2']['velocity_rad_s']=float('nan')
    elif change=='device':l.arms['left']['device_id']='replaced'
    else:l.p.closing.set()
    m.tick('left',t[0])
    assert m.public()['state']=='RELEASING'
    assert not hold.active
    assert '已就地保持' not in m.public()['message']


def test_adopted_held_arm_preserves_holding_torque_without_dip(controller):
    from xr_lerobot.leader.capture_hold import CaptureHold
    from xr_lerobot.leader.official_gravity import OfficialGravity

    m, l, t = controller
    hold = CaptureHold(l, lambda: t[0])
    l.capture_hold = hold
    for j in l.calibration.active['joints'].values():
        j['motor_reference_rad'] = 0.
    held_target = [0.04, 0.72, -0.30, -1.80, -1.10, -1.50]
    actual_pose = [0.04, 0.66, -0.30, -1.80, -1.10, -1.50]  # 0.06 rad steady-state preload on J2
    for side in ('left', 'right'):
        pose = actual_pose if side == 'left' else [0.] * 6
        for i, q in enumerate(pose, 1):
            l.samples[f'{side}_joint_{i}'].update(raw_rad=q, status=1)
    token = object()
    l.arms['left']['transport'].begin_home(token)
    hold.adopt('left', token, held_target)
    token_r = object()
    l.arms['right']['transport'].begin_home(token_r)
    hold.adopt('right', token_r, [0.] * 6)

    tr = l.arms['left']['transport']
    captured = []
    def record_cmd(i, tok, position=None, kp=0., kd=0., *, torque_ff=None):
        assert tok is token
        captured.append(('enable' if position is None else 'position', i, position, kp, kd, torque_ff))
        if position is not None and kp > 0:
            l.samples[f'left_joint_{i}']['raw_rad'] = position - (.06 if i == 2 and abs(position) > .1 else 0.)
    tr.home_command = record_cmd

    m.start(spec(m, 'both', 10) | {'after_return': 'hold'})
    m.tick('left', t[0])
    first_j2 = [c for c in captured if c[0] == 'position' and c[1] == 2][0]
    # Must preserve the 0.72 holding target (NOT drop to raw_rad 0.66), full Kp=40, and continuous static gravity ff.
    assert first_j2[2] == pytest.approx(0.72)
    assert first_j2[3] == 40.
    assert first_j2[5] == pytest.approx(OfficialGravity('left').static_effort(held_target)[1], abs=0.15)
    assert not [c for c in captured if c[0] in ('disable', 'enable')]

    for _ in range(1000):
        step(m, l, t)
        if not m.active:
            break
    assert m.public()['state'] == 'SUCCEEDED', m.public().get('message')
    assert hold.is_holding('left') and hold.arms['left']['target'] == pytest.approx([0.] * 6)


def test_cold_enabled_homing_applies_full_static_gravity_immediately(controller):
    from xr_lerobot.leader.official_gravity import OfficialGravity

    m, l, t = controller
    pose = [0.04, 0.80, -0.30, -1.80, -1.10, -1.50]
    for i, q in enumerate(pose, 1):
        l.samples[f'left_joint_{i}']['raw_rad'] = q
    for j in l.calibration.active['joints'].values():
        j['motor_reference_rad'] = 0.
    tr = l.arms['left']['transport']
    captured = []
    def record_cmd(i, tok, position=None, kp=0., kd=0., *, torque_ff=None):
        assert tok is tr.token
        captured.append((position, kp, torque_ff))
        if position is None:
            l.samples[f'left_joint_{i}']['status'] = 1
    tr.home_command = record_cmd

    m.start(spec(m, 'left', 10))
    step(m, l, t, 2)  # tick 1: PENDING -> ENABLING; tick 2: ENABLING -> HOLDING with ramp=0.4
    pos_cmds = [c for c in captured if c[0] is not None and c[1] > 0]
    assert len(pos_cmds) >= 6
    expected_ff = OfficialGravity('left').static_effort(pose)
    # Even while Kp ramp starts at 0.4, torque_ff is immediately 100% of static gravity compensation.
    for (_, kp, ff), exp in zip(pos_cmds[:6], expected_ff):
        assert ff == pytest.approx(exp, abs=1e-6)
    assert pos_cmds[0][1] == pytest.approx(40. * 0.4)
