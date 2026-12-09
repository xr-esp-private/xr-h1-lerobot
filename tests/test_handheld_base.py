"""Deterministic USB/IPC/ROS doubles. Never connect to a real ROS domain."""
import copy
import importlib.util
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from xr_lerobot.handheld_buttons import HeldMotion, motion_config, unique_bindings
from xr_lerobot.handheld_base import HandheldBase

ROOT = Path(__file__).resolve().parents[1]


def wire():
    spec = importlib.util.spec_from_file_location('base_wire', ROOT/'tools/ros/wired_base.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def mapping():
    return motion_config({name: {'side': 'right', 'bit': bit, 'active_high': True}
                          for bit, name in enumerate(('forward','backward','turn_left','turn_right'))})


def frame(at, seq, *pressed):
    return {side: {'seq':seq, 'received_monotonic':at,
                   'buttons':[side=='right' and i in pressed for i in range(5)]}
            for side in ('left','right')}


def test_held_motion_needs_release_and_hold_and_stops_on_stale_input():
    state = HeldMotion();config = mapping()
    assert state.feed(config,frame(0.,0,0),0.) is None
    assert state.feed(config,frame(.4,1,0),.4) is None
    assert state.feed(config,frame(.5,2),.5) is None
    assert state.feed(config,frame(.6,3,0),.6) is None
    assert state.feed(config,frame(.8,4,0),.8) is None
    assert state.feed(config,frame(.91,5,0),.91)=='forward'
    assert state.feed(config,frame(.91,5,0),.93)=='forward'  # no new input; producer must not renew it
    assert state.feed(config,frame(.91,5,0),1.2) is None
    assert state.feed(config,frame(1.21,6,0),1.21) is None


def test_conflicting_or_changed_direction_requires_all_keys_released():
    state = HeldMotion();config = mapping()
    state.feed(config,frame(0.,0),0.)
    state.feed(config,frame(.1,1,0),.1)
    assert state.feed(config,frame(.41,2,0),.41)=='forward'
    assert state.feed(config,frame(.42,3,0,2),.42) is None
    assert state.feed(config,frame(.8,4,2),.8) is None
    state.feed(config,frame(.9,5),.9)
    state.feed(config,frame(1.,6,2),1.)
    assert state.feed(config,frame(1.31,7,2),1.31)=='turn_left'
    assert state.feed(config,frame(1.32,8,3),1.32) is None


def test_button_reservation_is_per_side_and_motion_keys_must_be_unique():
    buttons={name:{'side':'left','bit':i} for i,name in enumerate(('start','stop','save'))}
    toggle={'side':'left','bit':3}
    unique_bindings(buttons,toggle,mapping())  # right bit 3 is free
    with pytest.raises(ValueError,match='相同'):
        unique_bindings(buttons,{'side':'right','bit':3},mapping())
    with pytest.raises(ValueError,match='相同'):
        unique_bindings(buttons,toggle,motion_config({'forward':{'side':'left','bit':0}}))


def capture_double():
    calls=[]
    class ROS:
        def ensure_base(self,*a,**kw):return 7
        def base_generation(self):return 7
        def wired_exchange(self,operation,body,**kw):calls.append((operation,body,kw));return {'ok':True}
    p=SimpleNamespace(config={'allow_hardware_execution':True},closing=threading.Event(),ros_transport=ROS())
    c=SimpleNamespace(p=p,lock=threading.RLock(),enabled=False,state='DISABLED',switching=False,
        worker_busy=False,linked_test=None,sid='arms',token='round',shutdown=threading.Event(),
        config={'base_motion':mapping()},leader=SimpleNamespace(lock=threading.RLock(),handheld={},
            arms={side:{'connected':True} for side in ('left','right')}))
    base=HandheldBase(c)
    base.enabled=True;base.enabled_generation=7;base.token="independent";base.input_connections={"right":c.leader.arms["right"]};base._snapshot()
    def tick(at,seq,*pressed):
        c.leader.handheld=frame(at,seq,*pressed)
        base.tick(at)
    return c,base,calls,tick


@pytest.mark.parametrize('bit,expected',[(0,(.1,0.)),(1,(-.1,0.)),(2,(0.,.4)),(3,(0.,-.4))])
def test_selected_buttons_send_correct_velocity_and_release_stops(bit,expected):
    c,base,calls,tick=capture_double()
    tick(0.,0);tick(.1,1,bit);tick(.41,2,bit)
    assert [operation for operation,_,_ in calls]==['base_begin','base_target']
    packet=calls[-1][1]
    assert (packet['linear_x'],packet['angular_z'])==expected
    assert packet['input_seq']==2 and packet['input_at']==.41
    tick(.43,3,bit)  # repeat is limited to configured 10Hz
    assert len(calls)==2
    tick(.52,4,bit)
    assert calls[-1][0]=='base_target' and calls[-1][1]['seq']==2
    tick(.53,5)
    assert calls[-1][0]=='base_stop' and not base.public()['active']


def test_cached_input_never_renews_lease_and_disabled_session_never_restarts():
    c,base,calls,tick=capture_double()
    tick(0.,0);tick(.1,1,0);tick(.41,2,0)
    base.tick(.53)  # exact same seq, still within freshness window
    assert len(calls)==2
    base.enabled=False
    base.tick(.54)
    assert calls[-1][0]=='base_stop'
    base.enabled=True
    tick(.6,3,0);tick(1.,4,0)
    assert len(calls)==3  # held across disable: no automatic rearm


def test_disconnect_and_reconnect_held_key_requires_release(monkeypatch):
    c,base,calls,tick=capture_double()
    tick(0.,0);tick(.1,1,0);tick(.41,2,0)
    c.leader.arms['right']['connected']=False
    tick(.42,3,0)
    assert calls[-1][0]=='base_stop'
    c.leader.arms['right']['connected']=True
    tick(.5,4,0);tick(.9,5,0)
    assert len(calls)==3
    assert not base.public()['enabled']
    monkeypatch.setattr('xr_lerobot.handheld_base.time.monotonic',lambda:.95)
    base.set_enabled({'enabled':True})
    tick(1.,6);tick(1.1,7,0);tick(1.41,8,0)
    assert calls[-1][0]=='base_target'


def test_no_target_if_session_ends_while_base_begin_is_in_flight():
    c,base,calls,tick=capture_double()
    original=c.p.ros_transport.wired_exchange
    def exchange(operation,body,**kwargs):
        result=original(operation,body,**kwargs)
        if operation=='base_begin':base.enabled=False
        return result
    c.p.ros_transport.wired_exchange=exchange
    tick(0.,0);tick(.1,1,0);tick(.41,2,0)
    assert [op for op,_,_ in calls]==['base_begin','base_stop']


def packets():
    begin={'id':'base','arm_id':'arms','publish_hz':10.,'sent_at':0.}
    target={'id':'base','seq':1,'input_seq':10,'input_at':0.,'sent_at':0.,'linear_x':.1,'angular_z':0.}
    return begin,target


def test_ros_lease_rate_expiry_and_replayed_input_does_not_renew():
    lease=wire().BaseVelocityLease();begin,target=packets()
    lease.begin(begin,0.,'arms');lease.submit(target,0.)
    assert lease.target(0.,'arms')==(.1,0.)
    assert lease.target(.05,'arms') is None
    assert lease.target(.1,'arms')==(.1,0.)
    with pytest.raises(ValueError,match='未更新'):
        lease.submit({**target,'seq':2,'sent_at':.15,'input_at':.15},.15)
    assert lease.updated_at==0.
    with pytest.raises(ValueError,match='断流'):lease.target(.21,'arms')
    lease.stop()
    with pytest.raises(ValueError,match='已结束'):lease.submit({**target,'seq':3},.22)


@pytest.mark.parametrize('changes',[
    {'linear_x':float('nan')},{'linear_x':True},{'linear_x':.21},
    {'angular_z':.51},{'angular_z':.1},{'input_at':-.21},{'sent_at':-.16},
])
def test_ros_lease_rejects_bad_velocity_or_stale_packet(changes):
    lease=wire().BaseVelocityLease();begin,target=packets()
    lease.begin(begin,0.,'arms')
    with pytest.raises(ValueError):lease.submit({**target,**changes},0.)
    assert lease.command is None


class FakeNode:
    def __init__(self):
        self.messages=[];self.others=[];self.subscribers=1
    def get_fully_qualified_name(self):return '/ours'
    def get_publishers_info_by_topic(self,topic):
        assert topic=='/cmd_vel'
        return [SimpleNamespace(node_namespace='/',node_name=name,endpoint_gid=name.encode()) for name in ['ours',*self.others]]
    def get_subscriptions_info_by_topic(self,topic):
        return [SimpleNamespace(node_namespace='/',node_name=name) for name in ['ours',*(['bodycontrol_node'] if self.subscribers else [])]]
    def create_subscription(self,cls,topic,callback,qos):
        self.observe=callback
        return SimpleNamespace()
    def create_publisher(self,cls,topic,depth):
        assert topic=='/cmd_vel' and depth==1
        return SimpleNamespace(get_subscription_count=lambda:self.subscribers,
            publish=lambda msg:self.messages.append((msg.linear.x,msg.angular.z)))


def publisher():
    node=FakeNode()
    message=lambda:SimpleNamespace(linear=SimpleNamespace(x=0.,y=0.,z=0.),angular=SimpleNamespace(x=0.,y=0.,z=0.))
    base=wire().BasePublisher(node,message)
    return node,base


def move(base):
    begin,target=packets()
    base.handle({'kind':'base_begin',**begin},0.,'arms')
    base.handle({'kind':'base_target',**target},0.,'arms')
    base.tick(0.,'arms')


def test_publisher_repeats_at_rate_and_sends_zero_on_lease_expiry():
    node,base=publisher()
    assert node.messages==[]
    move(base)
    for at in (.02,.04,.06,.08,.1,.12,.14,.16,.18,.2):base.tick(at,'arms')
    assert node.messages==[(.1,0.)]*3
    base.tick(.21,'arms');base.tick(.32,'arms');base.tick(.43,'arms')
    assert node.messages[-3:]==[(0.,0.)]*3
    assert base.lease.id is None


@pytest.mark.parametrize('cause',['arm-stop','subscriber-loss'])
def test_worker_stops_owned_motion_on_session_or_graph_change(cause):
    node,base=publisher();move(base)
    arm_id='arms'
    if cause=='arm-stop':arm_id=None
    else:node.subscribers=0
    base.tick(.21 if cause=='subscriber-loss' else .06,arm_id)
    assert node.messages==[(.1,0.),(0.,0.)]
    if cause=='subscriber-loss':assert base.zero_remaining==2
    assert base.lease.id is None


def test_stop_and_close_send_only_zero_and_idle_close_sends_nothing():
    node,base=publisher();base.close(0.)
    assert node.messages==[]
    move(base)
    base.handle({'kind':'base_stop','id':'base'},.01,'arms')
    base.close(.02)
    assert node.messages[1:]==[(0.,0.)]*3
    assert not base.stop_pending


def test_completed_stop_does_not_reactivate_after_later_disconnect():
    node,base=publisher();move(base)
    base.handle({'kind':'base_stop','id':'base'},.01,'arms')
    base.tick(.12,'arms');base.tick(.23,'arms')
    assert not base.stop_pending
    before=list(node.messages)
    node.subscribers=0;base.tick(.4,'arms')
    node.subscribers=1;base.tick(.6,'arms')
    assert node.messages==before and not base.stop_pending


def test_new_motion_cannot_receive_late_stop_burst_from_previous_lease():
    node,base=publisher();move(base)
    base.handle({'kind':'base_stop','id':'base'},.01,'arms')
    begin,target=packets()
    with pytest.raises(ValueError,match='补发'):
        base.handle({'kind':'base_begin',**begin,'id':'new','sent_at':.02},.02,'arms')
    base.tick(.12,'arms');base.tick(.23,'arms')
    base.handle({'kind':'base_begin',**begin,'id':'new','sent_at':.32},.32,'arms')
    base.handle({'kind':'base_target',**target,'id':'new','sent_at':.32,'input_at':.32},.32,'arms')
    base.tick(.32,'arms');base.tick(.42,'arms')
    assert node.messages[-2:]==[(.1,0.)]*2


def test_zero_publishes_and_next_press_is_not_blocked_without_subscribers():
    node,base=publisher();move(base);node.subscribers=0
    base.handle({'kind':'base_stop','id':'base'},.01,'arms')
    base.tick(.12,'arms');base.tick(.23,'arms')
    assert node.messages[-3:]==[(0.,0.)]*3
    assert not base.stop_pending and base.zero_remaining==0
    begin,target=packets()
    base.handle({'kind':'base_begin',**begin,'id':'new','sent_at':.32},.32,'arms')
    base.handle({'kind':'base_target',**target,'id':'new','sent_at':.32,'input_at':.32},.32,'arms')
    base.tick(.32,'arms')
    assert node.messages[-1]==(.1,0.)


def test_five_hz_output_has_fresh_renewals_with_one_tick_scheduling_delays():
    c,controller,_,_=capture_double()
    node,base=publisher();clock=[0.]
    c.config['base_motion']['publish_hz']=5.
    def exchange(operation,packet,**kwargs):
        base.handle({'kind':operation,**packet},clock[0],'arms')
        return {'ok':True}
    c.p.ros_transport.wired_exchange=exchange
    for step in range(71):
        clock[0]=step*.02
        if step not in (21,33):
            c.leader.handheld=frame(clock[0],step,*([0] if step else []))
            controller.tick(clock[0])
        base.tick(clock[0],'arms')
    assert controller.id is not None and base.lease.id==controller.id
    assert controller.error is None and base.error is None
    assert node.messages and all(message==(.1,0.) for message in node.messages)
    assert 5<=len(node.messages)<=6


def test_ipc_wait_does_not_hold_capture_lock_and_stop_follows_inflight_target():
    c,base,calls,tick=capture_double()
    tick(0.,0);tick(.1,1,0)
    entered,release,stopped=threading.Event(),threading.Event(),threading.Event()
    original=c.p.ros_transport.wired_exchange
    def exchange(operation,packet,**kwargs):
        if operation=='base_target':
            entered.set()
            assert release.wait(2)
        return original(operation,packet,**kwargs)
    c.p.ros_transport.wired_exchange=exchange
    worker=threading.Thread(target=lambda:tick(.41,2,0));worker.start()
    assert entered.wait(1)
    assert c.lock.acquire(blocking=False)
    try:
        c.enabled=False
        assert base.public()['active'] is False  # last complete status snapshot
    finally:c.lock.release()
    def stop():base.stop();stopped.set()
    stopping=threading.Thread(target=stop);stopping.start()
    assert not stopped.wait(.03)
    release.set();worker.join(2);stopping.join(2)
    assert stopped.is_set()
    assert [op for op,_,_ in calls]==['base_begin','base_target','base_stop']


def test_freshness_clock_is_taken_after_waiting_for_reader_lock(monkeypatch):
    c,base,_,_=capture_double();clock=[0.]
    monkeypatch.setattr('xr_lerobot.handheld_base.time.monotonic',lambda:clock[0])
    class ReaderLock:
        def __enter__(self):
            clock[0]=.12
            c.leader.handheld=frame(.12,1)
        def __exit__(self,*args):pass
    c.leader.lock=ReaderLock()
    base.tick()
    assert base.error is None and base.input.armed


def test_actual_ros_worker_tick_handles_base_messages_and_expires_on_arm_stop(monkeypatch):
    from test_wired_publish_clock import worker_tick, target
    node,base=publisher()
    tick,clock,incoming,_,answers,_=worker_tick(monkeypatch,base=base)
    begin,packet=packets()
    clock[0]=.01
    incoming.extend([{'kind':'base_begin',**begin,'arm_id':'s','sent_at':.01},
                     {'kind':'base_target',**packet,'sent_at':.01,'input_at':.01}])
    tick()
    assert node.messages==[(.1,0.)] and all(answer[1]['ok'] for answer in answers)
    clock[0]=.11
    incoming.extend([target(1,.11),{'kind':'base_target',**packet,'seq':2,'input_seq':11,'sent_at':.11,'input_at':.11}])
    tick()
    assert node.messages==[(.1,0.)]*2
    clock[0]=.32;tick()
    assert base.lease.id is None and node.messages[-1]==(0.,0.)
    clock[0]=.33;incoming.append({'kind':'base_target',**packet,'seq':3,'input_seq':12,'sent_at':.33,'input_at':.33});tick()
    assert answers[-1][1]['ok'] is False
    assert node.messages.count((.1,0.))==2


def test_failed_zero_publication_is_reported_and_retried_without_crashing_arm_tick(monkeypatch):
    from test_wired_publish_clock import worker_tick, target
    node,base=publisher();move(base)
    base.lease.arm_id='s'
    tick,clock,incoming,arms,answers,_=worker_tick(monkeypatch,base=base)
    original=base.publisher.publish
    attempted=[]
    def publish(message):
        if not attempted:
            attempted.append(True)
            raise RuntimeError('transient publish failure')
        original(message)
    base.publisher.publish=publish
    _,packet=packets()
    clock[0]=.01
    incoming.append({'kind':'base_target',**packet,'sent_at':.01,'input_at':.01})
    tick()  # repeated sequence rejects the target and its first zero fails
    assert answers[-1][1]['ok'] is False and '零速发布失败' in answers[-1][1]['error']
    assert node.messages[-1]==(0.,0.)  # next worker tick phase retries the pending zero
    clock[0]=.02;incoming.append(target(1,.02));tick()
    assert len(arms)==2 and base.lease.id is None


def test_standalone_works_with_capture_disabled_and_only_mapped_hand_connected():
    c,base,calls,tick=capture_double()
    c.enabled=False;c.state='DISABLED';c.sid=None;c.token=None
    c.leader.arms.pop('left')
    tick(0.,0);tick(.1,1,0);tick(.41,2,0)
    assert [op for op,_,_ in calls]==['base_begin','base_target']
    begin=calls[0][1]
    assert begin['mode']=='standalone' and begin['control_id'] and 'arm_id' not in begin


def test_generation_change_disarms_without_reconnecting_old_held_key():
    c,base,calls,tick=capture_double()
    tick(0.,0);tick(.1,1,0);tick(.41,2,0)
    c.p.ros_transport.base_generation=lambda:8
    tick(.42,3,0)
    assert not base.public()['enabled'] and calls[-1][0]=='base_stop'
    c.p.ros_transport.base_generation=lambda:7
    tick(.6,4);tick(.7,5,0);tick(1.,6,0)
    assert calls[-1][0]=='base_stop'


def test_standalone_ros_lease_has_no_arm_dependency_but_still_expires():
    lease=wire().BaseVelocityLease();begin,target=packets()
    begin.pop('arm_id');begin.update(mode='standalone',control_id='enabled-token')
    lease.begin(begin,0.,None);lease.submit(target,0.)
    assert lease.target(0.,None)==(.1,0.)
    assert lease.target(.1,'unrelated-arms')==(.1,0.)
    with pytest.raises(ValueError,match='断流'):lease.target(.21,None)


def test_standalone_publisher_emits_zero_when_disabled_without_any_arm_lease():
    node,base=publisher();begin,target=packets()
    begin.pop('arm_id');begin.update(mode='standalone',control_id='enabled-token')
    base.handle({'kind':'base_begin',**begin},0.,None)
    base.handle({'kind':'base_target',**target},0.,None)
    base.tick(0.,None);assert node.messages==[(.1,0.)]
    base.handle({'kind':'base_stop','id':'base'},.01,None)
    base.tick(.12,None);base.tick(.23,None)
    assert node.messages[-3:]==[(0.,0.)]*3


def test_invalid_standalone_owner_and_velocity_limit_messages():
    begin,_=packets()
    with pytest.raises(ValueError,match='显式启用'):
        wire().BaseVelocityLease().begin({**begin,'mode':'standalone'},0.,None)
    for field,value,unit in [('linear_speed_m_s',.5,'m/s'),('angular_speed_rad_s',.6,'rad/s'),('publish_hz',30,'Hz')]:
        with pytest.raises(ValueError,match=unit):motion_config({field:value})


def test_fast_usb_replacement_disarms_even_if_new_sample_is_already_fresh():
    c,base,calls,tick=capture_double()
    tick(0.,0);tick(.1,1,0);tick(.41,2,0)
    c.leader.arms['right']={'connected':True}  # same port can reconnect between monitor ticks
    tick(.42,3,0)
    assert not base.enabled and calls[-1][0]=='base_stop'


def test_generation_changes_during_ensure_base_never_begin_on_new_worker():
    c,base,calls,tick=capture_double()
    c.p.ros_transport.ensure_base=lambda **kw:8
    tick(0.,0);tick(.1,1,0);tick(.41,2,0)
    assert calls==[] and not base.enabled


def test_usb_reconnect_while_begin_in_flight_never_sends_target():
    c,base,calls,tick=capture_double()
    original=c.p.ros_transport.wired_exchange
    def exchange(operation,body,**kw):
        result=original(operation,body,**kw)
        if operation=='base_begin':c.leader.arms['right']={'connected':True}
        return result
    c.p.ros_transport.wired_exchange=exchange
    tick(0.,0);tick(.1,1,0);tick(.41,2,0)
    assert [op for op,_,_ in calls]==['base_begin','base_stop'] and not base.enabled



def test_direct_teleop_does_not_gate_on_other_publishers_or_create_monitor():
    node,base=publisher();node.others=['joystick_ctrl_node','http_bridge','factory_test']
    assert not hasattr(node,'observe')
    assert base.status(0.)['base_ready']
    move(base);base.tick(.1,'arms')
    assert node.messages==[(.1,0.)]*2
    assert base.status(.1)['base_competing_publishers']==[]


def test_direct_publisher_can_publish_before_subscriber_discovery():
    node,base=publisher();node.subscribers=0
    move(base)
    assert node.messages==[(.1,0.)]
    assert base.status(0.)['base_ready'] and not base.status(0.)['base_subscriber_ready']


def test_test_switch_cannot_leak_motion_into_capture_when_permission_defaults_off():
    c,base,calls,tick=capture_double()
    c.enabled=True;c.state='RECORDING';c.motion_buttons_enabled=False
    tick(0.,0);tick(.1,1,0);tick(.41,2,0)
    assert calls==[] and not base.enabled


def test_capture_authorization_sends_only_in_operator_phases_and_does_not_become_test_on_exit():
    c,base,calls,tick=capture_double()
    c.enabled=True;c.motion_buttons_enabled=True;c.state='RECORDING';base.mode='capture'
    tick(0.,0);tick(.1,1,0);tick(.41,2,0)
    assert calls[-1][0]=='base_target'
    c.state='RETURNING';tick(.42,3,0)
    assert calls[-1][0]=='base_stop' and base.enabled
    assert not base.public()['accepting_buttons']
    c.state='RECORDING';tick(.5,4,0);tick(.9,5,0)
    assert calls[-1][0]=='base_stop'
    tick(1.,6);tick(1.1,7,0);tick(1.41,8,0)
    assert calls[-1][0]=='base_target'
    c.enabled=False;tick(1.42,9,0)
    assert not base.enabled and calls[-1][0]=='base_stop'
    tick(1.5,10);tick(1.6,11,0);tick(2.,12,0)
    assert calls[-1][0]=='base_stop'
