import asyncio
import json
import math
import time
import uuid
from fastapi import Depends, Header
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from .core import safe_id
from .leader.reader import Leader
from .leader.calibration import NAMES, preview
from .leader.transport import connection_defaults, devices
from .leader.mapping import NATIVE_ANGLE_SOURCE,held_names,source_vector
from .leader.handheld import HANDHELD_LAYOUT
from .leader.homing import DEFAULT_SPEED_DEG_S

class Connection(BaseModel):
    side: str
    device_id: str = Field(min_length=1,max_length=240)
    baudrate: int = 921600
    protocol_confirmed: bool = True
    passive_only: bool = False
    query_only: bool = True

class Capture(BaseModel):
    joint_names: list[str] = Field(min_length=1,max_length=14)
    point: str

class Session(BaseModel):
    task: str = Field(default="双臂拖拽示教",min_length=1,max_length=500)
    duration_s: float = Field(default=60,ge=1,le=3600)

def register(app,p,trainer):
    from .wired_teleop import direct_enabled

    wired = direct_enabled(p)
    leader=Leader(p)
    p.leader=leader
    prefix="/api/v1/leader"
    def route(method,path,fn): getattr(app,method)(prefix+path,dependencies=[Depends(trainer)])(fn)

    def inventory():
        available = devices()
        layout = p.config.get("leader_layout", "damiao-7-v1")
        defaults = connection_defaults(available, p.db.get("leader", "config") or {},
                                       handheld=layout == HANDHELD_LAYOUT)
        return {"devices": available, "config": defaults, "protocol": "dm-u2can-v1",
                "source_layout": layout, "auto_connect": False}
    route("get","/devices",inventory)
    route("get","/state",lambda:leader.state())
    from .leader.serial_binding import SerialBinding
    binding = SerialBinding(p, leader)
    leader.serial_binding = binding
    route('get', '/serial-binding', binding.status)
    route('post', '/serial-binding/start', binding.start)
    route('post', '/serial-binding/next', binding.next)
    route('post', '/serial-binding/cancel', binding.cancel)
    def home_preview(side:str='both',speed_deg_s:float=DEFAULT_SPEED_DEG_S,native_zero:bool=False):
        with leader.lock:return leader.home.preview(side,speed_deg_s,native_zero=wired or native_zero)
    route('get','/home/preview',home_preview)
    route('get','/home',lambda:leader.home.public())
    def home_start(body:dict,x_idempotency_key:str|None=Header(None)):
        if wired and body.get('profile_version') != NATIVE_ANGLE_SOURCE:
            raise ValueError('原厂有线模式使用固定 HOME，请刷新回零预览')
        return leader.home.start(body,x_idempotency_key)
    route('post','/home',home_start)
    def home_stop(sid:str):return leader.home.stop(safe_id(sid))
    route('post','/home/{sid}/stop',home_stop)
    def connect(body:Connection): return leader.connect(**body.model_dump())
    route("post","/connect",connect)
    def disconnect(body:dict): return leader.disconnect(body.get("side"))
    route("post","/disconnect",disconnect)
    def release(body:dict):
        if body.get("confirm") is not True: raise ValueError("请确认示教端失能")
        return leader.release(body.get("side"))
    route("post","/release",release)
    def calibration():
        with leader.lock: return leader.calibration.status()
    route("get","/calibration",calibration)
    route("get","/mapping",lambda:leader.mapping)
    def sessions(): return [j for j in p.db.all("job") if j["kind"]=="leader-recording" and not j.get("deleted_at")]
    route("get","/sessions",sessions)
    def replay(jid:str):
        from .dataset_management import folder as dataset_folder
        folder=dataset_folder(p,safe_id(jid))
        manifest=json.loads((folder/"manifest.json").read_text())
        if manifest.get("source_kind")!="leader-only": raise ValueError("不是示教片段")
        # Cap response and downsample for browser, retain all authoritative JSONL.
        frames=[];count=manifest.get("samples",0)
        if type(count) is not int or not 0<=count<=180000: raise ValueError("示教记录帧数合同错误")
        stride=max(1,(count+1199)//1200)
        with (folder/"leader.jsonl").open() as stream:
            for i in range(180001):
                line=stream.readline(1024*1024)
                if not line: break
                if not line.endswith("\n"): raise ValueError("示教记录行超限或损坏")
                if i%stride==0:
                    row=json.loads(line)
                    if not isinstance(row,dict) or not isinstance(row.get("leader"),dict): raise ValueError("示教记录字段错误")
                    state=row["leader"]
                    if state.get("joint_names")!=NAMES or not isinstance(state.get("joints"),list) or len(state["joints"])!=14 or not isinstance(state.get("position_rad"),list) or len(state["position_rad"])!=14: raise ValueError("示教记录关节合同错误")
                    if any(not isinstance(j,dict) for j in state["joints"]):raise ValueError("示教记录 RAW 数据错误")
                    source_vector([j.get("raw_rad") for j in state["joints"]],state.get("held_joint_names",[]))
                    if any(v is not None and (not isinstance(v,(int,float)) or not math.isfinite(v)) for v in state["position_rad"]): raise ValueError("示教记录角度错误")
                    if not isinstance(row.get("timestamp_s"),(int,float)) or not math.isfinite(row["timestamp_s"]): raise ValueError("示教记录时间错误")
                    frames.append({"timestamp_s":row["timestamp_s"],"position_rad":state["position_rad"],"raw_rad":[j.get("raw_rad") for j in state["joints"]],"valid":state["valid"]})
                if len(frames)>=1200: break
        return {"manifest":manifest,"frames":frames,"downsample_stride":stride}
    route("get","/sessions/{jid}/replay",replay)
    async def events():
        async def stream():
            while not p.closing.is_set():
                yield "event: state\ndata: "+json.dumps(leader.state(),ensure_ascii=False,allow_nan=False)+"\n\n"
                await asyncio.sleep(.1)
        return StreamingResponse(stream(),media_type="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})
    route("get","/events",events)
    _register_gripper(p, leader, route)
    if not wired:
        _register_legacy(p, leader, route)


def _register_gripper(p, leader, route):
    def gripper_mapping(body:dict):
        with leader.lock:
            leader.busy()
            if not any(side in body for side in ('left','right')):raise ValueError('缺少左右爪子配置')
            rows=dict(leader.mapping.get('grippers') or {})
            for side in ('left','right'):
                row=body.get(side)
                if row is None:continue
                closed,open_=row.get('closed_raw'),row.get('open_raw')
                if row.get('enabled') is not True and closed is None and open_ is None:
                    rows[side]={**rows.get(side,{}),'enabled':False,'input':'joy'}
                    continue
                if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not 0<=v<=4095 for v in (closed,open_)) or abs(open_-closed)<64:
                    raise ValueError(side+'：闭合/张开原始值需在0–4095且间隔≥64（现场按压采值）')
                rows[side]={'enabled':row.get('enabled') is True,'input':'joy','closed_raw':float(closed),'open_raw':float(open_),'deadband':.02}
            if not rows:raise ValueError('缺少左右爪子配置')
            value={**leader.mapping,'grippers':rows}
            value['id']=uuid.uuid4().hex
            p.db.put("leader","mapping",value);leader.mapping=value;return value
    route("post","/gripper-mapping",gripper_mapping)


def _register_legacy(p, leader, route):
    # Direction acquisition and standalone recording are legacy profile tools.
    from .leader.alignment import Alignment

    alignment=Alignment(leader) if leader else None
    if leader:leader.alignment=alignment
    route("get","/alignment",lambda:alignment.public())
    def alignment_start(body:dict):return alignment.start(body.get('joint_name'),body.get('confirm'))
    route("post","/alignment/start",alignment_start)
    route("post","/alignment/check",lambda:alignment.check())
    route("post","/alignment/cancel",lambda:alignment.cancel())
    def alignment_save(body:dict):return alignment.save(body.get('confirm'))
    route("post","/alignment/save",alignment_save)

    def capture(body:Capture): return leader.capture(body.joint_names,body.point)
    route("post","/calibration/capture",capture)
    def apply(body:dict):
        with leader.lock:
            leader.busy()
            if body.get("confirm") is not True: raise ValueError("请确认应用示教标定")
            if body.get('method')=='zero_direction':
                return leader.calibration.apply_zero_direction(body.get('zero_pose_confirmed'),body.get('ratio_confirmed'))
            return leader.calibration.apply()
    route("post","/calibration/apply",apply)
    def reset(body:dict):
        with leader.lock:
            leader.busy()
            if body.get("confirm") is not True: raise ValueError("请确认新建草稿")
            leader.calibration.draft={"joints":{},"devices":{}};leader.calibration.save()
            return leader.calibration.status()
    route("post","/calibration/reset",reset)
    def rollback(body:dict):
        with leader.lock:
            leader.busy()
            if body.get("confirm") is not True: raise ValueError("请确认回滚示教标定")
            return leader.calibration.rollback(safe_id(body.get("version")))
    route("post","/calibration/rollback",rollback)
    def mapping(body:dict):
        with leader.lock:
            leader.busy()
            if alignment.public().get("state") in ("OBSERVING","PASSED"):raise ValueError("请先保存或取消方向检测，再修改映射")
            # 保留爪子标定段:关节映射更新不得清空grippers配置(2026-10-16
            # 现场事故:J7映射切换把爪子标定整个丢掉,跟随不再带爪子目标)。
            value={**leader.mapping,"id":uuid.uuid4().hex,"joints":body.get("joints",[])}
            held=held_names(value)
            if held and leader.layout!=HANDHELD_LAYOUT:raise ValueError("仅官方手持布局可关闭J7映射")
            # Validate the contract independently of connected hardware.
            preview({"joint_names":NAMES,"position_rad":[0]*14,"valid":True,"leader_profile_version":None},value)
            p.db.put("leader","mapping",value);leader.mapping=value;return value
    route("post","/mapping",mapping)
    route("get","/mapping/preview",lambda:preview(leader.state(),leader.mapping))

    def start(body:Session,x_idempotency_key:str|None=Header(None)): return leader.start_recording(body.model_dump(),x_idempotency_key)
    route("post","/sessions",start)
    def stop(jid:str,discard=False):
        with leader.lock:
            job=p.db.get("job",safe_id(jid))
            if not job or job["kind"]!="leader-recording" or jid not in p.stops: raise ValueError("示教录制任务不存在或已重启")
            if discard:
                if job["state"] not in ("QUEUED","RECORDING"): raise ValueError("仅正在录制的片段可废弃；已保存片段请在数据管理中删除")
                p.update_job(jid,discard=True)
            p.stops[jid].set();return {"stopping":True}
    route("post","/sessions/{jid}/stop",stop)
    def discard(jid:str): return stop(jid,True)
    route("post","/sessions/{jid}/discard",discard)
