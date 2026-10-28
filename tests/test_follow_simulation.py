import math
import time
import pytest
from fastapi.testclient import TestClient
from xr_lerobot.core import Platform,Store
from xr_lerobot.app import create_app
from xr_lerobot.follow_simulation import Receiver,JOINT_NAMES,run_test

SPEC={'mode':'simulation','unit':'rad','ttl_ms':500,'leader_profile_version':'synthetic-v1','mapping_version':'identity-v1'}
def target(seq=0):return {'seq':seq,'unit':'rad','joint_names':JOINT_NAMES,'position_rad':[.02]*14,'leader_profile_version':'synthetic-v1','mapping_version':'identity-v1'}
@pytest.fixture
def receiver(tmp_path):
    clock=[0.]
    return Receiver(Store(tmp_path/'db.sqlite'),clock=lambda:clock[0]),clock

def test_retries_never_extend_deadline(receiver):
    r,clock=receiver;s=r.begin(SPEC,'peer','key');assert r.begin(SPEC,'peer','key')['id']==s['id']
    first=r.update(s['id'],target(),'peer');clock[0]=.4;second=r.update(s['id'],target(),'peer')
    assert second['received_count']==first['received_count']==1
    clock[0]=.51;assert r.get(s['id'],'peer')['state']=='EXPIRED'
    assert r.begin(SPEC,'peer','key')['state']=='EXPIRED'
    with pytest.raises(ValueError):r.update(s['id'],target(1),'peer')

def test_owner_reorder_conflicts_and_stop(receiver):
    r,_=receiver;s=r.begin(SPEC,'peer','key');body=target();body.update(joint_names=JOINT_NAMES[::-1],position_rad=[i*.01 for i in range(14)])
    assert r.update(s['id'],body,'peer')['last_target_rad']==list(reversed(body['position_rad']))
    with pytest.raises(ValueError):r.update(s['id'],target(),'peer')
    with pytest.raises(ValueError):r.update(s['id'],target(1),'intruder')
    r.update(s['id'],target(2),'peer')
    with pytest.raises(ValueError):r.update(s['id'],target(1),'peer')
    assert r.stop(s['id'],'peer')['state']=='STOPPED';assert r.stop(s['id'],'peer')['execution'] is False

@pytest.mark.parametrize('change',[{'mode':'execute'},{'unit':'degree'},{'ttl_ms':0},{'leader_profile_version':None}])
def test_start_contract(receiver,change):
    r,_=receiver
    with pytest.raises(ValueError):r.begin({**SPEC,**change},'peer','key')

@pytest.mark.parametrize('change',[{'position_rad':[math.nan]*14},{'position_rad':[True]*14},{'position_rad':[2]*14},{'joint_names':['same']*14},{'joint_names':[{}]*14},{'seq':True},{'unit':'degree'},{'mapping_version':'changed'}])
def test_bad_targets(receiver,change):
    r,_=receiver;s=r.begin(SPEC,'peer','key')
    with pytest.raises(ValueError):r.update(s['id'],{**target(),**change},'peer')
    assert r.get(s['id'],'peer')['received_count']==0

def test_restart_interrupts_and_single_active(receiver):
    r,_=receiver;s=r.begin(SPEC,'peer','key')
    with pytest.raises(ValueError):r.begin(SPEC,'other','key2')
    restarted=Receiver(r.db);assert restarted.get(s['id'],'peer')['state']=='INTERRUPTED'
    assert restarted.begin(SPEC,'peer','key')['state']=='INTERRUPTED'
    assert restarted.begin(SPEC,'peer','new')['state']=='ACTIVE'

def test_local_bench_no_dataset_or_robot_calls(tmp_path,monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess,'run',lambda *a,**k:pytest.fail('must not call robot bridge'))
    p=Platform(tmp_path,{'role':'trainer','name':'test','host':'192.168.5.41','port':8092,'min_free_bytes':0})
    job,_=p.new_job('follow-test',{'target_device_id':None});run_test(p,job)
    final=p.db.get('job',job['id']);assert final['state']=='SUCCEEDED'
    assert final['result']['timeout_state']=='EXPIRED' and len(final['result']['acks'])==20
    assert not list((p.var/'datasets').iterdir())

def test_api_roles_watchdog_and_no_live_mode(tmp_path):
    p=Platform(tmp_path,{'role':'collector','name':'test','host':'192.168.5.47','port':8092,'min_free_bytes':0})
    with TestClient(create_app(p,discovery=False),base_url='http://testserver:8092') as c:
        assert c.post('/api/v1/follow-tests',json={}).status_code==403
        assert c.post('/api/v1/follow-simulation',json={**SPEC,'mode':'live'},headers={'X-Idempotency-Key':'k'}).status_code==409
        response=c.post('/api/v1/follow-simulation',json={**SPEC,'ttl_ms':100},headers={'X-Idempotency-Key':'k'})
        assert response.status_code==200;sid=response.json()['id'];time.sleep(.18)
        assert c.get('/api/v1/follow-simulation/'+sid).json()['state']=='EXPIRED'
    unauthorized=TestClient(create_app(p,discovery=False),base_url='https://testserver:8094')
    assert unauthorized.post('/api/v1/follow-simulation',json=SPEC).status_code==401
