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



def test_camera_preview_uses_shared_ros_source_and_bounds_payload(tmp_path,monkeypatch):
    import io,time
    from PIL import Image
    from xr_lerobot import camera_feed
    p,c=client(tmp_path,'collector')
    data=io.BytesIO();Image.new('RGB',(1600,1200),(80,100,120)).save(data,format='JPEG')
    class Feed:
        subscribed=False
        def set_subscription(self,on,timeout=3.,cameras=None):self.subscribed=on
        def frame(self,name,timeout=.4):
            return {'jpeg':data.getvalue(),'seq':7,'recv_mono':time.monotonic()-(.01 if self.subscribed else 30.),'pipeline_s':.02}
    feed=Feed();monkeypatch.setattr(camera_feed,'ensure',lambda p:feed)
    response=c.get('/api/v1/cameras/left?size=480x360')
    assert response.status_code==200 and feed.subscribed
    assert response.headers['x-xr-preview-source']=='ros' and response.headers['x-xr-frame-sequence']=='7'
    with Image.open(io.BytesIO(response.content)) as im:assert im.size==(480,360)
    assert len(response.content)<len(data.getvalue())
    assert c.get('/api/v1/cameras/left?size=4096x4096').status_code==409


def test_camera_proxy_forwards_only_preview_size_and_age_headers(tmp_path,monkeypatch):
    import httpx
    p,c=client(tmp_path);p.db.put('peer','h1',{'device_id':'h1'})
    seen=[]
    def transport(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200,content=b'jpeg',headers={'Content-Type':'image/jpeg',
            'X-XR-Frame-Age':'.12','X-XR-Preview-Source':'ros','X-Private':'must-not-forward'})
    monkeypatch.setattr(p,'peer_client',lambda peer:httpx.Client(base_url='https://h1:8094',transport=httpx.MockTransport(transport)))
    r=c.get('/api/v1/devices/h1/proxy/cameras/left?size=640x480&unrelated=ignored')
    assert r.status_code==200 and seen==[{'size':'640x480'}]
    assert r.headers['x-xr-frame-age']=='.12' and r.headers['x-xr-preview-source']=='ros'
    assert 'x-private' not in r.headers


def test_mjpeg_routes_relay_only_known_camera_streams_and_close_upstream(tmp_path,monkeypatch):
    import httpx
    from xr_lerobot import camera_stream
    trainer,client_trainer=client(tmp_path/'trainer')
    collector,client_collector=client(tmp_path/'collector','collector')
    trainer.db.put('peer','h1',{'device_id':'h1','role':'collector'})
    jpeg=b'\xff\xd8\r\n\r\n\xff\xd9'
    part=b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 8\r\n\r\n'+jpeg+b'\r\n'
    closed=[];requests=[]
    class Parts(httpx.AsyncByteStream):
        async def __aiter__(self):
            for chunk in (part[:3],part[3:29],part[29:-3],part[-3:]):yield chunk
        async def aclose(self):closed.append(True)
    def upstream(request):
        requests.append(request.url.path)
        return httpx.Response(200,stream=Parts(),headers={'Content-Type':camera_stream.MEDIA_TYPE})
    real_client=httpx.AsyncClient
    monkeypatch.setattr(trainer,'peer_client',lambda peer,**kw:real_client(base_url='https://h1',transport=httpx.MockTransport(upstream)))
    monkeypatch.setattr('xr_lerobot.app.httpx.AsyncClient',lambda **kw:real_client(base_url='http://console',transport=httpx.MockTransport(upstream)))
    for c,path in [(client_collector,'/api/v1/cameras/left/stream.mjpeg'),
                   (client_trainer,'/api/v1/devices/h1/proxy/cameras/left/stream.mjpeg')]:
        response=c.get(path)
        assert response.status_code==200 and response.content==part
        assert response.headers['content-type']==camera_stream.MEDIA_TYPE
        assert response.headers['cache-control']=='no-store'
    assert requests==['/api/cameras/left/stream.mjpeg','/api/v1/cameras/left/stream.mjpeg']
    assert len(closed)==2
    assert client_trainer.get('/api/v1/devices/h1/proxy/cameras/other/stream.mjpeg').status_code==403
    assert client_trainer.post('/api/v1/devices/h1/proxy/cameras/left/stream.mjpeg',json={}).status_code==403
    assert client_collector.get('/api/v1/cameras/other/stream.mjpeg').status_code==404


def test_mjpeg_disconnect_closes_an_idle_upstream():
    import anyio
    import httpx
    from xr_lerobot.camera_stream import MEDIA_TYPE, relay

    async def check():
        closed = anyio.Event()
        sent = anyio.Event()
        class Idle(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'first bytes'
                await anyio.sleep_forever()
            async def aclose(self):
                closed.set()
        upstream = httpx.AsyncClient(base_url='http://camera', transport=httpx.MockTransport(
            lambda request: httpx.Response(200, stream=Idle(), headers={'Content-Type': MEDIA_TYPE})))
        response = await relay(upstream, '/camera')
        async def receive():
            await sent.wait()
            return {'type':'http.disconnect'}
        async def send(message):
            if message['type']=='http.response.body':sent.set()
        with anyio.fail_after(1):
            await response({'type':'http','asgi':{'spec_version':'2.3'}}, receive, send)
        assert sent.is_set() and closed.is_set() and upstream.is_closed

    anyio.run(check)


def test_delete_model_releases_dataset_and_preserves_other_files(tmp_path):
    import json
    from xr_lerobot.dataset_management import blockers

    p, c = client(tmp_path)
    models = p.var / 'models'
    dataset = p.var / 'datasets' / 'source-data'
    dataset.mkdir()
    sample = dataset / 'sample'
    sample.write_text('source')
    for mid, source in (('model-a', 'source-data'), ('model-b', 'different-data')):
        folder = models / mid
        folder.mkdir()
        (folder / 'manifest.json').write_text(json.dumps({
            'kind': 'model', 'episode_id': mid, 'dataset_id': source, 'policy': 'act',
        }))
    route = '/api/v1/models/model-a/delete'
    payload = {'model_id': 'model-a', 'confirm': True}
    assert blockers(p, 'source-data')[0]['id'] == 'model-a'
    assert c.post(route, json={'model_id': 'model-b', 'confirm': True}).status_code == 409
    job = {'kind': 'training', 'id': 'training-b', 'state': 'RUNNING', 'spec': {'resume_model_id': 'model-a'}}
    p.db.put('job', job['id'], job)
    assert c.post(route, json=payload).status_code == 409
    p.db.put('job', job['id'], {**job, 'state': 'SUCCEEDED'})
    for field in ('model_id', 'previous_model_id'):
        p.db.put('installation', 'current', {field: 'model-a'})
        assert c.post(route, json=payload).status_code == 409
    p.db.put('installation', 'current', {'model_id': 'model-b'})
    assert c.post(route, json=payload).json() == {'model_id': 'model-a', 'deleted': True}
    assert c.post(route, json=payload).status_code == 200
    assert blockers(p, 'source-data') == []
    assert sample.read_text() == 'source'
    assert not (models / 'model-a').exists()
    assert [m['episode_id'] for m in c.get('/api/v1/models').json()] == ['model-b']
    assert p.db.get('job', job['id'])['state'] == 'SUCCEEDED'


def test_model_cleanup_resumes_on_restart_without_removing_active_copy(tmp_path, monkeypatch):
    import json
    import pytest
    from xr_lerobot import model_management

    p, _ = client(tmp_path)
    model = p.var / "models/model-a"
    model.mkdir()
    (model / "manifest.json").write_text(json.dumps({"kind": "model", "episode_id": "model-a"}))
    (model / "weights").write_bytes(b"pending removal")

    with monkeypatch.context() as patch:
        def fail_cleanup(_):
            raise OSError("interrupted")
        patch.setattr(model_management.shutil, "rmtree", fail_cleanup)
        with pytest.raises(OSError):
            model_management.delete_model(p, "model-a", {"model_id": "model-a", "confirm": True}, "admin")

    pending = p.var / "model-deleting/model-a"
    assert (pending / "weights").is_file() and not model.exists()
    model.mkdir()
    (model / "weights").write_bytes(b"new active copy")
    p.recover()
    assert not pending.exists()
    assert (model / "weights").read_bytes() == b"new active copy"
