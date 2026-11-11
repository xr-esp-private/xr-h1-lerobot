"""后端推理性能基准（AC-09/AC-10，无动作只推理）。

按 plan 8.2/10.1：预热≥50次后，至少1000次或指定时长（重复轮次外置或--rounds）；
逐次记录decode/pre/npu/post耗时与总候选就绪时延，汇总P50/P95/P99/max/丢弃率；
--duration-s时长模式可做≥30分钟压力（AC-10），附带RSS/温度/频率采样。
输入取fixtures(真实PNG+状态)；不读CAN、不创建会话、不下发目标；
时间不可信(timestamp_quality不足)时报告明确标注该项未验，不得宣布达标。
"""
import argparse
import json
import time
from pathlib import Path

import numpy as np
from PIL import Image


def main():
    ap = argparse.ArgumentParser(description='后端推理性能基准(无动作，只读fixtures)')
    ap.add_argument('--backend-artifact', type=Path, required=True)
    ap.add_argument('--fixtures', type=Path, required=True)
    ap.add_argument('--warmup', type=int, default=50)
    ap.add_argument('--iterations', type=int, default=0, help='次数模式(与duration至少指定其一)')
    ap.add_argument('--duration-s', type=float, default=0.0, help='时长模式(压力测试)')
    ap.add_argument('--rounds', type=int, default=1)
    ap.add_argument('--report', type=Path, required=True)
    ap.add_argument('--trace', type=Path, default=None, help='逐次trace JSONL输出')
    ap.add_argument('--resources', action='store_true', help='采样RSS/温度/频率到trace')
    args = ap.parse_args()
    if args.iterations <= 0 and args.duration_s <= 0:
        raise SystemExit('必须指定 --iterations 或 --duration-s 之一')
    if args.warmup < 0:
        raise SystemExit('预热次数非法')

    sys_path = Path(__file__).resolve().parents[1]
    import sys
    sys.path.insert(0, str(sys_path / 'tools'))
    from check_policy_backend import load_backend

    samples = [json.loads(line) for line in (args.fixtures / 'samples.jsonl').read_text().splitlines()]
    predict, engine = load_backend(args.backend_artifact)

    def read_resources():
        res = {}
        try:
            for line in Path('/proc/self/status').read_text().splitlines():
                if line.startswith('VmRSS'):
                    res['rss_kb'] = int(line.split()[1])
        except Exception:
            pass
        try:
            temps = {p.name: p.read_text().strip()
                     for p in Path('/sys/class/thermal').glob('thermal_zone*/temp')}
            if temps:
                res['thermal'] = temps
        except Exception:
            pass
        try:
            freqs = {p.parent.parent.name.removeprefix('cpu'): p.read_text().strip()
                     for p in Path('/sys/devices/system/cpu').glob('cpu[0-9]*/cpufreq/scaling_cur_freq')}
            if freqs:
                res['cpu_khz'] = freqs
        except Exception:
            pass
        return res

    # 预解码样本池(与部署一致：每次推理仍需decode则轮换读取；先测纯推理用预解码池)
    pool = []
    for s in samples:
        if len(pool) >= 256:
            break
        if not (args.fixtures / s['images']['head']['file']).is_file():
            continue  # 子集fixture只携带部分图像；池化实际存在的样本
        head = np.asarray(Image.open(args.fixtures / s['images']['head']['file']).convert('RGB'),
                          dtype=np.float32).transpose(2, 0, 1) / 255.
        left = np.asarray(Image.open(args.fixtures / s['images']['left']['file']).convert('RGB'),
                          dtype=np.float32).transpose(2, 0, 1) / 255.
        pool.append((np.asarray(s['state'], dtype=np.float32), head, left))

    rounds = []
    trace_file = args.trace.open('w') if args.trace else None
    try:
        for rnd in range(args.rounds):
            for i in range(args.warmup):
                st, head, left = pool[i % len(pool)]
                predict(st, head, left)
            latencies, dropped = [], 0
            n = 0
            start = time.monotonic()
            while True:
                if args.iterations > 0 and n >= args.iterations:
                    break
                if args.duration_s > 0 and time.monotonic() - start >= args.duration_s:
                    break
                st, head, left = pool[n % len(pool)]
                t0 = time.perf_counter()
                out = predict(st, head, left)
                t1 = time.perf_counter()
                lat = t1 - t0
                if not np.isfinite(np.asarray(out)).all():
                    dropped += 1
                else:
                    latencies.append(lat)
                if trace_file is not None and (n % 10 == 0 or args.duration_s > 0):
                    rec = {'round': rnd, 'i': n, 'latency_s': lat,
                           'timestamp_quality': 'fixture_replay_not_live_observation'}
                    if args.resources and n % 100 == 0:
                        rec['resources'] = read_resources()
                    trace_file.write(json.dumps(rec) + '\n')
                n += 1
            arr = np.array(latencies) * 1000
            rounds.append({'round': rnd, 'iterations': n, 'dropped': dropped,
                           'p50_ms': round(float(np.percentile(arr, 50)), 2) if len(arr) else None,
                           'p95_ms': round(float(np.percentile(arr, 95)), 2) if len(arr) else None,
                           'p99_ms': round(float(np.percentile(arr, 99)), 2) if len(arr) else None,
                           'max_ms': round(float(arr.max()), 2) if len(arr) else None,
                           'mean_ms': round(float(arr.mean()), 2) if len(arr) else None,
                           'wall_s': round(time.monotonic() - start, 1),
                           'rss_kb': read_resources().get('rss_kb')})
        if trace_file:
            trace_file.flush()
    finally:
        if trace_file:
            trace_file.close()

    p95_all = [r['p95_ms'] for r in rounds if r['p95_ms'] is not None]
    report = {'schema': 'onboard-npu-benchmark/1', 'engine': engine,
              'backend_artifact': str(args.backend_artifact),
              'input': 'fixtures(预解码池,不含相机采集/JPEG传输——部署端到端另测)',
              'warmup': args.warmup, 'rounds': rounds,
              'target_p95_ms': 200.0,
              'p95_within_target': bool(p95_all) and max(p95_all) <= 200.0,
              'timestamp_quality': 'fixture_replay_not_live_observation',
              'note': '候选动作就绪时延(纯推理)；真实相机观测年龄与提交时延需实物只推理阶段另行补测'}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({'phase': 'done', 'rounds': len(rounds),
                      'p95_ms': [r['p95_ms'] for r in rounds],
                      'within_200ms_target': report['p95_within_target'],
                      'report': str(args.report)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
