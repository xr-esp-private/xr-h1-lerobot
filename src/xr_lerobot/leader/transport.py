"""DM u2can envelope, pinned reference only; never expose arbitrary TX.
Reference: dmBots/motor-sdk 0b2ede457bdbf0882e29ab9958ab8fda047b7f4a,
Python例程/u2can/DM_CAN.py SHA256 6e9f4b6fb639ff2d5ebeb426d61b0af70c9146d47a05c0f57d034b94cc522e1d.
USB VID/PID is not a protocol confirmation. Passive by default.
"""
import errno
import fcntl
import os
import termios
from pathlib import Path
from .handheld import CAN_ID, REQUEST, decode as decode_handheld

PROTOCOL = "dm-u2can-v1"
_MASTER_ALIASES = {"left": "/dev/ttyMasterCANL", "right": "/dev/ttyMasterCANR"}


def _reject_official_node():
    # The stand-alone vendor node starts outside our job manager and does not
    # honor pySerial's advisory flock. Check it before opening either master.
    for entry in Path("/proc").glob("[0-9]*/comm"):
        try:
            running = entry.read_text().strip() == "arm_record_node"
        except OSError:  # Process exited or is inaccessible.
            continue
        if running:
            raise ValueError("官方 arm_record_node 正在运行，请在现场结束官方遥操后再连接示教臂")


def connection_defaults(inventory, saved, *, handheld):
    defaults = {side: dict(config) for side, config in saved.items()}
    if handheld:
        for device in inventory:
            if side := device.get("preferred_side"):
                defaults.setdefault(side, {"baudrate": 921600, "protocol_confirmed": True})
                defaults[side]["device_id"] = device["id"]
    return defaults

def devices():
    from serial.tools import list_ports
    ports=[p for p in list_ports.comports() if Path(p.device).name.startswith(("ttyACM","ttyUSB"))]
    identities={}
    for port in ports:
        key=(port.vid,port.pid,port.serial_number)
        identities[key]=identities.get(key,0)+1
    links={}
    for directory in ("by-id","by-path"):
        for path in sorted((Path("/dev/serial")/directory).glob("*")):
            if path.exists(): links.setdefault(str(path.resolve()),{})[directory]=path
    official_links = {
        side: path for side, name in _MASTER_ALIASES.items()
        if (path := Path(name)).is_symlink() and path.exists()
    }
    official_nodes = {side: str(path.resolve()) for side, path in official_links.items()}
    result=[]
    for port in sorted(ports,key=lambda p:p.device):
        node=str(Path(port.device).resolve()); options=links.get(node,{})
        unique=bool(port.serial_number) and identities[(port.vid,port.pid,port.serial_number)]==1
        # Never trust the surviving by-id link when two devices share a serial:
        # udev may retarget it to either device after unplug/replug.
        directory="by-id" if unique and "by-id" in options else "by-path"
        stable_link = options.get(directory)
        matching_sides = [side for side, target in official_nodes.items() if target == node]
        side = matching_sides[0] if len(matching_sides) == 1 else None
        path = official_links[side] if side else stable_link
        if not path:
            continue
        device_id = directory + "/" + stable_link.name if stable_link else path.name
        result.append({"id":device_id,"path":str(path),"node":node,
            **({"preferred_side": side} if side else {}),
            "binding_kind":"serial" if directory=="by-id" else "usb-port",
            "serial_number":port.serial_number,"duplicate_serial":not unique,
            "readable":os.access(path,os.R_OK),"writable":os.access(path,os.W_OK)})
    return result

class Parser:
    def __init__(self): self.buffer = bytearray(); self.rejected = 0
    def feed(self, data):
        self.buffer.extend(data)
        packets = []
        while len(self.buffer) >= 16:
            if self.buffer[0] != 0xAA or self.buffer[1] != 0x11 or self.buffer[15] != 0x55:
                del self.buffer[0]; self.rejected += 1; continue
            frame = bytes(self.buffer[:16]); del self.buffer[:16]
            can_id = int.from_bytes(frame[3:7],"little")
            if 0x11 <= can_id <= 0x17 and (frame[7]&15) == can_id-0x10:
                packets.append((can_id,frame[7:15]))
            elif can_id==CAN_ID and frame[2]==8 and decode_handheld(frame[7:15]) is not None:
                packets.append((can_id,frame[7:15]))
            else: self.rejected += 1
        return packets

class SerialTransport:
    def __init__(self, device_id, baudrate, core, confirmed=False):
        if baudrate not in (115200,460800,921600): raise ValueError("串口波特率不支持")
        candidate = next((d for d in devices() if d["id"] == device_id),None)
        if not candidate: raise ValueError("适配器未连接 WSL，请重新挂载")
        _reject_official_node()
        import serial
        self.core = core; self.confirmed = confirmed; self.parser = Parser(); self.handheld_enabled=False; self.tx_counts={"motor_status":0,"handheld_status":0,"disable":0}
        self.serial = serial.Serial(port=None, baudrate=baudrate, timeout=0, write_timeout=0.2, exclusive=True)
        self.serial.dtr=False; self.serial.rts=False
        self.serial.port=candidate["path"]
        exclusive = False
        try:
            self.serial.open()
            fcntl.ioctl(self.serial.fileno(), termios.TIOCEXCL)
            exclusive = True
            # Also catch a vendor launch that raced with open. Later opens
            # by the unprivileged vendor node are refused by the kernel.
            _reject_official_node()
        except Exception as exc:
            if exclusive:
                self.close()
            else:
                self.serial.close()
            if isinstance(exc, OSError) and exc.errno == errno.EBUSY:
                raise ValueError("示教串口已被占用，请先断开其他程序") from exc
            raise

    def receive(self): return self.parser.feed(self.serial.read(min(65536,self.serial.in_waiting)))

    def _command(self,joint,query):
        if not self.confirmed: raise ValueError("USB-CAN 封装协议尚未确认，仅被动接收")
        can_id,payload = self.core.payload(joint,query)
        self._write_frame(can_id,payload)
        if hasattr(self,"tx_counts"):self.tx_counts["motor_status" if query else "disable"]+=1

    def _write_frame(self,can_id,payload):
        frame=bytearray([0x55,0xAA,0x1e,0x03,0x01,0,0,0,0x0a,0,0,0,0,0,0,0,0,0,8,0,0,0,0,0,0,0,0,0,0,0])
        frame[13:17]=can_id.to_bytes(4,"little"); frame[21:29]=payload
        if self.serial.write(frame) != 30: raise OSError("USB-CAN 写入不完整")

    def query_handheld(self):
        if not self.confirmed or not self.handheld_enabled:raise ValueError('未配置官方手持布局，禁止发送手持状态请求')
        self._write_frame(CAN_ID,REQUEST)
        if hasattr(self,"tx_counts"):self.tx_counts["handheld_status"]+=1

    def query(self,joint): self._command(joint,True)
    def disable(self,joint): self._command(joint,False)
    def begin_home(self,token):
        if not self.confirmed or not self.handheld_enabled:raise ValueError('仅已确认的官方主臂可回到记录姿态')
        current=getattr(self,'_home_token',None)
        if token is None or (current is not None and current is not token):raise ValueError('回零通道已占用')
        self._home_token=token

    def home_command(self,joint,token,position=None,kp=0.,kd=0.,*,torque_ff=None):
        if token is None or token is not getattr(self,'_home_token',None):raise ValueError('没有有效的示教回零会话')
        if not self.confirmed or not self.handheld_enabled or type(joint) is not int or not 1<=joint<=6:raise ValueError('回零仅支持官方主臂J1–J6')
        if torque_ff is None:
            cid,payload=self.core.home_payload(joint,position,kp,kd)
        else:
            if position is None:raise ValueError('重力补偿保持需要位置目标')
            cid,payload=self.core.compensated_hold_payload(joint,position,kp,kd,torque_ff)
        self._write_frame(cid,payload)
        key='home_enable' if position is None else 'home_position'
        self.tx_counts[key]=self.tx_counts.get(key,0)+1

    def gravity_command(self,joint,token,kd=0.,torque_ff=0.):
        if token is None or token is not getattr(self,'_home_token',None):raise ValueError('没有有效的示教控制会话')
        if not self.confirmed or not self.handheld_enabled or type(joint) is not int or not 1<=joint<=6:raise ValueError('重力补偿仅支持官方主臂J1–J6')
        cid,payload=self.core.gravity_payload(joint,kd,torque_ff)
        self._write_frame(cid,payload)
        self.tx_counts['gravity_torque']=self.tx_counts.get('gravity_torque',0)+1

    def end_home(self,token):
        if token is getattr(self,'_home_token',None):self._home_token=None

    def close(self):
        try:
            if self.serial.is_open:
                fcntl.ioctl(self.serial.fileno(), termios.TIOCNXCL)
        except OSError:
            pass  # Disconnected adapter.
        finally:
            self.serial.close()
