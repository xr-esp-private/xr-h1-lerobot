"""Resident GPU policy through the real sender and a fake execution session."""
import json
import time
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from xr_lerobot.core import Platform
from xr_lerobot.follow_sender import run

ROOT=Path(__file__).resolve().parents[1]
report=json.loads((ROOT/'var/acceptance-follow-ml.json').read_text())
check=ROOT/'var/checks'/('follow-control-'+str(time.time_ns()))
p=Platform(check,{'role':'trainer','name':'Software QA only','host':'192.168.5.41','port':8092,'min_free_bytes':0})
p.root=ROOT # tools/ML environment shared read-only; identity/data/jobs remain isolated in check/var.
model=p.var/'models'/'fixture';model.mkdir();(model/'checkpoint').symlink_to(Path(report['output'])/'checkpoint',target_is_directory=True)
(model/'manifest.json').write_text(json.dumps({'policy':'smolvla','files':[],'action_contract':None}))
spec={'mode':'rehearsal','source':'policy','model_id':'fixture','task':'Software fixture only: move joints slightly',
    'target_device_id':None,'duration_s':2,'record':False,'fps':5,'cameras':['left'],'velocity':.05,'ttl_ms':1000,'confirm':False}
j,_=p.new_job('follow-control',spec);run(p,j)
final=p.db.get('job',j['id']);print(json.dumps(final,ensure_ascii=False),flush=True)
assert final['state']=='SUCCEEDED' and final['result']['sent']>=8 and final['result']['execution'] is False
(ROOT/'var/acceptance-follow-control.json').write_text(json.dumps({'scope':'GPU live policy -> sender -> fake execution only','job':final,'actual_motion_sent':False,'isolated_root':str(check)},ensure_ascii=False,indent=2))
