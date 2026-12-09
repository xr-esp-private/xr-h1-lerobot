# Active Context

- current: 2026-12-09 采集运动权限默认关闭、单工具卡片整合、已核实的默认按键标定均已更新3.32；未commit/push/发布新Release。
- status: awaiting-confirmation，等待本轮采集权限/工具卡片/默认标定验证。底盘直接控制已由用户明确确认正常，已记journal；不能将此前全部硬件场景一并称为验收通过。
- user-intent: 只有原“按键映射配置”弹窗维护采集/底盘键；独立“底盘运动测试”卡片只读映射/速度/状态并由人勾选“启动底盘测试”。不需要调姿/录制会话，不要第二套编辑入口。
- runtime: 官方~/.venvs/h1-lerobot；3.32为示教PC，整机原厂ROS/Zenoh。当前remote config auto网卡/allow_hardware_execution=true，已部署本轮补丁；保留配置/数据。

## 当前底盘实现与证据
- ui: BaseControlPanel.vue+LeaderPage，原HandheldCapturePanel.vue映射弹窗唯一编辑入口；普通启用/配置流程不传旧base_motion覆盖新映射，弹窗打开才保存底盘草稿；取消恢复。
- backend: /api/v1/leader/base-control GET/configure/enable；HandheldBase.enabled仅内存、重启关闭；所用手柄新鲜反馈/USB arms对象身份+ROS generation检查，重连取消启用，手动重勾/松键基线。capture/base提交共用capture.lock→base.lock。
- worker: BaseVelocityLease standalone模式不依赖arm_id。0.3秒长按，200ms输入TTL/300ms租约，单调seq，松键/超时/冲突零速，断网恢复仅补零速不恢复运动。
- cmd_vel: 前两次来源拦截均未通过用户实测，已全部撤除，不得恢复。最终故障快照：自身开始发包后被识别为未知来源；隔离真实Jazzy验证info为dict且完全无publisher_gid字段，原假定错误。
- direct-publish: 用户明确贴出键盘Twist脚本并要求直接发cmd_vel，反对复杂化。BasePublisher不创建来源订阅/不使用GID、不以其他pub或订阅者计数做门禁；人工启用后按键持续发Twist，松键固定3次零速直接发，无订阅也不永久卡stop_pending。保留手柄freshness/USB与ROS代次、限速/seq/TTL和默认关闭，机械臂控制权检查未变。参见coding.md用户明确例外。
- limits: 本应用前后0.01–0.2m/s，转向0.01–0.5rad/s，5–20Hz；0.5m/s被拒绝属本应用限制，不代表整机物理极限，未擅自放宽。
- historical-tests: 监测版296项Python回归、前端构建和10项helper通过；10项只读卡片浏览器场景；真实本地API验证唯一编辑器/0.5错误/取消；review audit_routes无阻断。首次review的3个P1（代际竞态、快速USB重连、并发配置）已修复并覆盖。
- historical-deployment: 先前监测版3.32 root配置逐字节保留，备份~/xr-h1-lerobot/var/upgrades/base-control-7bb9f12f74d649b1aea21208167a939c；base_enabled=false/active=false/ready=true，competing=[]，idle为/base_station_tracking,/factory_test,/http_bridge,/joystick_ctrl_node,/te。ROS ready，发布目标0；没有勾选、连接USB或发送运动命令。
- evidence: var/checks/base-control-ui-20261209/{remote-result,verification,editor-verification,deployed-browser}.json及deployed-3.32.png；实际3.32页面仅一个checkbox无编辑输入，已保存右手柄四动作显示正确；因服务重启，当前右手柄反馈未就绪，用户需手动重连。

## 本轮先前变更（尚未正式发布）
- 安装权限: tools/install_usb_mapping.py自动追加dialout/audio；仅2e88:4603示教USB、5852:7103 XR声卡设置指定网页用户OWNER/对应组/0660及即时节点授权，旧user manager无需重登。install_release.py快照/回滚规则、新增组成员和同inode/rdev节点权限，兼容旧快照。
- 3.32权限: 串口readable/writable均true；aplay -l/arecord -l在原user manager派生且无audio GID的进程中也能枚举XR-AUD-23FC，未播放/录音。权限、安装、回滚90测试通过，review通过。
- 真机入口: configuration.DEFAULTS/default.json默认allow_hardware_execution=true，保留显式false及旧collector迁移隔离；3.32本机已设true，133相关测试通过。
- 网络: wired_network.py默认auto；优先通往整机的可达物理以太网路由，fallback同网段单条7447可达链路，多候选报歧义；排除Wi-Fi/虚拟，保留手动指定不静默改选。周期重新检测，ROS与CameraFeed共用selected_network。3.32自动选enp129s0/10.42.0.1，三路MJPEG实际JPEG通过。
- local8092: WSL user service仍隔离界面预览，var/local-ui-preview/root独立数据，90-local-ui-preview.conf覆盖原unit。只允许采集configure与base-control/configure保存；enable/运动POST仍403，无硬件。前端最新产物已加载。
- git/release: 最新正式v0.2.5（源码a74cad8，main还含发布证据29ab404），Actions 48211250730通过。此后上述修改全在工作区/3.32补丁，未经用户要求未commit/push/发新版。
- history: 细节见archive/active-before-base-test-correction-20261209.md；更早v0.2.4实机底盘、USB/姿态与高速跟随验收未确认，不得混称已解决。

## 最新部署与等待
- 直接发布版已部署3.32：备份var/upgrades/base-control-137b4191d43049dab1615068cd3b8981；base_enabled=false/active=false/ready=true，ROSready，原映射/配置保留。未自动勾选或发真机运动。
- validation: 直接版290项相关回归通过，46项底盘/API包含其他pub存在/尚无订阅仍能发、零速不永久卡等待；独立review无阻断。真实ROS Jazzy隔离域229，listen/connect空/multicast关闭，四方向和松键零速由假底盘全部收到，未连整机。证据var/checks/base-control-ui-20261209/{direct-publish-deployment.json,isolated-base-direct-result.txt,isolated-info-format-result.txt,last-block-observation.txt}。
- awaiting-confirmation: 用户需要刷新网页、重新连接右手柄并人工勾选测试。不得声称实机运动/停止已解决，前两版被用户明确反馈仍失败；尚未新journal/progress/commit/push/Release。

## 2026-12-09 采集运动权限与工具卡片整合
- status: in-progress；用户已确认前一版底盘可控（journal已记录），新需求未验收。
- scope: motion_buttons_enabled每轮默认false不持久；test/capture授权分离，开始采集撤销test，采集checkbox显式允许才可发、可随时关闭；下轮默认false。单工具卡片合并映射入口/标定/只读底盘测试。
- implementation: HandheldBase.mode与capture token/permission校验；HandheldCapture enable/motion-buttons API与epoch；LeaderPage调用capturePanel.openMapping，BaseControlPanel嵌入并在采集中禁用test开关。等待全套/浏览器/review后部署3.32，不自动勾选运动。

## 2026-12-09 默认按键标定与工具顺序
- status: in-progress；用户要求按键映射置于按键标定下方，读取3.32现有标定作为默认，到手即用。
- evidence: API与var/handheld-button-calibration.json核对两侧均up3/down1/left4/right2/center0。只取无设备身份的方向bit，不拷贝位姿/轴零位。
- implementation: handheld_buttons.DEFAULT_BUTTON_CALIBRATION缺文件时deepcopy默认，不写用户var；有效用户文件优先source=saved，无文件source=default，损坏文件不覆盖并source=invalid。工具卡片顺序按键标定→映射→夹爪→底盘测试，默认/保存来源标记。待测试/review/部署3.32。

## 最新任务部署结果
- 采集权限/卡片/默认键位已完成，status awaiting-confirmation。300项相关Python回归、前端构建和10项helper通过，11项浏览器场景通过，独立review无遗留阻断（畸形JSON键位TypeError问题已修复覆盖）。
- 3.32备份：var/upgrades/capture-motion-0fb6bb9e6be24f3ca079f28a14944e53；配置与现有标定逐字节保留，source=saved；采集权限false、测试false。实际浏览器核对单卡片顺序/来源badge/两个开关默认off，未发POST/运动。证据var/checks/capture-motion-permission-20261209/{remote-result,deployed-browser,verification}.json。
- 新安装缺标定文件时默认左右up3/down1/left4/right2/center0，source=default，不写var。有效本地文件优先saved；坏文件不覆盖、source invalid，含list/dict畸形值不影响网页启动。
- 当前现场ROS为waiting_network/等待可连接整机的有线网卡；本次未改网卡配置，未擅自操作网络；本机网页正常，实际运动留给用户恢复链路后验证。
