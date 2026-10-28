> 当前部署与实时修复（2026-10-15）见[rt-follow-fix.md](rt-follow-fix.md)及[handoff.md](handoff.md)；本页下方旧bundle与阶段状态为历史记录，不能据此判定线上版本。

# ROS2示教原速持续跟随

更新：2026-10-15。**新版已正式上线192.168.3.49示教端和192.168.3.53整机端。** 用户再次明确要求上线后，正式xrctl部署成功，新驱动dynamic_protocol=1、网页bundle index-C5TMoQ5h.js、两端哈希一致。原标定保持，左右示教适配器查询连接已恢复，真实网页连接就绪。此前自动审批拦截已解除，不再是当前阻塞。实物全臂拖拽由用户现场验收。

## 用户最终要求与行为

网页取消速度上限、跟随时长、起步方式选择。启动发送ROS2、adaptive、speed_mode=source、continuous=true、start_mode=absolute、record=false。先对齐整机到示教当前逻辑角；没有起点偏移，后续逻辑目标与示教逻辑角对应。J7仍保持整机会话开始时位置。没有30/60秒自动结束，用户停止结束；断流、反馈失效、电机故障和磁盘写失败仍停止，不自动恢复。

位置与速度通过ROS2发送，TLS仅管理会话。速度来自达妙电机反馈，经方向/传动比/映射转换，短窗口滤波后发送；native逐轴速度前馈与位置纠偏，同时下发MIT位置与速度。source模式取消固定10deg/s和20deg/s²人为限制，电机协议可表达范围仍有效（DM4340为8rad/s、DM4310为30rad/s，**不是安全额定速度**）。软件不能保证有负载时实测角度/速度零误差；全速双臂现场验收仍待做。

整机关节边界从驱动已加载标定导出，含已有软限位余量。source模式将超界目标饱和到边界，速度置0，返回joint_limit_names，其他轴继续。示教回拖到范围内后恢复该轴跟随。native继续拒绝真正越界指令。有限模式与MoveJoints接口保持原行为。

## 为什么之前角度不同、突然停止

relative起步会计算follower_start-leader_start偏移，之前一次右J5偏移约1.167rad，随后保持该偏移跟随。因此双方相同关节不一定同逻辑角。job35d56028ef1c48869c26c86e6db4b75a日志为stream_target_invalid/target outside logical limits；属于整机拒绝越界目标。新版本absolute取消这种偏移，且普通示教超界仅在边界保持。

## 接口与保护

Driver1新增BeginDynamicJointStream（同BeginJointStream参数签名）与stream_dynamic_protocol=1能力；复用UpdateJointStreamWithVelocity、FinishJointStream及原side槽/CAN单写者。dynamic stream没有总时长，新的有效帧才续TTL，重复/错误/陈旧目标不会续租。ROS独立domain81、Cyclone业务IP、发现使用组播而目标和确认单播，latest-only、0.2秒lifespan、HMAC会话签名。ACK状态缓存最长50ms，并将缓存时长计入反馈年龄。

## 验证与交付状态

本地native9ctest通过；真实daemon+FakeCanTransport持续65秒、3240次更新，超过旧60秒仍活动，手动Finish有效。平台完整289项测试通过（48.53s）；新增70秒虚拟时钟测试（701次更新）、超界后恢复、绝对角无offset、手动停止、速度方向/保持、签名及重放保护。网页fixture校验无多余速度/时长/起步选择，只发送absolute+continuous+source，连接不发运动、显式启动、可停止。

此前已上线的有限ROS2版本有真实双机发布48–49Hz及1deg实物诊断证据（最大0.81deg、返回误差0.26deg）；这些**不能当作新版原速持续模式实物验收**。先隔离构建后，用户再次明确要求上线，正式生产部署现已成功。没有通过其他工具绕过审批，也未自动启动真实跟随。

独立构建入口在ROS仓库tools/xrctl lerobot stream-stage remote；只更新.runtime/source-speed-review-20261015，构建和运行fake CAN测试，不改变现有src/install、服务配置、标定、CAN状态。现已完成双端源码/静态产物同步、capability/哈希核对；新模式真实跨机FakeDriver150帧发送约48.8Hz，Stop/断流Expired通过，伪造与重复目标被忽略且未生成数据集。下一步由用户进行绝对角与人工拖拽现场验收。

## 新设备依赖

两端同一平台代码，以config/local.json角色trainer/collector区分。source模式需要ROS2 Jazzy系统Python的rclpy/std_msgs与rmw_cyclonedds_cpp；机器学习仍在独立venv，ROS worker在tools/ros，未安装ROS时网页能力报告未就绪，不能静默退回HTTP运动。ros_teleop_enabled=true、ros_teleop_domain=81，host应为当前业务网IPv4。新H1还需匹配本仓库新Driver1能力及已有应用标定。
