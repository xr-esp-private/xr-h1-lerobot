"""Offline CPU feasibility benchmark; artificial data, no platform service or motors."""
import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
import psutil

ROOT=Path(__file__).resolve().parents[1]

def run_phase(argv,name,*,output,env,measurements,timeout=1200):
    began=time.monotonic();peak=0;min_available=psutil.virtual_memory().available;error=None
    with (output/(name+'.log')).open('w') as log:
        proc=subprocess.Popen(argv,stdout=log,stderr=subprocess.STDOUT,env=env,cwd=ROOT,start_new_session=True)
        try:
            root=psutil.Process(proc.pid)
            while proc.poll() is None:
                available=psutil.virtual_memory().available;min_available=min(min_available,available)
                members=[root]+root.children(recursive=True);rss=0
                for member in members:
                    try:rss+=member.memory_info().rss
                    except psutil.NoSuchProcess:pass
                peak=max(peak,rss)
                if available<1536*1024**2:error='可用内存低于1.5GiB，终止验证';break
                if time.monotonic()-began>timeout:error='阶段超时，终止验证';break
                time.sleep(.2)
        finally:
            if proc.poll() is None:
                import signal
                os.killpg(proc.pid,signal.SIGTERM)
                try:proc.wait(5)
                except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
            result={'phase':name,'returncode':proc.returncode,'elapsed_s':time.monotonic()-began,
                'process_tree_peak_rss_bytes':peak,'system_min_available_bytes':min_available,'error':error}
            measurements.append(result);(output/'resources.json').write_text(json.dumps(measurements,indent=2));print(json.dumps(result),flush=True)
    if error or proc.returncode:raise RuntimeError(name+' failed: '+str(error)+'; see '+str(output/(name+'.log')))

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--steps',type=int,default=5);parser.add_argument('--threads',type=int,default=4)
    args=parser.parse_args()
    if not 1<=args.steps<=100 or not 1<=args.threads<=16:parser.error('验证步数1..100，线程1..16')
    output=ROOT/'var/checks'/('cpu-'+str(time.time_ns()));output.mkdir(parents=True)
    env={**os.environ,'XR_ML_DEVICE':'cpu','XR_ML_THREADS':str(args.threads),'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1',
        'PYTHONUNBUFFERED':'1','OMP_NUM_THREADS':str(args.threads),'MKL_NUM_THREADS':str(args.threads)}
    measurements=[]
    from functools import partial
    run=partial(run_phase,output=output,env=env,measurements=measurements)
    import torch
    assert torch.version.cuda is None and torch.cuda.is_available() is False,'需CPU版torch，不借用GPU'
    from smolvla_worker import assets,sha256
    base,vlm=assets();expected='7cd549ac2351fb069c0ddb3c34ad2d09cfc92b56a15dccdfc2e41467aaca01eb'
    assert sha256(base/'model.safetensors')==expected,'基础权重哈希错误'
    run([sys.executable,str(ROOT/'tools/smolvla_worker.py'),'sample',str(output/'dataset')],'sample',120)
    run([sys.executable,str(ROOT/'tools/ml_worker.py'),'train',str(output/'dataset'),str(output/'checkpoint'),'smolvla',str(args.steps),'1'],'train-and-independent-reload')
    update=json.loads((output/'checkpoint/weight-update.json').read_text());reload=json.loads((output/'checkpoint/reload.json').read_text());metrics=json.loads((output/'checkpoint/metrics.json').read_text())
    assert update['max_abs_change']>0 and update['device']=='cpu' and reload['ok'] and reload['device']=='cpu'
    assert reload['shape']==[1,4,14] and reload['actions_postprocessed'] is True
    steady=[m['step_s'] for m in metrics[1:]] or [metrics[0]['step_s']]
    import platform
    report={'scope':'customer laptop CPU SmolVLA feasibility, artificial dataset only','root':str(ROOT),'output':str(output),
        'hostname':platform.node(),'torch':torch.__version__,'compiled_cuda':torch.version.cuda,'device':'cpu','threads':args.threads,
        'steps':args.steps,'batch_size':1,'source_image_shape':[64,64,3],'base_sha256':expected,
        'source_revision':__import__('importlib.metadata',fromlist=['version']).version('lerobot'),
        'weight_update':update,'metrics':metrics,'mean_step_s_excluding_first':statistics.mean(steady),
        'reload':reload,'resources':measurements,'actual_motion_sent':False,
        'limitations':['synthetic 48 frames / 4 episodes, not real H1 task success','frozen VLM/vision per saved config; not full model fine-tuning','no video decode benchmark, no sustained thermal test','CPU real-time robot control not validated']}
    (ROOT/'var/acceptance-cpu-training.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print('CPU_TRAINING_SUCCESS '+json.dumps({'steps':args.steps,'mean_step_s':report['mean_step_s_excluding_first'],'update':update['max_abs_change'],'inference_s':reload['latency_s'],'peak_tree_GiB':max(m['process_tree_peak_rss_bytes'] for m in measurements)/1024**3}),flush=True)

if __name__=='__main__':main()
