"""HTTP sample training acceptance; creates labeled artificial data, never motion."""
import argparse
import json
import time
from pathlib import Path
import httpx

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--url',default='http://localhost:8092')
    parser.add_argument('--expected-device',required=True,choices=['cpu','cuda'])
    parser.add_argument('--preset',action='append',choices=['act-smoke','smolvla'])
    args=parser.parse_args();presets=args.preset or ['act-smoke','smolvla']
    client=httpx.Client(base_url=args.url+'/api/v1/',trust_env=False,timeout=30)
    def call(path,body=None):
        r=client.get(path) if body is None else client.post(path,json=body)
        r.raise_for_status();return r.json()
    def wait(job):
        began=time.monotonic()
        while time.monotonic()-began<360:
            j=call('jobs/'+job['id'])
            if j['state']=='SUCCEEDED':return j
            if j['state'] in ['FAILED','CANCELLED','INTERRUPTED']:raise RuntimeError(str(j))
            time.sleep(.5)
        call('jobs/'+job['id']+'/cancel',{})
        raise TimeoutError('job exceeded 360s, cancellation requested')
    cap=call('capabilities')
    assert cap['role']=='trainer' and cap['train'] and cap['ml']['device']==args.expected_device
    active=[j for j in call('jobs') if j['kind'] in ['training','inference','follow-control'] and j['state'] in ['QUEUED','RUNNING','VALIDATING']]
    assert not active,'do not interrupt an existing ML task'
    report={'url':args.url,'capabilities':cap,'jobs':[],'actual_motion_sent':False,'synthetic_data_only':True}
    for preset in presets:
        sample=wait(call('datasets/sample',{'preset':preset}))
        trained=wait(call('training-jobs',{'preset':preset,'dataset_id':sample['dataset_id'],'steps':1,'batch_size':1}))
        model=next(m for m in call('models') if m['episode_id']==trained['model_id'])
        assert model['training']['device']==args.expected_device and model['environment']['device']==args.expected_device
        checkpoint=ROOT/'var/jobs'/trained['id']/'checkpoints'
        update=json.loads((checkpoint/'weight-update.json').read_text());reload=json.loads((checkpoint/'reload.json').read_text())
        assert update['max_abs_change']>0 and reload['ok'] and reload['device']==args.expected_device
        entry={'preset':preset,'sample':sample,'training':trained,'model':model,'weight_update':update,'reload':reload}
        if preset=='smolvla':
            inference=wait(call('inference-jobs',{'model_id':trained['model_id'],'task':'Move the synthetic joints forward'}))
            assert inference['result']['shape']==[1,4,14] and inference['result']['actions_postprocessed']
            assert inference['result']['device']==args.expected_device
            entry['inference']=inference
        report['jobs'].append(entry)
        print(json.dumps({'preset':preset,'state':'SUCCEEDED','device':args.expected_device,'job':trained['id']}),flush=True)
    report['completed']=True
    (ROOT/'var/acceptance-auto-training.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    client.close();print('AUTO_TRAINING_API_SUCCESS',flush=True)


if __name__=='__main__':main()
