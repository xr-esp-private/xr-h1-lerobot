"""Isolated ROS worker manager. TLS controls sessions; signed ROS frames carry targets."""
import copy,importlib.util,ipaddress,json,os,secrets,select,shlex,socket,subprocess,threading,time
from pathlib import Path
from urllib.parse import urlparse

def dds_peer_addresses(peer_rows,own):
    """DDS静态Peer地址：优先mDNS自愈的peer_url，配对时写入的url仅兜底。

    2026-11-09用户定稿：配对库peer.url只在配对时写入，DHCP漂移后变死地址
    (两次现场事故：.20→.29→.23)；discovery会持续把对端当前IP刷进peer_url。
    每个对端只取一个地址(先peer_url后url，须与本机同/24)，跨网段忽略。
    """
    network=ipaddress.ip_network(str(own)+'/24',strict=False)
    peers=[]
    for peer in peer_rows:
        address=None
        for field in ('peer_url','url'):
            try:candidate=ipaddress.IPv4Address(urlparse(peer[field]).hostname)
            except (ValueError,KeyError,AttributeError,TypeError):continue
            if candidate in network:address=candidate;break
        if address is not None and str(address) not in peers:peers.append(str(address))
    return peers


class RosTransport:
    def __init__(self,p):
        self.p=p;self.proc=None;self.ipc=None;self.log=None;self.thread=None;self.stop=threading.Event()
        self.worker_stats={};self._ready=False;self.error=None;self.condition=threading.Condition();self.probes={};self.pending_probes={};self.sessions={};self.acks={};self.rejected=0
        self.worker=Path(p.config.get('ros_worker_path',p.root/'tools/ros/teleop_ros_worker.py'))
        self.wire=None
        if self.worker.exists() and self.worker.with_name('teleop_wire.py').exists():
            spec=importlib.util.spec_from_file_location('xr_teleop_wire_runtime',self.worker.with_name('teleop_wire.py'));module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);self.wire=module
    @property
    def ready(self):return bool(self._ready and self.proc and self.proc.poll() is None)
    def status(self):return {'ready':self.ready,'enabled':self.p.config.get('ros_teleop_enabled',False),'domain_id':self.p.config.get('ros_teleop_domain',81),'error':self.error,'rejected_frames':self.rejected,'frequency_hz':50,'wire_version':self.wire.WIRE_VERSION if self.wire else None,'worker_stats':dict(self.worker_stats)}
    def start(self):
        if not self.p.config.get('ros_teleop_enabled'):return
        try:
            if self.wire is None:raise ValueError('ROS worker源码未部署')
            setup=Path('/opt/ros/jazzy/setup.bash')
            if not setup.exists():raise ValueError('未安装ROS2 Jazzy')
            own=ipaddress.IPv4Address(self.p.config['host'])
            peers=dds_peer_addresses(self.p.db.all('peer'),own)
            self.dds_peers=peers
            folder=self.p.var/'ros';folder.mkdir(exist_ok=True)
            xml='<CycloneDDS><Domain><General><Interfaces><NetworkInterface address="'+str(own)+'"/></Interfaces><AllowMulticast>spdp,asm</AllowMulticast><MaxMessageSize>1200B</MaxMessageSize><FragmentSize>1024B</FragmentSize></General><Discovery><Peers>'+''.join('<Peer Address="'+ip+'"/>' for ip in peers)+'</Peers></Discovery></Domain></CycloneDDS>'
            config=folder/'cyclonedds.xml';config.write_text(xml)
            parent,child=socket.socketpair(socket.AF_UNIX,socket.SOCK_DGRAM);parent.setblocking(False)
            parent.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,262144)
            env={**os.environ,'ROS_DOMAIN_ID':str(self.p.config.get('ros_teleop_domain',81)),'RMW_IMPLEMENTATION':'rmw_cyclonedds_cpp','CYCLONEDDS_URI':config.as_uri(),'PYTHONUNBUFFERED':'1','ROS_AUTOMATIC_DISCOVERY_RANGE':'SUBNET'}
            env.pop('ROS_LOCALHOST_ONLY',None);env.pop('ROS_STATIC_PEERS',None)
            command='source '+shlex.quote(str(setup))+' && exec /usr/bin/python3 '+shlex.quote(str(self.worker))+' --fd '+str(child.fileno())+' --role '+shlex.quote(self.p.config['role'])+' --device-id '+shlex.quote(self.p.device_id)
            self.log=(self.p.var/'logs/ros-teleop.log').open('a')
            self.proc=subprocess.Popen(['/bin/bash','-c',command],env=env,pass_fds=(child.fileno(),),stdout=self.log,stderr=self.log)
            child.close();self.ipc=parent
            self.thread=threading.Thread(target=self._read,daemon=True,name='ros-teleop-ipc');self.thread.start()
        except Exception as exc:self.error=str(exc)[:300]
    def send(self,packet):
        if not self.ipc or not self.proc or self.proc.poll() is not None:raise ValueError(self.error or 'ROS2通信进程未就绪')
        # 2026-10-30 用户定稿:发送拥塞(无线DDS写阻塞)绝不杀跟随——短暂重试,
        # 目标帧(kind=target,5fps周期流)到限仍满则丢弃本帧等下一拍;整机端
        # 断流容忍+自动重开流会自愈。控制类消息(probe/stop等)到限仍如实报错。
        data=json.dumps(packet,separators=(',',':'),allow_nan=False).encode()
        deadline=time.monotonic()+.25
        while True:
            try:
                self.ipc.send(data);return
            except BlockingIOError:
                if time.monotonic()>=deadline:
                    if packet.get('kind')=='target':
                        self.dropped=(getattr(self,'dropped',0))+1;return
                    raise ValueError('ROS2发送队列拥塞，请稍候重试')
                time.sleep(.004)
    def ensure_peer(self,did,timeout=5):
        nonce=secrets.token_hex(16);deadline=time.monotonic()+timeout
        with self.condition:self.pending_probes[nonce]=did
        try:
            while time.monotonic()<deadline and not self.stop.is_set():
                if self.proc and self.proc.poll() is not None:raise ValueError('ROS2进程已退出，请查看ros-teleop.log')
                if self.ready:
                    self.send({'kind':'probe','dst':did,'nonce':nonce})
                    with self.condition:
                        self.condition.wait(.1)
                        if self.probes.pop(nonce,None)==did:return True
                else:self.stop.wait(.1)
            tried=getattr(self,'dds_peers',None) or []
            raise ValueError('ROS2跨机探测未通过(DDS对端: '+(', '.join(tried) or '无')+
                ')；若对端IP变化，重启双方服务将按mDNS刷新地址自愈')
        finally:
            with self.condition:self.pending_probes.pop(nonce,None);self.probes.pop(nonce,None)
    def register(self,sid,key):
        with self.condition:self.sessions[sid]=key;self.acks.pop(sid,None)
    def unregister(self,sid):
        with self.condition:self.sessions.pop(sid,None);self.acks.pop(sid,None)
    def publish(self,did,sid,payload):
        with self.condition:key=self.sessions.get(sid)
        if not key:raise ValueError('ROS2会话尚未绑定')
        self.send({'kind':'target','dst':did,'wire':self.wire.sign({'session_id':sid,'destination':did,'payload':payload},key)})
    def latest_ack(self,sid):
        with self.condition:return copy.deepcopy(self.acks.get(sid))
    def _read(self):
        while not self.stop.is_set():
            if self.proc.poll() is not None:
                self._ready=False;self.error='ROS2通信进程退出，请查看ros-teleop.log';break
            if not select.select([self.ipc],[],[],.1)[0]:continue
            frames=[]
            for _ in range(128):
                try:packet=json.loads(self.ipc.recv(65000))
                except BlockingIOError:break
                except (OSError,ValueError):break
                kind=packet.get('kind')
                if kind=='ready':self._ready=True;self.error=None
                elif kind=='stats':self.worker_stats=packet.get('value',{})
                elif kind=='probe_reply':
                    v=packet.get('value',{})
                    if isinstance(v,dict) and v.get('device_id')==packet.get('dst') and v.get('wire_version')==self.wire.WIRE_VERSION and packet.get('data_ready') is True:
                        with self.condition:
                            if self.pending_probes.get(v.get('nonce'))==packet['dst']:
                                self.probes[v['nonce']]=packet['dst'];self.condition.notify_all()
                elif kind=='ack':self._ack(packet.get('wire'))
                elif kind=='frame':frames.append(packet)
            # Authenticate before choosing the newest frame, so garbage cannot replace it.
            latest=None
            for frame in frames:
                try:
                    checked=self._authenticate(frame)
                    if checked and (latest is None or checked[1]['seq']>latest[1]['seq']):latest=checked
                except (ValueError,KeyError,TypeError,AttributeError):self.rejected+=1
            if latest:self._receive(*latest)
    def _ack(self,wire):
        try:
            sid=wire['body']['session_id']
            with self.condition:key=self.sessions.get(sid)
            if not key:return
            body=self.wire.verify(wire,key)
            with self.condition:
                old=self.acks.get(sid)
                if type(body.get('seq')) is not int:return
                if old and body['seq']<=old['seq']:return
                self.acks[sid]={**body,'received_at':time.monotonic()};self.condition.notify_all()
        except (ValueError,KeyError,TypeError,AttributeError):self.rejected+=1
    def _authenticate(self,packet):
        engine=getattr(self.p,'follow_execution',None)
        if engine is None:return None
        wire=packet['wire'];sid=wire['body'].get('session_id')
        with engine.lock:
            if sid!=engine.live_id:return None
            s=engine.get(sid,'admin')
            if s['state']!='ACTIVE' or s['spec'].get('transport')!='ros2':return None
            body=self.wire.verify(wire,s['ros_key'])
            if body.get('destination')!=self.p.device_id:raise ValueError('ROS目标设备不匹配')
            at=packet.get('received_at')
            # 目标是绝对逻辑角：晚到但仍在TTL预算内的帧仍安全可用，与worker的
            # QoS lifespan同步放宽，避免无线抖动把可用帧当作陈旧帧丢弃。
            if not isinstance(at,(int,float)) or not 0<=time.monotonic()-at<=.5:raise ValueError('ROS帧已陈旧')
            payload=body['payload']
            if type(payload.get('seq')) is not int:raise ValueError('ROS序号无效')
            if payload['seq']<=s['seq']:return None
            return s,payload
    def _receive(self,s,payload):
        engine=self.p.follow_execution;sid=s['id'];seq=payload['seq']
        try:
            if payload.get('stop') is True:
                fault=payload.get('fault')
                if fault is not None and (not isinstance(fault,str) or len(fault)>1000):raise ValueError('停止原因错误')
                engine.stop(sid,s['owner'],'capture_fault:'+fault if fault else 'ros_operator_stop');ack={'seq':seq,'accepted':True,'stopped':True}
            else:
                result=engine.update(sid,payload,s['owner'],origin='ros2')
                try:state=engine.snapshot(max_age=.05)
                except Exception as snapshot_exc:
                    # update()成功后会话可能立即被poll()终止；原始“无活动驱动”文案
                    # 掩盖真实终止原因，这里向操作端透传会话记录里的问题。
                    ended=engine.get(sid,s['owner'])
                    reason=ended.get('reason') or ended.get('state')
                    raise ValueError('会话已终止:'+str(reason)) if reason else snapshot_exc
                ack={'seq':result['seq'],'accepted':True,'position_rad':state['position_rad'],'feedback_age_s':state['feedback_age_s'],'received_count':result['received_count'],'update_ms':result['update_ms'],
                    'joint_limit_names':result.get('joint_limit_names',[]),
                    'velocity_limited':s['spec'].get('speed_mode')!='source' and any(abs(v)>s['spec']['velocity'] for v in payload.get('velocity_rad_s',[]))}
        except Exception as exc:
            ack={'seq':seq,'accepted':False,'error':str(exc)[:300]}
            try:engine.stop(sid,s['owner'],'ros_target_rejected')
            except Exception:pass
        try:self.send({'kind':'ack_publish','wire':self.wire.sign({'session_id':sid,**ack},s['ros_key'])})
        except ValueError:pass
    def close(self):
        self.stop.set();self._ready=False
        if self.proc:
            self.proc.terminate()
            try:self.proc.wait(3)
            except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait()
        if self.thread:self.thread.join(1)
        if self.ipc:self.ipc.close()
        if self.log:self.log.close()
