# Active Context

- current: 2026-12-09 汇总本轮界面改动，提交并推送main，已发布正式v0.2.5。
- status: done；用户在查看本地8092后回复“可以”，明确授权全部界面调整提交/推送main并发正式版，准备自行到示教机升级测试。
- scope: 紧凑示教连接、默认已绑定端口/真实状态；宽弹窗双栏按键映射；图内实际功能标注/高亮含底盘键；去掉额外列表；三路视频横排/大图、紧凑手柄图。
- tests: 7项连接helper单测，17项连接浏览器、24项图示浏览器、9项布局浏览器，58项连接相关与125项采集相关回归此前通过；每部分独立review通过。本轮CI所用248项Python回归通过，前端构建及10项helper测试通过；独立发布review无阻断，继续干净检出打包与Actions。
- known-test: 历史frontend/tests/transfer-tasks.test.mjs引用已删除源文件，main基线已存在，本次不改无关旧测试。
- local-deployment: 当前WSL xr-lerobot用户服务8092为隔离界面预览，代码/静态资源来自工作区，var/local-ui-preview/root独立数据；仅允许保存按键配置，禁止USB连接/采集/运动。旧安装保留；90-local-ui-preview.conf为覆盖配置，旧unit备份var/local-ui-preview/old-service-unit.txt。
- runtime: 官方运行环境~/.venvs/h1-lerobot，整机仅原厂ROS；自动测试不发实机动作，不自动升级/重启示教机。用户自行执行Release脚本升级。
- field-pending: 旧v0.2.4底盘长按停止、USB换口/姿态保存与高速跟随等实机效果尚未确认，不能借本轮界面认可宣称硬件效果解决。
- history: 前一轮完整记录见archive/active-before-ui-release-20261209.md；上次正式版v0.2.4源码2c800b1、latest校验通过。安装器不检查活动任务/承托确认，用户自行决定升级时机。

- release-result: v0.2.5已正式发布且为latest；源码a74cad8，Actions 48211250730全部成功；下载4附件均匹配GitHub官方摘要/SHA256SUMS，129个包文件逐项匹配干净检出，排除var/local.json/依赖/模型。证据var/checks/ui-release-v0.2.5/release-verification.json。用户自行在示教机升级；本次没有远端部署或发送运动。

## 2026-12-09 安装串口权限修复
- status: awaiting-confirmation；修复已完成并升级3.32，用户待刷新网页验证连接。
- evidence: 3.32两路tty为root:dialout 0660；xrrobot账户和运行中服务均无dialout，os.access读写均false。不是界面误判。
- plan: 安装USB助手同时追加dialout组；独立udev规则仅对2e88:4603示教USB授予指定网页用户所有权与0660，立即应用已有匹配设备，不打开串口；兼容旧用户服务组缓存且不重启user manager。事务快照覆盖新增规则。
- boundary: 只升级示教平台与系统授权，不启动采集/补偿/实机动作；真实连接效果待用户验证。

- tests-result: 83项安装/USB/回滚测试通过，独立review通过；3.32补丁升级成功，两路leader/devices API均readable/writable=true，health正常，local.json逐字节未变。旧文件与根权限快照已备份，证据var/checks/serial-permissions-20261209/remote-result.json。
- deployment: 只替换3.32两个安装工具并初始化权限、重启网页；未重启用户管理器/电脑，未连接串口或发送动作。仍显示v0.2.5本地权限补丁，尚未提交GitHub或发布新版。新增dialout+2e88:4603指定用户owner/0660规则；失败回滚覆盖新增组成员/原节点权限/规则。

## 2026-12-09 真机执行默认值
- status: awaiting-confirmation；默认值已修正，3.32本机开关设true并重启健康验证通过，待用户实际操作确认。
- evidence: 3.32 local.json allow_hardware_execution=false，源码DEFAULTS和发行default.json同样false；非service或USB问题。
- change: 单机工作站默认true，保留显式false与旧collector迁移隔离；3.32本机开关单独设true。不跳过反馈/限位/标定/人工触发，不通过发送目标验证。

- execution-tests: 133项安装/调姿/姿态/采集回归通过，独立review通过。3.32运行中settings确认true，两路串口权限仍正常，其余配置逐项一致；备份和证据var/checks/execution-default-20261209/remote-result.json。无串口连接或运动命令。尚未commit/push/发布新版。

## 2026-12-09 相机不可用
- status: awaiting-confirmation；3.32配置网卡enp2s0不存在，实际enp129s0=10.42.0.1；camera-feed.log报Zenoh No such device。备份本机配置后只改ros_direct_interface并重启网页。
- verification: ROS ready=true使用enp129s0，未发送目标；三路head/left/right MJPEG HTTP200且实际收到JPEG头。证据var/checks/camera-interface-20261209/remote-camera-result.json。重启断开示教USB查询，需要用户手动重连；待网页实际效果确认。

## 2026-12-09 自动有线网卡
- status: awaiting-confirmation；自动网卡改动已测试并部署3.32，待用户验证网页和现场拔插效果。
- design: 固定整机IP7447 TCP无payload探测，物理以太网/同网段过滤；有效系统路由优先，fallback仅单条可达；多条报歧义，manual不静默改选。无地址配置/网段扫描/动作自动恢复。
- wiring: 新wired_network.py；RosTransport每秒选择selected_network，CameraFeed同源并在链路变化关闭旧订阅，浏览器原有断流重连。
- tests: 首批53测试通过，普通用户3.32实测auto正确选enp129s0/10.42.0.1，IP_UNICAST_IF无需root。待完整回归和review后部署。
- audio-side-question: 用户询问5852:7103；3.32已注册ALSA card2并有PCM播放/采集，snd_usb_audio已加载，但/dev/snd root:audio 0660且xrrobot无audio组，aplay/arecord无权限。已解释，仅检查未改声卡。

- auto-result: 270项相关回归通过，独立review通过。首次部署期间现场断开网线NO-CARRIER/无IPv4，自动回滚；用户回复已恢复后再次部署成功。当前3.32配置auto，实际识别enp129s0/10.42.0.1，ROS就绪，三路MJPEG均HTTP200并收到JPEG，serial权限正常，其他配置不变，published_targets=0。证据var/checks/auto-network-20261209/remote-result.json。
- validation-boundary: 软件测试覆盖断网/插拔/网卡与地址变更以及相机旧订阅失效；现场仅验证恢复连线后的自动发现与图像，未主动拔线做完整会话恢复验收，不发送运动。当前全部权限/默认开关/网络改动均未commit/push/新发版。

## 2026-12-09 声卡权限安装修复
- status: awaiting-confirmation；安装声卡权限修复已完成并应用3.32，待用户实际声音流程验证。
- design: 标准audio组追加；5852:7103目标声卡持久OWNER网页用户/GROUPaudio/0660与即时现有ALSA节点授权，兼容旧user manager组缓存。其他声卡不改owner，不开放0666。
- rollback: 系统助手事务包含声卡规则、audio原成员资格和原节点uid/gid/mode/inode/rdev，旧快照兼容；只还原同节点。测试/审核后部署，不播放录音，不重启电脑或用户管理器。

- audio-result: 90项安装/USB/声卡/回滚测试通过，独立review通过。3.32根权限快照与两个工具备份后初始化成功；现有systemd user manager派生进程仍无audio GID但aplay -l/arecord -l均列出XR-AUD-23FC card2，证明即时授权无需重新登录。网页service_instance及config/local.json未变化，无播放/录音/运动。证据var/checks/audio-permissions-20261209/remote-result.json。安装代码尚未commit/push/发布新Release。

## 2026-12-09 独立底盘控制卡片
- status: awaiting-confirmation；独立卡片已完成并部署3.32，待用户现场验证；用户要求映射后单独勾选启用，不依赖调姿/录制；已解释0.5m/s超出本应用0.2m/s上限，保留0.2m/s与0.5rad/s限制并精确提示。
- implementation: BaseControlPanel.vue、/leader/base-control GET/configure/enable、HandheldBase独立非持久enabled；只要求映射所用手柄新鲜反馈和底盘ROS控制权。worker支持standalone租约，不以arm_id续租。旧采集弹窗移除底盘配置，避免陈旧草稿覆盖。
- safety: USB arm对象身份/ROS generation失效即取消勾选，重启默认关闭，松键基线+0.3秒长按+200ms输入TTL+零速补发保留。采集映射提交和启用共用锁。
- review: 首次review的3个P1（ensure_base代际竞态、快速USB重连、采集配置并发）已修复并加回归，待复审。底盘/API46项与浏览器11场景已通过。全套后部署3.32只读验证，不勾选/不运动。

- base-result: 290项Python回归、前端构建和10项helper测试通过，11项浏览器场景通过；替代reviewer audit_routes复审无P1/P2。3.32只部署6项运行代码/前端产物/手册，配置逐字节未改，启动后base enabled=false/active=false，published_targets=0。实际浏览器卡片可见/范围正确/未发POST。证据var/checks/base-control-ui-20261209/{remote-result,verification,deployed-browser}.json；现场备份var/upgrades/base-control-d5f5cd28269740029c5f48202de7096a。
- field-blocker: 3.32 ROS ready=true，但base_ready=false，存在/base_station_tracking、/factory_test、/http_bridge、/joystick_ctrl_node、/te等cmd_vel发布者；已告知用户卡片显示原因，未擅自停止原厂节点或绕过控制权检查。实际移动/停止未实机验证。
- local-preview: 本地8092也已加载新API/界面，仍隔离硬件；仅新增允许base-control/configure配置保存，enable/运动POST继续403。所有这轮权限/默认开关/自动网卡/底盘改动尚未commit/push/正式发版。

## 2026-12-09 底盘测试卡片纠正与空闲发布者
- status: in-progress；用户明确不接受第二套映射编辑，要求沿用原按键映射弹窗，测试卡片只有人工勾选启动。已还原modal底盘编辑，卡片只读映射/速度/状态与启动底盘测试checkbox。
- source-evidence: 3.32只读监听cmd_vel 8秒，包含joystick_ctrl_node/http_bridge等6发布者均0消息；仅存在发布者误判已确认。原厂bodycontrol启动配置包含joystick_ctrl_node。
- monitor: worker新增BEST_EFFORT/VOLATILE只读cmd_vel订阅，按GID近0.5秒实际消息判断竞争（零速/未知GID也算），own GID排除；自身订阅不算robot订阅端，启动0.5秒预热；新消息令graph缓存失效，下一个worker tick重新判断。未停止任何原厂节点。
- validation: 52底盘/API测试、10项卡片浏览器、实际本地唯一编辑器/0.5限值/取消草稿测试通过；独立review增量无阻断。待全套及3.32替换验证。
