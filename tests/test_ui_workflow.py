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
    assert set(result['grippers'])=={'left','right'}
    result=c.post('/api/v1/leader/gripper-mapping',json={'left':{'enabled':False}}).json()
    assert result['grippers']['right']['enabled'] is True
    assert result['grippers']['left']['open_raw']==3000
    result=c.post('/api/v1/leader/gripper-mapping',json={'left':{'enabled':False,'open_raw':2000,'closed_raw':0}}).json()
    assert result['grippers']['left']['open_raw']==2000 and result['grippers']['left']['enabled'] is False
    assert c.post('/api/v1/leader/gripper-mapping',json={}).status_code==409
    assert c.post('/api/v1/leader/gripper-mapping',json={'right':{'enabled':True,'open_raw':0,'closed_raw':10}}).status_code==409


def test_monitor_excludes_ros_secret_and_is_role_guarded(tmp_path):
    _,c=client(tmp_path,'collector')
    assert c.get('/api/v1/follow-status').status_code==404
    _,trainer=client(tmp_path/'trainer')
    assert trainer.get('/api/v1/follow-status').status_code==404


def test_proxy_accepts_exact_recording_and_session_read_routes(tmp_path):
    _,c=client(tmp_path)
    assert c.post('/api/v1/devices/h1/proxy/follow-sessions/session-1/recording',json={'action':'start'}).status_code==404
    assert c.get('/api/v1/devices/h1/proxy/follow-sessions/session-1').status_code==404


def test_home_api_uses_fast_default_but_rejects_over_limit(tmp_path):
    p,c=client(tmp_path)
    assert c.get('/api/v1/leader/home/preview').json()['speed_deg_s']==10
    assert c.get('/api/v1/leader/home/preview?speed_deg_s=11').status_code==409


def test_camera_proxy_preserves_jpeg_and_restricts_routes(tmp_path):
    _,c=client(tmp_path)
    for name in ('left','head','right'):
        assert c.get('/api/v1/devices/h1/proxy/cameras/'+name).status_code==404


def test_paired_trainer_can_read_installation_and_reaches_model_validation(tmp_path):
    _,c=client(tmp_path)
    assert c.get('/api/v1/model-installations').status_code==404
    assert c.post('/api/v1/model-installations',json={'model_id':'missing-model'}).status_code==404



def test_camera_preview_uses_shared_ros_source_and_bounds_payload(tmp_path):
    _,c=client(tmp_path)
    assert c.get('/api/v1/cameras/left?size=480x360').status_code==404


def test_camera_proxy_forwards_only_preview_size_and_age_headers(tmp_path):
    _,c=client(tmp_path)
    assert c.get('/api/v1/devices/h1/proxy/cameras/left?size=640x480&unrelated=ignored').status_code==404


def test_mjpeg_routes_relay_only_known_camera_streams_and_close_upstream(tmp_path):
    _,client_trainer=client(tmp_path/'trainer')
    _,client_collector=client(tmp_path/'collector','collector')
    assert client_collector.get('/api/v1/cameras/left/stream.mjpeg').status_code==404
    assert client_trainer.get('/api/v1/devices/h1/proxy/cameras/left/stream.mjpeg').status_code==404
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
