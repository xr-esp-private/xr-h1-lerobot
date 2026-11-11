"""P0(wsl-closed-loop-next-plan): 入模记录器与obs_id贯穿的平台侧测试。

- ModelInputRecorder: 有界队列丢弃显式计数、文件落盘、summary如实；
- LivePolicy.predict obs_id不匹配拒绝(经真实worker回显路径在ML venv另测)。
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from xr_lerobot.follow_sender import ModelInputRecorder  # noqa: E402


def test_recorder_bounded_drop_and_summary(tmp_path):
    r = ModelInputRecorder('job-rec-test', tmp_path, maxsize=4)
    for i in range(10):
        r.put('obs', n=i, obs_id='j-%05d' % i, images={'head': 'aGVsbG8='},
              position_rad=[0.0] * 14)
    r.close()
    summary = json.loads((tmp_path / 'jobs' / 'job-rec-test' / 'model-input' / 'summary.json').read_text())
    assert summary['recorded'] + summary['dropped'] == 10
    assert summary['dropped'] >= 6  # 4容量×排空竞争，至少6条被拒
    files = list((tmp_path / 'jobs' / 'job-rec-test' / 'model-input').glob('obs-*.json'))
    jpgs = list((tmp_path / 'jobs' / 'job-rec-test' / 'model-input').glob('obs-*-head.jpg'))
    assert len(files) == summary['recorded'] and len(jpgs) == summary['recorded']
    first = json.loads(files[0].read_text())
    assert first['obs_id'].startswith('j-') and 'kind' not in first


def test_recorder_predictions_events_jsonl(tmp_path):
    r = ModelInputRecorder('job-rec2', tmp_path, maxsize=16)
    r.put('predictions', obs_id='j-1', actions=[[0.1] * 16], inference_ms=12.5)
    r.put('events', t_monotonic_s=1.0, chunk_send=1, executed_points=8)
    r.close()
    d = tmp_path / 'jobs' / 'job-rec2' / 'model-input'
    preds = [json.loads(l) for l in (d / 'predictions.jsonl').read_text().splitlines()]
    events = [json.loads(l) for l in (d / 'events.jsonl').read_text().splitlines()]
    assert preds[0]['obs_id'] == 'j-1' and len(preds[0]['actions'][0]) == 16
    assert events[0]['executed_points'] == 8
    summary = json.loads((d / 'summary.json').read_text())
    assert summary == {'recorded': 2, 'dropped': 0}
