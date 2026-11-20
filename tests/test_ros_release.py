"""Native package unit tests use mocked systemd and no hardware."""
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest


@pytest.fixture
def native(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'tools/release'))
    import xr_ros_release
    return xr_ros_release


def test_native_bundle_keys_paths_and_executable_bits(tmp_path, native):
    import xr_bundle
    from build_release import seal

    key, pub = tmp_path/'key', tmp_path/'pub'
    subprocess.run(['openssl','genpkey','-algorithm','ED25519','-out',key], check=True)
    subprocess.run(['openssl','pkey','-in',key,'-pubout','-out',pub], check=True)
    stage = tmp_path/'stage'
    (stage/'ros2/bin').mkdir(parents=True)
    (stage/'ros2/bin/test').write_text('test')
    (stage/'ros2/plain.txt').write_text('data')
    bundle = tmp_path/'release.tar.gz'
    seal(stage,bundle,key,{'schema':xr_bundle.ROS_SCHEMA,'arch':'arm64','profile':'xr-aih1',
         'version':'1.2.3','os':'ubuntu-24.04','ros_distro':'jazzy','executables':['ros2/bin/test']})
    assert xr_bundle.verify_archive(bundle,pub,tmp_path/'unpacked')['arch']=='arm64'
    assert (tmp_path/'unpacked/ros2/bin/test').stat().st_mode & 0o777 == 0o755
    assert (tmp_path/'unpacked/ros2/plain.txt').stat().st_mode & 0o777 == 0o644
    with pytest.raises(xr_bundle.ReleaseError, match='类型'):
        xr_bundle.verify_archive(bundle,pub,schema=xr_bundle.SCHEMA)


def test_requires_onsite_confirmation_before_changes(native, monkeypatch, capsys):
    monkeypatch.setattr(native, 'target_prerequisites', lambda:pytest.fail('should not reach system gate'))
    args=SimpleNamespace(action='install',supported=False,addon=None,role=None,adopt_root=None,
                         interface=None,guard_home_ros_setup=None)
    assert native.run_cli(args)==1
    assert '现场机械臂支撑' in capsys.readouterr().out


def test_pilot_unit_isolates_state_and_binds_console_locally(native):
    root=native.PREFIX/'current'
    pilot=native.PREFIX/'transactions/example/observe'
    template=('[Unit]\n[Service]\nEnvironment=XR_ARM_DATA_DIR=/var/lib/xrlab/data\n'
              'ExecStart=/opt/xrlab/ros2/setup.bash --host 0.0.0.0 --config /etc/xrlab/robot-config.json '
              '--calibration /etc/xr-arm/arm-calibration.json\n')
    result=native.renderer(template,root,pilot.parent/'robot-config.json',pilot).decode()
    for path in ('/current/ros2/setup.bash', '/observe/arm-calibration.json',
                 '/observe/data', '/example/robot-config.json', '--host 127.0.0.1'):
        assert path in result
    assert 'ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST' in result
    assert '/etc/xr-arm/arm-calibration.json' not in result


def driver(status='observe_only'):
    return {'mode':status,'contract_version':3,'stream_protocol':1,
            'calibration':{'command_ready':status!='observe_only'},
            'joints':[{'valid':True}]*14, 'grippers':[{'valid':True}]*2,
            'active_commands':{'left':None,'right':None},'held_joints':[], 'held_grippers':[]}


def test_pilot_refuses_calibration_and_activity(native):
    native.observe_state(driver(),True)
    with pytest.raises(native.ReleaseError,match='观察模式'):
        native.observe_state(driver('operational'),True)
    state=driver()
    state['held_joints']=[{'side':'left','joint':1}]
    with pytest.raises(native.Busy,match='保持'):
        native.idle_state(state)
    with pytest.raises(native.ReleaseError,match='确认'):
        native.idle_state({'active_commands':{}})


def test_snapshot_restores_files_directories_and_missing_entries(native, tmp_path, monkeypatch):
    old=tmp_path/'driver.service'
    old.write_text('legacy')
    dropins=tmp_path/'driver.service.d'
    dropins.mkdir()
    (dropins/'ui.conf').write_text('source build')
    absent=tmp_path/'new.conf'
    monkeypatch.setattr(native,'system_files',lambda:(old,dropins,absent))
    transaction=tmp_path/'transaction'
    transaction.mkdir()
    native.snapshot(transaction,{},None,'/legacy/driver')
    old.write_text('candidate')
    native.erase(dropins)
    absent.write_text('candidate only')
    saved=native.restore_files(transaction)
    assert not absent.exists()
    assert old.read_text()=='legacy'
    assert (dropins/'ui.conf').read_text()=='source build'
    assert saved['driver_executable']=='/legacy/driver'


def test_read_only_pilot_disables_all_control_modules(native, tmp_path, monkeypatch):
    overlay = tmp_path/'device.json'
    overlay.write_text('{"product":"xr-aih1"}')
    output = tmp_path/'resolved.json'
    config = {'modules': {
        'arm': {'mode': 'control', 'operations': {'gripper': 'control'}},
        'body': {'mode': 'control', 'operations': {'transport': 'control', 'maintenance': 'disabled'}},
    }, 'hardware': {'lift': {'minimum_position_m': 1.0}}}
    monkeypatch.setattr(native, 'command', lambda *args, **kwargs: output.write_text(json.dumps(config)))
    native.config_for(tmp_path, overlay, output, observe=True)
    rendered = json.loads(output.read_text())
    assert rendered['modules']['body']['mode'] == 'observe'
    assert rendered['modules']['body']['operations'] == {'transport': 'observe', 'maintenance': 'disabled'}
    assert rendered['modules']['arm']['operations']['gripper'] == 'observe'
    assert rendered['hardware'] == config['hardware']
    assert set(native.OBSERVING) == {'xr-arm-can.service', native.DRIVER, native.GATEWAY, native.CONSOLE}


def test_status_reports_pid_for_driver_not_inspectable_by_user(native, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(native, 'PREFIX', tmp_path)
    monkeypatch.setattr(native, 'property_of', lambda unit, key: '1218')

    def restricted(pid):
        assert pid == 1218
        raise PermissionError('/proc/1218/exe')

    monkeypatch.setattr(native, 'driver_exe', restricted)
    args = SimpleNamespace(action='status', addon=None, role=None, adopt_root=None,
                           interface=None, guard_home_ros_setup=None)
    assert native.run_cli(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['driver_pid'] == 1218
    assert result['driver_executable'] is None
    assert result['release'] is None
