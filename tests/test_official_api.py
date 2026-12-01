from pathlib import Path
from fastapi.testclient import TestClient
import pytest
from xr_lerobot.app import create_app
from xr_lerobot.core import Platform


def client(p):
    return TestClient(create_app(p, discovery=False), base_url="http://testserver:8092")


@pytest.mark.parametrize("role",["trainer","collector"])
def test_official_status_on_either_host_never_starts_process_or_uses_collector(tmp_path,monkeypatch,role):
    p=Platform(tmp_path,{"role":role,"name":"test","host":"192.168.5.41","port":8092,"min_free_bytes":0})
    monkeypatch.setattr(p,'launch',lambda *a:pytest.fail('GET launched worker'))
    with client(p) as c:
        response=c.get('/api/v1/official/status')
        assert response.status_code==200
        state=response.json()
        assert state['owner_device_id']==p.device_id
        assert state['data_root']==str((p.var/'datasets').resolve())
        assert not state['configured'] and not state['ros_ready']
        assert c.post('/api/v1/official/environment-check').status_code==409
        assert not p.db.all('job')


def test_configured_environment_check_is_a_local_non_motion_job(tmp_path,monkeypatch):
    p=Platform(tmp_path,{"role":"trainer","name":"test","host":"192.168.5.41","port":8092,"min_free_bytes":0})
    python=tmp_path/'python';python.write_text('');python.chmod(0o700)
    setup=tmp_path/'setup.bash';setup.write_text('')
    p.config['official_runtime']={'python':str(python),'ros_setup':str(setup),'ros_domain_id':213,'rmw_implementation':'rmw_fastrtps_cpp'}
    launched=[];monkeypatch.setattr(p,'launch',lambda job,fn:launched.append(job))
    with client(p) as c:
        first=c.post('/api/v1/official/environment-check',headers={'X-Idempotency-Key':'once'})
        assert first.status_code==200
        assert first.json()['kind']=='official-environment-check'
        assert c.post('/api/v1/official/environment-check').json()['id']==first.json()['id']
        assert len(launched)==1
        assert c.get('/api/v1/official/status').json()['environment_check_job']['id']==first.json()['id']


def test_official_local_admin_endpoint_rejects_unauthenticated_peer_port(tmp_path):
    p=Platform(tmp_path,{"role":"trainer","name":"test","host":"192.168.5.41","port":8092,"min_free_bytes":0})
    with TestClient(create_app(p,discovery=False),base_url='https://testserver:8094') as c:
        assert c.get('/api/v1/official/status').status_code==401
        assert c.post('/api/v1/official/environment-check').status_code==401


def test_probe_process_protocol_is_local_and_records_result_without_ros(tmp_path):
    import sys
    from xr_lerobot.official_api import run_probe,profile_digest
    p=Platform(tmp_path,{'role':'trainer','name':'test','host':'192.168.5.41','port':8092,'min_free_bytes':0})
    setup=tmp_path/'setup.bash';setup.write_text(':')
    tools=tmp_path/'tools';tools.mkdir()
    (tools/'official_runtime_probe.py').write_text(
        'import json,sys;from pathlib import Path;Path(sys.argv[1]).write_text(json.dumps({"ok":True,"environment_verified":True,"ros_ready":False,"motion_sent":False}))')
    p.config['official_runtime']={'python':sys.executable,'ros_setup':str(setup),'ros_domain_id':213,'rmw_implementation':'rmw_fastrtps_cpp'}
    job,_=p.new_job('official-environment-check',{'profile_digest':profile_digest(p)})
    run_probe(p,job)
    result=p.db.get('job',job['id'])
    assert result['state']=='SUCCEEDED'
    assert result['result']['motion_sent'] is False and result['result']['ros_ready'] is False
    assert (p.var/'jobs'/job['id']/'probe.json').is_file()
    assert not p.processes


def test_pending_probe_can_be_cancelled_and_child_reaped(tmp_path):
    import sys,time,threading
    from xr_lerobot.official_api import run_probe,profile_digest
    p=Platform(tmp_path,{'role':'trainer','name':'test','host':'192.168.5.41','port':8092,'min_free_bytes':0})
    setup=tmp_path/'setup.bash';setup.write_text(':')
    tools=tmp_path/'tools';tools.mkdir();(tools/'official_runtime_probe.py').write_text('import time;time.sleep(10)')
    p.config['official_runtime']={'python':sys.executable,'ros_setup':str(setup),'ros_domain_id':213,'rmw_implementation':'rmw_fastrtps_cpp'}
    job,_=p.new_job('official-environment-check',{'profile_digest':profile_digest(p)})
    worker=threading.Thread(target=run_probe,args=(p,job));worker.start()
    try:
        deadline=time.monotonic()+2
        while not p.processes and time.monotonic()<deadline:time.sleep(.01)
        assert p.processes
        p.stops[job['id']].set();worker.join(3)
        assert not worker.is_alive()
        assert p.db.get('job',job['id'])['state']=='CANCELLED'
        assert not p.processes
    finally:
        p.stops[job['id']].set();worker.join(3)


def probe_platform(tmp_path,setup_text,worker_text):
    import sys
    p=Platform(tmp_path,{'role':'trainer','name':'test','host':'192.168.5.41','port':8092,'min_free_bytes':0})
    setup=tmp_path/'setup.bash';setup.write_text(setup_text)
    tools=tmp_path/'tools';tools.mkdir();(tools/'official_runtime_probe.py').write_text(worker_text)
    p.config['official_runtime']={'python':sys.executable,'ros_setup':str(setup),'ros_domain_id':213,'rmw_implementation':'rmw_fastrtps_cpp'}
    return p


def test_failed_ros_setup_never_runs_probe_or_reports_success(tmp_path):
    from xr_lerobot.official_api import run_probe,profile_digest
    p=probe_platform(tmp_path,'return 17','from pathlib import Path;Path("should-not-run").write_text("bad")')
    job,_=p.new_job('official-environment-check',{'profile_digest':profile_digest(p)})
    run_probe(p,job)
    assert p.db.get('job',job['id'])['state']=='FAILED'
    assert not (tmp_path/'should-not-run').exists()
    assert not p.processes


def test_probe_is_reaped_if_first_state_persistence_fails(tmp_path,monkeypatch):
    import xr_lerobot.official_api as api
    p=probe_platform(tmp_path,':','import time;time.sleep(10)')
    job,_=p.new_job('official-environment-check',{'profile_digest':api.profile_digest(p)})
    children=[];original=api.subprocess.Popen
    def start(*args,**kwargs):
        proc=original(*args,**kwargs);children.append(proc);return proc
    monkeypatch.setattr(api.subprocess,'Popen',start)
    monkeypatch.setattr(p,'update_job',lambda *a,**kw: (_ for _ in ()).throw(OSError('disk failed')))
    with pytest.raises(OSError,match='disk failed'):api.run_probe(p,job)
    assert len(children)==1 and children[0].poll() is not None
    assert not p.processes
