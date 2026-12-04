"""Collector-local action/cache timing; never compares clocks across machines."""
from contextlib import nullcontext
import copy
import json
import math
import os
import subprocess
import threading
import time
import httpx
from .core import SCHEMA,atomic_json,digest,safe_file,utc
from .action_adapter import JOINT_NAMES
from .policy_schema import POLICY_NAMES,feedback,grippers
from .follow_driver import vector


class ActionRecorder:
    def __init__(self,p,session,snapshot,camera=None,ros_feed=None):
        self.p=p;self.session=session;self.snapshot=snapshot;self.camera=camera;self.lock=threading.Lock()
        # 采集端ROS相机直订阅(配置开启时):帧龄用真实采集时间换算,对齐
        # 预算从缓存收据估计(~0.27s)降到采集间隔(~0.02s);不可用时自动回退HTTP。
        if ros_feed is None:
            from .camera_feed import ensure as _ensure_feed
            ros_feed=_ensure_feed(p)
        self.ros_feed=ros_feed
        self.wired=session['spec'].get('wired_h1') is True
        if self.ros_feed is not None and not self.wired:
            self.ros_feed.set_subscription(True)
        self.latest=None;self.stop=threading.Event();self.failed=threading.Event();self.errors=[]
        self.job,_=p.new_job('follow-recording',{'session_id':session['id'],'task':session['spec']['task']})
        self.folder=p.var/'datasets'/self.job['id']
        # 2026-11-03 用户要求:作业环境(升降/头部/起始关节角)在录制起点采样——
        # 封存时手臂已在段末,那时读不到起点;随manifest透传到模型,运行前恢复。
        self.environment=None
        try:
            from .follow_driver import lift_state,head_state
            environment={}
            if self.wired:
                head=snapshot();lift=head.get('lift_position_m')
            else:
                lift=lift_state(p).get('lift_position_m');head=head_state(p)
            if isinstance(lift,(int,float)):environment['lift_position_m']=float(lift)
            if isinstance(head.get('head_pitch_deg'),(int,float)):
                environment['head']={'pitch_deg':head['head_pitch_deg'],'yaw_deg':head['head_yaw_deg']}
            q=session.get('last_target_rad')
            if q:environment['position_rad']=[float(v) for v in q]
            if environment:self.environment=environment
        except Exception:
            self.environment=None  # 快照失败不阻断录制;运行时退回人工确认
        try:self.folder.mkdir(exist_ok=False)
        except Exception as exc:
            p.update_job(self.job['id'],state='FAILED',error=str(exc)[:500]);raise
        if isinstance(session['spec'].get('work_pose'),dict):
            self.environment={**(self.environment or {}),**copy.deepcopy(session['spec']['work_pose'])}
        self.thread=threading.Thread(target=self.run,daemon=True,name='follow-recorder');self.thread.start()

    def accepted(self,ack):
        with self.lock:self.latest=copy.deepcopy(ack)
    def finish(self,wait=False):
        self.stop.set()
        if wait:self.thread.join(6)

    def run(self):
        rows=[];sequences={};began=time.monotonic();spec=self.session['spec'];period=1/spec['fps']
        last_ack_seq=0;last_cam_seq={}
        self.p.update_job(self.job['id'],state='RECORDING',episode_id=self.job['id'])
        try:
            console=(nullcontext() if self.wired else
                     httpx.Client(base_url=self.p.config.get('console_url','http://127.0.0.1:8088'),timeout=1,trust_env=False))
            with console as client, (self.folder/'observations.jsonl').open('w') as out:
                while not self.stop.is_set() and not self.p.closing.is_set():
                    started=time.monotonic();self.p.free_check()
                    # 2026-10-27 用户要求提高达标率：无效帧双主因是采样瞬间"最新动作
                    # 已老(中位167ms)+相机帧已老(中位107ms)"。采样前等"新动作到达+
                    # 各相机新帧到达"再落笔（最多等到本周期90%），两分量同时压到下界。
                    def cams_fresh():
                        if self.ros_feed is None:return True
                        for c in spec['cameras']:
                            try:f=self.ros_feed.frame(c,timeout=.02)
                            except Exception:f=None
                            if f is not None and str(f['seq'])==last_cam_seq.get(c):return False
                        return True
                    def fresh():
                        with self.lock:a=copy.deepcopy(self.latest)
                        if not a or a.get('phase')!='following' or a.get('seq',0)<=last_ack_seq:return False
                        return cams_fresh()
                    while time.monotonic()<started+period*.9 and not fresh():
                        if self.stop.is_set() or self.p.closing.is_set():break
                        self.stop.wait(.005)
                    with self.lock:ack=copy.deepcopy(self.latest)
                    if ack is None or ack.get('phase')!='following':self.stop.wait(.02);continue
                    if ack.get('capture_state') is not None and ack['capture_state']!='RECORDING':self.stop.wait(.02);continue
                    # 2026-10-30 用户定稿:单拍数据毛刺(如顶限位时反馈闪NaN)只跳过
                    # 该拍继续录,绝不断段——此前vector()抛"动作必须为有限数值"直接
                    # 判死整段(91.7%有效的段报废)。
                    try:
                        state=self.snapshot();state_at=time.monotonic();q=vector(state['position_rad'])
                        if self.wired and not state.get('valid'):raise ValueError('有线整机关节反馈已失效')
                    except ValueError:
                        if self.wired:raise
                        self.skipped=(getattr(self,'skipped',0))+1;self.stop.wait(.02);continue
                    row={'index':len(rows),'timestamp_s':state_at-began,'utc':utc(),'joint_names':JOINT_NAMES,
                        'position_rad':q,'state_valid':bool(state['valid']),'state_feedback_age_s':state['feedback_age_s'],
                        'action_phase':ack['phase'],'action':ack['position_rad'],'action_seq':ack['seq'],'action_accepted_at':ack['accepted_at'],
                        'action_age_s':state_at-ack['accepted_monotonic_s'],'leader_observation':ack.get('leader_observation'),
                        'gripper_position':ack.get('gripper_position'),'gripper_opening':state.get('gripper_opening'),'images':{}}
                    if self.wired:
                        published=ack.get('driver',{})
                        if published.get('delivery')!='published':raise ValueError('缺少本地 ROS 发布记录')
                        row.update(action=vector(published['published_position_rad']),
                                   action_delivery='published',action_published_at=row.pop('action_accepted_at'))
                        if row.get('gripper_position') is None:row['gripper_position']=[-1.,-1.]
                    row.update(gripper_valid=state.get('gripper_valid'),gripper_feedback_age_s=state.get('gripper_feedback_age_s'),
                        active_side=spec.get('active_side','both'),capture_generation=ack.get('capture_generation'),capture_state=ack.get('capture_state'))
                    # 三相机并行取图:串行时第3路要等前两路,累积时间把对齐
                    # 误差顶爆5Hz的0.2s预算,整段被判仅观测(2026-10-17现场)。
                    def fetch(c):
                        if self.ros_feed is not None:
                            f=self.ros_feed.frame(c,timeout=.5)
                            if f is not None and (not self.wired or 0<=time.monotonic()-f['recv_mono']<=period*2):
                                acquisition=f['recv_mono']-f['pipeline_s']
                                delta=state_at-acquisition
                                return c,f['jpeg'],str(f['seq']),abs(delta),f['pipeline_s'],state_at,'ros-acquisition-estimate'
                        if self.wired:return c,None,None,0.,0.,state_at,'missing-ros-frame'
                        before=time.monotonic()
                        if self.camera:data,sequence,age=self.camera(c)
                        else:
                            response=client.get('/api/cameras/'+c+'/frame.jpg');response.raise_for_status()
                            data=response.content;sequence=response.headers.get('X-XR-Frame-Sequence');age=float(response.headers['X-XR-Frame-Age'])
                        received=time.monotonic();rtt=received-before
                        return c,data,sequence,age,rtt,received,'console-cache-receipt estimate'
                    from concurrent.futures import ThreadPoolExecutor
                    with ThreadPoolExecutor(max_workers=3,thread_name_prefix='frame') as pool:
                        fetched=dict((r[0],r) for r in pool.map(fetch,spec['cameras']))
                        # 偶发取图尖峰(封存ffmpeg/CAN负载抢占)重取一次,通常立刻拿到新缓存帧。
                        for c in spec['cameras']:
                            r=fetched[c]
                            bound=r[3]+r[4]+state['feedback_age_s']+(r[5]-state_at)+row['action_age_s']
                            if bound>period:
                                fetched[c]=fetch(c)
                    for c in spec['cameras']:
                        _,data,sequence,age,rtt,received,kind=fetched[c]
                        if data is None:
                            row['images'][c]={'valid':False,'timestamp_kind':kind}
                            continue
                        path=f'frames/{c}/{len(rows):06d}.jpg'
                        if not data.startswith(b'\xff\xd8') or not sequence:raise ValueError('相机JPEG/序号不完整')
                        safe_file(self.folder,path).parent.mkdir(parents=True,exist_ok=True);safe_file(self.folder,path).write_bytes(data)
                        # Conservative sum bounds receipt estimate uncertainty, not sensor synchronization.
                        uncertainty=age+rtt+state['feedback_age_s']+(received-state_at)+row['action_age_s']
                        # 2026-10-30 用户现场:三段87-89%全卡在90%可训练门槛下,
                        # 扣分帧全是保守求和界(0.2s)的相机毛刺(实测0.2~0.7s)。
                        # 界放宽到2×周期:毛刺帧不再误杀,真实断流(>0.4s)仍标无效。
                        valid=bool(sequence!=sequences.get(c) and math.isfinite(uncertainty) and age>=0 and
                            state['feedback_age_s']>=0 and 0<=row['action_age_s']<=period and uncertainty<=period*2)
                        row['images'][c]={'path':path,'sequence':sequence,'cache_age_s':age,'request_rtt_s':rtt,
                            'alignment_bound_s':uncertainty,'timestamp_kind':kind,'valid':valid}
                        sequences[c]=sequence
                    row['valid']=row['state_valid'] and bool(row['images']) and all(i['valid'] for i in row['images'].values())
                    if spec.get('handheld_capture'):
                        # 2026-10-30 用户工作流:单臂依次示教(另一臂连夹爪保持
                        # 不动是常态)——保持哨兵-1按真实语义翻译成"当前实际
                        # 开度"(保持=目标即现状),不再因未主动指令夹爪判无效。
                        try:
                            feedback(row)
                            pos=row.get('gripper_position');opening=row.get('gripper_opening')
                            if isinstance(pos,list) and isinstance(opening,list) and len(pos)==len(opening)==2:
                                row['gripper_position']=[opening[i] if pos[i]==-1 else pos[i] for i in (0,1)]
                            grippers(row['gripper_position'])
                        except ValueError:row['valid']=False
                    last_ack_seq=ack.get('seq',last_ack_seq)
                    for c,entry in row['images'].items():
                        if 'sequence' in entry:last_cam_seq[c]=entry['sequence']
                    out.write(json.dumps(row,allow_nan=False)+'\n');out.flush();os.fsync(out.fileno());rows.append(row)
                    # 2026-10-30 用户定稿:录制就绪=收到第一帧观测,直接开录;
                    # 相机对齐偏差只作为逐拍质量标注(valid字段)与段末quality
                    # 分级依据,不再阻塞开录(此前等"三路同时完美对齐"导致
                    # 15s超时整轮被杀)。
                    if not getattr(self,'ready_reported',False) and (not self.wired or all('path' in row['images'][c] for c in spec['cameras'])):
                        self.p.update_job(self.job['id'],recording_ready=True,samples=len(rows));self.ready_reported=True
                    self.stop.wait(max(0,period-(time.monotonic()-started)))
        except Exception as exc:
            if not self.stop.is_set():self.errors.append(str(exc)[:500]);self.failed.set()
        finally:
            if self.ros_feed is not None:
                self.ros_feed.set_subscription(False)
            self.p.update_job(self.job['id'],state='FINALIZING')
            try:
                # 2026-10-17 架构调整:ffmpeg预览合成不再在整机执行(ARM上
                # 耗时十几秒且抢占CPU污染下一段录制时序);哈希/质检/打包仍
                # 在本机完成(传输协议依赖manifest哈希)。预览由训练端拉回入
                # 库后用generate_previews补生成;整机上未拉回的数据暂无预览。
                preview_errors=[]
                count=sum(bool(v['valid']) for v in rows)
                real_expert=self.session['spec']['mode']=='hardware' and self.session['spec']['source']=='leader'
                # 2026-10-30 用户定稿:不检测录制质量——真机示教数据一律
                # 交训练;统计字段仅作信息保留,不再门禁类别。
                eligible=bool(real_expert and len(rows)>=2)
                quality={'samples':len(rows),'valid_samples':count,'errors':self.errors,'skipped_samples':getattr(self,'skipped',0),'valid_fraction':count/len(rows) if rows else 0,'preview_errors':preview_errors,'previews':'deferred-to-trainer',
                    'timestamp_limitation':'cache receipt estimate; no sensor acquisition timestamp',
                    'alignment_bound_max_s':max((i['alignment_bound_s'] for v in rows for i in v['images'].values()),default=None)}
                atomic_json(self.folder/'quality.json',quality)
                m={'schema':SCHEMA,'episode_id':self.job['id'],'kind':'dataset','state':'SEALED',
                    'category':'quarantined' if self.errors else ('trainable' if eligible else 'observation-only'),'source_kind':'h1-follow','source':spec['source'],
                    'provenance':'real H1 leader accepted actions' if real_expert else 'software rehearsal or policy rollout; not expert training data',
                    'device_id':self.p.device_id,'created_at':self.job['created_at'],'ended_at':utc(),'task':spec['task'],
                    'samples':len(rows),'fps':spec['fps'],'cameras':spec['cameras'],'joint_names':JOINT_NAMES,
                    'joint_space':self.session['contract'].get('coordinate_space','logical_joint'),'joint_unit':'rad','robot_model':'xr-aih1','action_contract':self.session['contract'],
                    'calibration_version':self.session['contract']['calibration_sha256'],'leader_profile_version':spec['leader_profile_version'],
                    'mapping_version':spec['mapping_version'],'start_mode':spec.get('start_mode','absolute'),'held_joint_names':spec.get('held_joint_names',[]),'synthetic':spec['mode']!='hardware','quality':quality,
                    'files':[{'path':str(f.relative_to(self.folder)),'size':f.stat().st_size,'sha256':digest(f)} for f in sorted(self.folder.rglob('*')) if f.is_file() and f.name!='manifest.json']}
                if self.wired:
                    m['provenance']='real H1 leader ROS targets published locally; robot feedback measured separately'
                    m['action_delivery']='published'
                m['active_side']=spec.get('active_side','both')
                if spec.get('handheld_capture'):m['policy_features']=POLICY_NAMES
                # 作业环境快照在录制起点采样(__init__),仅真机示教片段携带。
                if real_expert and self.environment:m['environment']=self.environment
                atomic_json(self.folder/'manifest.json',m)
                self.p.update_job(self.job['id'],state='FAILED' if self.errors else 'SUCCEEDED',progress=100,dataset_id=self.job['id'],quality=quality)
            except Exception as exc:
                self.failed.set();self.p.update_job(self.job['id'],state='FAILED',error=str(exc)[:500])


def generate_previews(folder):
    """训练端入库后补生成各相机mp4预览;不修改已封存manifest(附加文件)。"""
    rows=[json.loads(l) for l in (folder/'observations.jsonl').open()]
    cameras=sorted({c for row in rows for c in row.get('images',{})})
    m=json.loads((folder/'manifest.json').read_text()) if (folder/'manifest.json').exists() else {}
    period=1/m['fps'] if m.get('fps') else .5
    errors=[]
    for camera in cameras:
        frames=[row for row in rows if row['images'].get(camera,{}).get('path')]
        if not frames:continue
        listing=folder/(camera+'.concat')
        listing.write_text(''.join("file '"+row['images'][camera]['path']+"'\nduration "+str(max(.001,min(1,frames[i+1]['timestamp_s']-row['timestamp_s'])) if i+1<len(frames) else period)+"\n" for i,row in enumerate(frames)))
        result=subprocess.run(['ffmpeg','-v','error','-threads','2','-f','concat','-safe','0','-i',str(listing),
            '-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-movflags','+faststart','-y',str(folder/(camera+'.mp4'))],capture_output=True,timeout=180)
        if result.returncode:errors.append(camera+': '+result.stderr.decode(errors='replace')[-200:])
    return errors
