# 官方遥操、ROS本机采集与原生LeRobot训练改造
Status: in-progress
Owner: Codex
Updated: 2026-11-30

## 用户目标与覆盖关系

用户授权开始改代码并要求详细本地开发方案：直接采用官方驱动/遥操流程，保留当前网页大体结构并允许适配；遥操、采集、数据集和训练接官方流程；取消固定整机录制，在哪台后台主机启动示教，就在那台主机ROS订阅、本地保存。

本方案覆盖此前“修改旧arm_record_node绕过默认姿态”“我们自有整机HTTP录制”“冻结旧0.5.2训练环境为唯一路径”等建议。官方遥操原有进入动作归官方模式生命周期，网页必须明确其会产生运动；此次不改旧主臂C++动力学算法。原数据/模型/身份/配对保留。官方模式不再依赖旧Driver1逻辑标定/保持/力矩合同。旧自定义作业姿态、手持按钮和轨迹数据保留，不静默解释为官方参数；官方支持的输入才能启用对应功能，未具备原始按钮/任意作业姿态接口时不得假报已接入。主要开始/结束/保存操作由原网页位置承载官方会话。

“本机”指运行该网页后台服务/会话worker的主机，不是仅打开浏览器的设备；网页显式标注设备名/ID及本机保存目录。用户可在示教电脑或整机本机启动官方会话；通过另一台浏览器访问该主机仍在该后台主机录制。设备发现/传输允许用户明确选择目标执行主机，但禁止默认转发到collector。现有角色继续决定管理权限和计算功能，不能作为本地ROS采集能力的替代判断。

## 当前证据

- app.py collections受collector依赖限制，capabilities.collect及UI同样仅collector；collector.py通过HTTP console取raw_motor/JPEG，不能作为官方ROS采集路径。
- SystemDriver已通过独立ROS GatewayClient，但logical_joint和旧流合同不适合直接承接官方流程；本轮官方worker不绕回退役CAN/Driver1。
- 官方安装仓固定08a1439d，适配器e93a71c1（0.2.5），Python包固定LeRobot0.6.1。本地vendor源码0.5.2必须隔离；实际运行版本要probe，不按目录推断。
- 官方feature_layout固定state/action16，次序左7/左爪/右7/右爪；本平台旧顺序左7/右7/两爪。新制品明确schema，不更改旧权重归一化。
- 官方record_episode启用主臂程序/20进入遥操，控制循环与录制线程分离，输出原生LeRobot格式。passive也可能启动主臂和发送模式握手，不能当作无运动测试。
- H1地址以相邻ROS.env为准，目前3.53；示教电脑用户指定3.204。启动器/SSH只读查证均不算运行授权；开发验收不自动运动。

## 目标结构

网页原工作台/数据中心/训练/模型 → 本机官方工作流API与job管理 → 独立官方Python/ROS worker → 官方主臂模式+ROS话题/官方LeRobotDataset与训练CLI。

机器人application/x1继续持有执行CAN。示教USB只由官方主臂运行时或旧Reader之一占有，按互斥租约选择；新路径禁止两个同时打开。旧Reader不再因网页加载自动为官方模式抢设备。跨机ROS连接由显式进程环境配置（ros_setup、RMW、domain及Zenoh配置），不得为接入全局覆盖.bashrc或现有训练环境。

## 能力与配置合同

新增official_runtime本机配置：独立python绝对路径、ROS setup绝对路径、RMW实现/domain、Zenoh配置路径、官方adapter固定revision/版本、leader启动器路径、数据空间阈值。HTTP请求不允许传任意命令/脚本/文件路径。默认未配置时显示需要安装，不能假装就绪；GET检查不得启动节点或进入遥操。

状态包含environment_ready、ros_ready、leader_available、recording_supported、training_supported、owner_device_id、data_root、版本、当前会话/lease及阻断原因。环境存在、ROS订阅已发现、主臂已连接、进入遥操、首帧数据有效分别呈现，不能用import通过替代硬件就绪。

## 会话与控制

官方会话由本机admin或明确授权的配对请求创建，request_id/idempotency及confirm_motion明确。状态：QUEUED→PREFLIGHT→CONNECTING→ENTERING_TELEOP→TELEOPERATING/RECORDING→FINALIZING→SUCCEEDED；STOPPING/CANCELLED/INTERRUPTED/FAILED保留具体原因。新会话不绑定collector；同主机/同机器人同时只能有一个运动写者，旧跟随/准备/主臂回位也纳入冲突检测。

连接与预检阶段不得自动进入官方模式。显式开始后才由官方实现启动主臂、进入模式；界面说明官方默认准备运动，不再声称已替换成避障规划或已录制轨迹。停止分为结束片段保存、停止会话、废弃片段；正常结束与故障均取消发布，确认原厂Stop已提交并记录反馈状态，不能把退出Python线程当作实物停稳。官方不发送21的退出语义保留，不借退出触发回零卸力。子进程/主臂进程启动身份归属要追踪，只清理由本任务创建的进程，不终止其他官方服务。失联/超时不自动重试运动或自动恢复。

手持按钮作为可选官方ROS输入映射层：只有有明确原始按键话题时才保留start/stop/save操作，不能把20/21或夹爪码当作原始按键。未满足该能力时原控件显示原因，网页开始/结束/保存仍可工作。不得静默替换为旧Reader并与官方主臂并跑。

## ROS本机采集与数据

观测来自官方joint_states/左右joint_states、左右夹爪状态和指定CompressedImage话题；动作来自官方teleop action特征/实际发送目标。保留source stamp、receipt monotonic和帧龄，源缺失不能补0冒充真实状态。图像缺失/陈旧不得生成“有效可训练”帧，摄像头选择/尺寸/顺序固定在schema。控制与视频编码/磁盘写入独立，不受网页轮询节奏驱动。

每次本机任务写var/datasets/<id>/，含native LeRobot目录lerobot/、manifest/quality/session与日志引用。manifest显式source_kind=official-ros、coordinate_space=vendor_joint、官方interleaved schema、owner_device_id/recording_device_id、本机root、topic配置、版本/revision、任务文本/fps/片段/来源时间语义。禁止向target_peer隐式创建collection，禁止以原始motor或旧logical标签写新数据。

封存前检查meta/info.json、实际episode/frame计数、state/action名称/shape和数据文件；0帧、无图、损坏、未最终编码、停止超时留QUARANTINED/FAILED，不标SEALED可训练。目录使用平台生成ID、限定本机var根，无任意路径或覆盖。保存/废弃有明确状态与恢复资料，服务重启不自动重录；已封存数据不原地更改。数据中心就地列出，可显式传输，但采集不依赖传输。

## 训练/模型接官方

新增official engine分支使用隔离0.6.1原生训练CLI/配置、原生数据集，保留原训练页任务/日志/进度/数据选择。支持ACT与官方可用的SmolVLA/pi05能力按环境显式公布；不可用预设拒绝，禁止偷偷降级模型。先ACT极短样本验证链路，再真实数据正式训练；不干扰现有pi05实验。

新数据直接训练不再经过旧“取回整机素材→手工合并导出”。已有导出/旧模型仍保留legacy来源标识；跨版本需要独立显式转换/评估，不覆写统计。官方checkpoint保存原生config/preprocessor/postprocessor/归一化/训练参数/数据来源与schema，平台封装只是索引，不改官方特征。安装/部署/回滚/离线推理和运行官方策略也由官方engine处理，不能用旧模型运行器误解释16维顺序。

## 网页变化

保留示教工作台、设备连接、数据中心、训练、模型、传输/日志大体布局。在原示教区提供官方环境/话题就绪、运行主机/保存主机、进入官方遥操、开始/结束片段、停止全部、相机预览；旧自定义主臂维护降为兼容/高级入口并互斥。collector和trainer均可显示本机官方采集能力，浏览器不依据role强制把录制发给整机。数据行标记official/legacy及所属主机，训练页依据数据engine选择原生0.6.1或旧引擎；不新增一套与原网页无关的站点。

## 验收标准

| ID | 场景与必须结果 | 证据 |
|---|---|---|
| AC01 | 同一官方录制请求分别在trainer/collector后台创建，文件仅落各自var，owner与UI一致，无远端collection调用 | 双实例API/worker隔离测试 |
| AC02 | GET环境状态/打开网页不启主臂/不发20；真实开始需要confirm及独占lease，旧Reader/跟随冲突拒绝 | API与进程调用测试 |
| AC03 | 官方版本/schema固定；错误名字/顺序/单位或旧logical数据不得混入新engine | 纯合同/制品测试 |
| AC04 | 模拟官方ROS14轴+两爪+相机输入，原生dataset可读取且源时间/标签正确；不是HTTP观测冒充ROS | 隔离域假发布器与真实官方库读取 |
| AC05 | 开始/停止/故障/取消/关闭网页/服务重启均有状态；迟到任务不复活；已拥有子进程被清理，非本任务原厂进程不变 | 进程身份/时序回归与隔离ROS |
| AC06 | 有效数据封存，空/坏/未完编码隔离，保存/废弃/恢复不丢旧数据 | 真实临时目录测试 |
| AC07 | 本机官方数据在原训练入口训练ACT短任务并严格重载推理，记录实际engine/版本；不改现有训练作业 | 隔离venv小任务，不发动作 |
| AC08 | 模型安装/离线推理/官方策略运行均核对同schema，observe_only不进模式、不发送动作 | API/worker测试 |
| AC09 | 原网页主要导航不变，两种角色可在本机官方区操作，数据归属与预设能力正确；构建/类型检查通过 | UI fixture/构建 |
| AC10 | 部署前备份，源码与安装/HTTP资源一致，原厂application/x1不重启，采集地点由现场确认 | 部署校验/有限现场测试 |
| AC11 | 未证实的模式/按键/相机/实时碰撞不显示支持，日志ACK与到位不同，不用软件测试宣称抓取成功 | 负向回归与文案核对 |

## 工作分解与依赖

| 任务 | 实施入口 | 依赖 | 验收 |
|---|---|---|---|
| T00 | 本计划、handoff、active/map更新，固定官方源/环境审计 | 无 | 范围一致 |
| T01 | official_contract.py：schema/本机ownership/runtime合同、配置预检、manifest校验 | T00 | AC01/03/06 |
| T02 | official_workflow.py/API：本机会话job、互斥/权限/幂等、取消及恢复 | T01 | AC01/02/05 |
| T03 | tools/official_worker.py与ROS环境：官方主臂/模式/订阅/录制、子进程归属和停机 | T02 | AC02/04/05/11 |
| T04 | official dataset入库、质量/封存及数据中心识别 | T03 | AC03/06 |
| T05 | training.py原生engine、checkpoint/模型管理/推理分支 | T04 | AC07/08 |
| T06 | 原示教/训练/模型页面适配与本机状态/角色解耦 | T02–05 | AC01/09/11 |
| T07 | 独立环境部署工具、隔离ROS/官方库集成验收、源码/HTTP核对 | T03–06 | AC04/07/09/10 |

## 执行与证据纪律

按T01→T02→T03→T04→T05→T06实施，模块测试通过后再扩展；先隔离软件/ROS测试，再部署受审版本，开发测试不自动启动实物遥操、回零或抓取。纯状态probe不得用官方record/print-observation CLI，因为它们可能启动主臂。所有真实模式/任务启动留给用户在场显式操作。

使用平台现有.venv-agent测试；新增官方依赖独立.venv-official，不把Torch引入FastAPI进程；官方包/ROS ABI/视频编解码在独立worker验证。回滚只切回我方代码/服务和显式engine配置，旧数据/模型不删。机器人当前3.53，示教电脑3.204并不作为任务代码硬编码地址。

## 当前状态

T00/T01已有代码与测试证据；T02本机会话/lease/双向互斥/取消/恢复、T03官方API worker的控制与录制分离/进程归属/stop门控、T04原生文件质量校验/内容绑定/封存重试已实现并有软件测试。T06原App加入两种角色均可使用的官方示教区，构建与类型检查通过。尚无真实0.6.1 ROS全链路/浏览器/现场部署证据，不能将模块通过写成目标完成。

T05官方训练/checkpoint/推理及模型分支仍未实现；目前临时拒绝official engine落入旧训练器，下一步必须接通真实分支。T06训练/模型适配及相机预览、T07完整环境/ROS/部署仍待实施。当前观测仅保存官方adapter receipt monotonic，ROS header时间明确不可用，源时钟对齐尚未证明。详细实现/审查/测试范围见handoff.md。

实现入口：src/xr_lerobot/official_{contract,api,workflow,dataset}.py，tools/official_{runtime_probe,worker,session_runtime,stop,dataset_validate}.py，frontend/src/OfficialWorkflowPanel.vue。配置样例新增官方主臂绝对路径和SHA固定，仍未并入本机local.json；占位路径不能直接运行。GET状态无动作，POST environment-check仅非运动依赖检查，不表示机器人/ROS话题已就绪；session创建才经显式确认进入官方遥操，开发期间未在实物上调用。

证据：.venv-agent/bin/python -m pytest tests/test_official_contract.py tests/test_official_api.py tests/test_official_probe.py tests/test_platform.py -q → 65 passed/3.81s；只有Starlette上游弃用提示。覆盖trainer/collector本机归属、16维顺序、确认/参数拒绝、目录符号链接、特殊任务文本、GET无进程副作用、API权限、检查job幂等/取消及子进程回收。代码审查发现两处P2（目录链接越界、以短横线起始task解析）已修并补回归。测试不包含官方环境安装、真实ROS录制、训练或运动。

下一步：完成T02会话独占/互斥/停止协议，实施T03官方ROS worker和进程归属清理，再接T04数据封存、T05官方训练/模型和T06原网页适配。此时不部署或启用新真实运动入口。


复核补充：ROS setup失败须立即退出而非继续probe；子进程从创建后首次状态持久化起纳入finally，异常也有界终止并回收。新增test_official_probe.py对版本/revision不匹配及仅import、不构造/init/connect的策略测试；这属于隔离单元验证，不表示已安装官方环境。
