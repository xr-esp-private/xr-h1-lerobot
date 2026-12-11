"""Background owners survive browser disconnects; exclusive serial locks, no ROS."""
import copy
import json
import math
import os
import shutil
import threading
import time
import uuid
from collections import deque
from ..core import SCHEMA, atomic_json, digest, utc
from .calibration import Calibration, NAMES, preview
from .mapping import held_names, required_names
from .native import Core
from .transport import PROTOCOL, SerialTransport, devices
from .handheld import HANDHELD_LAYOUT, MOTOR_LAYOUT, CAN_ID, decode as decode_handheld

class Leader:
    def __init__(self,p,transport_factory=SerialTransport,core_factory=Core):
        from ..wired_teleop import direct_enabled

        self.wired_native = direct_enabled(p)
        self.p=p; self.factory=transport_factory; self.core_factory=core_factory; self.core=None
        self.layout=p.config.get("leader_layout",MOTOR_LAYOUT)
        if self.layout not in (HANDHELD_LAYOUT,MOTOR_LAYOUT):raise ValueError("未知示教布局")
        self.handheld={}
        self.handheld_history={side:deque(maxlen=300) for side in ("left","right")}
        self.lock=threading.RLock(); self.calibration=Calibration(p); self.arms={}; self.samples={}; self.history={n:deque(maxlen=500) for n in NAMES}
        self.seq=0; self.session_id=uuid.uuid4().hex; self.recording=None; self.recording_thread=None; self.following=None
        self.mapping=p.db.get("leader","mapping") or {"id":"identity-v1","joints":[{"source":n,"target":n,"ratio":1,"offset_rad":0} for n in NAMES]}
        from .homing import Homing
        self.home=Homing(self)
        from .capture_hold import CaptureHold
        self.capture_hold=CaptureHold(self)

    def busy(self, *, allow_held_home=False):
        held_home=(allow_held_home and not self.capture_hold.error
                   and all(a['phase']=='HELD' and a.get('leased') for a in self.capture_hold.arms.values()))
        if self.capture_hold.active and not held_home:raise ValueError('示教采集保持中，请先托住并结束本轮采集')
        if self.home.active:raise ValueError("示教回零中，请先停止并确认卸力")
        if self.following: raise ValueError("跟随中请先停止，再修改设备/标定/映射")
        if self.recording: raise ValueError("录制中请先保存或废弃片段，再修改设备/标定/映射")

    def connect(self,side,device_id,baudrate=921600,protocol_confirmed=False,passive_only=False,query_only=False):
        if side not in ("left","right"): raise ValueError("请选择左臂或右臂")
        with self.lock,self.p.lock:
            from ..official_workflow import reject_official_owner
            reject_official_owner(self.p)
            self.busy()
            if any(a["device_id"]==device_id and s!=side for s,a in self.arms.items()): raise ValueError("左右臂必须使用两个独立适配器")
            if side in self.arms: raise ValueError("请先断开该臂")
            if self.core is None: self.core=self.core_factory()
            transport=self.factory(device_id,baudrate,self.core,protocol_confirmed)
            transport.handheld_enabled=self.layout==HANDHELD_LAYOUT
            arm={"device_id":device_id,"protocol":PROTOCOL,"baudrate":baudrate,"confirmed":protocol_confirmed,"passive_only":passive_only,"query_only":query_only,"connected":True,
                "error":None,"stop":threading.Event(),"transport":transport,"release":threading.Event()}
            self.arms[side]=arm
            self.handheld.pop(side,None);self.handheld_history[side].clear()
            for n in NAMES:
                if n.startswith(side+'_'): self.samples.pop(n,None); self.history[n].clear()
            config=self.p.db.get("leader","config") or {};config[side]={"device_id":device_id,"baudrate":baudrate,"protocol_confirmed":protocol_confirmed}
            self.p.db.put("leader","config",config)
            arm["thread"]=threading.Thread(target=self._read,args=(side,arm),daemon=True,name='leader-'+side)
            arm["thread"].start()
        return self.state()

    def _read(self,side,arm):
        transport=arm["transport"]; next_poll=0; released=False; confirmations=0
        try:
            while not arm["stop"].is_set() and not self.p.closing.is_set():
                for can_id,payload in transport.receive():
                    now=time.monotonic()
                    if can_id==CAN_ID:
                        if self.layout!=HANDHELD_LAYOUT:continue
                        sample=decode_handheld(payload)
                        if sample is None:continue
                        n=f'{side}_joint_7'
                        with self.lock:
                            old=self.samples.get(n);dt=now-old['received_monotonic'] if old else 0
                            velocity=(sample['j7_input_rad']-old['raw_rad'])/dt if dt>0 else 0.
                            official_prev=old.get('official_j7_rad',old['raw_rad']) if old else 0.
                            official_vel=(sample['official_j7_rad']-official_prev)/dt if old and dt>0 else 0.
                            self.seq+=1;sample.update(received_monotonic=now,seq=self.seq)
                            self.handheld[side]=sample
                            self.handheld_history[side].append((now,sample["adc1_raw"],sample["joy_raw"]))
                            value={'raw_rad':sample['j7_input_rad'],'official_j7_rad':sample['official_j7_rad'],
                                'velocity_rad_s':velocity,'official_j7_velocity_rad_s':official_vel,'velocity_estimated':True,
                                'status':None,'torque_nm':None,'source_kind':'handheld_adc','adc1_raw':sample['adc1_raw'],
                                'received_monotonic':now,'seq':self.seq}
                            self.samples[n]=value;self.history[n].append((now,value['raw_rad'],velocity))
                        continue
                    joint=can_id-0x10
                    if self.layout==HANDHELD_LAYOUT and joint==7:continue
                    value=self.core.decode(joint,can_id,payload)
                    if value is None: continue
                    confirmations+=1;n=f"{side}_joint_{joint}"
                    with self.lock:
                        self.seq+=1; value.update(received_monotonic=now,seq=self.seq,source_kind='damiao_motor')
                        self.samples[n]=value; self.history[n].append((now,value["raw_rad"],value["velocity_rad_s"]))
                    if confirmations>=3: transport.confirmed=True
                with self.lock: arm["confirmed"]=transport.confirmed
                self.home.tick(side)
                self.capture_hold.tick(side)
                if transport.confirmed and not arm["passive_only"]:
                    if not self.capture_hold.owns(side) and ((not released and not arm["query_only"]) or arm["release"].is_set()):
                        for joint in range(1,7 if self.layout==HANDHELD_LAYOUT else 8): transport.disable(joint)
                        released=True; arm["release"].clear()
                    now=time.monotonic()
                    if now>=next_poll:
                        for joint in range(1,7 if self.layout==HANDHELD_LAYOUT else 8): transport.query(joint)
                        if self.layout==HANDHELD_LAYOUT:transport.query_handheld()
                        next_poll=now+0.02
                arm["stop"].wait(0.002)
        except Exception as exc:
            with self.lock: arm["error"]=str(exc)[:500]
        finally:
            self.capture_hold.closed(side)
            self.home.transport_closed(side)
            transport.close()
            with self.lock:
                arm["connected"]=False
                self.handheld.pop(side,None);self.handheld_history[side].clear()
                for n in NAMES:
                    if n.startswith(side+'_'): self.samples.pop(n,None); self.history[n].clear()

    def disconnect(self,side=None,closing=False):
        with self.lock:
            if not closing: self.busy()
            selected=[(s,a) for s,a in self.arms.items() if side in (None,s)]
            for _,a in selected: a["stop"].set()
        if closing and self.recording_thread:
            self.recording_thread.join(timeout=5)
        for _,a in selected: a["thread"].join(timeout=2)
        with self.lock:
            for s,a in selected:
                if a["thread"].is_alive(): raise ValueError("设备读取尚未结束，请稍后重试")
                self.arms.pop(s,None)
        return self.state()

    def release(self,side=None):
        with self.lock:
            if self.home.active:return self.home.stop(self.home.session["id"])
            arms=[a for s,a in self.arms.items() if side in (None,s)]
            if any(a["passive_only"] for a in arms): raise ValueError("仅接收模式禁止发送失能指令")
            if not arms or any(not a["confirmed"] or not a["connected"] for a in arms): raise ValueError("仅已确认协议且已连接的示教端可失能")
            for a in arms: a["release"].set()
        return {"requested":True,"confirmed_by_feedback":False}

    def handheld_state(self,side,sample,now):
        values=[v for v in self.handheld_history[side] if v[0]>=now-2.]
        joy=[v[2] for v in values];adc=[v[1] for v in values]
        duration=values[-1][0]-values[0][0] if values else 0.
        return {**copy.deepcopy(sample),'feedback_age_s':now-sample['received_monotonic'],
            'fresh':bool(self.arms.get(side,{}).get('connected') and now-sample['received_monotonic']<=.2),
            'joy_min':min(joy) if joy else None,'joy_max':max(joy) if joy else None,
            'adc_min':min(adc) if adc else None,'adc_max':max(adc) if adc else None,
            'window_duration_s':duration,'window_samples':len(values),
            'joy_changed':max(joy)!=min(joy) if duration>=1. and len(joy)>=10 else None}

    def state(self):
        with self.lock:
            now=time.monotonic(); profile=self.calibration.active; joints=[]; intervals=[]; received=[]
            held=held_names(self.mapping);required=required_names(self.mapping);control_received=[]
            for name in NAMES:
                v=copy.deepcopy(self.samples.get(name,{})); age=now-v["received_monotonic"] if v else None
                side=name.split('_')[0]; arm=self.arms.get(side,{})
                is_handheld=v.get("source_kind")=="handheld_adc"
                controlled=self.capture_hold.owns(side) and not self.capture_hold.error
                # 2026-10-27 用户反馈：反馈接收与"可用于示教"分开显示——
                # 电机使能中反馈其实一直在，不能显示成"无数据"。
                feedback_fresh=bool(v and age is not None and age<=0.2 and arm.get("connected"))
                raw_valid=bool(feedback_fresh and (is_handheld or v["status"]==0 or controlled and v['status']==1))
                # The operator assigns each live connection to a logical arm.
                # Saved USB paths are calibration provenance, not arm identity.
                c=profile["joints"].get(name) if profile and arm.get("connected") and profile.get("source_layout",MOTOR_LAYOUT)==self.layout else None
                position=self.core.position(v["raw_rad"],c) if raw_valid and c else None
                limits_ok=bool(c and (profile.get('method')=='zero-direction/v1' or (isinstance(c.get('minimum_rad'),(int,float)) and isinstance(c.get('maximum_rad'),(int,float)) and position is not None and c['minimum_rad']-0.03<=position<=c['maximum_rad']+0.03)))
                valid=raw_valid and position is not None and math.isfinite(position) and limits_ok
                hist=list(self.history[name]); diffs=[b[0]-a[0] for a,b in zip(hist,hist[1:]) if b[0]>a[0]]
                frequency=1/(sum(diffs)/len(diffs)) if diffs else None
                stable=[v for v in hist if v[0]>=now-1.2]
                if raw_valid:reason=''
                elif feedback_fresh and not is_handheld:reason='电机使能中：反馈正常，卸力后可用于示教'
                elif name.endswith('_7') and self.layout==HANDHELD_LAYOUT:reason='等待手持模块ADC反馈'
                else:reason='等待新鲜的卸力反馈'
                if not reason and (len(stable)<3 or stable[-1][0]-stable[0][0]<.95 or any(b[0]-a[0]>.2 for a,b in zip(stable,stable[1:])) or (not is_handheld and any(abs(v[2])>.05 for v in stable)) or max(v[1] for v in stable)-min(v[1] for v in stable)>.03):
                    reason='请保持静止至少一秒'
                direction_window=[h for h in hist if h[0]>=now-.6]
                direction_ready=bool(raw_valid and len(direction_window)>=3 and direction_window[-1][0]-direction_window[0][0]>=.45
                    and all(b[0]-a[0]<=.2 for a,b in zip(direction_window,direction_window[1:]))
                    and max(h[1] for h in direction_window)-min(h[1] for h in direction_window)<=math.radians(1))
                if diffs: intervals.extend(diffs)
                if v:
                    received.append(v["received_monotonic"])
                    if name in required:control_received.append(v["received_monotonic"])
                velocity_samples=[h[2] for h in hist if h[0]>=now-.12]
                motor_velocity=sum(velocity_samples)/len(velocity_samples) if velocity_samples else None
                # The latest measured velocity has the same freshness contract
                # as its position; a shorter smoothing window must not erase it.
                if motor_velocity is None and raw_valid:motor_velocity=v.get('velocity_rad_s')
                logical_velocity=motor_velocity*c['direction']*c.get('joint_rad_per_motor_rad',1) if valid and c and motor_velocity is not None else None
                if logical_velocity is not None and abs(logical_velocity)<.01:logical_velocity=0.
                joints.append({"name":name,**v,"motor_velocity_rad_s":motor_velocity,"logical_velocity_rad_s":logical_velocity,"mapped":name not in held,"feedback_age_s":age,"feedback_fresh":feedback_fresh,"raw_valid":raw_valid,"valid":bool(valid),"position_rad":position,"calibrated":bool(c),"feedback_hz":frequency,"capture_ready":not reason,"capture_reason":reason,"direction_capture_ready":direction_ready,"feedback_gap_count":sum(d>.05 for d in diffs)})
            span=max(received)-min(received) if len(received)==14 else None
            control_span=max(control_received)-min(control_received) if len(control_received)==len(required) else None
            intervals.sort()
            result={"device_id":self.p.device_id,"session_id":self.session_id,"seq":self.seq,"monotonic_s":now,"unit":"rad",
                "arms":{s:{**{k:v for k,v in a.items() if k not in ("stop","transport","thread","release")},"tx_counts":dict(getattr(a["transport"],"tx_counts",{}))} for s,a in self.arms.items()},
                "joints":joints,"joint_names":NAMES,"position_rad":[v["position_rad"] for v in joints],
                "valid":all(v["valid"] for v in joints if v["name"] in required) and control_span is not None and control_span<=0.1,
                "control_raw_ready":all(v["raw_valid"] for v in joints if v["name"] in required) and control_span is not None and control_span<=0.1,
                "controlled_joint_names":required,"held_joint_names":held,"control_frame_span_s":control_span,
                "raw_ready":all(v["raw_valid"] for v in joints) and span is not None and span<=0.1,
                "frame_span_s":span,"feedback_interval_p95_s":intervals[min(len(intervals)-1,int(len(intervals)*.95))] if intervals else None,
                "leader_profile_version":profile["id"] if profile else None,"mapping_version":self.mapping["id"],"recording":self.recording,"following":self.following,
                "source_layout":self.layout,"handheld":{side:self.handheld_state(side,v,now) for side,v in self.handheld.items()},
                "gripper":{"supported":False,"reason":"按官方采集方式仅记录手持原始输入，不提供独立夹爪控制"},"execution":False,"homing":self.home.public()}
            result['calibration_ready']=all(j['calibrated'] for j in joints if j['name'] in required)
            errors=[]
            if not self.wired_native and not result['calibration_ready']:
                errors.append('示教零位/方向适配未应用、布局不匹配或示教臂未连接')
            for side,label in (('left','左'),('right','右')):
                rows=[j for j in joints if j['name'] in required and j['name'].startswith(side+'_')]
                bad=[j for j in rows if not j['raw_valid']]
                if not bad:continue
                axes='、'.join('J'+j['name'].rsplit('_',1)[1] for j in bad)
                if not self.arms.get(side,{}).get('connected'):reason='串口未连接'
                elif any(j['feedback_age_s'] is None for j in bad):reason='未收到完整反馈，请检查该侧供电/CAN/USB连接'
                elif any(j['feedback_age_s']>.2 for j in bad):reason='反馈陈旧，最久%.1f秒未更新'%max(j['feedback_age_s'] for j in bad)
                elif self.capture_hold.owns(side):reason='受力保持异常（'+(str(self.capture_hold.error)[:60] if self.capture_hold.error else '反馈无效')+'），请结束本轮卸力后重试'
                elif self.home.active:reason='回零/保持执行中（正常状态）'
                elif all(j.get('feedback_fresh') for j in bad):reason='电机使能中（反馈正常）：开始采集时会自动失能'
                else:reason='电机未卸力或状态异常'
                errors.append(label+'示教臂 '+axes+'：'+reason)
            if not self.wired_native:
                if result['control_raw_ready'] and not result['valid'] and result['calibration_ready']:
                    errors.append('示教逻辑角超出标定范围或换算无效')
                from .alignment import readiness
                result['alignment_readiness']={n:readiness(result,n) for n in NAMES}
            if not result['control_raw_ready'] and all(j['raw_valid'] for j in joints if j['name'] in required):errors.append('示教两侧采样时间差超过100毫秒')
            result['readiness_errors']=errors
            result['coordinates']={'input_space':'vendor_input','input_unit':'rad','logical_space':'h1_logical_joint','logical_ready':result['valid'],'requires_calibration_for_input_recording':False}
            return result

    def capture(self,names,point):
        with self.lock:
            self.busy(); now=time.monotonic(); values={}
            state=self.state(); by_name={v["name"]:v for v in state["joints"]}
            if not names or any(n not in NAMES for n in names): raise ValueError("关节名不正确")
            for n in names:
                history=[v for v in self.history[n] if v[0]>=now-1.2]
                if not by_name[n]['capture_ready']:
                    raise ValueError(n+"：请保持静止至少一秒，确认新鲜的卸力反馈")
                values[n]=sum(v[1] for v in history)/len(history)
            for n,value in values.items(): self.calibration.capture(n,point,value,self.arms[n.split('_')[0]]["device_id"])
            return self.calibration.status()

    def start_recording(self,spec,key):
        with self.lock:
            prior=next((j for j in self.p.db.all("job") if key and j["kind"]=="leader-recording" and j.get("key")==key),None)
            if prior:
                if prior["spec"]!=spec: raise ValueError("幂等键已用于不同参数")
                return prior
            self.busy()
            if not self.state()["control_raw_ready"]: raise ValueError("参与映射的双臂关节需有新鲜的卸力反馈后才能录制")
            self.p.free_check(); job,_=self.p.new_job("leader-recording",spec,key); self.recording=job["id"]
            self.recording_thread=self.p.launch(job,self._record); return job

    def _record(self,job):
        try:
            self._record_impl(job)
        finally:
            # Covers mkdir/startup/ENOSPC failures as well as finalization.
            with self.lock: self.recording=None

    def _record_impl(self,job):
        jid=job["id"]; folder=self.p.var/"datasets"/jid; folder.mkdir()
        errors=[]; samples=0; valid=0; last_seq=-1; began=time.monotonic(); reason="duration"; versions=self.state(); gaps=0
        self.p.update_job(jid,state="RECORDING",episode_id=jid)
        try:
            atomic_json(folder/"leader-profile.json",self.calibration.active or {"id":None,"status":"unverified"})
            atomic_json(folder/"mapping.json",self.mapping)
            with (folder/"leader.jsonl").open('w') as stream:
                deadline=began
                while not self.p.stops[jid].is_set() and not self.p.closing.is_set() and time.monotonic()-began<job["spec"]["duration_s"]:
                    self.p.free_check(); state=self.state()
                    if not state["control_raw_ready"]: reason="feedback_lost"; errors.append("双臂反馈陈旧、非失能或断开"); break
                    if state["leader_profile_version"]!=versions["leader_profile_version"] or state["mapping_version"]!=versions["mapping_version"]: raise ValueError("片段版本发生变化")
                    if state["seq"]!=last_seq:
                        row={"index":samples,"timestamp_s":time.monotonic()-began,"leader":state,"action":None}
                        stream.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n'); samples+=1; valid+=int(state["valid"]);last_seq=state["seq"]
                    else: gaps+=1
                    if samples%25==0:
                        stream.flush();os.fsync(stream.fileno());self.p.update_job(jid,samples=samples)
                    deadline+=.02; self.p.stops[jid].wait(max(0,deadline-time.monotonic()))
                    if time.monotonic()-deadline>.02: deadline=time.monotonic()
                stream.flush();os.fsync(stream.fileno())
            if self.p.stops[jid].is_set(): reason="user_stop"
            if self.p.closing.is_set(): reason="service_stop"
        except Exception as exc: errors.append(str(exc));reason="source_or_storage_error"
        with self.lock:
            self.p.update_job(jid,state="FINALIZING")
            discarded=self.p.db.get("job",jid).get("discard",False)
        if discarded:
            shutil.rmtree(folder);self.p.update_job(jid,state="CANCELLED",samples=samples);return
        quality={"raw_samples":samples,"calibrated_samples":valid,"duplicate_snapshots_skipped":gaps,"errors":errors,
            "measured_snapshot_hz":samples/max(.001,time.monotonic()-began),"last_feedback_metrics":{j["name"]:{k:j.get(k) for k in ("feedback_hz","feedback_gap_count","feedback_age_s")} for j in self.state()["joints"]},"trainable":False,"reason":"仅 PC 示教角度，无 H1 接受动作/视觉对齐"}
        atomic_json(folder/"quality.json",quality)
        manifest={"schema":SCHEMA,"episode_id":jid,"state":"SEALED","kind":"dataset","category":"observation-only","source_kind":"leader-only",
            "device_id":self.p.device_id,"task":job["spec"]["task"],"created_at":job["created_at"],"ended_at":utc(),"end_reason":reason,
            "samples":samples,"quality":quality,"joint_names":NAMES,"held_joint_names":versions["held_joint_names"],"joint_unit":"radian","calibration_version":versions["leader_profile_version"],"mapping_version":versions["mapping_version"],
            "files":[{"path":f.name,"size":f.stat().st_size,"sha256":digest(f)} for f in sorted(folder.iterdir()) if f.is_file()]}
        atomic_json(folder/"manifest.json",manifest)
        self.p.update_job(jid,state="FAILED" if errors or not samples else "SUCCEEDED",progress=100,samples=samples,error='; '.join(errors) or None)
