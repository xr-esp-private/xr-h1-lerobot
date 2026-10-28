# Active Context

- last-updated: 2026-10-28
- current: 三问改动已部署双端:①反馈跟步暂停已删——回放允许偏差(漂移FAULT仅非回放阶段),cancel_return恢复FAULT侧,回放等待故障快速失败(hold_settled);②回放速度用户明确暂不改;③"回程轨迹"术语全清理(语音重生成+前端+注释+docs),只录起点→安全位一段,字段名return_trajectory保留。409 pytest全过。.49=ssh wlab@192.168.3.49(/home/wlab/xr-h1-lerobot,已rsync+重启,新bundle index-C3CI-UIA.js);.14=ssh wlab@192.168.3.14(仅dist已同步);本机.13是开发机(勿混淆,active旧记录".49"指远程trainer)。
- trajectory: 轨迹语义=起点→0点(用户的安全位=零位)；反向=回起点、正向=去安全位；镜像侧由标定换算生成并存入pose.return_trajectory；已存轨迹8991e633已按新算法重算。
- replay(10-28晚改为允许偏差): 倒带播放=录制节拍+线性插值+30°/s兜底,执行偏差不暂停;漂移FAULT仅非回放阶段;回放故障就地取消恢复保持,本轮不中断。到位"手推才能走"根因(PD稳态误差卡0.1暂停带)随暂停删除而消失。测试按钮入口保留僵尸使能自动失能;guard报错带关节号+status码。
- trajectory: 轨迹语义=起点→0点(用户的安全位=零位)；反向=回起点、正向=去安全位；镜像侧由标定换算生成并存入pose.return_trajectory(字段名保留兼容已存数据)；只录一段,文案已不再称"回程轨迹"。已存轨迹8991e633已按新算法重算。
- button-calibration: 手柄五键(上/下/左/右/中)方向标定向导在"首次对接与完整标定"卡；var/handheld-button-calibration.json持久化；映射弹窗用方向选择(侧+方向)，标定变化按方向意图自动重绑。
- transport: 跟随通道=ros2(用户明确要求用回ROS2，勿再擅自改)。当日教训：robot-link在示教未就绪时走兜底返回(round_trip 0)曾被误读为链路断；CLI `pub --once` 2s超时可能根本没发出。DDS配置生成AllowMulticast=spdp,asm。follow_execution(_api)校验已放宽ros2|http(发送端两通道等价携带velocity)。
- soft-limit: 驱动(xr-h1-ros2)软限位改钳位语义已隔离构建+9项ctest通过(stream-stage)，**未上线**——stream-publish需用户托臂确认。语义：流目标钳位不拒收、限位外可开流(走廊含限位带)、开流目标同步钳位。
- status: 采集流程待用户现场走完整闭环(使用已存起点→去安全位→开录→停录回位)；整机联动轨迹回放的镜像方向待现场确认(J1已验)。
- next: ①现场验收:回放全程不再需手推、不再中途FAULT;语音/网页文案已改"轨迹(起点→安全位)";②现场验收v3闭环+镜像方向逐轴确认(J2-J6)；③驱动钳位语义上线(需托臂)；④门控清单勾选(用户未回复)；⑤普通跟随模式入口遗留问题。
- user-policy: 不加拦截正常操作的软件门禁；限位=钳位不干扰运动；架构选择必须先问用户(ROS2/HTTP教训)；回放操作要"像放录像"不要护送式行军。
- online: trainer 192.168.3.49=ssh wlab(systemd --user xr-lerobot,根/home/wlab/xr-h1-lerobot,名称"训练与示教")、collector 192.168.3.14=ssh wlab(同根路径,静态dist免重启)；开发机=本机.13(也跑一个本地trainer实例)。当前双端bundle index-C3CI-UIA.js。相机503根因=xr-arm-console ROS线程竞态崩溃，已加监督自旋修复部署.14。
- context: 今日全程journal/2026-10-28.md；v3基础journal/2026-10-27-single-side-v3-unified.md；回放/镜像/标定细节均在其内。
