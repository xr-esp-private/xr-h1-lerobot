# Active Context

- last-updated: 2026-10-29
- docs-update: done。用户于2026-10-29确认README表达符合预期，并确认受力保持连接/跟随、起点头部与升降恢复两项均已实机验证；vendor跟踪规则已厘清。
- current(10-29下午,已部署双端): ①结束拆三=结束会话(任意状态一键,臂保持)/卸力(显式,先沿轨迹回安全位再左右依次2s慢卸)/整机回安全位(独立按钮,有轨迹=映射途经点ExecuteTrajectory沿录制轨迹回安全位,无轨迹回退直线回零);停录自动回安全位保留。②受力不再拦截连接/跟随(只拦回零中/保持故障/已跟随/已录制)。③头部+升降=采集初始环境固定:升降本就记录校验(10-27),新增head_state并入driver_state、pose.head记录、body-restore(升降→头部)自动恢复、validate 3°校验。415测试过,bundle index-DLblq4ws.js。
- replay-fix(10-29上午): 回安全位不动的真根因已修复并实测验证：轨迹尾段静止+反向回放从静止端精确起步→整定条件0.5s内误判"回放完成"提前结束(零移动零报错)。修复=整定仅允许最后途经点(last_wp)；撤销错误的"牵引式"改动。410测试过,回归测试复刻静止头数据形状。.12已部署,双向回放实测双臂全程走完。**教训：先取证再改码；"右臂电机弱"是错误归因。另：重启服务断USB不自动重连,需POST leader/connect(by-path设备,protocol_confirmed=true)。**
- semantics(10-28定稿,已部署): 安全位=轨迹录制开始处(调姿保存姿态)、起点位置=保存到达处(作业起点);去起点位置=原序、回安全位=倒序(每段停录自动)。语音8条+UI文案已翻转,bundle index-BpO3Tb9Y.js双端。IP漂移见online行。
- trajectory(10-29终版): 调姿自动回HOME(0点)后,卸力侧从HOME拖到作业姿态自动录轨迹,长按保存=作业姿态+轨迹一起落库;无轨迹引导步骤。作业姿态=轨迹末帧(开录起点),HOME=首帧(回位/卸力)。去作业姿态=原序、回HOME=倒序(就近接入,双侧同步节拍)。镜像侧由标定换算。
- replay(10-28晚改为允许偏差): 倒带播放=录制节拍+线性插值+30°/s兜底,执行偏差不暂停;漂移FAULT仅非回放阶段;回放故障就地取消恢复保持,本轮不中断。到位"手推才能走"根因(PD稳态误差卡0.1暂停带)随暂停删除而消失。测试按钮入口保留僵尸使能自动失能;guard报错带关节号+status码。
- trajectory(10-29终版): 调姿自动回HOME(0点)后,卸力侧从HOME拖到作业姿态自动录轨迹,长按保存=作业姿态+轨迹一起落库;无轨迹引导步骤。作业姿态=轨迹末帧(开录起点),HOME=首帧(回位/卸力)。去作业姿态=原序、回HOME=倒序(就近接入,双侧同步节拍)。镜像侧由标定换算。
- button-calibration: 手柄五键(上/下/左/右/中)方向标定向导在"首次对接与完整标定"卡；var/handheld-button-calibration.json持久化；映射弹窗用方向选择(侧+方向)，标定变化按方向意图自动重绑。
- transport: 跟随通道=ros2(用户明确要求用回ROS2，勿再擅自改)。当日教训：robot-link在示教未就绪时走兜底返回(round_trip 0)曾被误读为链路断；CLI `pub --once` 2s超时可能根本没发出。DDS配置生成AllowMulticast=spdp,asm。follow_execution(_api)校验已放宽ros2|http(发送端两通道等价携带velocity)。
- soft-limit: 驱动(xr-h1-ros2)软限位钳位语义**已上线**(10-29用户托臂确认后stream-publish,9ctest过,双服务active,备份在.runtime/stream-install-before-publish-20261029T022839Z,回滚=xrctl lerobot stream-rollback)。语义：流目标钳位不拒收、限位外可开流(走廊含限位带)、开流目标同步钳位。待现场重试联动轨迹测试验证右臂从限位外被拉回。
- status: 采集流程待用户现场走完整闭环(使用已存起点→去安全位→开录→停录回位)；整机联动轨迹回放的镜像方向待现场确认(J1已验)。
- next: ①现场重试联动轨迹测试(右臂限位外应能开流并被拉回)+新语义文案验收+换向连测；②镜像方向逐轴确认(J2-J6)；③门控清单勾选(用户未回复)；④普通跟随模式入口遗留问题。
- user-policy: 不加拦截正常操作的软件门禁；限位=钳位不干扰运动；架构选择必须先问用户(ROS2/HTTP教训)；回放操作要"像放录像"不要护送式行军。
- online: 现场IP漂移(DHCP,10-28晚)：训练端192.168.3.12(device_id 670cbd62,ssh wlab,/home/wlab/xr-h1-lerobot,名称"训练与示教")、整机192.168.3.13(866dd6ca,ssh wlab,静态dist免重启)；**部署前先curl :8092/api/v1/health按device_id认机器,勿信旧IP**(.49/.14已失效,本开发机现为.193)。当前双端bundle index-BpO3Tb9Y.js。相机503根因=xr-arm-console ROS线程竞态崩溃，已加监督自旋修复部署整机。
- context: 今日全程journal/2026-10-28.md；v3基础journal/2026-10-27-single-side-v3-unified.md；回放/镜像/标定细节均在其内。
