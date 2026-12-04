import copy
import json
import pytest
from xr_lerobot.action_adapter import JOINT_NAMES
from xr_lerobot.work_trajectory import portable_trajectory,deployment_trajectory,synchronized_preparation,safe_home_trajectory,playback_trajectory


def test_home_rewinds_corners_and_parks_wrist_only_at_home():
    home=[0.]*7;corner=[.2,.6,0,0,0,0,-.25];work=[.6,.2,0,0,0,0,-.25]
    trajectory={s:{'positions':[home,corner,work],'times':[0.,1.,2.]} for s in ('left','right')}
    current=work[:]+work[:];current[6]=-.7;current[13]=.4
    result=safe_home_trajectory(trajectory,current)
    assert result['left']['positions'][1][:6]==work[:6]
    assert result['left']['positions'][2][:6]==corner[:6]
    assert all(row[6]==-.7 for row in result['left']['positions'][:-1])
    assert result['left']['positions'][-1]==[0.]*7
    assert result['left']['times'][-1]==pytest.approx(result['right']['times'][-1])
    # Starting in the middle must not visit the work end before reversing.
    middle=safe_home_trajectory(trajectory,corner+corner)
    assert not any(row[0]==.6 for row in middle['left']['positions'])


def test_idle_arm_is_not_pulled_to_the_other_arms_work_pose():
    home=[0.]*7;work=[.2,.6,1.2,0,0,0,-.2]
    trajectory={s:{'positions':[home,work],'times':[0.,1.]} for s in ('left','right')}
    current=work[:]+home[:]
    result=safe_home_trajectory(trajectory,current)
    assert any(row[:6]==work[:6] for row in result['left']['positions'])
    assert not any(row[1]==pytest.approx(.6) for row in result['right']['positions'])
    assert result['right']['positions'][-1]==[0.]*7
    played=playback_trajectory(result,period=.02)
    assert len(result['left']['times'])<len(played['left']['times'])<=300
    assert played['left']['positions'][-1]==[0.]*7
    long={side:{'positions':[[0.]*7,[1.]*7],'times':[0.,40.]} for side in ('left','right')}
    fitted=playback_trajectory(long,period=.02,max_points=300)
    assert len(fitted['left']['times'])<=300
    assert fitted['left']['positions'][-1]==[1.]*7


def test_one_far_joint_still_joins_recorded_pose_then_home():
    home=[0.]*7;work=[.1,.2,.3,.4,.5,-.36,-.2]
    trajectory={s:{'positions':[home,work],'times':[0.,1.]} for s in ('left','right')}
    current=work[:]+work[:]
    current[5]=-.36-1.598
    result=safe_home_trajectory(trajectory,current)
    assert result['left']['positions'][0][5]==pytest.approx(current[5])
    assert result['left']['positions'][1][:6]==work[:6]
    assert result['left']['positions'][-1]==[0.]*7


def test_home_has_no_direct_zero_fallback_and_distant_pose_joins_path():
    assert safe_home_trajectory(None,[0.]*14) is None
    with pytest.raises(ValueError,match='禁止直线回零'):safe_home_trajectory(None,[.2]*14)
    trajectory={s:{'positions':[[0.]*7,[.2]*7],'times':[0.,1.]} for s in ('left','right')}
    far=[2.]*14
    home=safe_home_trajectory(trajectory,far)
    assert home['left']['positions'][0]==far[:7]
    assert home['left']['positions'][1][:6]==[.2]*6
    assert home['left']['positions'][-1]==[0.]*7
    invalid_home={s:{'positions':[[.5]*7,[.8]*7],'times':[0.,1.]} for s in ('left','right')}
    joined=safe_home_trajectory(invalid_home,[.8]*14)
    assert joined['left']['positions'][0]==[.8]*7
    assert any(row[:6]==[.5]*6 for row in joined['left']['positions'])
    assert joined['left']['positions'][-1]==[0.]*7


def recorded():
    profile={'id':'cal','joints':{n:{'direction':-1 if n.endswith('_2') else 1,'motor_reference_rad':.3} for n in JOINT_NAMES}}
    mapping={'id':'map','joints':[{'source':n,'target':n,'ratio':1,'offset_rad':0} for n in JOINT_NAMES]}
    raw={side:[[.3]*6,[.3+(-.2 if i==1 else .2) for i in range(6)]] for side in ('left','right')}
    pose={'leader_profile_version':'cal','mapping_version':'map','position_rad':([.2]*6+[-.25])*2,
          'return_trajectory':{**raw,'duration_s':2.}}
    return pose,profile,mapping


def test_portable_trajectory_uses_recorded_calibration_and_keeps_actual_j7():
    pose,profile,mapping=recorded();before=copy.deepcopy(pose)
    result=portable_trajectory(pose,profile,mapping)
    for side in ('left','right'):
        assert result[side]['positions'][0]==[0.]*6+[-.25]
        assert result[side]['positions'][-1]==[.2]*6+[-.25]
        assert result[side]['positions'][1]==pytest.approx([.2]*6+[-.25])
    assert pose==before
    assert deployment_trajectory({**pose,'robot_return_trajectory':result})['left']==result['left']


def test_portable_trajectory_applies_target_ratio_and_offset():
    pose,profile,mapping=recorded()
    mapping['joints'][0].update(ratio=2,offset_rad=.01);pose['position_rad'][0]=.41
    result=portable_trajectory(pose,profile,mapping)
    assert result['left']['positions'][0][0]==pytest.approx(.01)
    assert result['left']['positions'][-2][0]==pytest.approx(.41)


def test_preparation_retimes_both_arms_together_using_fourteen_axis_speed():
    trajectory={'left':{'positions':[[0.]*7,[.5]*7],'times':[0.,.2]},
                'right':{'positions':[[0.]*7,[.1]*7],'times':[0.,.2]}}
    result=synchronized_preparation(trajectory,[0.]*14)
    assert result['left']['times']==result['right']['times']==pytest.approx([0.,.08,5.08])
    assert result['right']['positions'][-1]==pytest.approx([.1]*7)
    for side,lane in result.items():
        for a,b,t0,t1 in zip(lane['positions'],lane['positions'][1:],lane['times'],lane['times'][1:]):
            assert max(abs(x-y) for x,y in zip(a,b))/(t1-t0)<=.100001


@pytest.mark.parametrize('field',['leader_profile_version','mapping_version'])
def test_portable_trajectory_never_uses_a_different_calibration(field):
    pose,profile,mapping=recorded();pose[field]='different'
    with pytest.raises(ValueError,match='版本'):portable_trajectory(pose,profile,mapping)


def test_legacy_raw_trajectory_is_rejected_instead_of_silently_skipped():
    pose,_,_=recorded()
    with pytest.raises(ValueError,match='示教6轴原始角度'):deployment_trajectory(pose)
    with pytest.raises(ValueError,match='缺少整机作业轨迹'):deployment_trajectory({'position_rad':[.5]*14})


@pytest.mark.parametrize('corrupt',['nan','nonincreasing','wrong_home','wrong_end','wrong_dimension'])
def test_deployment_trajectory_validates_before_motion(corrupt):
    pose,profile,mapping=recorded();result=portable_trajectory(pose,profile,mapping)
    if corrupt=='nan':result['left']['positions'][0][0]=float('nan')
    if corrupt=='nonincreasing':result['left']['times'][1]=0
    if corrupt=='wrong_home':result['left']['positions'][0][0]=.3
    if corrupt=='wrong_end':result['left']['positions'][-1][0]=1
    if corrupt=='wrong_dimension':result['left']['positions'][0].pop()
    with pytest.raises(ValueError):deployment_trajectory({**pose,'robot_return_trajectory':result})


def test_legacy_raw_rejection_happens_before_home_or_policy_loading(tmp_path):
    from test_follow_execution import platform
    from xr_lerobot.follow_driver import FakeDriver
    from xr_lerobot.follow_sender import run
    p=platform(tmp_path,'trainer');model=p.var/'models/m';model.mkdir();pose,_,_=recorded()
    (model/'manifest.json').write_text(json.dumps({'policy':'act','files':[],'action_contract':FakeDriver().contract,'environment':pose}))
    events=[]
    class Target:
        def home(self,*a):events.append('home')
        def begin(self,*a):events.append('begin')
        def close(self):pass
    def policy(*args):events.append('policy');raise AssertionError('Should fail before loading')
    job,_=p.new_job('follow-control',{'source':'policy','mode':'hardware','model_id':'m'})
    run(p,job,target_factory=Target,policy_factory=policy)
    assert p.db.get('job',job['id'])['state']=='FAILED'
    assert '示教6轴' in p.db.get('job',job['id'])['error']
    assert events==[]


def test_collector_home_uses_portable_reverse_path_and_zeroes_all_seven_axes(tmp_path,monkeypatch):
    from test_follow_execution import platform
    from xr_lerobot.app import create_app
    from xr_lerobot import follow_execution_api as module
    from fastapi.testclient import TestClient
    p=platform(tmp_path);model=p.var/'models/m';model.mkdir();pose,profile,mapping=recorded()
    environment={**pose,'robot_return_trajectory':portable_trajectory(pose,profile,mapping)}
    (model/'manifest.json').write_text(json.dumps({'environment':environment}))
    events=[]
    class Driver:
        def __init__(self,*args):pass
        def snapshot(self):return {'valid':True,'position_rad':pose['position_rad'][:]}
        def close(self):pass
    monkeypatch.setattr(module,'SystemDriver',Driver)
    def execute(p,engine,body,owner):events.append(body);return {'accepted':True}
    monkeypatch.setattr(module,'robot_return_safe',execute)
    client=TestClient(create_app(p,discovery=False),base_url='http://testserver:8092')
    result=client.post('/api/v1/robot-home',json={'model_id':'m','confirm':True})
    assert result.status_code==200,result.text
    assert result.json()['mode']=='trajectory' and len(events)==1
    assert events[0]['sides']['left']['positions'][-1]==[0.]*7
    assert events[0]['sides']['left']['positions'][1]==pytest.approx(pose['position_rad'][:7])
    (model/'manifest.json').write_text(json.dumps({'environment':pose}))
    result=client.post('/api/v1/robot-home',json={'model_id':'m','confirm':True})
    assert result.status_code==409 and '示教6轴' in result.text and len(events)==1


def test_nearest_entry_joins_segment_and_preserves_forward_corners_and_speed():
    from xr_lerobot.work_trajectory import nearest_work_trajectory
    rows=[[0.]*7,[.6,0,0,0,0,0,0],[.6,.6,0,0,0,0,0],[1.,.6,0,0,0,0,0]]
    trajectory={s:{'positions':rows,'times':[0.,1.,2.,3.]} for s in ('left','right')}
    current=[.59,.3,0,0,0,0,.9]*2
    path=nearest_work_trajectory(trajectory,current,velocity=.05)
    assert path['left']['positions'][0]==current[:7]
    assert path['left']['positions'][1][:2]==pytest.approx([.6,.3])
    assert path['left']['positions'][2]==rows[2]
    assert path['left']['positions'][-1]==rows[-1]
    assert [0.]*7 not in path['left']['positions']
    for side,lane in path.items():
        for a,b,t0,t1 in zip(lane['positions'],lane['positions'][1:],lane['times'],lane['times'][1:]):
            assert max(abs(x-y) for x,y in zip(a,b))/(t1-t0)<=.050001
    with pytest.raises(ValueError):nearest_work_trajectory(None,current)


def test_fixed_wrist_alignment_copies_path_and_keeps_six_axis_geometry():
    from xr_lerobot.work_trajectory import align_constant_wrists
    path={s:{'positions':[[.1]*6+[-.23],[.2]*6+[-.23]],'times':[0.,1.]} for s in ('left','right')}
    before=copy.deepcopy(path)
    aligned=align_constant_wrists(path,{'left':.007})
    assert path==before
    assert all(q[6]==.007 for q in aligned['left']['positions'])
    assert [q[:6] for q in aligned['left']['positions']]==[q[:6] for q in path['left']['positions']]
    assert aligned['right']==path['right']
    with pytest.raises(ValueError):align_constant_wrists(path,{'left':float('nan')})


def test_portable_trajectory_uses_collector_soft_limits_before_endpoint_check():
    pose,profile,mapping=recorded()
    pose['return_trajectory']['left'][-1][3]=.8
    unclamped=portable_trajectory(pose,profile,mapping)
    assert unclamped['left']['positions'][-2][3]==pytest.approx(.5)
    assert unclamped['left']['positions'][-1][3]==pytest.approx(.2)
    pose['robot_joint_limits']=[{'minimum_rad':-1.,'maximum_rad':1.} for _ in range(14)]
    pose['robot_joint_limits'][3]['maximum_rad']=.22
    raw=copy.deepcopy(pose['return_trajectory'])
    path=portable_trajectory(pose,profile,mapping)
    assert path['left']['positions'][-2][3]==pytest.approx(.22)
    assert path['left']['positions'][-1][3]==pytest.approx(.2)
    assert pose['return_trajectory']==raw


def test_unequal_lanes_keep_both_original_corners_on_home_return():
    from xr_lerobot.work_trajectory import mapped_trajectory
    profile={'joints':{n:{'motor_reference_rad':0.,'direction':1} for n in JOINT_NAMES}}
    mapping={'joints':[{'source':n,'target':n} for n in JOINT_NAMES]}
    raw={'left':[[value,0,0,0,0,0] for value in (0.,.1,.2,.3)],
         'right':[[value,0,0,0,0,0] for value in (0.,.4,0.)]}
    current=[.3]+[0.]*13
    result=mapped_trajectory(raw,profile,mapping,current)
    assert len(result['left']['positions'])==len(result['right']['positions'])==5
    for side in ('left','right'):
        for original in raw[side]:
            assert any(row[:6]==pytest.approx(original) for row in result[side]['positions'])
    home=safe_home_trajectory(result,current)
    assert any(row[0]==pytest.approx(.2) for row in home['left']['positions'])
    assert not any(row[0]==pytest.approx(.4) for row in home['right']['positions'])
    assert home['left']['positions'][-1]==home['right']['positions'][-1]==[0.]*7


def test_vendor_raw_pose_and_path_keep_joint_three_sign_and_wrist_anchor():
    from xr_lerobot.action_adapter import JOINT_NAMES
    from xr_lerobot.leader.handheld import HANDHELD_LAYOUT
    from xr_lerobot.leader.mapping import NATIVE_ANGLE_SOURCE, execution_input, native_handheld, preview, preview_velocity
    from xr_lerobot.work_trajectory import portable_trajectory

    mapping={'id':'old-map','joints':[{'source':n,'target':n} for n in JOINT_NAMES]}
    mapping['joints'][2].update(ratio=2.,offset_rad=.5)
    mapping['joints'][6].update(mode='hold')
    profile={'id':'old-profile','joints':{'left_joint_3':{'direction':-1,'motor_reference_rad':-.0860227359}}}
    raw=1.37922484
    old=-1.46524758
    contract={'coordinate_space':'vendor_joint'}
    raw_angles=[0.]*14
    raw_angles[2]=raw
    raw_angles[13]=-.42
    state={'source_layout':HANDHELD_LAYOUT,'joint_names':JOINT_NAMES,'control_raw_ready':True,
           'valid':True,'leader_profile_version':'old-profile','position_rad':[0.,0.,old]+[0.]*11,
           'joints':[{'name':n,'raw_valid':True,'raw_rad':v,'velocity_rad_s':.3}
                     for n,v in zip(JOINT_NAMES,raw_angles)]}
    assert native_handheld(contract,state['source_layout'])
    assert not native_handheld({'coordinate_space':'logical_joint'},state['source_layout'])
    source,direct=execution_input(state,mapping,True)
    target=preview(source,direct,{'left_joint_7':.2})
    assert target['position_rad'][2]==raw
    assert target['position_rad'][6]==.2 and target['position_rad'][13]==-.42
    assert preview_velocity(source,direct)[2]==.3
    assert preview(state,mapping,{'left_joint_7':.2})['position_rad'][2]==old*2+.5

    pose={'action_contract':contract,'leader_profile_version':profile['id'],'mapping_version':mapping['id'],
          'position_rad':target['position_rad'],
          'return_trajectory':{'left':[[0.]*6,raw_angles[:6]],'right':[[0.]*6,[0.]*6]}}
    import pytest
    with pytest.raises(ValueError,match='旧方向换算'):
        portable_trajectory(pose,profile,mapping)
    pose['leader_angle_source']=NATIVE_ANGLE_SOURCE
    path=portable_trajectory(pose,profile,mapping)
    assert path['left']['positions'][-2][2]==raw
    assert path['left']['positions'][-2][6]==.2
    assert path['right']['positions'][-2][6]==-.42
    assert path['left']['positions'][-1]==target['position_rad'][:7]


def test_native_work_path_starts_at_measured_robot_home():
    from xr_lerobot.action_adapter import JOINT_NAMES
    from xr_lerobot.leader.mapping import NATIVE_ANGLE_SOURCE
    from xr_lerobot.work_trajectory import deployment_trajectory, portable_trajectory

    mapping={'id':'map','joints':[{'source':n,'target':n} for n in JOINT_NAMES]}
    profile={'id':'profile'}
    goal=[.4]*14
    pose={'action_contract':{'coordinate_space':'vendor_joint'},'leader_angle_source':NATIVE_ANGLE_SOURCE,
          'leader_profile_version':'profile','mapping_version':'map','position_rad':goal,
          'return_trajectory':{'left':[[.12]*6,[.4]*6],'right':[[.1]*6,[.4]*6],
                               'robot_home_rad':[.02]*14}}
    path=portable_trajectory(pose,profile,mapping)
    assert path['left']['positions'][:2]==[[.02]*6+[.4],[.12]*6+[.4]]
    assert path['left']['times']==path['right']['times']
    assert deployment_trajectory({'position_rad':goal,'robot_return_trajectory':path})
