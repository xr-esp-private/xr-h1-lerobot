import copy
from types import SimpleNamespace
import pytest
from xr_lerobot import capture_pose
from xr_lerobot.handheld_capture import HandheldCapture
from test_capture_start_pose import pose_context
from test_leader_homing import controller


def test_setup_needs_confirmation_but_not_saved_pose(pose_context):
    p,l,_,_=pose_context;p.leader=l
    l.capture_hold=SimpleNamespace(public=lambda:{'state':'RELEASED'},active=False)
    c=HandheldCapture(p,voice=SimpleNamespace(status=lambda:{'available':True}))
    c.config={'target_device_id':'wired-h1'}
    with pytest.raises(ValueError,match='确认'):c.enable({'setup_pose':True})
    with pytest.raises(ValueError,match='参数'):c.enable({'setup_pose':'yes','confirm':True,'supported':True})
    s=c.enable({'setup_pose':True,'confirm':True,'supported':True})
    assert s['enabled'] and s['setting_pose'] and s['start_pose'] is None
    assert c.round_pose is None and c.commands.get_nowait()==('prepare',c.token)
    with pytest.raises(ValueError):c.command('start')


def test_setup_follow_save_and_record_in_same_session(pose_context,monkeypatch):
    p,l,robot,_=pose_context;p.leader=l;l.recording=None;events=[];local={'state':'RELEASED'};remote={'holding':True,'generation':0}

    source=l.state()
    def hold():
        events.append('local-hold');local['state']='HELD'
        for j in source['joints']:j['status']=1
    def release():
        events.append('local-release');local['state']='RELEASED'
        for j in source['joints']:j['status']=0
    l.state=lambda:copy.deepcopy(source)
    l.capture_hold=SimpleNamespace(hold=hold,release=release,public=lambda:local.copy(),active=False)
    robot['position_rad']=[.21]*14;robot['position_rad'][6]=.7;robot['position_rad'][13]=-.6
    class Peer:
        def __init__(self,*a):pass
        def driver_state(self):return copy.deepcopy(robot)
        def get(self,sid):return {'state':'ACTIVE','last_ack':{'phase':'aligning' if remote['holding'] else 'following','capture_generation':remote['generation']}}
        def call(self,path,body=None):
            events.append(path)
            if path.endswith('capture-control'):
                remote['holding']=body['action']!='resume';remote['generation']+=1
                return {'last_target_rad':robot['position_rad'][:],'capture_generation':remote['generation']}
            if path.endswith('recording'):return {'recording':{'dataset_id':'segment'}}
            if path=='jobs/segment':return {'recording_ready':True}
            raise AssertionError(path)
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda name,*a:events.append('voice:'+name),status=lambda:{'available':True}),target_factory=Peer)
    c.config={'target_device_id':'wired-h1','task':'apples','cameras':['left']}
    # 回零先行步骤由专门用例覆盖；此处打桩以聚焦同会话保存/录制流程
    monkeypatch.setattr(c,'home_leader_to_zero',lambda token:events.append('home-zero'))
    def follow(spec,key):
        assert spec['record'] is False
        events.append('follow');c.job_id='follow-job';l.following='follow-job'
        p.db.put('job',c.job_id,{'state':'RUNNING','ack_seq':1})
        c.attach({'id':'one-sid','last_target_rad':robot['position_rad'][:]})
    monkeypatch.setattr(p,'start_follow_job',follow,raising=False)
    c.enable({'confirm':True,'supported':True,'setup_pose':True});c.commands.get_nowait()
    c.prepare(c.token)
    assert c.state=='ADJUSTING' and not c.channel()['holding'] and local['state']=='RELEASED'
    assert c.start_pose is None and not any('recording' in e or 'return' in e for e in events)
    assert events.index('follow')<events.index('local-release')<events.index('voice:adjusting')
    with pytest.raises(ValueError):c.command('start')
    assert c.save_pose({})['state']=='SAVING_POSE'
    with pytest.raises(ValueError):c.save_pose({})
    assert c.commands.get_nowait()==('save_following',c.token)
    c.save_following_pose(c.token)
    assert c.state=='HOLDING' and not c.setting_pose and c.channel()['holding'] and local['state']=='HELD'
    assert c.start_pose['position_rad']==robot['position_rad'] and c.round_pose==c.start_pose
    assert p.db.get('leader','capture-start-pose')==c.start_pose
    assert c.sid=='one-sid' and not any('recording' in e for e in events)
    c.command('start');c.record_start(c.token)
    assert c.sid=='one-sid' and c.state=='RECORDING' and local['state']=='RELEASED'


def test_held_pose_record_checks_ownership_alignment_and_no_j7_gate(pose_context):
    p,l,robot,_=pose_context;l.following='own';l.recording=None
    l.capture_hold=SimpleNamespace(public=lambda:{'state':'HELD'})
    source=l.state()
    for j in source['joints']:j['status']=1
    l.state=lambda:copy.deepcopy(source)
    robot['position_rad']=[.2]*14;robot['position_rad'][6]=.8
    with pytest.raises(ValueError,match='本轮'):capture_pose.record(p,l,'wired-h1',robot,following_job='other')
    robot['position_rad'][0]=.3
    assert not capture_pose.motors_aligned(l,robot)
    # 2026-10-27 用户要求：即使整机未跟到示教姿态，也直接记录整机当前实际角度。
    # 2026-12-09 用户要求取消限位：实测角原样记录，不再按软限位夹紧。
    robot['position_rad'][5]=-1.509
    pose=capture_pose.record(p,l,'wired-h1',robot,following_job='own')
    assert pose['position_rad'][0]==.3 and pose['position_rad'][5]==-1.509 and pose['position_rad'][6]==.8
    assert p.db.get('leader','capture-start-pose')['id']==pose['id']


def test_cancel_while_saving_does_not_persist_pose(pose_context,monkeypatch):
    p,l,robot,_=pose_context;p.leader=l
    l.capture_hold=SimpleNamespace(hold=lambda:None,public=lambda:{'state':'HELD'})
    c=HandheldCapture(p,voice=SimpleNamespace())
    c.enabled=True;c.setting_pose=True;c.token='token';c.config={'target_device_id':'wired-h1'}
    c.target=SimpleNamespace(driver_state=lambda:robot)
    def cancel(*a,**k):
        c.enabled=False
        raise ValueError('本轮操作已取消')
    monkeypatch.setattr(c,'wait',cancel)
    with pytest.raises(ValueError,match='取消'):c.save_following_pose('token')
    assert p.db.get('leader','capture-start-pose') is None


def test_setup_sender_starts_held_then_follows_without_saved_pose(pose_context):
    from xr_lerobot.follow_sender import run
    p,l,_,_=pose_context;p.leader=l;sent=[];source=l.state();seq=[0]
    for j in source['joints']:
        j.update(position_rad=.2,logical_velocity_rad_s=.1)
    source['frame_span_s']=.01
    def state():
        seq[0]+=1
        return copy.deepcopy(source)|{'seq':seq[0]}
    l.state=state;l.following=None
    l.capture_hold=SimpleNamespace(public=lambda:{'state':'HELD'})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,interrupt=lambda:None))
    p.handheld_capture=c;c.enabled=True;c.setting_pose=True;c.token='t'
    spec={'mode':'rehearsal','source':'leader','transport':'local','velocity_mode':'adaptive',
          'speed_mode':'source','continuous':True,'start_mode':'absolute','record':False,
          'handheld_capture':True,'duration_s':1,'fps':5,'cameras':['left']}
    job,_=p.new_job('follow-control',spec);c.job_id=job['id']
    class Target:
        def begin(self,body,key):
            return {'id':'setup-sid','last_target_rad':[0.]*14,'spec':{'held_joint_names':[]},
                    'joint_limits':[{'minimum_rad':-1.,'maximum_rad':1.}]*14}
        def update(self,sid,body):
            sent.append(body)
            if len(sent)==1:c._channel={'holding':False,'generation':1,'position_rad':[0.]*14}
            else:p.stops[job['id']].set()
            return {'seq':body['seq']}
        def stop(self,sid,**kw):return {'state':'STOPPED'}
        def close(self):pass
    run(p,job,target_factory=Target)
    assert len(sent)==2 and sent[0]['phase']=='aligning' and sent[0]['position_rad']==[0.]*14
    assert sent[1]['position_rad']==[.2]*14 and sent[1]['capture_generation']==1
    assert c.start_pose is None and c.sid=='setup-sid'
    assert p.db.get('job',job['id'])['state']=='CANCELLED'
