# Handoff: xr-h1-lerobot

Updated: 2026-10-14 by Codex
State: in-progress
Plan: [训练删除入口](training-delete.md), [自动 CPU/GPU 训练](auto-training.md), [CPU 训练确认](cpu-validation.md), [plan.md](plan.md), [VLA 增量计划](vla-implementation.md), [连续跟随软件计划](follow-execution.md)
Progress: [progress.md](progress.md)

Latest（2026-10-14 HH官方手持接入完成）：见vendor-handheld-integration.md。客户.29已采用vendor-handheld-v1=6达妙反馈+CAN0x08手持ADC生成J7，JOY/按键/LED仅采集，不建独立夹爪控制。只查询电机1..6和固定手持状态请求；缺ADC失效、无假J7电机/状态/补零。原标定草稿4项及应用版SHA不变，布局绑定防旧标定误用。真实14维raw_ready/capture_ready均true；手持两侧ADC约1722/1414，派生角-0.278/-0.586rad，disable计数0，无任何运动命令。修复ADC量化差分速度导致假性不稳定；电机速度阈值保持。最终189pytest/Vue构建、16文件/HTTP哈希通过，bundledPlaywright+Edge只读网页成功、无错误无POST，方向按钮enabled=true，J7滚轮提示/物理校准指南通过；此前CUA超时不再等于无浏览器验收。证据handheld-acceptance-20261014.json及handheld-live-final-20261014.json。客户左右连接保留query_only；服务仅本项目重启。新trainer模板默认官方布局，旧local未指定仍7电机兼容。手册14页已读/3与12页渲染，手册Start/旧node初始化会运动，未调用。下一步用户现场方向核对/零位及H1实际对应验收，不宣称已完成真实策略任务。PC/H1运行本批未apply，无commit/push。

Latest（2026-10-14 禁用方向按钮/手持代码发现）：见vendor-handheld-findings.md。线上J1–6各约46Hz卸力反馈，J7两侧无反馈，14轴门槛导致按钮禁用；用户澄清6转轴+手持末端。HOME/robot_ws_24_04是安装运行包，源码参考robot_ws/src/armcontrol。原代码CAN0x08 GripperJoystick包含adc1/joy/按键，adc1生成整机J7输入、joy单独夹爪开合，因此不应当作单纯6→7缺轴。安装arm_record_node静态nm存在对应符号，但完整源码版本尚未证明。旧node构造enable/disable未运行。当前网页缺此手持输入，按钮根因尚未修复。探索的6轴配置/就绪修正未部署，相关源码已恢复线上版本，副本var/checks/customer-cpu/source-topology-exploration；远端服务/配置未改。下一步接手持CAN0x08只读解析/独立ADC&joy视图、比例/方向核对，再修按钮；禁止旧node/SDK使能或回零。无本轮电机发送。

Latest（2026-10-14 AA自动方向核对）：leader-auto-alignment.md。客户.29已部署默认零位+方向流程和AlignmentPanel（11文件/HTTPhash通过）。用户正向轻拖，服务观察既有RAW自动判轴/方向/稳定性；错轴/多轴/过期/换设备拒绝，人工确认物理动作后保存方向证据。新增zero-direction/v1标定：14零位+14首次方向确认，无需行程端点；之后保留方向仅重标零位。应用明确确认同零姿态/传动1:1，不自动验证二者，也不伪造端点/测量限位；H1实物对应明确pending。完整169测试＋最终受影响33测试及Vue构建通过。客户已有草稿/应用版SHA不变；重启后arms={}、alignmentIDLE，不自动重连，无本轮电机/采集/检测请求。用户需刷新并手动重连再按向导操作。H1 .47在线合同超时/标定502，实际标定/物理对应未核验；浏览器/真实拖拽仍OPEN。PC/H1本批未更新。

Latest（2026-10-14 标定确认交互）：用户报告底部确认区需滚动、像卡死。已改LeaderPage每个记录按钮原位展开确认/取消并聚焦，整臂零位同样就地确认，保存中/结果/失败就地反馈；移除工作台底部确认区。Vue类型/构建、客户.29四文件哈希及HTTP新bundle通过；仅静态更新，无服务重启、无任何采集或电机请求。证据inline-capture-20261014.json，浏览器点击未验。下一步用户刷新界面核对原位确认。后端/标定草稿未改。

Latest（2026-10-14 LC示教布局/标定）：用户要求去掉两个勾选、默认达妙协议、双臂读数左右分栏、参考整机标定。已实现并客户.29部署10文件哈希/HTTP验证。网页/API默认query_only=true、protocol_confirmed=true，连接只查询，不自动卸力或使能；显式passive=true仍零TX（取代上一条网页默认被动需求）。读数双7轴面板；标定工作台左列表/中编辑器/右列表，整机同义姿态说明、稳定一秒可采、零位+两端点确认记录、进度/方向/范围/缺项/完整应用/回滚；配置语义与整机逐字段相等。159 pytest、Vue构建通过。arms={}、seq=0、active=null、0/42，部署期间无连接/串口发送/运动。计划leader-calibration-workbench.md、指南leader-arm-guide.md。CUA超时，浏览器交互仍OPEN，真实反馈/实物标定待现场；PC/H1未部署本批。后续不能再称网页默认仅接收，应说明默认只查询无自动disable。

Latest（2026-10-14 HTTP网页连接修复）：见http-leader-connection.md WEB1–4。LeaderPage误用crypto.randomUUID（LAN HTTP无该API）已改共用key；增加state轮询/响应更新、卡片错误、串口已打开标签。新增网页/API默认passive_only=true，禁止自动卸力/查询，release拒绝；全套156 pytest、Vue构建、无randomUUID VM请求构造通过。客户.29六文件源码/静态部署哈希及HTTP新bundle通过；仅独立平台重启，host旧.34更新.29、discovery_error=null，身份/证书保留。两个真实串口通过API被动连接均connected=true/error=null；3秒seq=0，后已断开全部。无电机指令、H1不动。用户截图9.1左/9.2右只保存软件标签，物理左右尚未验证。CUA超时，WEB5浏览器点击仍OPEN。刷新页面默认仅接收；旧IP问题已修复，不再沿用下文旧诊断。真实关节反馈仍无。

Latest intent / verification（2026-10-14）：客户笔记本改为192.168.3.29，用户在机械臂前，只授权读数据、禁止运动。SSH主机指纹已核对；Hub下两套2e88:4603同序列号USB-CAN分别ttyACM0/1、by-path 9.1/9.2，权限可读；未绑定物理左右。两路921600/115200/460800各6秒只读监听，全部RX=0，串口数据TX=0，未使能/失能/查询/归零、未调用leader/connect（其读线程会自动卸力/查询）、未跟随。串口参数恢复、端口已关闭。证据var/checks/customer-cpu/usb-passive-20261014.json和同日inventory.txt，详见progress.md最新条目。下一步确认两臂电源/CAN与准确适配协议；USB识别通过、关节读数仍OPEN。服务运行但host仍旧.34，设备发现No such device；本次未修改配置或重启。真实执行关闭；此前真机/标定边界不变。

Latest user intent（2026-10-12）：训练页支持删除训练。前端列表/日志弹窗拆成独立“删除训练/删除记录”和“清空日志”，直接确认，无需下拉选择；运行中须先取消，checkpoint随任务目录删除，数据集及独立模型包保留。后端现有清理保护不改。11项任务清理测试、Vue类型/构建通过；PC/H1 apply、三端HTTP资源哈希及原8088健康通过，证据acceptance-training-delete.json。浏览器自动连接/DOM读取超时，弹窗点击验收仍OPEN；没有删除任何线上记录。具体见training-delete.md。下次浏览器可用先以临时终态任务核对删除确认/取消/列表更新；不清用户原数据。

Previous intent（2026-10-12）：用户同意同源代码自动GPU/CPU选择，CUDA环境不可运行则CPU训练。auto-training.md AUTO1–4完成：统一install_ml.py（setup/xrctl共用）、CPU完整锁、ACT/SmolVLA runtime、后台诊断、CPU训练能力、网页设备/批大小/内存、模型实际环境记录。运行中OOM/坏数据不自动换设备重启。153平台pytest、Vue类型/构建通过。

Latest verification：客户192.168.3.34正式项目`/home/wlab/xr-h1-lerobot`已独立安装，user服务正常，CPU Torch2.8.0+cpu、auto→cpu；HTTP ACT任务34ffcfd496de4e6c99e1b74a5a35ded7、SmolVLA任务f061046a3aee4fa9b0db568a58b58f07成功（人工各1步权重更新/模型保存/重载，SmolVLA独立离线推理成功），CPU环境锁记录正确。浏览器CPU4线程/训练环境已就绪/免密通过。现PC auto→RTX4060，ACT/SmolVLA各1步实际GPU训练/重载回归通过。PC/H1平台apply all，87源/工具/配置/静态哈希一致，原8088正常；两端真实执行false。证据acceptance-auto-cpu-training.json、acceptance-auto-gpu-training.json、acceptance-deployment.json，客户最终87文件源码/静态哈希与双端一致、平台/ML pip check通过、厂商Torch未改，证据acceptance-auto-customer-deployment.json；原5步CPU性能证据保留。

Boundary/next：客户http://192.168.3.34:8092，独立身份，尚未与H1配对/接示教USB；原cpu-check与厂商环境未改。下一步现场配对、USB协议/卸力/42项标定、真实专家action+图像采集；再做真实训练/任务效果与长时CPU性能。真实执行默认关闭，ROS新driver/gateway仍只本地构建未部署，CPU实时运动时序未放宽。无需重做已完成的CPU/GPU样例验收。无commit/push/真实运动。

Previous intent（2026-10-12）：按顺序写完代码，真机测试后置。L08 E1–E6软件已完成：Driver1流式命令槽/watchdog/标定哈希、gateway流侧几何豁免、持久双臂会话、示教/实时SmolVLA统一发送、对齐、接受动作+源RAW/逻辑角+H1反馈/图像时序采集、原生LeRobot导出与网页实时日志。详细接口/约束/代码位置见follow-execution.md，变更证据见progress.md最新段。

Latest verification：140平台pytest、9项Driver1 ctest、13项gateway纯逻辑测试通过，两个ROS包本地构建和Vue类型/构建通过。人工两集12帧导出、GPU两步实际参数更新/独立重载/实时输入后处理4×14通过；持续GPU软件任务b107a6b7fb2c4a9296f10c5b0756d4db发送10目标成功。独立平台双端apply和79文件/HTTP哈希一致、原8088健康；PC浏览器演练/实时日志通过，最终跨机任务461c9ceeb38944149888f81108613100成功29目标/STOPPED，重复去重/独立EXPIRED/过期拒绝/硬件关闭409通过。最新证据var/acceptance-follow-execution.json、acceptance-follow-ml.json、acceptance-follow-control.json、acceptance-deployment.json。

Boundary：只更新独立平台，ROS Driver1和gateway新代码没有部署或重启，actual_motion_sent=false，两端allow_hardware_execution缺省false。真实USB协议/卸力/物理标定/小幅双臂跟随/实际action图像质量/任务成功待现场测试，H1当前不能直接启用新流。当前实时推理位于PC，RK3588性能未验。WSL系统Python缺rclpy，ROS节点级E2E未跑。人工fixture只在var/checks，不能冒充真实专家数据。无commit/push，原microduck未改。

Completed：双端独立环境、免密 HTTP 网页品牌具身智能、采集与哈希续传、ACT 验收；新增实际官方 SmolVLA 权重微调/独立进程离线推理/API/网页入口。最新 5 步 GPU 训练任务 ed1174ce63e7435fbf978a919d98fbc7，参数更新与 [1,4,14] 输出验证成功。数据为合成样例，不能宣称真实 H1 技能训练完成。证据 var/acceptance-vla.json，详见 acceptance.md。

Previous intent（2026-10-12，无示教臂推进）：已新增 L08a 模拟跟随协议联调，见 follow-simulation.md。follow_simulation.py/follow_api.py/FollowTestPanel.vue，PC示教页可用本机模拟接收端；可选已配对H1做网络模拟，始终不连接Driver1/不产生trainable数据。111测试通过（新增17），Vue构建通过；PC已apply local，线上本机任务8a9c8897bb014019b800bec498a7f05b成功（20目标/去重/停止/超时），HTTP静态哈希通过，证据var/acceptance-follow-simulation.json。H1已恢复，apply remote完成；跨机任务ec8b7097d362491cafbd9ebfd5e7eda3 SUCCEEDED，20目标/去重/STOPPED/EXPIRED通过，execution=false，证据var/acceptance-follow-network.json。双端63个源码/工具/配置/静态文件哈希一致，原8088控制台健康。下一步是Driver1流式执行和fake CAN验证；L08真实跟随并未完成。

Previous intent（示教接口首期）：用户已批准 leader-arm-plan.md 的 L01–L07，并明确两个同款 USB2CAN、一臂一个。首期软件已实现：leader/ transport+native+reader+calibration，leader_api.py，LeaderPage.vue；trainer 增加 leader 能力，H1 collector 禁用 USB 后端。两臂独占后台线程；同款重复序列号时双方都绑定 by-path，避免 by-id 随插拔跳转。固定核心源快照与 SHA，pyserial3.5 双端平台依赖；未改 ML/CUDA。后台片段 observation-only/leader-only/action=null，不假装 H1 训练动作。说明见 leader-arm-guide.md。

示教证据：94 平台测试（其中 16 项示教）通过，Vue 类型检查/构建通过，双端 apply、60 个源码/配置/工具/静态哈希一致、原 8088 控制台健康，浏览器示教页/SSE/标定弹窗通过。var/acceptance-leader.json、var/acceptance-deployment.json；截图 leader-page.jpg / leader-calibration.jpg 在本线程 visualizations。

硬件状态：仍只看到 7-1 / 2e88:4603 / HDSC CDC Device 00000000050C → ttyACM0。已用921600被动接收2秒，TX=0、没有匹配电机反馈，未确认封装/卸力。当前未保存左右臂绑定，未打开常驻读数，避免假定这个适配器属于哪只臂。没有 H1 运动。第二设备、实际供电/接线/ID/比特率/协议及逐轴拖拽/标定/真实片段是 OPEN，不能宣称 L01–L07 实机全部完成。
Previous intent（UI04）：新增数据集直接彻底删除、训练记录/日志清理、SSE 实时日志。78 测试通过，双端部署/线上源码静态哈希/浏览器验收通过。真实 ACT 5 步任务 51e2dc11fecc445382975b8cd32863b1 成功；两端专用 fixture 删除清理、HTTP SSE 增量帧通过，证据 var/acceptance-ui04.json。VLA 直控待续，不宣称完成。

Previous user intent：回看/日志改弹窗，并补齐数据集管理。UI03 已实现和双端部署：原生模态回看/日志/推理结果、远端 Range 回看、列表搜索筛选/容量、确认删除入回收站/恢复/完整 ID 永久清理、后端使用保护与审计。64 测试通过，浏览器回看/日志下载/删除恢复验收通过；临时 fixture 已恢复，H1 原始数据未删除。源码可迁移、Git 提交范围见 new-device.md；仍无独立 .git、无 commit/push。

Hardware next action：待用户接入第二个适配器和示教臂供电/CAN，先重新枚举并 attach，再确认厂商封装/波特率/反馈，明确左右绑定；先单臂逐轴 RAW+status0 验证，再双臂42项标定和真实片段回看/传输。不凭 USB2CAN 字样勾选协议确认，不运行 SDK enable 演示。当前 API 默认被动收，匹配3帧反馈或明确协议确认后才查询/失能。

Subsequent（已被上述软件实现推进）：Driver1可更新/取消会话、实际接受动作/图像时序、持久去重与流侧几何豁免代码均已完成；真机仍为旧驱动/gateway，待统一部署和物理验收。不能宣称真实VLA任务成功。
Remaining：示教真实硬件验收和 L08 物理连续跟随；真实 action 数据、闭环任务效果、RK3588 推理、新板物理首次安装、全方向网络发现重连、其他尚未覆盖的完整浏览器交互等待验收。现有线上推理为 trainer/CUDA，新增独立笔记本 CPU 离线推理验证；H1 只收模型与采集；合成模型不绑定 H1，不能直接实机执行。

Runtime：客户CPU http://192.168.3.34:8092；PC http://localhost:8092；H1 http://192.168.5.47:8092。两端 peer HTTPS 8094 保留配对。PC WSL systemd user，H1 system，均 xr-lerobot.service。已有双端操作走原 ROS tools/xrctl lerobot，远端地址以 ROS .env.xr-sync 为源。新板独立入口见 new-device.md。

Historical verification（L08a）：111 平台测试通过（含16示教、17模拟跟随），Vue 类型检查/构建通过，prepare_vla 固定权重与全部 VLM 文件校验通过；setup trainer dry-run 通过。最新线上源码/静态哈希证据 var/acceptance-deployment.json。数据/模型/身份不入 Git，不复制设备环境。现有 microduck CUDA 环境未修改。

Blockers/limits：Hyper-V 防火墙限制 H1→PC 8094，以 PC 拉取满足传输；未修改管理员规则。H1 浏览器工具此前超时，但 HTTP API 可达。新板 OS 依赖与硬件栈需现场验收。
