"""Synthetic, no-ROS acceptance of the real native API→train→model→infer path.

Run with .venv-agent; dataset and policies run only in .venv-official. Artifacts
stay in var/checks, never the production dataset/model directories.
"""
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import time
import uuid

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / 'src'))


def make_dataset(root):
    import numpy as np
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    from xr_lerobot.official_contract import FEATURE_NAMES
    features = {key: {'dtype': 'float32', 'shape': (16,), 'names': list(FEATURE_NAMES)}
                for key in ('observation.state', 'action')}
    features['observation.images.head'] = {'dtype': 'video', 'shape': (64, 64, 3),
                                         'names': ['height', 'width', 'channels']}
    dataset = LeRobotDataset.create(repo_id='xr/nativefixture', root=str(root), fps=10,
                                   robot_type='synthetic-official-h1-schema', features=features, use_videos=True)
    for episode in range(2):
        for i in range(16):
            state = (np.sin(np.arange(16, dtype=np.float32) * .1 + i * .05 + episode * .2) * .15).astype(np.float32)
            state[7] = .3 + i * .01; state[15] = .6 - i * .01
            image = np.zeros((64, 64, 3), dtype=np.uint8)
            image[:, (i * 3) % 50:(i * 3) % 50 + 8, episode] = 150
            dataset.add_frame({'observation.state': state, 'action': state.copy(),
                               'observation.images.head': image, 'task': 'synthetic native acceptance only'})
        dataset.save_episode()
    dataset.finalize()


def wait_job(p, jid):
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        job = p.db.get('job', jid)
        if job['state'] in ('SUCCEEDED', 'FAILED', 'CANCELLED', 'INTERRUPTED'):
            if job['state'] != 'SUCCEEDED':
                raise RuntimeError(json.dumps(job, ensure_ascii=False))
            return job
        time.sleep(.2)
    p.stops[jid].set()
    raise TimeoutError('native acceptance job timeout: ' + jid)


def main():
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    from xr_lerobot.core import Platform, atomic_json
    from xr_lerobot.training import seal
    from xr_lerobot.official_contract import ENGINE, action_contract
    folder = SOURCE / 'var/checks/official-training-061' / ('run-' + uuid.uuid4().hex[:12])
    folder.mkdir()
    p = Platform(folder, {'role': 'trainer', 'name': 'native acceptance', 'host': '127.0.0.1',
                          'port': 8092, 'min_free_bytes': 0})
    p.root = SOURCE
    p.config['official_ml'] = {'python': str(SOURCE / '.venv-official/bin/python'), 'device': 'cpu'}
    dataset = p.var / 'datasets/nativefixture'; dataset.mkdir()
    with (folder / 'fixture.log').open('w') as log:
        subprocess.run([p.config['official_ml']['python'], str(Path(__file__)), '--make-dataset', str(dataset / 'lerobot')],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    seal(dataset, 'nativefixture', {'kind': 'dataset', 'engine': ENGINE, 'action_contract': action_contract(),
        'task': 'synthetic native acceptance only', 'source_kind': 'official-acceptance-fixture',
        'robot_model': 'synthetic-official-h1-schema', 'provenance': 'synthetic acceptance, no physical recording'})
    client = TestClient(create_app(p, discovery=False), base_url='http://testserver:8092')
    response = client.post('/api/v1/training-jobs', json={'dataset_id': 'nativefixture', 'preset': 'act-smoke',
                                                       'steps': 2, 'batch_size': 1})
    response.raise_for_status()
    training = wait_job(p, response.json()['id'])
    metrics = []
    for line in (p.var / 'jobs' / training['id'] / 'output.log').read_text().splitlines():
        try: metric = json.loads(line)
        except json.JSONDecodeError: continue
        if metric.get('phase') == 'training': metrics.append(metric)
    assert [metric['step'] for metric in metrics] == [1, 2]
    model_id = training['model_id']
    response = client.post('/api/v1/inference-jobs', json={'model_id': model_id, 'task': 'synthetic native acceptance only'})
    response.raise_for_status()
    inference = wait_job(p, response.json()['id'])
    collector = Platform(folder / 'collector', {'role': 'collector', 'name': 'native install acceptance',
                         'host': '127.0.0.1', 'port': 8092, 'min_free_bytes': 0})
    collector.root = SOURCE
    collector.config['official_ml'] = dict(p.config['official_ml'])
    shutil.copytree(p.var / 'models' / model_id, collector.var / 'models' / model_id)
    install_client = TestClient(create_app(collector, discovery=False), base_url='http://testserver:8092')
    response = install_client.post('/api/v1/model-installations', json={'model_id': model_id})
    response.raise_for_status()
    installed = response.json()
    assert installed['engine'] == ENGINE and installed['execution_authorized'] is False
    assert inference['result']['execution'] is False and len(inference['result']['raw_action']) == 16
    report = {'ok': True, 'folder': str(folder), 'training_job_id': training['id'], 'model_id': model_id,
              'inference_job_id': inference['id'], 'training_result': training['result'], 'installation': installed,
              'training_metrics': metrics,
              'scope': 'synthetic API/native training/strict reload/offline inference/install only; no ROS or robot'}
    atomic_json(folder / 'acceptance.json', report)
    atomic_json(folder.parent / 'latest-acceptance.json', {'folder': str(folder), 'ok': True})
    print(json.dumps({'ok': True, 'folder': str(folder)}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--make-dataset':
        make_dataset(Path(sys.argv[2]))
    else:
        main()
