"""Only the pinned core parses motor feedback and converts joint calibration."""
import ctypes
import hashlib
import json
import os
import subprocess
import threading
from pathlib import Path

ROOT = Path(os.environ.get("XR_LEROBOT_ROOT", Path(__file__).resolve().parents[3]))
_build_lock = threading.Lock()

def build(root=ROOT):
    packaged = root / "tools/native/leader.so"
    if packaged.is_file():
        return packaged
    vendor = root / "vendor/xr_arm_reference"
    manifest = json.loads((vendor / "source.json").read_text())
    inputs = [vendor / name for name in manifest["files"]]
    for name, sha in manifest["files"].items():
        if hashlib.sha256((vendor/name).read_bytes()).hexdigest() != sha:
            raise ValueError("示教协议核心源码哈希不一致")
    bridge = root / "tools/native/leader_core.cpp"
    version = hashlib.sha256(b"".join(p.read_bytes() for p in [*inputs, bridge])).hexdigest()[:20]
    output = root / "var/native" / ("leader-" + version + ".so")
    with _build_lock:
        if not output.exists():
            output.parent.mkdir(parents=True, exist_ok=True)
            tmp = output.with_suffix(".tmp.so")
            subprocess.run(["g++", "-std=c++17", "-O2", "-shared", "-fPIC", 
                "-I"+str(vendor/"include"), str(vendor/"src/damiao_protocol.cpp"),
                str(vendor/"src/joint_calibration.cpp"), str(bridge), "-o", str(tmp)], check=True, capture_output=True)
            os.replace(tmp, output)
    return output

class Core:
    def __init__(self):
        self.lib = ctypes.CDLL(str(build()))
        self.lib.leader_decode.argtypes = [ctypes.c_int, ctypes.c_ushort, ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(ctypes.c_double)]
        self.lib.leader_decode.restype = ctypes.c_int
        self.lib.leader_position.argtypes = [ctypes.c_double, ctypes.c_double, ctypes.c_int, ctypes.c_double, ctypes.c_double]
        self.lib.leader_position.restype = ctypes.c_double
        self.lib.leader_payload.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_ubyte)]
        self.lib.leader_payload.restype = ctypes.c_int
        self.lib.leader_home_payload.argtypes=[ctypes.c_int,ctypes.c_int,ctypes.c_double,ctypes.c_double,ctypes.c_double,ctypes.POINTER(ctypes.c_ubyte)]
        self.lib.leader_home_payload.restype=ctypes.c_int
        if hasattr(self.lib, "leader_compensated_hold_payload"):
            self.lib.leader_compensated_hold_payload.argtypes = [
                ctypes.c_int, ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
                ctypes.POINTER(ctypes.c_ubyte)]
            self.lib.leader_compensated_hold_payload.restype = ctypes.c_int
        if hasattr(self.lib, "leader_gravity_payload"):
            self.lib.leader_gravity_payload.argtypes=[ctypes.c_int,ctypes.c_double,ctypes.c_double,ctypes.POINTER(ctypes.c_ubyte)]
            self.lib.leader_gravity_payload.restype=ctypes.c_int

    def decode(self, joint, can_id, payload):
        if len(payload) != 8: return None
        out = (ctypes.c_double*6)()
        if not self.lib.leader_decode(joint, can_id, (ctypes.c_ubyte*8).from_buffer_copy(payload), out): return None
        return dict(zip(("raw_rad", "velocity_rad_s", "torque_nm", "status", "mos_c", "rotor_c"), out))

    def position(self, raw, c):
        return self.lib.leader_position(raw,c["motor_reference_rad"],c["direction"],c.get("joint_rad_per_motor_rad",1),c.get("joint_reference_rad",0))

    def payload(self, joint, query):
        data = (ctypes.c_ubyte*8)()
        can_id = self.lib.leader_payload(joint, int(query), data)
        if not can_id: raise ValueError("非法示教电机 ID")
        return can_id, bytes(data)

    def home_payload(self,joint,position=None,kp=0.,kd=0.):
        if type(joint) is not int or not 1<=joint<=6:raise ValueError("示教回零仅支持J1–J6")
        data=(ctypes.c_ubyte*8)()
        cid=self.lib.leader_home_payload(joint,int(position is None),0. if position is None else position,kp,kd,data)
        if not cid:raise ValueError('非法示教回零指令，限J1–J6及固定增益范围')
        return cid,bytes(data)

    def compensated_hold_payload(self, joint, position, kp, kd, torque_ff):
        if type(joint) is not int or not 1 <= joint <= 6:
            raise ValueError('重力补偿保持仅支持J1–J6')
        if not hasattr(self.lib, 'leader_compensated_hold_payload'):
            raise ValueError('当前原生库不支持重力补偿保持')
        data = (ctypes.c_ubyte*8)()
        cid = self.lib.leader_compensated_hold_payload(joint, position, kp, kd, torque_ff, data)
        if not cid:
            raise ValueError('非法重力补偿保持参数')
        return cid, bytes(data)

    def gravity_payload(self,joint,kd=0.,torque_ff=0.):
        if type(joint) is not int or not 1<=joint<=6:raise ValueError("重力补偿仅支持J1–J6")
        if not hasattr(self.lib, "leader_gravity_payload"):raise ValueError("当前原生库不支持重力补偿指令")
        data=(ctypes.c_ubyte*8)()
        cid=self.lib.leader_gravity_payload(joint,float(kd),float(torque_ff),data)
        if not cid:raise ValueError('非法重力补偿力矩/阻尼参数')
        return cid,bytes(data)
