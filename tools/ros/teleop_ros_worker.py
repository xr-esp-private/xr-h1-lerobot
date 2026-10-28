"""ROS-only subprocess. No CAN/Driver1 methods; signed frames cross a socketpair."""
import argparse,json,os,socket,time
from teleop_wire import topic,pack,unpack,WIRE_VERSION
from array import array

def main():
    import rclpy
    from rclpy.node import Node
    from rclpy.executors import ExternalShutdownException
    from rclpy.qos import QoSProfile,HistoryPolicy,ReliabilityPolicy,DurabilityPolicy
    from rclpy.duration import Duration
    from std_msgs.msg import String,UInt8MultiArray
    parser=argparse.ArgumentParser();parser.add_argument('--fd',type=int,required=True);parser.add_argument('--role',choices=['trainer','collector'],required=True);parser.add_argument('--device-id',required=True);args=parser.parse_args()
    ipc=socket.socket(fileno=args.fd);ipc.setblocking(False)
    def send(value):
        try:ipc.send(json.dumps(value,allow_nan=False).encode())
        except (BlockingIOError,OSError):pass
    def decode(msg):
        if len(msg.data)>60000:raise ValueError('ROS帧超限')
        return json.loads(msg.data)
    # lifespan与采集端帧陈旧判定同步为0.5s：目标为绝对角，无线抖动下晚到帧仍可用。
    qos=QoSProfile(history=HistoryPolicy.KEEP_LAST,depth=1,reliability=ReliabilityPolicy.BEST_EFFORT,durability=DurabilityPolicy.VOLATILE,lifespan=Duration(seconds=.5))
    stats={'target_rx':0,'ack_rx':0,'wire_tx':0,'decode_errors':0,'wire_bytes_max':0}
    rclpy.init();node=Node('xr_teleop_'+args.role+'_'+args.device_id.replace('-','')[:8]);peers={};pending={}
    own=topic(args.device_id)
    def publish(pub,value):pub.publish(String(data=json.dumps(value,separators=(',',':'),allow_nan=False)))
    def publish_wire(pub,value):
        raw=pack(value);pub.publish(UInt8MultiArray(data=array('B',raw)));stats['wire_tx']+=1;stats['wire_bytes_max']=max(stats['wire_bytes_max'],len(raw))
    if args.role=='collector':
        ack=node.create_publisher(UInt8MultiArray,own+'/ack',qos);probe=node.create_publisher(String,own+'/probe_reply',qos)
        def target_callback(msg):
            stats['target_rx']+=1
            try:send({'kind':'frame','wire':unpack(msg.data),'received_at':time.monotonic()})
            except (ValueError,TypeError,AttributeError):stats['decode_errors']+=1
        def probe_callback(msg):
            try:
                value=decode(msg)
                if isinstance(value.get('nonce'),str) and len(value['nonce'])<=80:publish(probe,{'device_id':args.device_id,'nonce':value['nonce'],'wire_version':WIRE_VERSION})
            except (ValueError,TypeError,AttributeError):stats['decode_errors']+=1
        target_sub=node.create_subscription(UInt8MultiArray,own+'/target',target_callback,qos)
        node.create_subscription(String,own+'/probe',probe_callback,qos)
    def peer(dst):
        if dst not in peers:
            if len(peers)>=8 or not isinstance(dst,str) or len(dst)>80:raise ValueError('peer limit')
            prefix=topic(dst);pub=node.create_publisher(UInt8MultiArray,prefix+'/target',qos);probe_pub=node.create_publisher(String,prefix+'/probe',qos)
            def ack_callback(msg):
                stats['ack_rx']+=1
                try:send({'kind':'ack','wire':unpack(msg.data),'dst':dst})
                except (ValueError,TypeError,AttributeError):stats['decode_errors']+=1
            def reply_callback(msg):
                try:send({'kind':'probe_reply','value':decode(msg),'dst':dst,'data_ready':pub.get_subscription_count()>0 and subs[0].get_publisher_count()>0})
                except (ValueError,TypeError,AttributeError):stats['decode_errors']+=1
            subs=[node.create_subscription(UInt8MultiArray,prefix+'/ack',ack_callback,qos),node.create_subscription(String,prefix+'/probe_reply',reply_callback,qos)]
            peers[dst]=(pub,probe_pub,subs)
        return peers[dst]
    def tick():
        # Drain pending IPC and publish only the latest target per destination.
        for _ in range(128):
            try:packet=json.loads(ipc.recv(65000))
            except BlockingIOError:break
            except (ValueError,OSError):break
            try:
                kind=packet['kind']
                if kind=='target' and args.role=='trainer':pending[packet['dst']]=(packet['wire'],time.monotonic())
                elif kind=='probe' and args.role=='trainer':publish(peer(packet['dst'])[1],{'nonce':packet['nonce']})
                elif kind=='ack_publish' and args.role=='collector':publish_wire(ack,packet['wire'])
                elif kind=='close':rclpy.shutdown();return
            except (KeyError,ValueError,TypeError):pass
        for dst,(wire,at) in list(pending.items()):
            if time.monotonic()-at<=.1:publish_wire(peer(dst)[0],wire)
        pending.clear()  # Never repeat a target or renew a lease after input stops.
    def report():
        matches={'targets':sum(v[0].get_subscription_count() for v in peers.values()),'acks':sum(v[2][0].get_publisher_count() for v in peers.values())} if args.role=='trainer' else {'targets':target_sub.get_publisher_count(),'acks':ack.get_subscription_count()}
        send({'kind':'stats','value':{**stats,**matches}})
    node.create_timer(1.,report)
    node.create_timer(.02,tick)
    send({'kind':'ready','device_id':args.device_id})
    try:rclpy.spin(node)
    except (ExternalShutdownException,KeyboardInterrupt):pass
    finally:
        node.destroy_node()
        if rclpy.ok():rclpy.shutdown()
        ipc.close()
if __name__=='__main__':main()
