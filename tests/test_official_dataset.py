import importlib.util
import json
import hashlib
import os
from pathlib import Path
import subprocess

import pytest

from xr_lerobot.core import atomic_json
from xr_lerobot.official_contract import FEATURE_NAMES
from xr_lerobot.official_dataset import seal_episode, sync_episodes
from test_official_session import host, body
from xr_lerobot.official_workflow import create_session, episode_command

SOURCE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('official_dataset_validate', SOURCE / 'tools/official_dataset_validate.py')
validator = importlib.util.module_from_spec(spec); spec.loader.exec_module(validator)


def rows(count=3):
    return [{'observation.state': [0.] * 16, 'action': [.1] * 16,
             'index': i, 'frame_index': i, 'episode_index': 0, 'timestamp': i / 10} for i in range(count)]


@pytest.mark.parametrize('field,value', [('action', [0.] * 14), ('action', [float('nan')] * 16),
    ('observation.state', [float('inf')] * 16), ('frame_index', 4), ('timestamp', 5), ('episode_index', 1)])
def test_native_rows_reject_corrupt_or_mislabeled_data(field, value):
    values = rows(); values[1][field] = value
    with pytest.raises(ValueError): validator.validate_rows(values, 3, 10)


def test_native_rows_count_and_gripper_validation():
    assert validator.validate_rows(rows(), 3, 10) == 3
    with pytest.raises(ValueError, match='count'): validator.validate_rows(rows(), 4, 10)
    values = rows(); values[0]['action'][7] = 2
    with pytest.raises(ValueError, match='gripper'): validator.validate_rows(values, 3, 10)


def episode(tmp_path):
    p = host(tmp_path)
    job, _ = create_session(p, body())
    p.update_job(job['id'], state='TELEOP')
    command = episode_command(p, job['id'])
    root = Path(command['dataset_path']); (root / 'meta').mkdir(parents=True)
    info = {'fps': 10, 'total_frames': 3, 'total_episodes': 1,
            'features': {name: {'shape': [16], 'dtype': 'float32', 'names': list(FEATURE_NAMES)}
                         for name in ('observation.state', 'action')}}
    atomic_json(root / 'meta/info.json', info)
    (root / 'data').mkdir(); (root / 'data/frames.parquet').write_bytes(b'fixture-payload')
    quality = {'ok': True, 'samples': 3, 'episodes': 1, 'fps': 10, 'videos': {}}
    quality['verified_files'] = [{'path': path.relative_to(root).as_posix(), 'size': path.stat().st_size,
                                 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
                                for path in sorted(root.rglob('*')) if path.is_file()]
    atomic_json(root / 'quality.json', quality)
    ack = {'state': 'RECORDED', 'frames': 3, 'quality': quality}
    return p, job, command, root, ack


def test_validated_episode_seals_locally_and_appears_as_native_lerobot(tmp_path):
    p, job, command, root, ack = episode(tmp_path)
    manifest = seal_episode(p, job, command, ack)
    assert manifest['source_kind'] == 'official-ros'
    assert manifest['owner_device_id'] == p.device_id
    assert manifest['category'] == 'trainable' and manifest['samples'] == 3
    assert 'lerobot/meta/info.json' in {row['path'] for row in manifest['files']}
    assert not root.exists()
    assert seal_episode(p, job, command, ack) == manifest


def test_unverified_or_symlink_episode_is_never_sealed(tmp_path):
    p, job, command, root, ack = episode(tmp_path)
    ack['quality']['ok'] = False
    with pytest.raises(ValueError, match='unverified'): seal_episode(p, job, command, ack)
    ack['quality']['ok'] = True
    outside = tmp_path / 'other'; outside.write_text('other')
    (root / 'link').symlink_to(outside)
    with pytest.raises(ValueError, match='symlink'): seal_episode(p, job, command, ack)
    assert not (root.parent / 'manifest.json').exists()
    assert root.exists()


def test_interrupted_seal_after_rename_can_be_explicitly_retried(tmp_path, monkeypatch):
    p, job, command, root, ack = episode(tmp_path)
    eid = command['id']
    folder = p.var / 'jobs' / job['id']
    atomic_json(folder / 'acks' / (eid + '.json'), ack)
    root.rename(root.parent / 'lerobot')
    seal, _ = p.new_job('official-seal', {'session_id': job['id'], 'episode_id': eid}, 'official-seal-' + eid)
    p.update_job(seal['id'], state='INTERRUPTED')
    launched = []
    monkeypatch.setattr(p, 'launch', lambda job, fn: launched.append((job, fn)))
    sync_episodes(p, job)
    assert not launched
    sync_episodes(p, job, retry_eid=eid)
    assert len(launched) == 1
    sync_episodes(p, job, retry_eid=eid)
    assert len(launched) == 1
    launched[0][1](launched[0][0])
    assert (root.parent / 'manifest.json').is_file()
    assert p.db.get('job', seal['id'])['state'] == 'SUCCEEDED'


@pytest.mark.parametrize('mutation', ['delete', 'truncate', 'replace_same_size', 'add'])
def test_files_changed_after_worker_validation_cannot_be_sealed(tmp_path, mutation):
    p, job, command, root, ack = episode(tmp_path)
    path = root / 'data/frames.parquet'
    if mutation == 'delete': path.unlink()
    elif mutation == 'truncate': path.write_bytes(b'bad')
    elif mutation == 'replace_same_size': path.write_bytes(b'x' * path.stat().st_size)
    else: (root / 'data/extra.parquet').write_bytes(b'extra')
    with pytest.raises(ValueError, match='verified_'):
        seal_episode(p, job, command, ack)
    assert not (root.parent / 'manifest.json').exists()


def test_real_parquet_and_video_decoding_in_existing_isolated_ml_environment(tmp_path):
    # This exercises physical Parquet and MP4 validation, not a ROS/LeRobot
    # end-to-end acceptance. It doesn't import/train policies or construct robots.
    python = Path.home() / '.venvs' / 'h1-lerobot' / 'bin' / 'python'
    if not python.is_file(): pytest.skip('local Arrow/AV fixture runtime unavailable')
    script = tmp_path / 'fixture.py'
    script.write_text('''import json,sys
from pathlib import Path
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import av
from official_dataset_validate import validate_native
from xr_lerobot.official_contract import FEATURE_NAMES
root=Path(sys.argv[1]);(root/'meta').mkdir(parents=True);(root/'data/chunk-000').mkdir(parents=True)
features={key:{'shape':[16],'dtype':'float32','names':list(FEATURE_NAMES)} for key in ('observation.state','action')}
features['observation.images.head']={'dtype':'video','shape':[16,16,3]}
(root/'meta/info.json').write_text(json.dumps({'features':features,'fps':10,'total_frames':3,'total_episodes':1}))
rows=[{'observation.state':[0.]*16,'action':[.1]*16,'index':i,'frame_index':i,'episode_index':0,'timestamp':i/10} for i in range(3)]
parquet=root/'data/chunk-000/file-000.parquet';pq.write_table(pa.Table.from_pylist(rows),parquet)
video=root/'videos/observation.images.head/chunk-000/file-000.mp4';video.parent.mkdir(parents=True)
with av.open(str(video),'w') as container:
 stream=container.add_stream('mpeg4',rate=10);stream.width=16;stream.height=16;stream.pix_fmt='yuv420p'
 for i in range(3):
  frame=av.VideoFrame.from_ndarray(np.full((16,16,3),i*20,dtype=np.uint8),format='rgb24')
  for packet in stream.encode(frame):container.mux(packet)
 for packet in stream.encode():container.mux(packet)
(root/'source-receipts.jsonl').write_text(''.join(json.dumps({'frame_index':i,'recorded_monotonic':100+i/10,'sent_action_monotonic':100+i/10,'observation_receipts':{key:100+i/10 for key in ('left_arm','right_arm','left_gripper','right_gripper','camera.head.decoded')}})+'\\n' for i in range(3)))
result=validate_native(root,3,['head']);assert result['samples']==3 and result['videos']['head']==3
rows[1]['action']=[float('nan')]*16;pq.write_table(pa.Table.from_pylist(rows),parquet)
try:validate_native(root,3,['head'])
except ValueError as exc:assert 'vector_invalid' in str(exc)
else:raise AssertionError('corrupt real parquet accepted')
print('real-parquet-video-validation: PASS')
''')
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(SOURCE / 'src'), str(SOURCE / 'tools')]))
    result = subprocess.run([str(python), str(script), str(tmp_path / 'native')],
                            env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert 'PASS' in result.stdout


def test_official_native_data_never_falls_through_to_legacy_training(tmp_path):
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    from xr_lerobot.training import train
    p, job, command, root, ack = episode(tmp_path)
    manifest = seal_episode(p, job, command, ack)
    client = TestClient(create_app(p, discovery=False), base_url='http://testserver:8092')
    response = client.post('/api/v1/training-jobs', json={'dataset_id': manifest['episode_id'], 'preset': 'act', 'steps': 1, 'batch_size': 1})
    assert response.status_code == 409 and '至少一路相机' in response.text
    assert not [j for j in p.db.all('job') if j['kind'] == 'training']
    with pytest.raises(ValueError, match='至少一路相机'):
        train(p, {'spec': {'dataset_id': manifest['episode_id'], 'preset': 'act', 'steps': 1, 'batch_size': 1}})
