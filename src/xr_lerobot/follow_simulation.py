"""L08a protocol bench. No driver/ROS/CAN imports and no execution switch."""
import hashlib
import json
import math
import threading
import time
import uuid
from .action_adapter import JOINT_NAMES, finite
from .core import Store, safe_id, utc, atomic_json

class Receiver:
    def __init__(self,db,lock=None,clock=time.monotonic):
        self.db=db;self.lock=lock or threading.RLock();self.clock=clock;self.deadlines={}
        for s in db.all('follow-simulation'):
            if s['state']=='ACTIVE':
                s.update(state='INTERRUPTED',ended_at=utc(),reason='receiver_restart');db.put('follow-simulation',s['id'],s)

    def expire(self):
        with self.lock:
            for sid,deadline in list(self.deadlines.items()):
                if self.clock()>=deadline:
                    s=self.db.get('follow-simulation',sid)
                    if s and s['state']=='ACTIVE':
                        s.update(state='EXPIRED',ended_at=utc(),reason='source_timeout');self.db.put('follow-simulation',sid,s)
                    self.deadlines.pop(sid,None)

    def get(self,sid,owner):
        with self.lock:
            self.expire();s=self.db.get('follow-simulation',safe_id(sid))
            if not s:raise FileNotFoundError(sid)
            if owner!='admin' and s['owner']!=owner:raise ValueError('会话属于其他设备')
            return s

    def begin(self,body,owner,key):
        if not key:raise ValueError('需要幂等键')
        safe_id(key)
        if body.get('mode')!='simulation' or body.get('unit')!='rad':raise ValueError('此接口仅接受 simulation / rad，不能驱动电机')
        ttl=body.get('ttl_ms',500)
        if type(ttl) is not int or not 100<=ttl<=3000:raise ValueError('超时需为 100–3000ms')
        for field in ('leader_profile_version','mapping_version'):
            safe_id(body.get(field))
        with self.lock:
            self.expire()
            old=next((s for s in self.db.all('follow-simulation') if s['key']==key and s['owner']==owner),None)
            if old:
                if old['spec']!=body:raise ValueError('幂等键参数不一致')
                return old
            if any(s['state']=='ACTIVE' for s in self.db.all('follow-simulation')):raise ValueError('已有模拟跟随会话')
            s={'id':uuid.uuid4().hex,'owner':owner,'key':key,'spec':body,'mode':'simulation','execution':False,'state':'ACTIVE',
                'created_at':utc(),'seq':-1,'received_count':0,'unit':'rad','joint_names':JOINT_NAMES,'last_target_rad':None}
            self.db.put('follow-simulation',s['id'],s);self.deadlines[s['id']]=self.clock()+ttl/1000
            return s

    def update(self,sid,body,owner):
        with self.lock:
            s=self.get(sid,owner)
            if s['state']!='ACTIVE':raise ValueError('会话已结束，需新建；不会自动恢复')
            if body.get('unit')!='rad' or any(body.get(k)!=s['spec'][k] for k in ('leader_profile_version','mapping_version')):raise ValueError('单位或版本变化')
            seq=body.get('seq');names=body.get('joint_names');values=body.get('position_rad')
            if type(seq) is not int or seq<0 or not isinstance(names,list) or len(names)!=14 or not all(isinstance(n,str) for n in names) or set(names)!=set(JOINT_NAMES) or not isinstance(values,list) or len(values)!=14:raise ValueError('序号或14轴合同错误')
            positions=list(map(finite,values))
            # This is a deliberately bounded synthetic bench range, NOT H1 soft limits.
            if any(abs(v)>1 for v in positions):raise ValueError('模拟测试角度限于 ±1rad，不代表 H1 行程')
            payload_hash=hashlib.sha256(json.dumps(body,sort_keys=True,allow_nan=False).encode()).hexdigest()
            if seq==s['seq']:
                if s['last_payload_hash']!=payload_hash:raise ValueError('同一序号不能修改目标')
                return s # retries never extend watchdog deadlines
            if seq<s['seq']:raise ValueError('拒绝过期或乱序目标')
            s.update(seq=seq,last_payload_hash=payload_hash,last_target_rad=[dict(zip(names,positions))[n] for n in JOINT_NAMES],
                received_count=s['received_count']+1,received_monotonic_s=self.clock(),received_at=utc())
            self.db.put('follow-simulation',sid,s);self.deadlines[sid]=self.clock()+s['spec']['ttl_ms']/1000
            return s

    def stop(self,sid,owner):
        with self.lock:
            s=self.get(sid,owner)
            if s['state']=='ACTIVE':
                s.update(state='STOPPED',ended_at=utc(),reason='explicit_stop');self.db.put('follow-simulation',sid,s)
            self.deadlines.pop(sid,None);return s


def run_test(p,job):
    folder=p.var/'jobs'/job['id'];folder.mkdir()
    stop=p.stops[job['id']];remote=job['spec'].get('target_device_id');client=None;session=None
    with (folder/'output.log').open('w',buffering=1) as log:
        def write(s):log.write(utc()+' '+s+'\n')
        p.update_job(job['id'],state='RUNNING')
        try:
            if remote:
                peer=p.paired(remote)
                if peer['role']!='collector':raise ValueError('目标需为已配对采集端')
                client=p.peer_client(peer,timeout=3)
                def rpc(method,path,body=None):
                    response=client.request(method,'/api/v1/follow-simulation'+path,json=body,
                        headers={'X-Idempotency-Key':job['id']})
                    response.raise_for_status();return response.json()
            else:
                receiver=Receiver(Store(folder/'receiver.sqlite'))
                def rpc(method,path,body=None):
                    if path=='':return receiver.begin(body,'local-test',job['id'])
                    sid=path.split('/')[1]
                    if path.endswith('/targets'):return receiver.update(sid,body,'local-test')
                    if path.endswith('/stop'):return receiver.stop(sid,'local-test')
                    return receiver.get(sid,'local-test')
            write('模拟跟随联调：不连接 Driver1，不发送电机命令；target='+str(remote or '本机模拟接收端'))
            spec={'mode':'simulation','unit':'rad','ttl_ms':500,'leader_profile_version':'synthetic-v1','mapping_version':'synthetic-identity-v1'}
            session=rpc('POST','',spec);sid=session['id']
            assert rpc('POST','',spec)['id']==sid
            acks=[]
            for seq in range(20):
                if stop.is_set() or p.closing.is_set():break
                body={'seq':seq,'unit':'rad','joint_names':JOINT_NAMES,'position_rad':[.03*math.sin(seq*.1+i*.1) for i in range(14)],
                    'leader_profile_version':spec['leader_profile_version'],'mapping_version':spec['mapping_version']}
                start=time.monotonic();ack=rpc('POST','/'+sid+'/targets',body)
                retry=rpc('POST','/'+sid+'/targets',body)
                if ack['received_count']!=retry['received_count']:raise ValueError('重复目标未去重')
                acks.append({'seq':seq,'rtt_s':time.monotonic()-start,'received_count':ack['received_count']})
                write('seq='+str(seq)+' 接收确认 / 重复请求去重通过')
                p.update_job(job['id'],progress=int((seq+1)/20*80));stop.wait(.1)
            ended=rpc('POST','/'+sid+'/stop',{})
            if ended['state']!='STOPPED':raise ValueError('停止确认失败')
            # A separate session intentionally loses its source; no heartbeats.
            expired=None
            if not stop.is_set() and not p.closing.is_set():
                timeout_spec={**spec,'ttl_ms':100}
                if client:
                    response=client.post('/api/v1/follow-simulation',json=timeout_spec,headers={'X-Idempotency-Key':job['id']+'-timeout'})
                    response.raise_for_status();timeout_session=response.json()
                else:timeout_session=receiver.begin(timeout_spec,'local-test',job['id']+'-timeout')
                time.sleep(.2);expired=rpc('GET','/'+timeout_session['id'])
                if expired['state']!='EXPIRED':raise ValueError('断流超时未结束')
                write('主动停止、断流超时通过；不会自动恢复')
            result={'mode':'simulation','execution':False,'source':'synthetic','target_device_id':remote,'session_id':sid,'acks':acks,
                'stop_state':ended['state'],'timeout_state':expired['state'] if expired else None,'trainable':False}
            atomic_json(folder/'result.json',result)
            p.update_job(job['id'],state='CANCELLED' if stop.is_set() or p.closing.is_set() else 'SUCCEEDED',progress=100,result=result)
        finally:
            if session:
                try:rpc('POST','/'+session['id']+'/stop',{})
                except Exception as exc:write('停止确认未收到，接收端 watchdog 结束会话：'+str(exc)[:200])
            if client:client.close()
