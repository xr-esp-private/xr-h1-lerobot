import copy
import math
import uuid
from ..core import atomic_json, utc
from .handheld import MOTOR_LAYOUT,HANDHELD_LAYOUT
from .mapping import NATIVE_ANGLE_SOURCE

NAMES = [f"{side}_joint_{i}" for side in ("left","right") for i in range(1,8)]
# Same semantic direction contract as xr_arm_console/calibration.py.
# Kept in sync with the whole-body manual calibration contract; no ROS dependency.
import json
import os
from pathlib import Path
APP_ROOT = Path(os.environ.get("XR_LEROBOT_ROOT", Path(__file__).resolve().parents[3]))
JOINT_SEMANTICS = json.loads((APP_ROOT/"config/leader-joint-semantics.json").read_text())
SEMANTICS = [(v['endpoint_a']['label'],v['endpoint_b']['label']) for v in JOINT_SEMANTICS.values()]


class Calibration:
    def __init__(self,p):
        self.p=p; self.draft=p.db.get("leader","draft") or {"joints":{},"devices":{}}
        self.active=p.db.get("leader","active")

    def save(self): self.p.db.put("leader","draft",self.draft)

    def native_mirror_gains(self, profile_version):
        """Reuse verified physical-side gains; USB paths are archive provenance."""
        active = self.active or {}
        # 2026-12-09 用户现场:有线直连下姿态记的是整机标定版本
        # (vendor-handheld-raw-v1),与示教标定 id 不同——只要版本没变且当前
        # 标定已核验,就直接用当前标定换算,不再要求两个 id 相等。
        if not profile_version:
            raise ValueError('作业姿态缺少示教标定版本，请重新跟随调姿并记录')
        if profile_version != active.get('id') and profile_version != NATIVE_ANGLE_SOURCE:
            raise ValueError('镜像回放需要作业姿态对应的已核验示教配置（当前示教标定已更换，请重新跟随调姿并记录）')
        if profile_version == active.get('id'):
            profile = active
        else:
            # 整机侧角度源版本：示教标定 id 与姿态不同,用当前已核验的标定。
            if not active:
                raise ValueError('镜像回放需要先应用当前示教设备的零位/方向适配')
            profile = active
        if profile_version == active.get('id'):
            from ..artifacts import safe_id

            path = self.p.var / 'leader' / 'calibration' / (safe_id(profile_version) + '.json')
            try:
                profile = json.loads(path.read_text())
            except (OSError, ValueError) as exc:
                raise ValueError('镜像回放缺少已核验示教配置存档') from exc
        if (profile != active or profile.get('schema') != 'xr.leader-calibration/v1'
                or profile.get('source_layout') != HANDHELD_LAYOUT
                or profile.get('scale_operator_confirmed') is not True):
            raise ValueError('镜像回放的示教配置版本或传动比例未核验')

        devices = profile.get('devices') or {}
        gains = {}
        for side, label in (('left', '左'), ('right', '右')):
            device = devices.get(side)
            gains[side] = []
            for axis in range(1, 7):
                name = f'{side}_joint_{axis}'
                joint = profile.get('joints', {}).get(name, {})
                evidence = joint.get('direction_evidence') or {}
                direction = joint.get('direction')
                scale = joint.get('joint_rad_per_motor_rad')
                if (type(direction) is not int or direction not in (-1, 1)
                        or isinstance(scale, bool) or not isinstance(scale, (float, int))
                        or not math.isfinite(scale) or scale <= 0
                        or evidence.get('physical_motion_confirmed') is not True
                        or evidence.get('name') != name or evidence.get('direction') != direction
                        or evidence.get('source_layout') != HANDHELD_LAYOUT
                        or not device or evidence.get('device_ids', {}).get(side) != device):
                    raise ValueError(f'{label}臂 J{axis} 镜像方向或比例未核验')
                gains[side].append(direction * scale)
        return gains

    def required_names(self):
        from .mapping import required_names
        mapping=self.p.db.get("leader","mapping")
        return required_names(mapping) if mapping else NAMES

    def status(self):
        missing=[]
        for n in self.required_names():
            c=self.draft["joints"].get(n,{})
            missing.extend(f"{n}:{k}" for k in ("zero","a","b") if k not in c)
        return {"draft":self.draft,"active":self.active,"missing":missing,"completed":3*len(self.required_names())-len(missing),"required_names":self.required_names(),
            "semantics":dict(zip(NAMES,[SEMANTICS[i%7] for i in range(14)])),
            "history":self.p.db.all("leader-profile"),"joint_semantics":JOINT_SEMANTICS,
            "candidates":{n:self.candidate(n) for n in NAMES}}

    def candidate(self,name):
        c=self.draft['joints'].get(name,{})
        missing=[k for k in ('zero','a','b') if k not in c]
        a,b,zero=(c.get(k) for k in ('a','b','zero'))
        direction=(1 if b>a else -1) if a is not None and b is not None and a!=b else None
        span=abs(b-a) if a is not None and b is not None else None
        reason='待采集：'+ '、'.join(missing) if missing else ''
        if not missing and (span<math.radians(4) or not min(a,b)<zero<max(a,b)):
            reason='端点间隔需超过 4°，零位必须在两个端点之间'
        return {'verified_direction':c.get('verified_direction'),'direction_evidence':c.get('direction_evidence'),'completed':3-len(missing),'missing':missing,'direction':direction,'span_rad':span,'ready':not reason,'reason':reason}

    def capture(self,name,point,value,device_id):
        if name not in NAMES or point not in ("zero","a","b") or not math.isfinite(value): raise ValueError("标定参数错误")
        side=name.split('_')[0]
        layout=self.p.config.get('leader_layout',MOTOR_LAYOUT)
        if self.draft.get('source_layout',layout)!=layout:raise ValueError('采集布局已更换，请新建标定草稿')
        self.draft['source_layout']=layout
        if self.draft["devices"].get(side) not in (None,device_id): raise ValueError("示教设备已更换，请先新建标定草稿")
        self.draft["devices"][side]=device_id
        c=self.draft["joints"].setdefault(name,{})
        c[point]=value; c[point+"_captured_at"]=utc(); self.save()

    def apply(self):
        if self.status()["missing"]: raise ValueError("请完成参与映射关节的零位和语义端点")
        joints={}
        for name in self.required_names():
            c=self.draft["joints"][name]; zero,a,b=(c[k] for k in ("zero","a","b"))
            if not all(math.isfinite(v) for v in (zero,a,b)) or abs(b-a)<math.radians(4) or not min(a,b)<zero<max(a,b):
                raise ValueError(name+"：端点间隔需超过 4°，零位必须在两个端点之间")
            joints[name]={"motor_reference_rad":zero,"joint_reference_rad":0,"direction":1 if b>a else -1,
                "joint_rad_per_motor_rad":1,"minimum_rad":-abs(a-zero),"maximum_rad":abs(b-zero),"endpoints_motor_rad":[a,b]}
        profile={"id":uuid.uuid4().hex,"schema":"xr.leader-calibration/v1","source_layout":self.p.config.get("leader_layout",MOTOR_LAYOUT),"created_at":utc(),"devices":copy.deepcopy(self.draft["devices"]),"joints":joints}
        # Single DB active-pointer update; history is immutable and portable JSON.
        atomic_json(self.p.var/"leader/calibration"/(profile["id"]+".json"),profile)
        self.p.db.put("leader-profile",profile["id"],profile)
        self.activate(profile); return profile

    def apply_zero_direction(self,zero_pose_confirmed,ratio_confirmed):
        if zero_pose_confirmed is not True or ratio_confirmed is not True:
            raise ValueError('请确认示教零姿态与整机一致、机械传动比例为1:1')
        joints={}
        for name in self.required_names():
            c=self.draft['joints'].get(name,{})
            zero=c.get('zero');direction=c.get('verified_direction');e=c.get('direction_evidence',{})
            side=name.split('_')[0]
            if not isinstance(zero,(int,float)) or not math.isfinite(zero) or direction not in (-1,1) or e.get('physical_motion_confirmed') is not True or e.get('name')!=name or e.get('direction')!=direction or e.get('source_layout',MOTOR_LAYOUT)!=self.p.config.get('leader_layout',MOTOR_LAYOUT) or e.get('device_ids',{}).get(side)!=self.draft['devices'].get(side):
                raise ValueError(name+'：请记录零位并完成方向核对')
            # 手持滚轮J7是厂商公式派生角:0°天然定义在ADC中点(±2rad范围中心),
            # 不使用人工记录值——记录曾把锚点记到端点,导致整机腕启动时自动
            # 转到极限(2026-10-16现场)。电机J1–J6零位仍以记录值为准。
            if name.endswith('_7') and self.p.config.get('leader_layout')==HANDHELD_LAYOUT:zero=0.
            joints[name]={'motor_reference_rad':zero,'joint_reference_rad':0,'direction':direction,'joint_rad_per_motor_rad':1,'direction_evidence':copy.deepcopy(e)}
        profile={'id':uuid.uuid4().hex,'schema':'xr.leader-calibration/v1','method':'zero-direction/v1','source_layout':self.p.config.get('leader_layout',MOTOR_LAYOUT),'created_at':utc(),
            'devices':copy.deepcopy(self.draft['devices']),'joints':joints,'zero_pose_operator_confirmed':True,'scale_operator_confirmed':True,
            'robot_semantic_reference':'xr-aih1-logical-joints/v1','physical_h1_correspondence':'pending_real_validation'}
        atomic_json(self.p.var/'leader/calibration'/(profile['id']+'.json'),profile)
        self.p.db.put('leader-profile',profile['id'],profile);self.activate(profile);return profile

    def activate(self,profile):
        self.p.db.put("leader","active",profile); self.active=profile

    def rollback(self,version):
        profile=self.p.db.get("leader-profile",version)
        if not profile: raise ValueError("标定版本不存在")
        self.activate(profile); return profile


from .mapping import preview
