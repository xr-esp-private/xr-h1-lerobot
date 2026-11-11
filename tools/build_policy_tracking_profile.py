"""Build model-bound grasp timing tolerances from its actual demonstration export.

Run in the ML environment. This measures normal action-feedback differences;
it does not alter calibration, gains, model weights, or requested joint angles.
"""
import argparse,json,math
from pathlib import Path
import pyarrow.parquet as pq


def percentile(values,p):
    values=sorted(values);x=(len(values)-1)*p;i=int(x);f=x-i
    return values[i]*(1-f)+values[min(i+1,len(values)-1)]*f


def build(root,model_id):
    manifest=json.loads((root/'var/models'/model_id/'manifest.json').read_text())
    dataset=root/'var/datasets'/manifest['dataset_id']
    source=json.loads((dataset/'manifest.json').read_text());groups={}
    for path in (dataset/'lerobot/data').rglob('*.parquet'):
        for row in pq.read_table(path).to_pylist():
            window=source['exported_windows'][row['episode_index']]
            groups.setdefault(window['episode_id'],[]).append((window['first_timestamp_s']+row['frame_index']/source['fps'],row))
    active=manifest.get('active_side','both');tolerances=[math.radians(.5)]*14;cases={}
    for side,base,grip in [('left',0,14),('right',7,15)]:
        if active not in ('both',side):continue
        examples=[]
        for sid,rows in groups.items():
            previous=1.
            for t,r in sorted(rows,key=lambda v:v[0]):
                opening=r['action'][grip]
                if previous>=.9 and opening<.9:
                    errors=[r['action'][base+j]-r['observation.state'][base+j] for j in range(6)]
                    if not all(math.isfinite(v) for v in errors):raise ValueError('nonfinite tracking example')
                    examples.append({'source':sid,'t_s':t,'error_rad':errors});break
                previous=opening
        if len(examples)<10:raise ValueError('need >=10 source episodes with closing transition: '+side)
        for j in range(6):
            value=max(math.radians(.5),percentile([abs(r['error_rad'][j]) for r in examples],.95)+math.radians(.35))
            if value>math.radians(5):raise ValueError('tracking tolerance exceeds 5deg; inspect demonstrations')
            tolerances[base+j]=value
        cases[side]=examples
    if not cases:raise ValueError('no active-side examples')
    return {'version':1,'model_id':model_id,'dataset_id':manifest['dataset_id'],
            'calibration_sha256':manifest['action_contract']['calibration_sha256'],
            'method':'source episode first opening<0.9; abs action-feedback p95 + 0.35deg, floor0.5deg',
            'tolerance_rad':tolerances,'examples':cases}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('model_id');parser.add_argument('--root',type=Path,default=Path('.'))
    args=parser.parse_args();profile=build(args.root,args.model_id)
    path=args.root/'var/policy-tracking'/(args.model_id+'.json');path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(profile,ensure_ascii=False,indent=2)+'\n')
    print(path);print('tolerances deg:',[round(math.degrees(v),3) for v in profile['tolerance_rad']])
