# Active Context

- current: 2026-12-07 有线示教快速摆动不同步/反向卡顿修复。
- status: awaiting-confirmation；代码与软件验收已完成，等待用户现场快摆/反向/保存保持的效果确认，不记为实机已解决。
- user-authorization: 用户确认示教臂已承托或卸力，允许仅更新重启192.168.3.204；本轮已执行。未授权自动实体运动，本轮未自动连接USB、启补偿或发关节目标。
- running: ~/xr-h1-lerobot-run；服务实例2baae86004b2dc7e8299e0ec045450b2；官方Python不变。
- robot: 管理Wi-Fi192.168.3.36；有线end1已UP10.42.0.2；示教机enp2s0/10.42.0.1。反馈、健康和位置通道就绪，上线核验published_targets=0。
- proven-cause: 原厂ELF2490140b555076c4a351a2c6dc4cada39e336d8627b01b29422441079ae6a852的0.1rad步差比较上一成功目标，不是实测角。原本actual±.075裁剪会增加滞后、反向可能跳.15rad。位置流目标速度/前馈力矩=0，不支持速度向量。参数服务核验100Hz、timeout.2s、step.1rad。
- changes: 限幅改已发目标，突发按间隔缩步；12ms发布历史及前驱窗口保证该消费者间隔范围内coalesce步差≤.095；worker去掉第二10ms等待；wired leader归一position模式、不等无效速度、不套record_data EMA；保存保持冻结published_position_rad。policy、训练标签、停止和失效不重发语义保留。
- validation: 577 passed / 12 skipped，前端类型检查与构建通过；独立review通过，另150组随机发布/消费模拟。现场高速手感尚未证明；消费者停顿超过12ms或异常网络仍需诊断。
- preservation: 本机配置、身份、数据/模型清单、leader标定/姿态记录哈希一致。未改整机驱动，未commit/push。
- backup: ~/deploy-backups/wired-follow-timing-20261207-1796608390570761873；只覆盖6个已核对基线的代码文件。
- evidence: docs/wired-follow-timing.md；var/checks/wired-follow-timing-20261207/；tests/test_wired_teleop.py、test_wired_publish_clock.py。
- next: 用户从网页手动连接和启动后，核验快速摆动/反向及保存保持。如果仍有问题，取本次session的driver.diagnostics（请求/已发/实测/反馈时间/限幅/发布间隔）和匹配原厂step-skip日志，不能只以send_hz或SUCCEEDED判实机通过。
- inherited-goal: 单机架构代码与文档精简已由本轮及其他AI合并在当前未提交工作树；保留自有示教录制/回放/训练/本机模型功能。旧双端部署/配对/传输退役，历史设计在docs/history。
- history: 更早任务状态完整保留于 .ai/memory/archive/active-before-20261207.md；其中2026-12-04的“实测角接受窗”推断已被本轮匹配ELF证据纠正，不得恢复。

- serial-followup 2026-12-07 10:00 CST: 用户反馈找不到串口；只读检查3.204的/api/v1/leader/devices返回devices=[]，系统无ttyACM/USB/MasterCAN及serial链接，lsusb无外接Hub/2e88:4603。内核09:24:59休眠恢复时3-9 Hub及3-9.1/3-9.2两示教USB断开；09:53:36 usb3-port9及usb4-port1报over-current condition。账号已有dialout，服务active，未改代码/重启/操作硬件。待现场排查Hub供电/线材/端口并重新枚举；不能归因网页配置，也不能把过流原因认定为具体器件损坏。高速示教现场验证仍待USB恢复。

- standalone-serial-mapping 2026-12-07: 用户要求抽取原厂串口映射；已核对现场robot_ws/tools/usbcan.rules和/etc/udev/rules.d/usbcan.rules、20-x1robot.rules，原厂按USB拓扑KERNELS映射ttyMasterCANL/R，存在旧规则同名冲突。新增tools/map_leader_serial.py（标准库、默认只读、明确指定左右、可输出/安装、冲突默认拒绝，显式替换则备份保留其他设备规则，不trigger/开串口/重启）；说明docs/leader-serial-mapping.md，发布白名单包含工具。独立副本已放3.204的~/leader-serial-mapping/。6个相关测试通过（含续行旧规则零写入拒绝），独立review指出的跨祖先匹配和续行删除风险已修复；现场udevadm verify生成样例Success1/Fail0；未安装规则，未确定当前物理左右，现场--list仍无串口。状态awaiting-confirmation，需USB恢复后操作者确认左右再运行安装，不能宣称实机映射已生效。

- serial-wizard-correction 2026-12-07: 用户明确要求原厂先左后右插入的傻瓜操作，否定手填左右串口。新增默认无参数sudo交互向导：拔两侧确认0设备、只插左确认1设备、再插右识别唯一新增并确保左臂仍在，按USB拓扑识别而非tty号/同序列号；过滤现场VID/PID。写前重验拓扑，自动备份旧规则并安装、reload，仅对所选两tty触发udev change和settle，检查别名后报告成功。不打开串口、不重启服务。高级--list仍只读。11项相关测试通过（含异常/取消/重编号），已更新示教机~/leader-serial-mapping/的脚本和说明；仅验证--help，未代用户执行交互绑定。状态awaiting-confirmation，需要用户在现场按向导验证。此条替代上一条“默认只读”的工具入口说明。
