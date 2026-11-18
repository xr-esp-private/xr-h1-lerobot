"""Paired cross-host ROS2 test with FakeDriver only. Never opens a hardware session."""
import argparse,copy,json,math,time,uuid,statistics
from tempfile import TemporaryDirectory
from pathlib import Path
from xr_lerobot.core import Platform
from xr_lerobot.ros_transport import RosTransport, dds_network
from xr_lerobot.lan import current_lan
from xr_lerobot.follow_sender import RosPeerTarget
from xr_lerobot.action_adapter import JOINT_NAMES


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,required=True);parser.add_argument('--target',required=True);parser.add_argument('--expire',action='store_true');parser.add_argument('--frames',type=int,default=150);parser.add_argument('--hardware-payload',action='store_true');args=parser.parse_args()
    if not 1<=args.frames<=10000:raise ValueError('frames out of range')
    p=Platform(args.root)
    if p.config['role']!='trainer':raise ValueError('run on trainer')
    worker_p=copy.copy(p);worker_p.device_id='diagnostic-'+uuid.uuid4().hex
    scratch = TemporaryDirectory(prefix="xr-ros-diagnostic-")
    worker_p.var = Path(scratch.name)
    (worker_p.var / "logs").mkdir()
    def network():
        lan = current_lan(p.config.get('discovery_interface'), p.configured_host)
        return dds_network(lan, 0, p.db.all('peer'), 0)
    p.ros_transport=ros=RosTransport(worker_p,network_source=network);ros.start();target=RosPeerTarget(p,args.target,'rehearsal');s=None
    try:
        s=target.begin({'mode':'rehearsal','source':'leader','task':'ROS2 software diagnostic only','record':False,'transport':'ros2','velocity_mode':'adaptive','start_mode':'absolute','speed_mode':'source','continuous':True,
            'leader_profile_version':'ros-test','mapping_version':'ros-test','velocity':math.radians(10),'ttl_ms':500},uuid.uuid4().hex)
        if s['execution'] is not False:raise ValueError('diagnostic must never execute hardware')
        if s['spec'].get('speed_mode')!='source' or s['spec'].get('continuous') is not True or s['spec'].get('start_mode')!='absolute':raise ValueError('collector is still the previous version; diagnostic cannot validate new source mode')
        start=time.monotonic();last=None;wire_bytes=[];ack_history={};rtts=[]
        for seq in range(1,args.frames+1):
            began=time.monotonic();t=began-start
            payload={'seq':seq,'joint_names':JOINT_NAMES,'position_rad':[.02*math.sin(t)]*14,'velocity_rad_s':[.02*math.cos(t)]*14,
                'unit':'rad','leader_profile_version':'ros-test','mapping_version':'ros-test'}
            if args.hardware_payload:
                payload['position_rad']=[.02*math.sin(t+i*.1) for i in range(14)]
                payload['velocity_rad_s']=[.02*math.cos(t+i*.1) for i in range(14)]
                payload['leader_observation']={'seq':seq,'joint_names':JOINT_NAMES,'position_rad':payload['position_rad'][:],
                    'raw_motor_rad':[.2*math.sin(t+i*.2) for i in range(14)],'feedback_age_max_s':.01,'frame_span_s':.02,'held_joint_names':[]}
            wire=ros.wire.sign({'session_id':s['id'],'destination':args.target,'payload':payload},s['ros_key']);wire_bytes.append(len(ros.wire.pack(wire)))
            result=target.update(s['id'],payload);last=payload
            a=ros.latest_ack(s['id'])
            if a and a['seq'] not in ack_history:
                ack_history[a['seq']]=a['received_at']
                if result.get('ack_rtt_ms') is not None:rtts.append(result['ack_rtt_ms'])
            time.sleep(max(0,.02-(time.monotonic()-began)))
        for _ in range(20):
            ack=ros.latest_ack(s['id'])
            if ack and ack['seq']==args.frames:break
            time.sleep(.01)
        assert ack and ack['accepted'] and ack['seq']>=max(1,args.frames-5),ack
        elapsed=time.monotonic()-start
        invalid=ros.wire.sign({'session_id':s['id'],'destination':args.target,'payload':{**last,'seq':args.frames+1}},s['ros_key']);invalid['mac']='0'*64
        ros.send({'kind':'target','dst':args.target,'wire':invalid});time.sleep(.05)
        # Replay cannot move or renew the lease. Both are deliberately software-only.
        ros.publish(args.target,s['id'],last);time.sleep(.05)
        if args.expire:
            time.sleep(.7);final=target.get(s['id']);assert final['state']=='EXPIRED',final['state']
        else:
            final=target.stop(s['id']);assert final['state']=='STOPPED',final['state']
        before=final;assert before['seq']==args.frames,before['seq']
        print(json.dumps({'execution':False,'transport':'ros2','sent':args.frames,'accepted':before['received_count'],'ack_seq':ack['seq'],'publish_hz':args.frames/elapsed,'receive_hz':before['received_count']/elapsed,'packed_bytes_max':max(wire_bytes),'ack_rtt_p50_ms':statistics.median(rtts) if rtts else None,'ack_gap_max_ms':max([b-a for a,b in zip(ack_history.values(),list(ack_history.values())[1:])],default=0)*1000,
            'final_state':final['state'],'invalid_and_replayed_ignored':True,'dataset_id':final.get('dataset_id')},ensure_ascii=False))
    finally:
        if s:
            try:target.stop(s['id'])
            except Exception:pass
        target.close();ros.close();scratch.cleanup()
if __name__=='__main__':main()
