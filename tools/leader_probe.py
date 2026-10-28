"""Passive serial probe: opens selected enumerated USB path, sends zero bytes."""
import argparse
import json
import time
from xr_lerobot.leader.native import Core
from xr_lerobot.leader.transport import SerialTransport, devices
parser=argparse.ArgumentParser()
parser.add_argument("--device")
parser.add_argument("--baud",type=int,default=921600)
parser.add_argument("--seconds",type=float,default=2)
args=parser.parse_args()
if not args.device:
    print(json.dumps(devices(),ensure_ascii=False,indent=2))
else:
    core=Core();t=SerialTransport(args.device,args.baud,core,False);counts={};end=time.monotonic()+min(10,max(1,args.seconds))
    try:
        while time.monotonic()<end:
            for can_id,payload in t.receive():
                value=core.decode(can_id-0x10,can_id,payload)
                if value:counts[str(can_id)]=counts.get(str(can_id),0)+1
            time.sleep(.002)
    finally:t.close()
    print(json.dumps({"device":args.device,"baud":args.baud,"tx_bytes":0,"matched_feedback_counts":counts,"rejected_bytes":t.parser.rejected,"protocol_confirmed":bool(counts)},ensure_ascii=False))
