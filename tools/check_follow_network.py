"""Deployed platform-only rehearsal. Never reads or commands Driver1/CAN."""
import json,time,uuid
from acceptance import ROOT,clients,call,wait
from xr_lerobot.action_adapter import JOINT_NAMES

pc,h1=clients
caps=[call(c,'capabilities') for c in clients]
assert all(c['follow_execution'] is False and c['follow_rehearsal'] is True for c in caps)
did=call(h1,'identity')['device_id']
job=call(pc,'follow-jobs',{'target_device_id':did,'mode':'rehearsal','source':'synthetic','task':'软件跨机验收，无电机动作',
    'duration_s':2,'record':False,'ttl_ms':1000})
final=wait(pc,job)
assert final['result']['execution'] is False and final['result']['sent']>=10 and final['result']['session_state']=='STOPPED'
key=uuid.uuid4().hex
spec={'mode':'rehearsal','source':'leader','record':False,'ttl_ms':200,'leader_profile_version':'synthetic-v1','mapping_version':'identity-v1'}
r=h1.post('/api/v1/follow-sessions',json=spec,headers={'X-Idempotency-Key':key});r.raise_for_status();session=r.json();sid=session['id']
body={'seq':1,'position_rad':[.01]*14,'unit':'rad','joint_names':JOINT_NAMES,'leader_profile_version':'synthetic-v1','mapping_version':'identity-v1'}
ack=call(h1,'follow-sessions/'+sid+'/targets',body)
assert ack==call(h1,'follow-sessions/'+sid+'/targets',body)
time.sleep(.4)
expired=call(h1,'follow-sessions/'+sid)
assert expired['state']=='EXPIRED' and expired['received_count']==1 and expired['execution'] is False
assert h1.post('/api/v1/follow-sessions/'+sid+'/targets',json={**body,'seq':2}).status_code==409
r=h1.post('/api/v1/follow-sessions',json={**spec,'mode':'hardware','confirm':True},headers={'X-Idempotency-Key':uuid.uuid4().hex})
assert r.status_code==409
before=[j for j in call(pc,'jobs') if j['kind']=='follow-control' and j['spec'].get('target_device_id') is None]
report={'updated_at':time.time(),'scope':'deployed platform software rehearsal only','actual_motion_sent':False,
    'robot_driver_deployed':False,'hardware_enabled':False,'capabilities':caps,'network_job':final,'expiry_session':expired,
    'duplicate_ack':ack,'hardware_request_rejected':True,'local_ui_job':before[0] if before else None,
    'deployment_hash_count':len(json.loads((ROOT/'var/acceptance-deployment.json').read_text())['source_hashes']),
    'software_tests':{'platform_pytest':140,'driver_ctest':9,'gateway_pure_tests':13,'local_ros_build':['xr_arm_driver','xr_motion_guard'],'vue_build':True},
    'ml_evidence':'acceptance-follow-ml.json','continuous_gpu_evidence':'acceptance-follow-control.json'}
(ROOT/'var/acceptance-follow-execution.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print(json.dumps({'network_job':final['id'],'sent':final['result']['sent'],'state':final['state'],'expiry':expired['state'],'execution':False},ensure_ascii=False),flush=True)
