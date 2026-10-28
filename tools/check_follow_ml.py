"""Offline software-only export -> GPU fine-tune -> resident live-input inference acceptance.

Creates artificial contract fixtures only under var/checks; never reads a robot,
never publishes a product dataset/model and never dispatches motor commands.
"""
import base64
import json
import os
import subprocess
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from xr_lerobot.artifacts import SCHEMA,digest
from xr_lerobot.action_adapter import JOINT_NAMES
from xr_lerobot.follow_driver import FakeDriver,rehearsal_observation
from export_demonstrations import export

ROOT=Path(__file__).resolve().parents[1]

def main():
    output=ROOT/'var/checks'/('follow-ml-'+str(time.time_ns()));output.mkdir(parents=True)
    folders=[];image=base64.b64decode(rehearsal_observation([0.]*14,['left'])['images']['left'])
    contract={**FakeDriver().contract,'calibration_sha256':'f'*64}
    for eid in ('fixture-a','fixture-b'):
        folder=output/eid;folder.mkdir();(folder/'frames').mkdir();rows=[]
        for i in range(6):
            name=f'frames/{i}.jpg';(folder/name).write_bytes(image)
            rows.append({'joint_names':JOINT_NAMES,'position_rad':[.01+i*.001]*14,'action':[.02+i*.001]*14,'action_seq':i+1,
                'action_age_s':.01,'valid':True,'state_valid':True,'timestamp_s':i*.2,
                'images':{'left':{'path':name,'valid':True,'alignment_bound_s':.02}}})
        (folder/'observations.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))
        manifest={'schema':SCHEMA,'episode_id':eid,'state':'SEALED','category':'trainable','source':'leader','source_kind':'h1-follow',
            'synthetic':False,'task':'Software fixture only: move joints slightly','action_contract':contract,'calibration_version':'f'*64,
            'leader_profile_version':'fixture-v1','mapping_version':'fixture-v1','fps':5,'cameras':['left'],
            'warning':'Artificial validation fixture under var/checks, never real demonstration',
            'files':[{'path':str(f.relative_to(folder)),'size':f.stat().st_size,'sha256':digest(f)} for f in folder.rglob('*') if f.is_file()]}
        (folder/'manifest.json').write_text(json.dumps(manifest));folders.append(folder)
    info=export(folders,output/'lerobot')
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    ds=LeRobotDataset('local/xr_h1_demonstrations',root=output/'lerobot',video_backend='pyav')
    assert ds.features['action']['names']==JOINT_NAMES and len(ds)==12
    print('EXPORT OK: 2 artificial episodes / 12 frames / H1 joint names',flush=True)
    from smolvla_worker import train
    train(output/'lerobot',output/'checkpoint',2,1)
    print('TRAIN + OFFLINE RELOAD OK',flush=True)
    obs=rehearsal_observation([.012]*14,['left'])
    result=subprocess.run([sys.executable,str(ROOT/'tools/live_policy_worker.py'),str(output/'checkpoint/policy')],
        input=json.dumps({'observation':obs,'task':'Software fixture only: move joints slightly'})+'\n',capture_output=True,text=True,timeout=180,
        env={**os.environ,'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1'})
    if result.returncode:raise RuntimeError(result.stderr[-3000:])
    replies=[json.loads(line) for line in result.stdout.splitlines()]
    assert replies[0]['ready'] is True and replies[1]['actions_postprocessed'] is True
    assert len(replies[1]['actions'])==4 and all(len(row)==14 for row in replies[1]['actions'])
    fake=FakeDriver();fake.begin('test',[0]*14,.05,1000)
    for i,row in enumerate(replies[1]['actions']):fake.update('test',i+1,row)
    fake.finish('test')
    report={'scope':'artificial export/GPU training/live-input inference/fake execution only','output':str(output),
        'export':info,'steps':2,'weight_update':json.loads((output/'checkpoint/weight-update.json').read_text()),
        'reload':json.loads((output/'checkpoint/reload.json').read_text()),'live_worker':replies[1],
        'fake_driver_targets':4,'actual_motion_sent':False}
    (ROOT/'var/acceptance-follow-ml.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print('LIVE IMAGE/STATE/TEXT INPUT + POSTPROCESSED 4x14 TARGETS + FAKE DRIVER OK',flush=True)

if __name__=='__main__':main()
