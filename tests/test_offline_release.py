import fcntl
import io
import json
import subprocess
import tarfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from xr_lerobot.upgrade import UpgradeAdmission


@pytest.fixture
def release(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'tools/release'))
    import xr_install
    return xr_install


@pytest.fixture
def signing(tmp_path):
    private = tmp_path/'key.pem'
    public = tmp_path/'public.pem'
    subprocess.run(['openssl','genpkey','-algorithm','ED25519','-out',private], check=True)
    subprocess.run(['openssl','pkey','-in',private,'-pubout','-out',public], check=True)
    return private, public


def test_signed_archive_validation(tmp_path, release, signing):
    from build_release import seal
    private, public = signing
    payload = tmp_path/'payload'
    app = payload/'app'
    app.mkdir(parents=True)
    (app/'hello.txt').write_text('signed')
    bundle = tmp_path/'test.tar.gz'
    seal(payload, bundle, private, {'version':'0.1.0','arch':'amd64','profile':'trainer'})
    result = release.verify_archive(bundle, public, tmp_path/'extract')
    assert result['version']=='0.1.0'
    assert (tmp_path/'extract/app/hello.txt').read_text()=='signed'
    tampered = tmp_path/'tampered.tar'
    with tarfile.open(bundle) as original, tarfile.open(tampered,'w') as test:
        for member in original.getmembers():
            value = io.BytesIO(b'forged') if member.name=='app/hello.txt' else original.extractfile(member)
            test.addfile(member,value)
    with pytest.raises(release.ReleaseError,match='文件校验失败'):
        release.verify_archive(tampered, public)
    others = tmp_path/'untrusted.pem'
    subprocess.run(['openssl','genpkey','-algorithm','ED25519','-out',others], check=True)
    with pytest.raises(release.ReleaseError,match='签名验证失败'):
        release.verify_archive(bundle, others)


@pytest.mark.parametrize('wired_only', [True, False])
def test_release_verifies_only_the_web_listener_for_wired_mode(tmp_path, release, monkeypatch, wired_only):
    app = tmp_path/'app'
    app.mkdir()
    state = tmp_path/'state'
    (state/'identity').mkdir(parents=True)
    (state/'identity/identity.json').write_text('{"device_id":"device"}')
    (app/release.MANIFEST).write_text(json.dumps({'version':'0.1.0','build_id':'build','files':{}}))
    health = {'ok':True,'device_id':'device','service_instance':'new','role':'trainer',
              'release_version':'0.1.0','build_id':'build'}
    endpoints = []

    def read_api(config, path, certificate=None):
        endpoints.append((path, certificate))
        return health if path=='health' else {'paths':{'root':str(app)}}

    monkeypatch.setattr(release, 'read_api', read_api)
    active = release.verify_live(app, {'role':'trainer','ros_direct_wired':wired_only}, state, 'old')
    assert active['service_instance']=='new'
    assert any(certificate is not None for _,certificate in endpoints) is (not wired_only)


def test_wrong_architecture_is_rejected(release, monkeypatch):
    monkeypatch.setattr(release.platform, 'machine', lambda:'x86_64')
    with pytest.raises(release.ReleaseError,match='架构'):
        release.check_platform({'arch':'arm64','profile':'collector'}, 'collector')


def test_upgrade_admission_keeps_health_available(tmp_path):
    lock_path = tmp_path/'admission.lock'
    lock_path.touch()
    app = FastAPI()
    app.add_middleware(UpgradeAdmission, path=lock_path)

    @app.post('/mutation')
    def action():
        return {'applied':True}

    @app.get('/health')
    def health():
        return {'ok':True}

    with TestClient(app) as client, lock_path.open('r+b') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert client.post('/mutation').status_code==503
        assert client.get('/health').status_code==200
        fcntl.flock(lock,fcntl.LOCK_UN)
        assert client.post('/mutation').json()=={'applied':True}


@pytest.mark.parametrize('startup', [True,False])
def test_activation_preserves_state_and_restores_previous_on_failure(tmp_path, release, monkeypatch, startup):
    prefix=tmp_path/'installation'
    old=prefix/'versions/old'
    new=prefix/'versions/new'
    for slot in (old,new):
        (slot/'app').mkdir(parents=True)
    config=tmp_path/'local.json'
    config.write_text('{"role":"trainer"}')
    state=tmp_path/'var'
    (state/'identity').mkdir(parents=True)
    (state/'identity/identity.json').write_text('{"device_id":"same-device"}')
    shared=state/'dataset-marker'
    shared.write_text('keep existing data')
    settings={'role':'trainer','config':str(config),'state':str(state),'adopt':None,'previous':None}
    release.switch(prefix/'current',old)
    monkeypatch.setattr(release,'unit_file',lambda role:tmp_path/'dummy.service')
    monkeypatch.setattr(release,'systemd',lambda *a,**k:str(old/'app'))
    monkeypatch.setattr(release,'read_api',lambda *a,**k:
        {'ready':True,'interlock':True,'role':'trainer','device_id':'same-device','service_instance':'old'})
    def validate(*args):
        assert (prefix/'current').resolve()==new
        if not startup:
            raise release.ReleaseError('health failed')
        return {'device_id':'same-device','build_id':'new'}
    monkeypatch.setattr(release,'wait_live',validate)
    if startup:
        assert release.activate(prefix,settings,new,old)['build_id']=='new'
        assert (prefix/'current').resolve()==new
        assert json.loads((prefix/'install.json').read_text())['previous']=='old'
    else:
        with pytest.raises(release.ReleaseError,match='health failed'):
            release.activate(prefix,settings,new,old)
        assert (prefix/'current').resolve()==old
    assert shared.read_text()=='keep existing data'


def test_busy_platform_preserves_current_pointer(tmp_path, release, monkeypatch):
    previous=tmp_path/'old'
    previous.mkdir()
    release.switch(tmp_path/'current',previous)
    config=tmp_path/'local.json'
    config.write_text('{"role":"trainer"}')
    monkeypatch.setattr(release,'read_api',lambda *args:
        {'interlock':True,'ready':False,'blockers':['job:training']})
    with pytest.raises(release.Busy,match='job:training'):
        release.activate(tmp_path,{'role':'trainer','config':str(config),'state':str(tmp_path),'adopt':None},
                         tmp_path/'candidate',previous)
    assert (tmp_path/'current').resolve()==previous


def test_legacy_service_must_be_stopped_before_adoption(tmp_path, release, monkeypatch):
    old=tmp_path/'legacy'
    (old/'config').mkdir(parents=True)
    config=old/'config/local.json'
    config.write_text('{"role":"trainer"}')
    monkeypatch.setattr(release,'systemd',lambda role,*a,**k:'active')
    with pytest.raises(release.Busy,match='旧版服务没有升级互锁'):
        release.activate(tmp_path,{'role':'trainer','config':str(config),
                                  'state':str(old/'var'),'adopt':str(old)},tmp_path/'candidate',None)
    assert not (tmp_path/'current').is_symlink()


def test_completed_interrupted_activation_recovers_install_record(tmp_path, release, monkeypatch):
    candidate=tmp_path/'versions/new'
    (candidate/'app').mkdir(parents=True)
    config=tmp_path/'local.json'
    config.write_text('{"role":"trainer"}')
    settings={'role':'trainer','config':str(config),'state':str(tmp_path/'state'),
              'adopt':None,'previous':'old'}
    pending=tmp_path/'activation.json'
    pending.write_text(json.dumps({'candidate':'new','old_slot':'old','old_instance':'old-process',
                                   'settings':settings}))
    release.switch(tmp_path/'current',candidate)
    monkeypatch.setattr(release,'verify_live',lambda *args:{'build_id':'new'})
    release.reconcile_activation(tmp_path)
    assert json.loads((tmp_path/'install.json').read_text())==settings
    assert not pending.exists()


def test_distribution_launcher_propagates_errors(release, signing, tmp_path):
    from build_release import build_installer
    import sys

    build_installer(tmp_path, signing[0])
    result=subprocess.run([sys.executable,tmp_path/'xr-install','check'],capture_output=True)
    assert result.returncode==1
    signature=tmp_path/'xr-install.sig'
    assert signature.stat().st_size==64


def test_systemd_parses_generated_unit(tmp_path, release, monkeypatch):
    import shutil

    if not shutil.which('systemd-analyze'):
        pytest.skip('systemd-analyze unavailable')
    venv=tmp_path/'h1-lerobot'
    (venv/'bin').mkdir(parents=True)
    (venv/'bin'/'python').symlink_to('/usr/bin/true')
    monkeypatch.setenv('H1_LEROBOT_VENV', str(venv))
    prefix=tmp_path/'install root'
    app=prefix/'current/app'
    (app/'systemd').mkdir(parents=True)
    (app/'.venv-agent/bin').mkdir(parents=True)
    (app/'.venv-agent/bin/xr-lerobot').symlink_to('/usr/bin/true')
    template=Path(release.__file__).parent/'xr-lerobot.service.in'
    shutil.copy2(template,app/'systemd')
    unit=tmp_path/'xr-lerobot.service'
    unit.write_bytes(release.unit_body(prefix,'trainer',None))
    result=subprocess.run(['systemd-analyze','verify',unit],capture_output=True,text=True)
    assert result.returncode==0,result.stderr
