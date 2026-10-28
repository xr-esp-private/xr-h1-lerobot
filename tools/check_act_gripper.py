"""Synthetic-only 16-feature ACT train/reload/worker probe. Never opens hardware."""
import base64
import io
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
import numpy as np
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from xr_lerobot.policy_schema import POLICY_NAMES


def main():
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    root=Path(__file__).resolve().parents[1]
    output=root/'var/checks'/('act-gripper-'+str(time.time_ns()));output.mkdir(parents=True)
    features={'observation.state':{'dtype':'float32','shape':(16,),'names':POLICY_NAMES},
        'action':{'dtype':'float32','shape':(16,),'names':POLICY_NAMES},
        'observation.images.left':{'dtype':'image','shape':(64,64,3),'names':['height','width','channels']}}
    dataset=LeRobotDataset.create(repo_id='local/act_gripper_probe',root=output/'dataset',fps=5,robot_type='synthetic',use_videos=False,features=features)
    for episode in range(3):
        for i in range(8):
            q=np.array([.01*i]*14+[.3,.7],dtype=np.float32)
            dataset.add_frame({'observation.state':q,'action':q,'observation.images.left':np.full((64,64,3),80+episode*30,dtype=np.uint8),'task':'synthetic gripper probe'})
        dataset.save_episode()
    dataset.finalize()
    subprocess.run([sys.executable,str(root/'tools/ml_worker.py'),'train',str(output/'dataset'),str(output/'checkpoint'),'act-smoke','2','2'],check=True)
    # Keep trained weights intact. A separate deterministic test fixture checks
    # worker serialization, since two smoke steps do not train a grasping policy.
    fixture=output/'worker-fixture';shutil.copytree(output/'checkpoint/policy',fixture)
    from safetensors.torch import load_file,save_file
    weights=load_file(fixture/'model.safetensors')
    weights['model.action_head.weight'].zero_();weights['model.action_head.bias'].zero_()
    weights['model.action_head.bias'][14]=.3;weights['model.action_head.bias'][15]=.7
    save_file(weights,fixture/'model.safetensors')
    image=io.BytesIO();Image.new('RGB',(64,64),(100,100,100)).save(image,format='JPEG')
    observation={'valid':True,'position_rad':[0.]*14,'gripper_opening':[.3,.7],'gripper_valid':[True,True],
        'gripper_feedback_age_s':[0.,0.],'images':{'left':base64.b64encode(image.getvalue()).decode()}}
    request=json.dumps({'observation':observation,'task':'synthetic'})+'\n'
    proc=subprocess.run([sys.executable,str(root/'tools/live_policy_worker.py'),str(fixture)],input=request,capture_output=True,text=True,timeout=90)
    if proc.returncode:raise RuntimeError(proc.stderr[-2000:])
    lines=[json.loads(line) for line in proc.stdout.splitlines()]
    assert lines[0]['ready'] and lines[1]['actions_postprocessed'],lines
    assert len(lines[1]['actions'][0])==16 and abs(lines[1]['actions'][0][14]-.3)<1e-5 and abs(lines[1]['actions'][0][15]-.7)<1e-5
    evidence={'ok':True,'scope':'synthetic ACT 16-feature train/reload and deterministic worker fixture, no hardware','reload':json.loads((output/'checkpoint/reload.json').read_text()),'worker_shape':[len(lines[1]['actions']),16]}
    (output/'result.json').write_text(json.dumps(evidence,indent=2));print(json.dumps({'output':str(output),**evidence}))

if __name__=='__main__':main()
