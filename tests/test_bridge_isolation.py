import subprocess
import sys
from pathlib import Path


def test_system_bridge_stream_operations_need_no_site_packages():
    root=Path(__file__).resolve().parents[1]
    script=r'''
import runpy,json,hashlib
from pathlib import Path
m=runpy.run_path(BRIDGE,run_name='isolated_bridge')
fn=m['stream_operation'];names=m['contract'](json.dumps({'applied':True,'joints':{f'{s}_joint_{i}':{'direction':1,'motor_reference_rad':0} for s in ('left','right') for i in range(1,8)}}).encode())['joint_names']
raw=json.dumps({'applied':True,'joints':{n:{'direction':1,'motor_reference_rad':0} for n in names}}).encode()
class File:
 def read_bytes(self):return raw
fn.__globals__['Path']=lambda value:File()
class Backend:
 def __init__(self):self.calls=[]
 def call(self,method,signature=None,values=()):
  self.calls.append(method)
  if method=='GetState':return (json.dumps({'backend':'vendor_ros','coordinate_space':'logical_joint','execution_limits':{'maximum_effort_nm':1},'calibration':{'command_ready':True},'contract_version':3,'stream_protocol':1,'stream_velocity_protocol':1,'calibration_sha256':hashlib.sha256(raw).hexdigest(),
   'joints':[{'side':n.split('_')[0],'index':int(n[-1]),'joint_position_rad':0,'rated_effort_nm':1,'valid':True,'feedback_age_us':0} for n in names]}),)
  return (True,'ok','')
b=Backend()
for op in ('snapshot','stream_begin','stream_update','stream_finish'):
 result=fn(b,{'operation':op,'id':'fixture','positions':[0]*14,'velocity':.05,'ttl_ms':1000,'seq':1})
 assert result.get('accepted',result.get('valid'))
result=fn(b,{'operation':'stream_update','id':'fixture','positions':[0]*14,'velocities':[.1]*14,'seq':2})
assert result['accepted'] and b.calls.count('UpdateJointStreamWithVelocity')==2
assert b.calls.count('BeginJointStream')==2 and b.calls.count('FinishJointStream')==2
assert 'xr_lerobot.core' not in __import__('sys').modules
print('stdlib-only bridge begin/update/finish passed with fake backend')
'''
    result=subprocess.run([sys.executable,'-S','-c','BRIDGE='+repr(str(root/'tools/driver_bridge.py'))+'\n'+script],capture_output=True,text=True)
    assert result.returncode==0,result.stderr


def test_system_driver_waits_for_worker_before_command_timeout(tmp_path,monkeypatch):
    import os
    from types import SimpleNamespace
    from xr_lerobot import follow_driver
    root=tmp_path
    (root/'var/logs').mkdir(parents=True)
    setup=root/'setup.bash';setup.write_text('')
    monkeypatch.setenv('XR_GATEWAY_SETUP',str(setup))
    original=follow_driver.subprocess.Popen
    commands=[]
    worker="import time,json,sys; time.sleep(.3); print(json.dumps({'ready':True}),flush=True); line=sys.stdin.readline(); print(json.dumps({'ok':True,'result':{'snapshot':True}}),flush=True); sys.stdin.read()"
    def launch(command,**kwargs):
        commands.append(command)
        return original([sys.executable,'-u','-c',worker],**kwargs)
    monkeypatch.setattr(follow_driver.subprocess,'Popen',launch)
    driver=follow_driver.SystemDriver(SimpleNamespace(root=root,var=root/'var',config={}))
    try:
        assert driver.call('snapshot',timeout_s=.2)=={'snapshot':True}
        assert '--ready-handshake' in commands[0][-1]
    finally:driver.close()
