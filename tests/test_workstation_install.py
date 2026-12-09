"""Clean-install and migration checks for the single-machine product boundary."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tarfile
import tomllib
import pytest

from fastapi.testclient import TestClient
from xr_lerobot.app import create_app
from xr_lerobot.configuration import DEFAULTS, WIRED, normalize
from xr_lerobot.core import Platform, atomic_json

ROOT = Path(__file__).resolve().parents[1]


def test_release_version_metadata_is_consistent():
    from xr_lerobot import __version__
    from xr_lerobot.core import VERSION
    version = tomllib.loads((ROOT/'pyproject.toml').read_text())['project']['version']
    npm = json.loads((ROOT/'frontend/package.json').read_text())
    lock = json.loads((ROOT/'frontend/package-lock.json').read_text())
    assert {__version__, VERSION, npm['version'], lock['version'],
            lock['packages']['']['version']} == {version}
    assert 'INSTALLER_VERSION="v'+version+'"' in (ROOT/'install.sh').read_text()


def test_repository_does_not_track_retired_course_or_dependency_caches():
    names = subprocess.check_output(['git','ls-files','-z'],cwd=ROOT).decode().split('\0')
    assert not [name for name in names if name and (
        Path(name).parts[0] == 'course' or 'node_modules' in Path(name).parts
        or '.vitepress' in Path(name).parts)]


@pytest.mark.parametrize('name', ['var/private.json', 'config/local.json', '.env',
    '.venv/lib/secret.py', '.ai/memory/active.md', 'src/xr_lerobot/var/private.json',
    'assets/.env.production', 'assets/private.key', 'tools/ros/session.log',
    'src/xr_lerobot/__pycache__/core.pyc', 'frontend/dist/assets/private.pem'])
def test_release_rejects_machine_state_even_under_runtime_directories(name):
    spec = importlib.util.spec_from_file_location('release_allowlist', ROOT/'tools/build_release.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert not module.included(name)


def test_workstation_defaults_enable_wired_execution_and_preserve_explicit_opt_out():
    assert normalize({})['allow_hardware_execution'] is True
    assert normalize({'allow_hardware_execution':False})['allow_hardware_execution'] is False
    assert normalize({'role':'collector'})['allow_hardware_execution'] is False


def test_default_and_old_configuration_keep_calibration_without_network_roles(tmp_path):
    assert json.loads((ROOT / 'config/default.json').read_text()) == {**DEFAULTS, **WIRED}
    value = normalize({'role': 'trainer', 'peer_port': 8094, 'ros_teleop_domain': 81,
                       'ros_direct_wired': False, 'console_url': 'http://old:8088',
                       'ros_direct_calibration_sha256': 'a' * 64,
                       'ros_direct_joint_limits': [{'minimum_rad': -1., 'maximum_rad': 1.}],
                       'allow_hardware_execution': True})
    assert not {'role', 'peer_port', 'ros_teleop_domain', 'console_url', 'ros_direct_wired'} & value.keys()
    # The OEM model owns the 14-axis limits; the hand-made coordinate hash is gone.
    assert not {'ros_direct_calibration_sha256', 'ros_direct_joint_limits'} & value.keys()
    assert value['allow_hardware_execution'] is True
    assert normalize({'role': 'collector', 'allow_hardware_execution': True})['allow_hardware_execution'] is False
    p = Platform(tmp_path, {**value, 'ros_teleop_enabled': False})
    assert not p.cert.exists() if hasattr(p, 'cert') else not (p.var / 'identity/cert.pem').exists()


def test_local_model_rehearsal_and_wired_execution_share_live_api(tmp_path, monkeypatch):
    p = Platform(tmp_path, {'ros_teleop_enabled': False})
    folder = p.var / 'models/test-model'
    folder.mkdir()
    atomic_json(folder / 'manifest.json', {'policy': 'act'})
    app = create_app(p)
    launched = []
    monkeypatch.setattr(p, 'launch', lambda job, worker: launched.append(job))
    with TestClient(app, base_url='http://test:8092') as client:
        body = {'source': 'policy', 'mode': 'rehearsal', 'transport': 'wired',
                'model_id': 'test-model', 'ttl_ms': 1000}
        response = client.post('/api/v1/follow-jobs', json=body)
        assert response.status_code == 200, response.text
        assert len(launched) == 1
        p.update_job(launched[0]['id'], state='SUCCEEDED')
        response = client.post('/api/v1/follow-jobs', json={**body, 'mode': 'hardware',
            'target_device_id': 'wired-h1', 'confirm': True})
        assert response.status_code == 200, response.text
        assert launched[-1]['spec']['transport'] == 'wired'
        assert client.get('/api/v1/devices').status_code == 404


def test_release_is_self_contained_and_excludes_machine_state(tmp_path):
    spec = importlib.util.spec_from_file_location('build_workstation_release', ROOT / 'tools/build_release.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    archive = tmp_path / 'release.tar.gz'
    module.build(ROOT, archive, 'test-tag', 'test-revision')
    with tarfile.open(archive) as bundle:
        names = set(bundle.getnames())
        assert 'xr-h1-lerobot/frontend/dist/index.html' in names
        assert 'xr-h1-lerobot/src/xr_lerobot/configuration.py' in names
        for helper in ('install_usb_mapping.py', 'leader_usb_helper.py', 'map_leader_serial.py', 'install_release.py'):
            assert 'xr-h1-lerobot/tools/' + helper in names
        assert not any('/var/' in n or '/.venv' in n or '/config/local.json' in n
                       or '/tools/release/' in n or '/tests/' in n for n in names)
        bundle.extractall(tmp_path / 'unpacked', filter='data')
    source = tmp_path / 'unpacked/xr-h1-lerobot'
    # Import the extracted code with the lightweight test interpreter, without ROS/ML startup.
    script = "import sys;sys.path.insert(0,'src');from xr_lerobot.core import Platform;from xr_lerobot.app import create_app;p=Platform('.',{'ros_teleop_enabled':False});assert any(r.path=='/api/v1/follow-jobs' for r in create_app(p).routes)"
    subprocess.run([__import__('sys').executable, '-c', script], cwd=source, check=True)


def test_standard_service_install_configures_usb_helper_first(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('workstation_service', ROOT / 'tools/service.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'ROOT', tmp_path)
    monkeypatch.setattr(module.Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(module.sys, 'argv', ['service.py', 'install'])
    calls = []
    monkeypatch.setattr(module.subprocess, 'run', lambda command, **kw: calls.append(command))
    module.main()
    assert calls[0][:2] == ['sudo', '/usr/bin/python3']
    assert calls[0][2].endswith('/tools/install_usb_mapping.py')
    assert calls[0][3] == '--user'
    assert ['systemctl', '--user', 'restart', 'xr-lerobot.service'] in calls
    assert module.usb_helper_command(tmp_path/'a path', 'wlab') == [
        'sudo','/usr/bin/python3',str(tmp_path/'a path/tools/install_usb_mapping.py'),'--user','wlab']


def test_service_upgrade_preserves_customer_settings_and_skips_duplicate_sudo(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('upgrade_service', ROOT/'tools/service.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'ROOT', tmp_path/'new root')
    monkeypatch.setattr(module.Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(module.sys, 'argv', ['service.py','install','--skip-usb-helper'])
    unit = tmp_path/'.config/systemd/user/xr-lerobot.service'
    unit.parent.mkdir(parents=True)
    unit.write_text('[Unit]\nDescription=Custom\n[Service]\nWorkingDirectory=/old\n'
                    'ExecStart=/old/python \\\n  old-command\nEnvironment=SITE=custom\n'
                    'EnvironmentFile=/custom.env\nTimeoutStopSec=90\n[Install]\nWantedBy=default.target\n')
    calls = []
    monkeypatch.setattr(module.subprocess, 'run', lambda command, **kw: calls.append(command))
    module.main()
    updated = unit.read_text()
    assert 'Environment=SITE=custom' in updated
    assert 'EnvironmentFile=/custom.env' in updated
    assert 'TimeoutStopSec=90' in updated
    assert 'old-command' not in updated and '/old' not in updated
    assert f'WorkingDirectory={tmp_path}/new root' in updated
    assert updated.count('ExecStart=') == 1
    assert not any(command[0] == 'sudo' for command in calls)
    assert calls.count(['systemctl','--user','restart','xr-lerobot.service']) == 1


@pytest.mark.parametrize('existing', [False, True])
def test_generated_unit_passes_real_systemd_verification(tmp_path, monkeypatch, existing):
    import shutil
    import sys
    if not shutil.which('systemd-analyze'):
        pytest.skip('systemd-analyze unavailable')
    spec = importlib.util.spec_from_file_location('verified_service', ROOT/'tools/service.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    app = tmp_path/'app with spaces'
    app.mkdir()
    monkeypatch.setattr(module, 'ROOT', app)
    monkeypatch.setattr(module.Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(module, 'official_python', lambda: Path(sys.executable))
    monkeypatch.setattr(module.sys, 'argv', ['service.py','install','--skip-usb-helper'])
    unit = tmp_path/'.config/systemd/user/xr-lerobot.service'
    unit.parent.mkdir(parents=True)
    runtime=tmp_path/'runtime';runtime.mkdir(mode=0o700)
    monkeypatch.setenv('XDG_RUNTIME_DIR', str(runtime))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path/'.config'))
    if existing:
        (unit.parent/'xr-customer.service').write_text('[Service]\nExecStart=/usr/bin/true\n')
        unit.write_text('[Unit]\nRequires=xr-customer.service\n[Service]\nExecStart=/usr/bin/true\nWorkingDirectory=/tmp\nEnvironment=CUSTOM=keep\n')
    real_run = subprocess.run
    checked = []
    def command(args, **kwargs):
        if args[0] == 'systemd-analyze':
            checked.append(True)
            return real_run(args, **kwargs)
        return subprocess.CompletedProcess(args, 0)
    monkeypatch.setattr(module.subprocess, 'run', command)
    module.main()
    assert checked
    assert f'WorkingDirectory={app}\n' in unit.read_text()
