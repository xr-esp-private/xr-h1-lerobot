"""ROS-only subprocess. No CAN/Driver1 methods; signed frames and optional direct
vendor position topics cross a socketpair."""
import argparse,json,os,secrets,socket,time
from wired_position import CommandActivity, PositionLease, arm_feedback, SIDES, POSITION_TOPICS, FEEDBACK_MAX_AGE
from array import array

def main():
    import rclpy
    from rclpy.node import Node
    from rclpy.executors import ExternalShutdownException
    from rclpy.qos import QoSProfile,HistoryPolicy,ReliabilityPolicy,DurabilityPolicy
    from rclpy.duration import Duration
    from std_msgs.msg import String,UInt8MultiArray
    parser=argparse.ArgumentParser();parser.add_argument('--fd',type=int,required=True);parser.add_argument('--role',choices=['trainer','collector'],required=True);parser.add_argument('--device-id',required=True);parser.add_argument('--direct-wired',action='store_true');parser.add_argument('--sample-cache');args=parser.parse_args()
    if args.direct_wired and (args.role!='trainer' or not args.sample_cache):
        parser.error('wired mode requires trainer role and a sample cache')
    if not args.direct_wired:
        from teleop_wire import topic,pack,unpack,WIRE_VERSION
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
    rclpy.init()
    name='xr_teleop_'+args.role+'_'+args.device_id.replace('-','')[:8]
    if args.direct_wired:name+='_'+secrets.token_hex(4)
    node=Node(name);peers={};pending={}
    own=topic(args.device_id) if not args.direct_wired else None
    direct_publishers={}
    direct_stop_publishers={}
    lease=PositionLease()
    feedback={}
    health={}
    direct_next=0.0
    published_targets=0
    graph={}
    last_conflict=None
    external_motion_until=0.
    command_monitor_healthy=True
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
    def yield_to(source):
        nonlocal last_conflict
        if lease.id is None:return
        last_conflict='检测到其他控制源 '+source+'，网页已停止发布，请重新接管'
        stop_direct(reason=last_conflict, publish_stop=False)

    def poll_commands():
        nonlocal command_monitor_healthy
        try:
            for topic_name,sub in command_monitors.items():
                integer=topic_name=='/joystick_info'
                for _ in range(8):
                    frame=samples.take(sub,integer=integer)
                    if frame is None:break
                    gid,value=frame
                    if integer and value not in (20,21) and not 100<=value<300:
                        continue
                    source=activity.observe(topic_name,gid,time.monotonic())
                    if source:yield_to(source)
        except RuntimeError as exc:
            command_monitor_healthy=False
            node.get_logger().error(str(exc))
            stop_direct(reason=str(exc))

    if args.direct_wired and args.role=='trainer':
        from std_msgs.msg import Float64MultiArray, Empty, UInt8, Int32
        from sensor_msgs.msg import JointState
        from diagnostic_msgs.msg import DiagnosticArray
        from action_msgs.msg import GoalStatusArray
        from std_msgs.msg import Bool
        from wired_samples import SampleReader
        samples=SampleReader(args.sample_cache)
        monitor_node=Node(name+'_watch')
        activity=CommandActivity(node.get_fully_qualified_name(),time.monotonic())
        watched={
            Float64MultiArray: ('/record_data','/record_data_delta','/goal_data',*POSITION_TOPICS,
                                *(f'/{motion}_{side}_{unit}' for side in SIDES
                                  for motion,unit in (('movej','angle'),('movel','pose'),('movep','pose')))),
            String: ('/action/execute','/arm_move_cmd',
                     *(f'/{side}_arm/{motion}' for side in SIDES for motion in ('movej','movel','movep'))),
            Empty: ('/action/stop',*(f'/{side}_arm/stop' for side in SIDES)),
            Int32: ('/joystick_info',),
        }
        for side in SIDES:
            # Match the original gateway's reliable, depth-1 position writer.
            direct_publishers[side]=node.create_publisher(Float64MultiArray,f'/{side}_arm/joint_position_command',1)
            direct_stop_publishers[side]=node.create_publisher(Empty,f'/{side}_arm/stop',1)
            def feedback_callback(msg,side=side):
                try:q=arm_feedback(side,list(msg.name),list(msg.position))
                except ValueError:return
                now=time.monotonic()
                feedback[side]=(q,now)
                send({'kind':'wired_feedback','side':side,'position':q,'received_monotonic_s':now})
            node.create_subscription(JointState,f'/{side}_joint_states',feedback_callback,qos)
            def gripper_callback(msg,side=side):
                send({'kind':'wired_aux','field':side+'_gripper','value':msg.data/255.,
                      'received_monotonic_s':time.monotonic()})
            node.create_subscription(UInt8,f'/{side}_gripper_state',gripper_callback,qos)
        def body_feedback(msg, fields):
            if len(msg.name)!=len(msg.position):return
            angles=dict(zip(msg.name,msg.position))
            for name,field,scale in fields:
                if name in angles:
                    value=angles[name]*scale
                    if -10000<value<10000:
                        send({'kind':'wired_aux','field':field,'value':value,'received_monotonic_s':time.monotonic()})
        from math import degrees
        node.create_subscription(JointState,'/lift/joint_states',
            lambda msg:body_feedback(msg,[('lift_joint','lift_position_m',1.)]),qos)
        node.create_subscription(JointState,'/head/joint_states',
            lambda msg:body_feedback(msg,[('head_pitch_joint','head_pitch_deg',degrees(1.)),
                                          ('head_yaw_joint','head_yaw_deg',degrees(1.))]),qos)
        grip_pub=node.create_publisher(Int32,'/joystick_info',1)

        def health_callback(msg):
            for status in msg.status:
                if status.name not in ('left_arm','right_arm'):continue
                fields={item.key:item.value for item in status.values}
                try:
                    required=int(fields['required_mask'],0)
                    online=int(fields['online_mask'],0)
                    codes=[int(value.strip(),0) for value in fields['joint_err_codes'].split(',')]
                    level=status.level if isinstance(status.level,int) else ord(status.level)
                    ok=level==0 and required&127==127 and online&required==required and fields['can_bus_ok']=='true' and codes==[1]*7
                except (KeyError,TypeError,ValueError):ok=False
                health[status.name.removesuffix('_arm')]=(ok,time.monotonic())
        node.create_subscription(DiagnosticArray,'/arm_health',health_callback,qos)

        def monitor_motion(msg):
            nonlocal external_motion_until
            if lease.id is None:
                external_motion_until=time.monotonic()+.75 if msg.data else 0.
        node.create_subscription(Bool,'/arm_move_state',monitor_motion,qos)

        def monitor_goals(side):
            def callback(msg):
                active=any(goal.status in (1,2,3) for goal in msg.status_list)
                activity.action(side,active)
                if active:yield_to('/arm_moveit_bridge')
            return callback
        action_qos=QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL)
        action_monitors={side:node.create_subscription(GoalStatusArray,
            f'/{side}_arm_controller/follow_joint_trajectory/_action/status',
            monitor_goals(side),action_qos) for side in SIDES}
        command_qos=QoSProfile(depth=8,reliability=ReliabilityPolicy.BEST_EFFORT)
        # This node is not added to the executor. rcl supplies GIDs for samples
        # that Jazzy's rclpy would otherwise deliver without their source.
        command_monitors={topic_name:monitor_node.create_subscription(msg_type,topic_name,
                            lambda msg:None,command_qos)
                          for msg_type,topics in watched.items() for topic_name in topics}

    def answer(packet, **values):
        send({'kind':'wired_result','request':packet.get('request'),**values})

    def stop_direct(reason='直连会话已停止', *, publish_stop=True):
        if lease.id is None:return
        # A reservation alone never actuates the robot. Shared stop messages
        # can cancel another controller, so only send them for our motion.
        should_stop=(publish_stop and lease.position_publish_attempted
                     and not activity.blockers(time.monotonic()))
        pending=lease.stop()
        errors=[]
        if should_stop:
            for pub in direct_stop_publishers.values():
                try:pub.publish(Empty())
                except RuntimeError as exc:errors.append(str(exc))
        if pending:answer(pending[0],ok=False,error=reason)
        if errors:raise ValueError('本机 ROS 停止消息发布失败：'+', '.join(errors))

    def health_ready(now):
        return all(side in health and health[side][0] and now-health[side][1]<=2.5 for side in SIDES)

    def actual_position(now):
        if any(side not in feedback or now-feedback[side][1]>FEEDBACK_MAX_AGE for side in SIDES):
            raise ValueError('原厂双臂反馈陈旧')
        if abs(feedback['left'][1]-feedback['right'][1])>.1:
            raise ValueError('原厂双臂反馈时间未对齐')
        if not health_ready(now):
            raise ValueError('原厂双臂健康反馈不可用')
        if not graph.get('command_monitor_ready') or not command_monitor_healthy or graph.get('missing_topics'):
            raise ValueError('原厂位置接口或控制监测未就绪')
        blockers=activity.blockers(now)
        if blockers:
            raise ValueError('检测到其他手臂控制源：'+', '.join(blockers))
        if lease.id is None and now < external_motion_until:
            raise ValueError('原厂机械臂仍在执行其他运动')
        return feedback['left'][0]+feedback['right'][0]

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
        nonlocal direct_next,published_targets,last_conflict
        if args.direct_wired and command_monitor_healthy:poll_commands()
        # Drain pending IPC and publish only the latest target per destination.
        for _ in range(128):
            try:packet=json.loads(ipc.recv(65000))
            except BlockingIOError:break
            except (ValueError,OSError):break
            try:
                kind=packet['kind']
                if kind=='target' and args.role=='trainer' and not args.direct_wired:pending[packet['dst']]=(packet['wire'],time.monotonic())
                elif kind=='probe' and args.role=='trainer' and not args.direct_wired:publish(peer(packet['dst'])[1],{'nonce':packet['nonce']})
                elif kind=='ack_publish' and args.role=='collector':publish_wire(ack,packet['wire'])
                elif kind.startswith('wired_') and args.direct_wired and args.role=='trainer':
                    try:
                        now=time.monotonic()
                        if kind=='wired_begin':
                            if not 0<=now-packet['sent_at']<=.15:raise ValueError('直连接管请求已过期')
                            lease.begin(packet,actual_position(now),now)
                            last_conflict=None
                            answer(packet,ok=True)
                        elif kind=='wired_target':
                            if lease.id is None and last_conflict:raise ValueError(last_conflict)
                            actual_position(now)
                            replaced=lease.submit(packet,now)
                            if replaced:answer(replaced[0],ok=False,error='目标已被更新帧替换')
                        elif kind=='wired_stop':
                            if lease.id==packet['id']:stop_direct()
                            answer(packet,ok=True)
                    except (KeyError,ValueError,TypeError) as exc:
                        answer(packet,ok=False,error=str(exc))
                elif kind=='close':
                    try:
                        if args.direct_wired:stop_direct()
                    except ValueError as exc:node.get_logger().error(str(exc))
                    rclpy.shutdown();return
            except (KeyError,ValueError,TypeError):pass
        for dst,(wire,at) in list(pending.items()):
            if time.monotonic()-at<=.1:publish_wire(peer(dst)[0],wire)
        pending.clear()  # Never repeat a target or renew a lease after input stops.
        now=time.monotonic()
        if args.direct_wired and lease.id is not None and now>=direct_next:
            direct_next=now+.02
            packet=None
            try:
                if lease.pending:packet=lease.pending[0]
                result=lease.target(now,actual_position(now))
                if result:
                    packet,command=result
                    lease.position_publish_attempted=True
                    direct_publishers['left'].publish(Float64MultiArray(data=command[:7]))
                    direct_publishers['right'].publish(Float64MultiArray(data=command[7:]))
                    for side,value in enumerate(packet['gripper']):
                        if value!=-1.:
                            grip_pub.publish(Int32(data=100+side*100+min(99,round(value*100))))
                    published_targets+=1
                    answer(packet,ok=True,delivery='published',position_rad=command,seq=packet['seq'])
            except (RuntimeError,ValueError) as exc:
                error=str(exc)
                try:stop_direct(error)
                except ValueError as stop_exc:error+='；'+str(stop_exc)
                if packet:answer(packet,ok=False,error=error)
                node.get_logger().error(error)
    def report():
        if args.direct_wired:
            now=time.monotonic()
            endpoints={topic_name:{bytes(ep.endpoint_gid):ep.node_namespace.rstrip('/')+'/'+ep.node_name
                                   for ep in node.get_publishers_info_by_topic(topic_name)}
                       for topics in watched.values() for topic_name in topics}
            activity.refresh(endpoints,now)
            for side,sub in action_monitors.items():
                if sub.get_publisher_count()==0:activity.action(side,False)
            missing=[topic_name for topic_name in POSITION_TOPICS
                     if not any(ep.node_name in ('armcontrol_node','arm_control_node')
                                for ep in node.get_subscriptions_info_by_topic(topic_name))]
            sources=activity.blockers(now)
            if sources:yield_to(', '.join(sources))
            monitoring=(command_monitor_healthy and activity.monitoring(now)
                        and all(activity.own_node in endpoints[topic_name].values()
                                for topic_name in POSITION_TOPICS))
            native_motion=now<external_motion_until and lease.id is None
            graph.update(commands_ready=monitoring and not (missing or sources or native_motion),
                         missing_topics=missing, command_monitor_ready=monitoring,
                         native_motion_active=native_motion, competing_publishers=sources,
                         idle_publishers=activity.idle_publishers(now), last_conflict=last_conflict)
            send({'kind':'stats','value':{**graph,'active_id':lease.id,'health_ready':health_ready(now),
                                           'published_targets':published_targets,
                                           'gripper_ready':grip_pub.get_subscription_count()>0}})
        else:
            matches={'targets':sum(v[0].get_subscription_count() for v in peers.values()),'acks':sum(v[2][0].get_publisher_count() for v in peers.values())} if args.role=='trainer' else {'targets':target_sub.get_publisher_count(),'acks':ack.get_subscription_count()}
            send({'kind':'stats','value':{**stats,**matches}})
    node.create_timer(.1 if args.direct_wired else 1.,report)
    node.create_timer(.002,tick)
    send({'kind':'ready','device_id':args.device_id})
    try:rclpy.spin(node)
    except (ExternalShutdownException,KeyboardInterrupt):pass
    finally:
        if args.direct_wired:
            samples.close()
            monitor_node.destroy_node()
        node.destroy_node()
        if rclpy.ok():rclpy.shutdown()
        ipc.close()
if __name__=='__main__':main()
