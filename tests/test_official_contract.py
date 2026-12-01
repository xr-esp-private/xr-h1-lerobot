from types import SimpleNamespace as NS
from pathlib import Path
import json
import pytest
from xr_lerobot.official_contract import (FEATURE_NAMES, action_contract, local_owner, record_spec,
    runtime_status, record_command, validate_info, validate_vector)


def platform(tmp_path, role="trainer"):
    var=tmp_path/role/"var";var.mkdir(parents=True)
    return NS(var=var,device_id="device-"+role,config={"role":role,"console_url":"http://robot:8088"})


@pytest.mark.parametrize("role",["trainer","collector"])
def test_recording_owner_is_local_and_independent_of_role_or_robot(tmp_path,role):
    p=platform(tmp_path,role);value=local_owner(p)
    assert value['owner_device_id']==p.device_id
    assert Path(value['data_root'])==p.var/'datasets'
    assert value['storage']=='local-ros'


def test_official_layout_is_interleaved_and_does_not_relabel_old_schema():
    assert FEATURE_NAMES[7]=='left_gripper.pos'
    assert FEATURE_NAMES[8]=='right_joint_1.pos'
    assert FEATURE_NAMES[15]=='right_gripper.pos'
    assert action_contract()['coordinate_space']=='vendor_joint'
    assert len(set(FEATURE_NAMES))==16


@pytest.mark.parametrize("body",[{}, {"confirm_motion":1}, {"confirm_motion":True,"task":"x","root":"/tmp"},
    {"confirm_motion":True,"task":"x","fps":True}, {"confirm_motion":True,"task":"x","cameras":["head","head"]},
    {"confirm_motion":True,"task":"x","duration_s":0}])
def test_invalid_or_unconfirmed_requests_never_build_motion(body):
    with pytest.raises(ValueError):record_spec(body)


def test_status_is_side_effect_free_and_does_not_claim_runtime_or_ros_ready(tmp_path):
    p=platform(tmp_path);value=runtime_status(p)
    assert not value['configured']
    assert not value['environment_verified'] and not value['ros_ready']
    assert not (p.var/'datasets').exists()


def test_shell_metacharacters_in_task_stay_one_literal_argv_and_root_is_local(tmp_path):
    p=platform(tmp_path);python=tmp_path/'python';python.write_text('');python.chmod(0o700)
    setup=tmp_path/'setup.bash';setup.write_text('')
    p.config['official_runtime']={'python':str(python),'ros_setup':str(setup),'ros_domain_id':213,'rmw_implementation':'rmw_fastrtps_cpp'}
    text='pick "cup"; $(touch /tmp/not-a-command)'
    command=record_command(p,'a'*32,record_spec({'confirm_motion':True,'task':text}))
    assert '--task='+text in command['argv']
    assert Path(command['dataset_path']).is_relative_to(p.var/'datasets')
    assert command['owner_device_id']==p.device_id
    assert command['env']['ROS_DOMAIN_ID']=='213'
    assert '--passive' not in command['argv']


def test_unconfigured_runtime_cannot_prepare_execution(tmp_path):
    with pytest.raises(ValueError,match='official_python_missing'):
        record_command(platform(tmp_path),'a'*32,record_spec({'confirm_motion':True,'task':'pick'}))


def native_info():
    return {'features':{key:{'dtype':'float32','shape':[16],'names':list(FEATURE_NAMES)} for key in ['action','observation.state']},
            'fps':30,'total_frames':3,'total_episodes':1}


def test_native_feature_validation_rejects_legacy_order_even_when_dimension_matches():
    info=native_info();assert validate_info(info)['samples']==3
    names=info['features']['action']['names'];names[7],names[8]=names[8],names[7]
    with pytest.raises(ValueError,match='official_feature_mismatch'):validate_info(info)


@pytest.mark.parametrize('value',[0,-1,True])
def test_empty_or_invalid_frame_metadata_cannot_be_sealed(value):
    info=native_info();info['total_frames']=value
    with pytest.raises(ValueError,match='official_dataset_empty'):validate_info(info)


@pytest.mark.parametrize('value',[float('nan'),float('inf'),True])
def test_nonfinite_or_bool_actions_rejected(value):
    vector=[0.]*16;vector[0]=value
    with pytest.raises(ValueError,match='nonfinite'):validate_vector(vector)


def test_both_grippers_checked_at_official_interleaved_positions():
    for index in (7,15):
        vector=[0.]*16;vector[index]=1.01
        with pytest.raises(ValueError,match='gripper_outside'):validate_vector(vector)


def test_symlink_dataset_root_not_allowed(tmp_path):
    p=platform(tmp_path);elsewhere=tmp_path/'elsewhere';elsewhere.mkdir()
    (p.var/'datasets').symlink_to(elsewhere,target_is_directory=True)
    with pytest.raises(ValueError,match='root_invalid'):local_owner(p)


@pytest.mark.parametrize('component',['task','working'])
def test_task_symlinks_cannot_redirect_official_recording(tmp_path,component):
    p=platform(tmp_path);python=tmp_path/'python';python.write_text('');python.chmod(0o700)
    setup=tmp_path/'setup.bash';setup.write_text('')
    p.config['official_runtime']={'python':str(python),'ros_setup':str(setup),'ros_domain_id':213,'rmw_implementation':'rmw_fastrtps_cpp'}
    task=p.var/'datasets'/('a'*32);task.parent.mkdir()
    elsewhere=tmp_path/'outside';elsewhere.mkdir()
    if component=='task':task.symlink_to(elsewhere,target_is_directory=True)
    else:
        task.mkdir();(task/'working').symlink_to(elsewhere,target_is_directory=True)
    with pytest.raises(ValueError,match='task_directory_invalid'):
        record_command(p,'a'*32,record_spec({'confirm_motion':True,'task':'pick'}))


def test_leading_dash_task_stays_literal_in_argparse(tmp_path):
    import argparse
    p=platform(tmp_path);python=tmp_path/'python';python.write_text('');python.chmod(0o700)
    setup=tmp_path/'setup.bash';setup.write_text('')
    p.config['official_runtime']={'python':str(python),'ros_setup':str(setup),'ros_domain_id':213,'rmw_implementation':'rmw_fastrtps_cpp'}
    command=record_command(p,'a'*32,record_spec({'confirm_motion':True,'task':'--passive'}))
    parser=argparse.ArgumentParser();parser.add_argument('--task');parser.add_argument('--passive',action='store_true')
    parsed,_=parser.parse_known_args(command['argv'][3:])
    assert parsed.task=='--passive' and not parsed.passive
