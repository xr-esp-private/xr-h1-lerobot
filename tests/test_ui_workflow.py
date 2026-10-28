from fastapi.testclient import TestClient
from xr_lerobot.app import create_app
from xr_lerobot.core import Platform


def client(tmp_path, role='trainer'):
    p=Platform(tmp_path,{'role':role,'name':'ui-test','host':'127.0.0.1','port':8092,'min_free_bytes':0})
    return p,TestClient(create_app(p,discovery=False),base_url='http://testserver:8092')


def test_gripper_update_preserves_other_side_and_joint_mapping(tmp_path):
    p,c=client(tmp_path)
    right={'enabled':True,'open_raw':600,'closed_raw':4095}
    left={'enabled':True,'open_raw':3000,'closed_raw':0}
    assert c.post('/api/v1/leader/gripper-mapping',json={'right':right}).status_code==200
    result=c.post('/api/v1/leader/gripper-mapping',json={'left':left}).json()
    assert result['grippers']['right']['open_raw']==600
    assert result['grippers']['left']['closed_raw']==0
    result=c.post('/api/v1/leader/mapping',json={'joints':result['joints']}).json()
    assert set(result['grippers'])=={'left','right'}
    result=c.post('/api/v1/leader/gripper-mapping',json={'left':{'enabled':False}}).json()
    assert result['grippers']['right']['enabled'] is True
    assert result['grippers']['left']['open_raw']==3000
    result=c.post('/api/v1/leader/gripper-mapping',json={'left':{'enabled':False,'open_raw':2000,'closed_raw':0}}).json()
    assert result['grippers']['left']['open_raw']==2000 and result['grippers']['left']['enabled'] is False
    assert c.post('/api/v1/leader/gripper-mapping',json={}).status_code==409
    assert c.post('/api/v1/leader/gripper-mapping',json={'right':{'enabled':True,'open_raw':0,'closed_raw':10}}).status_code==409


def test_monitor_excludes_ros_secret_and_is_role_guarded(tmp_path):
    p,c=client(tmp_path,'collector')
    assert c.get('/api/v1/follow-status').json()=={'session':None}
    p.follow_execution.live_id='test-session'
    p.follow_execution.live_record={'id':'test-session','ros_key':'must-not-leak','key':'private-key',
        'state':'ACTIVE','spec':{'source':'leader','purpose':'record','task':'pick'},
        'recording':{'dataset_id':'clip-1','task':'pick'}}
    result=c.get('/api/v1/follow-status').json()
    assert result['session']['recording']['dataset_id']=='clip-1'
    assert 'ros_key' not in result['session'] and 'key' not in result['session']
    p.follow_execution.live_record.pop('recording')
    p.follow_execution.live_record['sealing']={'dataset_id':'clip-1'}
    for state in ('SUCCEEDED','FAILED'):
        p.db.put('job','clip-1',{'id':'clip-1','state':state,'error':'disk' if state=='FAILED' else None})
        assert c.get('/api/v1/follow-status').json()['segment_state']==state
    p,c=client(tmp_path/'trainer')
    assert c.get('/api/v1/follow-status').status_code==403


def test_proxy_accepts_exact_recording_and_session_read_routes(tmp_path,monkeypatch):
    import httpx
    p,c=client(tmp_path)
    p.db.put('peer','h1',{'device_id':'h1'})
    seen=[]
    def transport(request):
        seen.append((request.method,request.url.path))
        return httpx.Response(200,json={'ok':True})
    monkeypatch.setattr(p,'peer_client',lambda peer:httpx.Client(base_url='https://h1:8094',transport=httpx.MockTransport(transport)))
    assert c.post('/api/v1/devices/h1/proxy/follow-sessions/session-1/recording',json={'action':'start'}).status_code==200
    assert c.get('/api/v1/devices/h1/proxy/follow-sessions/session-1').status_code==200
    assert c.post('/api/v1/devices/h1/proxy/follow-sessions/session-1/extra/recording',json={}).status_code==403
    assert c.get('/api/v1/devices/h1/proxy/follow-sessions/session-1/state').status_code==403
    assert c.post('/api/v1/devices/h1/proxy/follow-sessions/session-1/stop',json={}).status_code==403
    assert len(seen)==2


def test_home_api_uses_fast_default_but_rejects_over_limit(tmp_path):
    p,c=client(tmp_path)
    assert c.get('/api/v1/leader/home/preview').json()['speed_deg_s']==10
    assert c.get('/api/v1/leader/home/preview?speed_deg_s=11').status_code==409


def test_camera_proxy_preserves_jpeg_and_restricts_routes(tmp_path,monkeypatch):
    import httpx
    p,c=client(tmp_path)
    p.db.put('peer','h1',{'device_id':'h1'})
    seen=[]
    jpeg=b'\xff\xd8\xff\xe0camera-frame\xff\xd9'
    def transport(request):
        seen.append(request.url.path)
        if request.url.path.endswith('/right'):
            return httpx.Response(503,json={'detail':'camera offline'})
        return httpx.Response(200,content=jpeg,headers={'Content-Type':'image/jpeg'})
    monkeypatch.setattr(p,'peer_client',lambda peer:httpx.Client(base_url='https://h1:8094',transport=httpx.MockTransport(transport)))
    for name in ('left','head'):
        result=c.get('/api/v1/devices/h1/proxy/cameras/'+name)
        assert result.status_code==200 and result.content==jpeg
        assert result.headers['content-type']=='image/jpeg'
        assert result.headers['cache-control']=='no-store'
    result=c.get('/api/v1/devices/h1/proxy/cameras/right')
    assert result.status_code==503 and result.json()=={'detail':'camera offline'}
    for route in ('cameras','cameras/other','cameras/head/extra'):
        assert c.get('/api/v1/devices/h1/proxy/'+route).status_code==403
    assert c.post('/api/v1/devices/h1/proxy/cameras/head',json={}).status_code==403
    assert len(seen)==3


def test_paired_trainer_can_read_installation_and_reaches_model_validation(tmp_path):
    p,_=client(tmp_path,'collector')
    p.db.put('peer','pc',{'device_id':'pc','role':'trainer','incoming_token':'paired-pc-token'})
    p.db.put('peer','other-robot',{'device_id':'other-robot','role':'collector','incoming_token':'paired-robot-token'})
    c=TestClient(create_app(p,discovery=False),base_url='https://testserver:8094')
    headers={'Authorization':'Bearer paired-pc-token'}
    assert c.get('/api/v1/model-installations',headers=headers).status_code==200
    assert c.post('/api/v1/model-installations',headers=headers,json={'model_id':'missing-model'}).status_code==404
    assert c.post('/api/v1/model-installations/rollback',headers=headers,json={}).status_code==403
    assert c.get('/api/v1/model-installations').status_code==401
    assert c.get('/api/v1/model-installations',headers={'Authorization':'Bearer paired-robot-token'}).status_code==403
    assert c.post('/api/v1/model-installations',headers={'Authorization':'Bearer paired-robot-token'},json={'model_id':'model'}).status_code==403
    assert not p.db.get('installation','current')
