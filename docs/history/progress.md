> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# 实施进度

## 2026-10-10 — Codex — P0/P1

Changed：按已批准计划创建独立 sibling 项目、AGENTS、角色配置、FastAPI/Vue 平台，隔离 `.venv-agent` / `.venv-lerobot` / var。案例固定提交 5e0d14b4244264187964f39540823d46d4014f72。扩展原 xrctl 的 lerobot 子命令。

Evidence：双端 systemd 服务启动，平台依赖与 ML 独立。PC 原 microduck 的 Python 3.12 / torch 2.9.1+cu128 验证 CUDA 可用，未修改原环境。新环境 torch 2.8+cu128 识别 RTX 4060 Laptop；H1 torch 2.8+cpu / PyAV；分别保存全量精确依赖快照。

Decision：ARM64 dataset extra 会要求不同 torchcodec/torch 版本，显式安装 dataset 依赖并固定 PyAV，不升级 ROS 系统 Python 包。

## 2026-10-10 — Codex — P2/P4

Changed：身份、HTTPS 固定证书、短时单次配对码、设备令牌、mDNS、心跳与角色校验；持久分块索引、4MiB 块/整文件哈希、原子入库、去重。增加 PC 主动领取接收队列与 120 秒租约，取消与失败保留数据。

Evidence：两端发现公告入库；真实配对及 PC→H1 API 可达。H1→PC TCP 被 Hyper-V 防火墙阻止，Windows localhost 可访问。128MiB fixture 接收 4MiB 后停 PC，重启自动续传完成；重复发送去重、源保留。`var/acceptance-resilience.json`。

Decision：保留防火墙现状，用 PC 主动拉取；设备页显示连接方向，不把主动 TCP 超时当成全部能力在线。

## 2026-10-10 — Codex — P3

Changed：仅 GET 复用原 console 观测/相机，不新增 DDS 节点或设备写入。录制、保存/废弃、JPEG、MP4、缓存时间/序号/有效掩码、质量报告、关节名称从实际状态合同读取；缺 action 保持 observation-only。

Evidence：最新两集 19/20 条记录，各 18 张图；传至 PC manifest 一致。左夹爪反馈缺失在质量报告中体现。录制中实际重启 H1 新平台，部分记录 QUARANTINED，原封存集保留。两端原生 LeRobot dataset 写读与真实视频解码通过。见 `var/acceptance-capture.json`、`acceptance-collector-restart.json`、`acceptance-dataset*.json`。

Decision：现有缓存能力首期限定 1–5Hz，时间明确是缓存接收估算；不伪造传感器同步或动作标签。

## 2026-10-10 — Codex — P5/P6

Changed：白名单 GPU worker、单 GPU 守卫、日志/指标、取消、原子 checkpoint 权重保存、独立 episode 样例评估、重载、模型 schema/环境/来源打包；传回 H1，安装兼容性和回滚检查。32 项平台测试、前端构建、原 xrctl 10 项回归通过。

Evidence：CUDA ACT 5 步训练/评估/重载成功，模型包回传；合成模型安装被拒绝；fixture 安装/回滚与篡改拒绝测试。实际取消进程组并保留可打开的 safetensors。源与静态资源双端/线上 SHA256 一致，原控制台状态 API 正常。见 `var/acceptance-training.json`、`acceptance-jobs.json`、`acceptance-deployment.json`。

Correction：实际服务重启测试发现 systemd 同时向 worker 发 SIGTERM，可能早于 uvicorn shutdown 标志，初版误报 FAILED；已将无取消请求的 SIGTERM 标为 INTERRUPTED，并保留不自动重训的语义。新 checkpoint 先写临时目录、再原子替换权重，防止取消时损坏已有版本。

Remaining：浏览器自签名证书提示需要操作者完成信任，未绕过；双向主动 API 连接受网络限制；SmolVLA 权重训练与真实 H1 兼容包未验收。逐项状态以 [acceptance.md](acceptance.md) 为准，不标一期全部完成。没有 commit/push。

## 2026-10-10 — Codex — HTTP 入口与免密工作台

Changed：用户明确要求不要 HTTPS 网页和密码登录。网页使用 HTTP 8092，设备通信拆到 HTTPS 8094；旧配对地址迁移且保留身份/令牌。移除登录页、退出按钮、登录 API 与 session 校验；初次打开直接加载页面。浏览器 POST 幂等键使用 getRandomValues，兼容 H1 HTTP 页面。验收工具不再读取密码或执行登录。

Evidence：35 项平台测试、Vue 类型检查/构建通过；xrctl apply all 两端就绪。Windows PC/H1 HTTP health 正常；两端未携带凭据访问 capabilities/devices/datasets/jobs 均为 200。PC 浏览器实际显示 TRAINER 总览、GPU 和已有数据，未要求密码。源与静态资源线上哈希一致，原 8088 控制台正常。复用已封存真实 H1 集再次发送到 PC，任务 SUCCEEDED、manifest 一致、原件保留，设备通道继续使用固定证书 TLS；证据 var/acceptance-http-access.json。

Limits：H1 浏览器工具两次超时，Windows/WSL API 均正常，不将该页渲染标为已验；完整业务交互及 P7 仍开放。旧 HTTPS 网页和手工证书信任要求已被用户调整替代，不再作为阻塞项。

Next：继续完整网页业务流程验收。未 commit/push，未发送真实运动命令。

## 2026-10-10 — 标签改名与环境重新核验

按用户要求将网页品牌、页签标题改为“具身智能”，环境状态明确区分“采集环境已就绪”/“训练环境已就绪”。技术目录与依赖名称仍保留 lerobot。Vue 类型检查/构建通过，两端经 xrctl apply all 部署，线上源与静态哈希校验通过；PC 浏览器实际显示新标题与品牌、训练环境和 GPU。

重新执行 xrctl lerobot diagnose all：PC torch 2.8.0+cu128 / CUDA true / RTX4060 Laptop；H1 torch 2.8.0+cpu / PyAV；两端 LeRobotDataset 与 SmolVLA 模块可导入，vla_weights_validated=false。重新运行 acceptance_training.py，样例任务成功，ACT 5 步 loss 0.670658→0.364518；独立 episode 评估 loss 0.282631；checkpoint 重载有限输出 [2,14]；模型回传 H1 成功，未绑定合成模型被正确拒绝激活。证据 var/acceptance-training.json，训练任务 49a590f6d89d4256adc8eac2d3856143。

确定可用范围为双端基础运行环境、H1 observation-only 采集与传输、PC ACT 样例训练/重载和模型包回传。SmolVLA 权重训练、真实示教动作标签、H1 策略推理与执行尚未验收，不得宣称完整 VLA 功能已经完成。没有 commit/push 或真实运动。


## 2026-10-10 — VLA 实际微调/推理与仓库可迁移性

- 新增 tools/smolvla_worker.py、prepare_vla.py、acceptance_vla.py：固定官方权重/源提交，严格加载，CUDA 微调，新进程离线推理，归一化与 tokenizer 随模型保存。实际 API 样例/训练/推理全部 SUCCEEDED，训练任务 ed1174ce63e7435fbf978a919d98fbc7；证据见 acceptance.md。
- 网页增加 VLA 样例、SmolVLA 微调与文字离线推理；后台训练/推理共享 GPU 排他，依然不自动发送真实动作。新增 action_adapter 与系统 Python Driver1 桥接，合同绑定/单位/顺序有测试；运行时几何帷幕豁免尚未实现，真实运动未完成。
- tools/setup.py、service.py 支持项目自身首次安装/服务管理；固定案例提交、角色/架构检查、相对依赖路径。prepare_vla 补全 VLM 配置/tokenizer 的固定哈希下载。部署排除 .git 与生成单元，源码一致校验扩展到 tools 与版本锁。
- 50 平台测试、Vue 类型检查/构建通过，prepare_vla 完成官方权重与 VLM 文件哈希校验，setup trainer --dry-run 通过。无新板实机安装证据，未 init/commit/push。

- 收尾：双端 apply 成功，verify_deployment 实测 39 个源码/工具/配置锁/静态资源哈希一致，原控制台健康；PC 浏览器显示 VLA 样例入口和训练/推理 SUCCEEDED。独立临时路径下 collector/trainer 安装命令与固定源码校验通过（不执行安装）。


## 2026-10-10 — UI03 弹窗与数据管理交付

- 回看、日志/指标、推理结果改为原生 dialog 模态弹窗，带 Esc/焦点约束/背景锁滚动；视频按 URL 流式播放，切换相机、质量/概览/文件页；日志每 3 秒刷新，已实测下载成功。截图在 Codex visualizations 的 dataset-modal.jpg、log-modal.jpg。
- 数据列表新增任务/ID 搜索、类别筛选、容量、时间排序；删除先入回收站、可恢复；永久删除要求完整 ID 和匹配 manifest 哈希，记录审计。动作仅作用所选设备，不级联另一设备副本、训练产物或任务日志。
- 后端新增 dataset_management.py；同锁检查活动任务/续传/上传/模型引用，与训练/传输任务登记互斥；已删除 ID 拦截重新上传；原子移动与 PURGING/墓碑支持重启/重复请求。当前模型离线推理依赖源数据，所以模型关联会阻止数据删除，页面说明原因。
- 代理明确放行数据管理、视频 Range/日志读取，保留设备认证；collector 不可删除 trainer 数据。切换设备同步清空旧列表，避免新设备尚在加载时操作旧设备数据。
- 64 平台测试通过、Vue 类型检查/构建通过；双端 apply 健康。浏览器验证本地/远端视频 readyState=4、Esc 关闭、临时记录删除/回收站/恢复、永久删除 ID 缺失禁用、训练日志与下载。临时记录 ui-management-fa0e5151a710 已恢复，文件哈希不变；H1 原始数据未删除。证据 var/acceptance-ui-management.json；远端 Range 返回 206/1024 字节。
- 全量永久清理仅在 pytest 临时目录验收，未清理用户线上数据。没有 commit/push。

## 2026-10-10 UI04：彻底删除、任务清理和实时日志

数据集删除弹窗新增“完全删除，不放入回收站”。后台受版本、依赖、角色及路径保护，以 PURGING 记录可重试清理，完成后仅保留防重导入 tombstone。任务提供仅清空日志/删除记录与工作目录两种清理；保留独立数据集和模型。只允许终态且进程已退出，持久幂等元数据防止重复训练，清理故障重启可续。

训练提交即打开日志弹窗；SSE 250ms 检查新增日志，按字节游标/世代续接，心跳/终态结束，中文分段安全；窗口最后 50,000 字符，自动滚动可关闭，显示步数、loss、显存、运行状态。worker 无缓冲输出并打印准备/训练/验证阶段。78 测试通过，Vue 类型检查构建通过。双端和浏览器验收另记。

UI04 双端部署及线上哈希检查通过，实际双端专用 fixture 完全删除/任务清理通过。HTTP SSE 实测 0.760s / 1.264s 新增帧到达；网页真实 ACT 5 步训练 51e2dc11fecc445382975b8cd32863b1 成功、checkpoint reload OK，自动弹窗/实时状态/指标通过。证据 var/acceptance-ui04.json。原数据及训练日志未删除；审计缓存同步清理，最后代码检查和同步收尾。

## 2026-10-10 示教接口方案与 USB 挂载（Codex）

用户确认示教端在当前 PC，通过 USB-CAN 接入（最初串口说法已更正）。先给方案；另明确授权识别并挂载刚插入的适配器。已读 H1 协议、DriverCore、标定、Driver1、平台采集实现，形成 docs/leader-arm-plan.md（draft），首期卸力拖拽读数/独立同逻辑标定/网页/leader-only 片段，后续 H1 连续跟随与有效动作标签分阶段验收。

Windows 设备 7-1 / 2e88:4603 / COM11；普通 bind 因管理员权限拒绝，通过标准 UAC 运行指定 usbipd bind 后 attach 成功。WSL 识别 HDSC CDC Device、cdc_acm、ttyACM0、by-id 链接，用户 dialout 读写可用，usbipd 状态 Attached。没有打开串口或发送任何电机帧，没有改 H1 服务。证据 var/acceptance-leader-usb.json。准确型号/封装/CAN 通道数仍 OPEN；不要把 CDC 设备当现役 SocketCAN，更不能直接运行含 enable 的 SDK 演示。

## 2026-10-10 — Codex — 示教 L01–L07 软件实施

用户批准首期，补充两个同款 USB2CAN、一臂一个。新增纯查询/失能传输、每臂独占后台读取、反馈新鲜度/频率/P95/间隔统计、同 H1 公式的独立 42 项语义标定/历史/回滚、14 轴映射、trainer 本机 API/SSE 和 Vue 示教页。后台示教片段固定 leader-only/observation-only/action=null；支持保存/废弃/曲线回看，复用数据生命周期。没有 H1 运动下发。

现工程 ROS 无关核心固定快照及 SHA，C ABI 仅解析/角度换算/查询/失能。固定 pyserial 3.5 在平台环境，ML/microduck 环境不变。原计划独立读进程调整为同平台进程的独占后台线程（HTTP/TLS 本来共享生命周期），补串口 exclusive、服务停止时结束 SSE/封存片段、重启不自动打开设备。

14 项新增测试通过，覆盖碎片/噪声封装、白名单、双适配器隔离、陈旧/断线、稳定采集、标定绑定/回滚、坏映射、录制哈希/版本/废弃/满盘/正常关闭、API 权限/回看/删除使用保护；此前 78 项回归通过。Vue 类型检查/生产构建通过。实机当前只见一个设备，921600 被动接收 2 秒无反馈，TX=0；封装、第二设备、供电/接线及真实拖拽仍待验证，不宣称卸力/双臂实时率已通过。部署与浏览器验收随后补记。

示教收尾验收：最终 93 项测试通过（新增15项），生产 Vue 构建通过；重复 USB 序列号用双方固定端口绑定，测试验证 by-id 重定向不改变两臂身份。双端平台依赖均安装 pyserial3.5，apply 后 health 正常。verify_deployment 校验 60 个源码/工具/原生核心/锁/静态文件哈希一致，8088 原控制台健康。在线 PC leader 接口/SSE 与浏览器示教/标定弹窗正常；H1 leader 返回403，后端未构造USB管理器。证据 var/acceptance-leader.json，真实反馈仍无，硬件验收保持 OPEN；无 commit/push。

最终补充真实目录创建异常注入：mkdir 抛 ENOSPC 时也释放录制所有权、任务 FAILED、不发布 manifest；避免只能重启才能再次录制。最终 94 项测试通过（16 项示教），setup trainer dry-run 包含固定核心构建步骤。没有新板实机安装证据。

## 2026-10-12 — Codex — L08a 无示教臂联调

用户暂未接示教臂，要求推进下一阶段。PC在线、H1连接超时；实施无电机执行路径的模拟跟随协议与网页入口，本机模拟接收端无需USB/GPU/H1，配对H1在线后可用同一协议。持久会话、14轴名称/rad/有限值/版本/序号校验、请求去重、主动停止、接收端watchdog、重启中断；合成目标始终不进入Driver1或数据集。新增17项测试，总111通过，Vue构建通过。H1真实流式接口、跟随和时序采集仍未实现；跨机模拟验收等待H1恢复，不以本机结果替代。计划/操作见 follow-simulation.md。

L08a 本机线上验收：任务 8a9c8897bb014019b800bec498a7f05b SUCCEEDED，20个目标均收到确认、重复不增加接收计数、STOPPED、独立断流 EXPIRED；execution=false，无新增数据集。HTTP HTML与静态资源逐文件哈希通过，日志读取通过。证据 var/acceptance-follow-simulation.json。页面恢复最近联调任务，避免刷新丢失查看入口；旧轮询响应不能覆盖新任务。H1跨机/真实执行仍OPEN；未commit/push。

## 2026-10-12 — Codex — H1 恢复与跨机模拟验收

用户告知H1上线，复查双端HTTP健康、角色正确且无活动任务后，通过原ROS `tools/xrctl lerobot apply remote` 同步独立平台。PC→已配对H1真实网络模拟任务 ec8b7097d362491cafbd9ebfd5e7eda3 SUCCEEDED：20组14维rad合成目标均确认；每组重复请求去重通过；主动STOPPED、独立断流EXPIRED；execution=false、trainable=false，无电机动作。证据 var/acceptance-follow-network.json。

verify_deployment 实测双端 63 个源码/配置/工具/静态文件SHA256一致，HTTP页面及资源与本机产物一致，原8088控制台状态正常，双端 follow_simulation=true、follow_execution=false。沿用此前111测试与Vue构建结果，本轮无代码修改。L08a跨机模拟验收完成；真实Driver1连续跟随、示教硬件标定和动作/视觉时间对齐仍待实施/实机验收。没有commit/push。

## 2026-10-12 — Codex — L08连续跟随与VLA软件闭环

用户明确“先把所有代码写完，后面上真机测试”。已完成E1–E6软件实现，范围见 [follow-execution.md](follow-execution.md)。ROS Driver1新增Begin/Update/FinishJointStream，复用原命令槽/50Hz限速循环与parked hold；序号去重/冲突/TTL、Heartbeat不可续租，实际加载标定SHA256。gateway对明确joint_stream的侧豁免几何帷幕，混合命令仅Halt普通请求；显式Stop与硬件检查保留。两个ROS包仅本地构建，不部署/重启真机驱动。

平台新增持久双臂执行会话、系统Python驻留桥、PC示教/策略后台发送、初始对齐、实际接受action审计、示教RAW/逻辑角和H1实测反馈分别记录、视觉缓存时间边界/质量、异步预览封存、至少两episode的原生LeRobot导出。训练保留action合同/标定绑定；SmolVLA驻留worker接新图像/状态/文字，反归一化后共用执行接口，单后台预取下一chunk，取消/陈旧/断流结束。网页默认软件演练，实时SSE模态日志、导出面板；真实执行缺省关闭。

Evidence：140平台pytest通过（29项新增跟随专项）、Driver1 9/9 ctest通过（fake CAN执行真实daemon路径）、gateway纯逻辑13测试通过；xr_arm_driver+xr_motion_guard本地colcon构建、Vue类型检查/生产构建通过。人工两集12帧原生LeRobot导出读回、官方SmolVLA GPU两步loss 2.286794424→1.583551884、参数更新/独立重载/4×14后处理通过；持续GPU→sender→fake driver任务b107a6b7fb2c4a9296f10c5b0756d4db成功发送10组。证据var/acceptance-follow-ml.json、acceptance-follow-control.json，人工数据仅var/checks，不冒充H1训练集。

独立平台经xrctl lerobot apply all更新（不执行ROS apply）。PC浏览器本机演练20目标成功、实时日志弹窗和终态通过；最终配对PC→H1任务461c9ceeb38944149888f81108613100成功，29组目标，session 4aac2ca2a8494f23bba29fc60c6ef511正常STOPPED；重复帧仅计1次、独立断流EXPIRED、过期更新拒绝、硬件请求409拒绝均通过。发现并修正审计写盘延迟被错误加到接收端续租时间的问题，新增慢磁盘测试；停止不等待MP4封存，单侧停止失败仍尝试另一侧，目录/写盘失败终止会话。

双端79个源码/工具/配置/前端产物哈希一致，HTTP资源一致，原8088控制台健康。证据var/acceptance-follow-execution.json、acceptance-deployment.json；截图follow-execution-result.jpg在本线程visualizations。两端follow_execution=false，actual_motion_sent=false，ROS新驱动/gateway仍未部署；现有设备身份、模型、原始数据、microduck环境保留，无commit/push。

Limits/next：接两USB-CAN并确认封装/供电/卸力反馈，左右42项标定和映射；再统一部署ROS新驱动/gateway并现场验证对齐/小幅跟随/显式停止/断网，采两集真实专家action+图像、核对时间与质量，再训练并验证任务。当前推理在PC，RK3588推理未验；WSL系统Python缺rclpy，节点级ROS E2E未运行。相机只有缓存接收估算，不能宣称硬件同步或真实任务成功；失败/重启未封存原始目录保留recovery信息，需人工核对恢复/清理。

## 2026-10-12 — Codex — 客户笔记本本机 CPU 训练实测

用户明确客户 Ubuntu 无 NVIDIA，训练要在客户本机 CPU 执行，并授权 SSH 确认。实测 192.168.3.34 为昭阳悦 Pro15 IRL/83GY，i7-13620H、16GB、Ubuntu24.04.3。独立 `/home/wlab/xr-h1-lerobot-cpu-check/.venv` 安装 Torch2.8.0+cpu/torchvision0.23.0+cpu 与固定 LeRobot/官方模型，pip check 通过；厂商用户 Torch2.7.1+cu126 结束时复查保持原位原版本，未改系统 Python、ROS、现有平台服务或 microduck。

代码新增 ml_runtime.py、check_cpu_training.py、trainer-cpu-check 依赖锁和 CPU/资源监测测试；SmolVLA train/load/live worker 与 ml_worker 分发去除强制 CUDA，auto 设备选择、CPU FP32、线程配置、CPU 内存指标；ACT 仍限 CUDA。实际 CPU 5 优化步（人工48帧4集、单图像、14维、chunk4、batch1、4线程，冻结视觉/语言主体，约9988万动作专家参数），第2–5步平均2.077s、权重变化0.0004986776；训练/重载进程树峰值4.928GiB，整个训练及独立重载阶段54.98s。离线新进程加载15.07s，CPU推理1.652s，输出有限且反归一化1×4×14，checkpoint约1.681GiB。

Evidence：var/acceptance-cpu-training.json、acceptance-cpu-monitor.json、acceptance-cpu-gpu-regression.json；var/checks/customer-cpu 下安装快照与日志/指标。四个训练/推理运行文件本地/远端哈希与验收时一致；benchmark资源监测仅提取函数后增加故障注入，另记脚本哈希。145平台pytest通过，客户笔记本低内存读数/阶段超时注入使真实子进程终止；RTX4060原CUDA路径实际1步参数更新与独立重载成功。无实际内存耗尽、无遗留训练进程、无真实运动、无commit/push。

Limits/next：仅CPU SmolVLA样例微调能力确认，不是完整模型从零训练或真实任务成功；长时热稳定、多相机/视频、CPU实时跟随未验。客户缺FFmpeg系统组件，TorchCodec不可用，图片样例/PyAV可用；真实视频需另验。客户完整网页/示教平台、CPU生产安装器与任务入口尚未迁移，PC/H1线上平台仍为此前版本；详见cpu-validation.md。

## 2026-10-12 — Codex — CPU/GPU同源自动适配与客户正式平台

用户批准“检测不到GPU则CPU训练，一套代码通配”。完成auto-training.md的AUTO1–4：独立setup与ROS xrctl ML安装共用install_ml.py，自动选择CPU/CUDA依赖锁；runtime自动检测CUDA初始化可用性、CPU回退/强制CUDA明确失败；ACT补齐CPU训练和重载，SmolVLA统一runtime；启动后台ML诊断、CPU训练capability、单设备任务互斥、网页实际设备/批大小默认1/内存指标；模型记录实际执行设备及Torch构建对应环境锁。运行中OOM等不自动重启/降级。

客户192.168.3.34新项目/home/wlab/xr-h1-lerobot已独立安装平台+CPU ML，pip check通过，示教native构建成功，user systemd服务已启用并重启健康；原cpu-check/厂商系统环境保持。HTTP实际ACT任务34ffcfd496de4e6c99e1b74a5a35ded7、SmolVLA任务f061046a3aee4fa9b0db568a58b58f07成功，各1优化步实际权重更新/模型封装/重载，SmolVLA再提交离线推理成功；全程auto，CPU锁/运行设备记录正确。浏览器打开客户网页，显示CPU训练4线程/环境就绪，无密码。当前GPU auto ACT与SmolVLA各1步/重载通过。

153平台pytest、Vue类型/构建通过；原PC/H1独立平台apply all与87文件源码/静态资源哈希一致，原8088正常，trainer CUDA/cap.train=true，collector CPU/cap.train=false，硬件执行均false。证据var/acceptance-auto-cpu-training.json、acceptance-auto-gpu-training.json、acceptance-deployment.json及customer-cpu/auto-install.log、auto-api.log。无commit/push/真实运动，客户尚未配对H1或连接USB-CAN。CPU实时控制、实际专家数据/任务效果、长期热稳定/视频吞吐仍待验收。

自动适配收尾：客户正式项目已同步完整源码/前端源/文档/测试，87个运行源码与静态文件SHA256与当前PC/H1相同，HTTP静态资源核对通过；客户平台和ML两套pip check通过，系统用户Torch2.7.1+cu126原版本/位置再次确认。证据var/acceptance-auto-customer-deployment.json。

## 2026-10-12 — Codex — 训练页直接删除入口

用户要求“训练里面支持删除训练”。后端已有终态任务清理，原UI隐藏在“清理记录/日志”选择框。本轮将列表及日志弹窗拆成独立“删除训练/删除记录”和“清空日志”，直接打开对应确认框，明确工作目录checkpoint会清理、数据集及独立模型包保留。运行中禁用删除并提示先取消，VALIDATING也显示取消入口；未改变后端删除权限/幂等/路径保护。

11项现有任务清理测试、Vue类型/构建通过；PC/H1经xrctl apply all，客户前端原子更新；三端HTML/JS/CSS哈希一致，PC/H1完整87文件部署核对与原8088健康通过。证据var/acceptance-training-delete.json。浏览器连接/DOM读取超时，未完成弹窗点击验证，此项OPEN；无线上训练记录/数据/模型删除，无真实运动/commit/push。详情training-delete.md。

## 2026-10-14 — Codex — 客户笔记本双 USB-CAN 只读检查
Request: 客户笔记本已变更为192.168.3.29，双臂经USB Hub连接；用户在机械臂前，明确禁止控制运动。本次只枚举/GET与串口被动接收，禁止使能、失能、查询、归零、跟随、策略执行。
Evidence: SSH主机密钥与原客户笔记本指纹一致；Genesys 05e3:0610 Hub下识别两个2e88:4603 HDSC CDC，ttyACM0/ttyACM1，两者序列号00000000050C重复；by-path分别9.1/9.2，未指定物理左右。服务active，leader/state arms={}、seq=0；串口无现有占用。两路同时在921600/115200/460800各被动监听6秒，所有阶段RX=0 bytes/0匹配帧；O_RDONLY打开，TIOCEXCL独占，未调用write、控制API或SDK命令，TX数据=0；仅设置串口接收参数，结束恢复原termios并释放独占/关闭。
Artifacts: var/checks/customer-cpu/usb-readonly-inventory-20261014.txt、usb-passive-20261014.txt、usb-passive-20261014.json。
Decision: 不调用现有leader/connect：reader在3帧反馈后会自动disable/query，不满足本轮纯被动边界。未保存左右绑定/标定，未修改或重启远端服务。不能将USB识别成功称为关节读数成功；零数据不能区分电源/接线/反馈模式/协议/CAN速率原因。
Next: 请现场确认两臂电机电源是否已打开、CAN接线及厂商适配器配置。确认准确协议后再制定仅状态查询的检查；当前不自动下发。平台config/local.json host仍192.168.3.34，health discovery_error=[Errno19]No such device；需后续更新IP并核对证书/发现，当前只读检查未修改。实际执行false，未发送真实运动，无commit/push。

## 2026-10-14 — Codex — WEB1–4 HTTP示教连接修复
Changed: LeaderPage POST使用现有兼容HTTP的platform-api.key，移除secure-context-only crypto.randomUUID；连接响应和轮询刷新state、卡片就地展示错误，标签改串口已打开以区分反馈；新增默认仅接收模式（Connection API默认true），reader被动时禁止自动query/disable，release明确拒绝。Reader内部默认保留旧调用行为，网页/API默认被动。源码tests/test_leader.py新增3项确认协议/连续反馈下零TX及API默认被动回归。文档http-leader-connection.md。
Evidence: 全套156 pytest通过（示教19项）；Vue类型/构建通过；Node VM无randomUUID环境POST构造通过。客户192.168.3.29仅更新6源/产物文件并按tools/service.py重启独立平台（重启前arms={}无录制），host从旧.34更新.29，身份/证书保持；discovery_error=null。源码静态6哈希一致，HTTP新bundle SHA通过。双路网页所用POST连接显式passive_only=true/protocol_confirmed=false验证connected=true/error=null，3秒seq=0/raw_ready=false，随后disconnect，最终arms={}。未发送任何电机数据/未启动控制，H1未改动。证据var/checks/customer-cpu/web-connection-fix-20261014.json、web-passive-connect-20261014.txt。
Limit: CUA创建IAB页面20秒超时；真实浏览器按钮复验OPEN，不声称浏览器端到端验收。USB反馈仍零，不能声称关节数据已读取；物理左右待确认。未更改串口权限，无commit/push。
Next: 用户Ctrl+F5刷新.29页面，保持仅接收测试按钮/显示；进一步确认机械臂电源与CAN配置，未授权主动诊断前不发query或disable。

## 2026-10-14 — Codex — LC1–5 示教双栏与标定工作台
Changed: 用户明确统一达妙u2can协议，移除仅接收/协议确认勾选；网页与API默认protocol_confirmed=true、query_only=true、passive_only=false，连接仅白名单状态查询，取消旧自动disable，卸力保留独立操作；显式passive=true仍保证任何反馈下零发送。LeaderPage实时读数左右各7轴面板，分侧计数/标定入口；标定弹窗改左关节列表/中编辑器/右列表，RAW、稳定反馈、姿态说明、零位/动作端A/B、确认记录、单轴3项/单臂21项/总42项进度、方向/范围/缺项、完整应用。Capture readiness与后台采样共享条件；配置leader-joint-semantics.json逐字段对齐整机JOINT_SEMANTICS，数值换算继续用固定core，未改H1。
Evidence: 全套159 pytest通过、Vue类型构建通过；新增query-only默认无自动disable、稳定/陈旧反馈采集和非对称反向标定换算回归。两个checkbox静态移除断言、语义配置与整机AST完全一致。客户.29独立平台stop→同步10文件→tools/service.py start，源码/配置/静态哈希一致，HTTP新bundle455e18f3d559fba73d7e8cb39e94143b9cd2d62d98e1059a2b81edcb6c08e475匹配；health发现正常、arms={}、seq=0、execution=false，标定0/42/active=null。未点击连接、未打开串口、未查询或卸力、未发送真实运动。证据var/checks/customer-cpu/leader-workbench-20261014.json；指南leader-arm-guide.md与计划leader-calibration-workbench.md。
Limit: bundle全局含其他组件inline-check，不能用全局class不存在判断此页checkbox；本页源静态断言和线上源/产物一致确认。CUA创建页20秒超时，实际浏览器布局点击仍OPEN；真实反馈与实物42项标定尚未完成。只部署客户笔记本，PC/H1未更新此批。无commit/push。
Next: 用户刷新.29示教页查看双栏和标定工作台；下一步在用户现场允许的时机连接后读状态、确认各轴反馈，再手动标定；不得将本轮软件验收当作实物完成。

## 2026-10-14 — Codex — 标定采集确认就地显示
Request: 用户发现点击记录后需滚到工作台底部确认，误以为卡死；要求改善交互。
Changed: LeaderPage移除工作台外的底部确认区，每个零位/动作端行在原记录按钮位置展开确认保存/取消，并自动聚焦确认按钮；整臂零位亦在原按钮处展开；保存中、成功、失败均就地显示。后端采集/稳定校验/标定数据未改。
Evidence: Vue类型检查/构建通过；客户.29仅4个前端源码/产物原子更新、源码静态哈希与HTTP新入口和bundle验证通过。旧确认容器不存在，保留data-capture-confirm属性用于焦点，最初全子串不存在断言因该属性命名误判，已修正为旧容器class断言。var/checks/customer-cpu/inline-capture-20261014.json。
Boundary: 未重启服务、未连接串口、未请求采集/查询/卸力/运动，未动用户标定草稿。网页按钮实际点击未运行，不声称真实浏览器验收。无commit/push。
Next: 用户刷新后在原按钮处确认保存，不再向工作台底部滚动。

## 2026-10-14 — Codex — AA1–5 引导式自动方向核对
Request: 用户希望网页自动测试示教逻辑角度，能够对应整机；继承禁止电机运动，本轮只实现观察反馈与文件操作，不执行真实检测。
Changed: leader/alignment.py新增稳定基线→人工正向轻拖→自动轴号/方向判断→静止确认→人工语义确认保存证据；5–20°提示、5°门槛、45°上限、90秒超时；错轴/多轴/断连/过期拒绝，不自动猜映射。AlignmentPanel轮询检测结果，观察中锁选轴；明确比例/零姿态并未自动验证。默认标定改14零位+14首次方向核对，后续同设备可保留方向只重标零位；高级42项保留。apply_zero_direction须确认同零姿态和传动1:1，保留设备/源会话/实际差值/方向语义确认，method=zero-direction/v1，不捏造示教端点/限位，physical_h1_correspondence=pending_real_validation；Reader仅该方法允许无示教测量限位，其他profile缺限位仍无效。H1执行端限位与既有硬件关闭配置不改。
Evidence: 完整169 pytest通过；最终加强profile证据与Reader有效性后受影响33项pytest通过（含新增Reader无虚构端点集成），Vue类型/构建通过。客户.29独立平台stop→同步11源/静态/说明文件→start，11文件源码/静态hash与HTTP新bundle b2b3fb80b32b44d5d095e597cc1d1c6acf90c88c6cd07b56d3675f1905bb48f3匹配；calibration draft+active重启前后SHA97c03ac8992ebcf22553ea7320c368fa4f7f6d9da27f6e29dbbc4f110f7fdeac相同。alignment=IDLE、arms={}、execution=false。证据var/checks/customer-cpu/auto-alignment-20261014.json，计划leader-auto-alignment.md。
Boundary: 本轮没有连接、采集、检测start/check/save、查询、卸力或运动请求；旧用户读数线程随重启停止，不自动重连。H1.47在线GET8092合同超时、8088标定502，未获取有效在线标定，因此只能对齐同源逻辑语义，不宣称H1物理对应已验证。浏览器点击、实物拖拽/零姿态/比例仍OPEN。PC/H1未部署此批，无commit/push。
Next: 用户刷新.29并手动重新连接双臂，记录同定义零姿态；逐轴按提示正向轻拖，自动检测并确认保存。H1在线后补实际标定/物理轴对应和已知角度比例验收，再允许后续真实跟随。

## 2026-10-14 — Codex — 方向检测禁用根因与原有采集代码只读核查
Observed: 客户.29两个USB已连接，J1–J6约46Hz/status0，左右J7无任何数据，部分正在拖动轴capture_ready=false。14轴全部就绪条件导致方向按钮禁用。用户随后明确是6转动关节+手持末端，并指向HOME的robot_ws_2404。
Found: 实际目录robot_ws_24_04，运行arm_record_node；可读参考源码在robot_ws/src/armcontrol。静态安装二进制nm/strings确认GripperJoystick/GetAdc1/GetJoy，源码用CAN0x08手持ADC生成J7，joy独立产生夹爪输入；因此此前“6→7缺轴无法对应”判断不完整，应接入手持输入而非补零/固定轴。源码与二进制完整版本是否相同仍待证明；手持ADC比例实现±2rad与注释±2.8798不一致。
Safety: 旧节点构造会enable/disable，未运行任何旧节点/SDK示例/启动脚本，未进行串口发送/采集/方向检测。只GET状态、读文件、file/nm/strings/zip目录。未修改远端或重启服务。
Code state: 开始了scope readiness与6轴源配置探索，用户指出手持代码后撤销这批未部署源码改动，保存探索副本var/checks/customer-cpu/source-topology-exploration，恢复线上最近auto-alignment源。当前线上仍14轴门槛，尚未修复手持缺数据，不声称按钮已恢复。
Evidence: var/checks/customer-cpu/alignment-disabled-20261014.txt、vendor-code-inventory/details/arm-source/handheld-protocol/2404-runtime-20261014.txt；首库存命令被/opt/containerd权限阻断，后改限定HOME读取成功。说明docs/vendor-handheld-findings.md。
Next: 以原代码CAN0x08手持输入为准接入只读白名单解析/采集，分开J7 ADC与夹爪joy，再调整就绪提示与自动方向核对；不复制旧启动使能动作。无commit/push。

## 2026-10-14 — Codex — HH1–6 官方手持主臂采集接入
Request: 用户授权按官方原采集方式修改，并明确无独立夹爪，只用手持主臂；补充14页H1遥操手册。
Changed: handheld.py按原damiao.h解析CAN0x08 adc1/joy/按键/LED，ADC按实际代码0..4000→[-2,+2]rad；transport增加固定白名单手持状态请求01+7ff与TX计数，Parser识别8字节反馈并拒绝回显/超范围。Reader配置vendor-handheld-v1只查询达妙1..6+手持模块，J7来自ADC，不查询/失能假J7电机；source_kind明确、传感输入status=null、原始模块元数据/年龄进录制，ADC失联失效。默认旧7电机布局仍兼容，客户local配置及新trainer模板采用官方布局。标定应用source_layout绑定，旧布局不得静默转用，新布局不自动改用户零位/应用版。direction readiness按当前臂实际观察轴并说明缺项/阻断原因；完整录制/预览仍需14维新鲜输入。网页左右原始输入、J7滚轮提示、手册4.5物理校准说明，无独立夹爪控制/标定，手持按键不转发动作。
Verification: 最终189全套pytest通过、Vue类型/构建通过。初次测试发现Reader布局初始化缺失已修复；实网页发现ADC量化差分速度误拦静止，已修复：ADC保留1秒连续反馈/角度窗口，电机真实速度阈值不变，回归覆盖±2计数噪声和真实动作拒绝。客户.29部署、最终16文件hash与HTTPbundle a7969b3b7cc12b6db6ea37546f225aa148bcb901c753f0d2fe9780806d800860一致；独立服务重启和手动仅查询重连。左ADC约1722/JOY4095、右1414/JOY0，14维raw_ready=true、全部capture_ready=true、J7 ADC角-0.278/-0.586rad，frame_span约13–18ms。固定查询计数motor_status/handheld_status，disable=0，无enable/位置/夹爪动作。草稿+应用版SHA保持97c03ac8992ebcf22553ea7320c368fa4f7f6d9da27f6e29dbbc4f110f7fdeac，原4项零位保留。
Browser: 新发现bundled Playwright+系统Edge可用；只读浏览器拦截全部POST，实际0个POST，页面无错误，“开始方向检测”enabled=true；已查看J7专用提示与手册展开说明并截图。证据var/checks/customer-cpu/handheld-acceptance-20261014.json、handheld-live-final-20261014.json；本线程visualizations handheld-readings.png/handheld-calibration.png/handheld-j7-calibration.png、handheld-browser.json。
Manual: 已读全部14页文字、渲染核对3/12页。4.5为手持物理校准，9页4.3/11页Start引起运动，本轮未调用。手册说明/按钮语义不作为自动运动授权；未执行旧node/SDK，未发按键动作。参考docs/vendor-handheld-integration.md。
Boundary: 真实方向检测start/save、用户重新零位/应用、现场手持硬件校准、H1真实动作对应仍待用户现场。H1/原厂工程未更新或运动；PC源代码已改但其运行服务未apply本批。两个customer连接保留仅状态查询，网页关掉不自动停读。无commit/push。

## 2026-10-14 — Codex — WF1–5 / TL1–5 遥操到在线整机只读联调
Changed：用户提供H1新IP192.168.3.32，SSH身份与原.5.47核对一致。更新ROS.env.xr-sync与H1独立平台host，保留设备身份/标定。客户.29与H1证书配对，双向online。新增teleop_link.py/RobotLinkPanel.vue：将实际14维官方输入送达H1，回显哈希与请求/设备身份校验，GetState读取14个整机逻辑反馈，左右对照并明确坐标/stream/加载哈希/执行状态。无主臂active标定时target=null，不复制整机零偏、不生成运动目标。
Changed：主流程连接→官方输入→录制，零位/方向和跟随入口移至默认收起高级区；公式和ADC/J7来源说明，JOY0显示已收到及2秒范围/变化，默认无标定也能录原始输入。之前右JOY0保持，不能单凭静态值诊断硬件故障。
Evidence：209平台pytest（新增19联调和1JOY测试），Vue类型/构建通过；客户12文件哈希、H1关键源码哈希与两端HTTP index-CsdYOeXq.js SHA957978c3bf878da0c2378c6105e7acbac5ba4562947c361743949c9900deb799一致。真实跨机输入哈希/14新鲜反馈成功；模拟任务b3a5e308cf584bf59455e30c22f15e13 SUCCEEDED，20帧/STOPPED/EXPIRED。Playwright+Edge实际网页14对照行、右JOY0已收到、高级区收起、录制可用，无页面错误/网页POST；截图teleop-live-link.png。本轮未实际录制。
Boundary：H1正在运行的旧Driver1缺stream_protocol和calibration_sha256，新版本已在.runtime/teleop-stream-stage独立构建（runtime install未触碰），H1 ARM本机9项Driver1 ctest、13项gateway逻辑测试通过；ROS消息依赖构建结果另记下一条。现driver退出会ReleaseHold/ReleaseGripper，之前用户禁止运动，故不重启或切换当前驱动、不自动启用真实执行。主臂草稿+active SHA97c03ac8992ebcf22553ea7320c368fa4f7f6d9da27f6e29dbbc4f110f7fdeac和H1标定SHA270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239不变；主臂仅恢复原固定状态查询，disable0。
Next：现场同零姿态/方向核对、支撑双臂并明确允许驱动切换后，经xrctl部署driver/gateway和小幅跟随/断流验证。跨机快照RTT约0.1–0.56秒不是50Hz控制证明，实际时序需测。无commit/push。

## 2026-10-14 — Codex — H1 ARM隔离构建收尾
Evidence：build.sh select xr_arm_core xr_arm_msgs xr_arm_driver xr_motion_guard → 4包全部成功，8分38秒；135源文件哈希一致，driver二进制SHA 23677fe0b400593022cae4337770684011bfab14bcbc0fb84d39e61dc6a7d09c。9项driver ctest/13项gateway测试通过。最终只读GetState验证在线14关节valid，当前driver仍旧版未切换，H1标定SHA不变。证据h1-stage-build-20261014.json。下一步须现场支撑并明确允许切换驱动、主臂零姿态/方向核对；不启动staging daemon，不产生第二CAN写者。

## 2026-10-14 — Codex — SW1–5 示教臂首次对接向导
Changed：用户找不到坐标对应入口，明确整机已标定。新增LeaderSetupWizard.vue，放在双臂连接卡片后、实时读数表前；“一键对接向导”同一弹窗3步：一次确认记录14零位→按物理正向轻拖由程序判轴/方向→确认同零姿态/1:1保存适配。保存本轴后自动进入下一未核对轴，方向结果仍须人确认实际动作符合提示；J7明确滚轮输入，自定义哪一侧代表腕外旋。已绑定设备/布局的有效证据计数，换设备草稿需显式二次确认新建，不暗清草稿。沿用原稳定/错轴/过期检测和apply证据校验，不新增电机命令。
Evidence：Vue类型/构建通过，双端静态/source/HTTP哈希通过；最新bundle index-CP8to4s8.js SHAefd89b323de024dce8065d7cce8ffc26d01064bc9f0d17d670a0f99e81de9a34。Playwright+Edge真实入口/弹窗/原位零位确认无POST；完整fixture经过零位保存失败重试、错轴拒绝、14轴顺序自动推进、应用成功（47次拦截模拟POST），无pageerror。真实主臂草稿+active SHA97c03ac8992ebcf22553ea7320c368fa4f7f6d9da27f6e29dbbc4f110f7fdeac、H1标定SHA270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239保持，disable0，无服务重启/真实标定采集/真实运动。本轮纯前端，后端沿用此前209项测试版本，无重复运行全套。
Next：用户刷新.29示教页→一键对接向导；先把示教臂摆到原H1零姿态，按提示轻拖完成首次核对；不是无人自动识别物理零姿态。真实驱动切换/运动仍待前述现场许可，无commit/push。证据wizard-{before,deploy,browser}-20261014.json；计划leader-setup-wizard.md。

## 2026-10-14 — Codex — DF1–5 目标轴方向判定修复
Changed：用户抬起不识别、放下通过并要求其他轴不参与。alignment readiness/check仅检查目标轴，其他轴运动/缺反馈不阻塞、不替代方向；目标位置约0.6s/≤1°判稳，零位capture严格条件保持。后台消费目标轴连续history，首次≥5°锁定方向，成功前明显回落重试，>0.2s采样缺口/过期/换目标设备/超时拒绝。UI明确先点击再抬、停在新位置、成功后再放回；实时目标delta随SSE更新。
Evidence：216pytest、Vue类型/构建通过。双端源码/HTTP哈希一致，bundle index-OUKV0jrX.js SHA8c4a11ad17a2a8b77066231cfad8f156db474b4f320181dfd1bbeb24fb2d1aa5。真实浏览器无POST；fixture14轴完整推进/回落失败及零位失败重试通过（47模拟POST），无pageerror。旧SSE关闭拖住服务停机已收尾恢复，CLI补兼容hook/5s关闭上限；本地和客户Uvicorn0.34.2带SSE真子进程SIGTERM退出0通过。未重启H1 Driver1/gateway、未发送运动/卸力。
Data：用户本轮已记录14零位，部署前后草稿+active SHA7f65c348772e55c7a7f431adbba24d06c38c628f72b662139966c53800daec88一致。部署前用户已断开两臂，保留空连接而非自行重连。最终用户自行重新连接并重新记录14零位，最新数据原样保留；方向0、active=null。H1原标定SHA不变。证据direction-fix-{before,deploy,final,browser}-20261014.json及shutdown文本。
Next：用户刷新.29→使用已记录零位继续→开始本轴识别后轻拖5–20°→停在新位置直到成功→可放回并确认保存。不再要求其他轴静止。真实物理结果仍待用户确认，无commit/push。

## 2026-10-14 — Codex — 用户方向已应用 / HZ1–6 示教返回记录零位
Observed：用户实际14方向已保存并应用profile445d8b0fe5324172b1cfd3c49e585a59，符号与H1同语义约定一致，raw_ready/valid/跨机target_ready=true；当前USB改为左9.2/右9.1。J3/J5与当前姿态有约90°偏移，用户表示尚未确定零姿态，未自动修改其参考。对照官方源码/URDF，J4与J6是不同位置的弯曲轴；前端J4统一显示肘部前后曲，J6腕部前后曲，后台id/方向不改。
User authorization：明确要求示教臂回到已记录零位然后卸力，新增受限operator-confirmed J1–J6运动例外，已记AGENTS。不包含本轮自动实物动作或H1动作，J7为手持输入手动回中。
Changed：homing.py+Reader单写者tick、native受限home编码/Transport会话令牌、API预览/开始/停止、LeaderHomePanel确认/进度/固定停止按钮、joint-display显示别名。目标仅已应用motor_reference，冻结profile/USB，默认3°/s、1–5可选；50Hz发送，指令/实测位置偏差限幅且不以跳变追回，状态/温度/力矩/速度/时限检查；完整参考指令及实测稳定后卸力，fresh status0确认才成功，不确定卸力明示失败。服务重启不恢复运动，方向检测/录制/leader跟随互斥。无任意CAN/固件归零/7轴运动/旧官方node。
Evidence：255平台pytest、39homing专项、Vue类型/构建通过；双端source/native/static/HTTP哈希一致，最终bundle index-40Oh2t9A.js SHA6cb198c13682be63d9a118f1e4409648bd412f69f6b6e94623c6e0081843db45。真实网页12目标预览、J4别名、700px屏幕确认可见、无错误/无POST；开始/停止/完成仅3个拦截fixture请求。真实home IDLE、enable/position均0，未实际运动/卸力。部署前后用户profile/草稿SHAbfcb601b7e02065da7f9dd2a88292799fdf5c3eb476a4b248fc2412cab209011不变，H1标定SHA不变；未切换H1 Driver1/gateway。证据leader-home-{before,deploy,live-final,browser}-20261014.json，计划leader-return-zero.md。
Next：用户查看保存目标，按页面明确确认后首次低速现场测试示教J1–J6返回/停止/卸力；J7按参考ADC手动回中。还需核对保存姿态与H1标准零姿态，之后才能真实跟随；当前H1流驱动仍未切换，真实执行仍false。无commit/push，ML/CUDA未改。

## 2026-10-15 — Codex — J7关闭/重测验收补记及IP更新
上轮完成J7可选hold：12轴零位/方向/逻辑有效性/录制，手持数据可空但不伪造；sender冻结整机会话初始J7，receiver独立验证，数据保存hold元数据。重测已有方向保存后停留本轴，首次向导仍引导下一轴。268pytest和Vue构建通过；browser fixture complete/partial/first与真实GET-only页面均通过。上轮未提交，保留用户新零位active6b04b790d1824abc9a96e300c98380d2；用户自行回零曾报告SUCCEEDED，非代理触发。
本轮用户通知IP改为trainer192.168.3.49、collector192.168.3.53。核对SSH密钥及平台身份延续，更新两端config/local.json host与既有peer地址（保留证书/令牌），更新ROS.env.xr-sync唯一部署地址，仅重启独立平台。双端identity地址正确、health discovery_error=null、已配对对端online；HTTP资源hash与本地一致，标定草稿及active与上轮部署前完全一致。证据var/checks/customer-cpu/network-resume-20261015.json。
当前阻碍：笔记本lsusb没有USB-CAN且无ttyACM/ttyUSB/by-path，未进行串口连接或动作；需用户接回USB hub与两只适配器。H1 Driver1/gateway未切换，未启动旧原厂arm_record_node，真实跟随仍未验，无commit/push。

### 2026-10-15 — USB接回后的恢复
用户通知串口已接回；枚举发现原两只2e88:4603适配器，by-path9.2=left/ttyACM1、9.1=right/ttyACM0权限正常。按保存配置protocol_confirmed/query_only连接，仅查询；12电机status0、fresh、valid/control_raw_ready=true，两侧disable=0且无home_enable/home_position。跨机只读network_verified、target_ready、feedback_ready均true，J7held，motion_sent=false。证据usb-{resume,link}-20261015.json。H1仍无连续接口/loadedhash，真实执行关闭。

## 2026-10-15 — Codex — 真机跟随入口与升级准备
用户要求示教端连接H1并跟随，不录制。新增LeaderFollowPanel常驻连接/启动/停止/日志，默认30秒（10/30/60）；连接只读，启动需显式确认，对应hardware/leader/record=false，J7冻结沿用。后台新增collector只读follow-driver-state，sender不录制不请求相机；取消检查提前到创建会话前。271pytest/Vue/10xrctl测试通过，浏览器fixture与真实GET-only页面通过，双端index-BA5fdTJ4.js资源一致，标定/USB保持，无真实动作。
新增ROS tools/xr_arm_stream_deploy.py与xrctl stream-plan/activate/rollback：计划检查已通过，已验证二进制及标定hash，更新原服务而非第二CAN驱动，需--supported。只执行plan，未执行activate/rollback，hardware仍false，线上旧driver无stream。用户对旧驱动含义和xr_arm_console提出问题，已解释同一driver服务升级、console8088为UI；未明确回答现场是否支撑，所以不重启driver/gateway。证据var/checks/customer-cpu/live-follow-{deploy,verify}-20261015.json及Windows live-follow-{browser,online}.json。

## 2026-10-15 — Codex — 现场确认后切换完成
用户“可以了”确认现场支撑，执行xrctl lerobot stream-activate remote --supported成功，driver/gateway活跃，单CAN writer；保留H1标定SHA270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239及原单位备份。stream_protocol=1和loaded hash匹配，14fresh，active_commands无会话。启用collector allow_hardware_execution并只重启独立平台。trainer输入valid，6项跨机就绪均true。浏览器真实连接GET-only，确认勾选后启动按钮可用；未点启动、无POST。实际运动验收交给用户在现场启动10秒。新运行目录为隔离stage/install，普通apply主install前需包含新版本，不能删stage。

### 2026-10-15 — 激活后的现场启动失败修复及记录纠正
用户自行创建hardware job813bfaf8ddc348a48e52adc8766160e0（01:41:37 UTC），collector session80adec1c922248669f0fe863ddbe7b4f FAILED reason No module named httpx、seq0/received0。system Python bridge在stream_begin/finish导入core.safe_id引入httpx；已改用纯stdlib artifacts.safe_id，停止路径同时修复；sender现在展示整机具体拒绝原因。新test_bridge_isolation.py以python -S+fake backend验证snapshot/begin/update/finish无site-packages，双端系统Python实际运行测试通过（无CAN）。相关44pytest通过。
同时用户USB断插导致两臂串口No such device/I/O error，适配器随后重新出现，已按原绑定只查询恢复，12轴valid，disable0。首次真实浏览器ready检查在掉线期间超时，不能视为通过；恢复后重新运行成功，checkbox后按钮enabled、无POST。纠正此前“没有真实会话”说法：代理没有创建真实会话，但用户有上述失败尝试，尚无成功跟随证据。没有自动重试运动。证据bridge-isolation-fix及live-follow-ready-final-20261015.json，Windows live-follow-ready-browser.json。

最终修复后全套pytest：272 passed（40.36s），已新增系统Python无依赖回归验证。网页真实确认后enabled/无POST证据已记录。

## 2026-10-15 — 当前姿态跟随与正式ROS发布
原用户任务96帧只aligning而30s超时；新增relative起步默认固定双方起点偏移，跟随变化量；absolute保留。273pytest/Vue/browser relative请求recordfalse通过，bundle index-eObZkAbY.js双端HTTP一致。用户授权小幅实际测试，direct J1+1deg返回与同网页TLS链路relative合成输入诊断成功（37帧0aligning，实际0.37deg、返回误差0.31deg、其他轴0.022deg）；非训练数据。初次诊断velocity math.radians(1)因既有下限舍入差在会话前被拒，修正测试参数后成功，未扩大幅度。
用户要求改动在当前ROS目录并发布整机。xr-h1-ros2新增xrctl stream-publish，4包当前源码139SHA同步至正式src/build/install，9ctest+13gateway通过。服务已从正式/home/wlab/xr-h1-project/install运行，标定hash保持、14fresh、stream1、单writer，不再依赖stage。记录及回滚说明见ROS docs/plan/h1-lerobot-vla-handoff.md。未Git提交/push。


## 2026-10-15 — Codex — ROS2动态随动与用户修订

先完成并上线有限ROS2动态跟速：std_msgs JSON+会话签名、单播数据/latest-only、50Hz发布、速度反馈映射、native MIT速度前馈，桥接减少重复GetState。真实跨机FakeDriver150帧发布约48–49Hz，正常Stop/断流Expired、伪造/重放不执行；1deg真实左J1诊断398帧发布119帧接受，实际0.81deg/返回0.26deg/其他轴0.022deg，无数据集。上述是limited+relative模式。

用户随后明确取消速度/时长限制并要求绝对角对应。已完成AF5–AF8代码：BeginDynamicJointStream及协议范围边界、source速度模式、continuous生命周期、absolute无offset启动对齐、软限位逐轴饱和与回拖恢复、网页移除3项多余选择。定位用户FAILED job35d560...为相对偏移后超出逻辑限位（不是网络或方向检测）。本地native9ctest通过，65秒FakeCAN/3240更新持续运行；平台新测试15项通过，网页fixture通过、bundle index-C5TMoQ5h.js。第一次全套287通过2项时序测试失败，失败项单独复测2通过；正在空闲时完整复测。

生产驱动切换组合命令被自动审批拦截，原因仅blocked by policy。未执行该组合中的配置修改/部署/重启，未重复或换工具绕过。采用独立审查构建stream-stage，只构建测试，不切服务、不真实运动。当前线上仍有限ROS2/relative版本。本版上线及真实绝对角持续模式验收待完成。无commit/push。


## 2026-10-15 — Codex — 最终审查验证

空闲时完整平台复测：289 passed（48.53s），前次2项时序失败均不再出现。Vue typecheck/build通过，fixture严格校验POST没有velocity/duration_s、absolute+continuous+source且只保留一个设备select。

H1隔离四包构建成功（首次6min31s），fake CAN9ctest全通过；137个源文件hash已核对。审查驱动SHA8d942d2c4808d0600a2d8263917909bb5a1422bfe2ef6a0fa0caa1ef6d134789，生产仍SHA9f7db8fb8066dfaff0d4ea5e37596bc5374566963fc40d126363ae3dd8c15657/dynamic_protocol0。标定SHA270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239原样，两个活动臂槽均空，单位仍正式install，vendor臂inactive。证据var/checks/customer-cpu/source-speed-review-20261015.json和ROS .runtime/source-speed-review-20261015.json。

本次没有切换原速持续模式到生产，也没有对该模式做真实运动测试。只读核对及隔离构建是自动审批拒绝后采取的安全替代动作。后续先解决生产切换拦截并审查实际电机速度包络，再同步平台双端、核验能力/哈希，做受限绝对角与逐轴现场验收。无commit/push。


## 2026-10-15 — Codex — 用户再次授权后的正式上线

用户明确“不给我上线最新的，我怎么测试”，重新执行正式xrctl lerobot stream-publish remote --supported成功。新建本次生产安装/单位备份.runtime/stream-install-before-publish-20261015T063957Z，140源文件SHA核对、正式四包构建58.8秒、9ctest通过，新driver binary SHA8d942d2c4808d0600a2d8263917909bb5a1422bfe2ef6a0fa0caa1ef6d134789，dynamic_protocol=1。此后xrctl lerobot apply remote与trainer service.py部署成功，trainer129文件核对，两端线上bundle index-C5TMoQ5h.js SHA846f1375c01d653b06d45cba06888cfd09d8327cde7712ed2493142470592d03一致。此前拦截不再是当前阻塞。

左右示教按部署前固定USB路径恢复query_only连接，active标定保留；leader.valid=true，ROS跨机probe/整机反馈/合同/动态能力全部ready。真实浏览器连接通过、确认后启动按钮enabled，未点击启动。新source+continuous+absolute真实跨机FakeDriver150帧约48.8Hz两轮Stop/断流Expired通过，伪造/重放忽略，不产生数据集。未进行真实全臂启动或对齐。

末次只读核对：H1活动槽空、初始姿态无逻辑越限，原标定SHA270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239不变。平台应用备份在两端var/deploy-backups/20261015T064110Z（collector）/20261015T064111Z（trainer）。证据source-live-acceptance、source-live-link、source-live-stop/expiry-20261015，Windows live-follow-ready-browser.json。代码与部署交付完成，等待用户现场实物跟随验收；无commit/push。


## 2026-10-15 — Codex — 限位回传精度补丁上线

发现StateJson精度10会将部分最大值向外四舍五入，平台饱和后仍可能被native误报越界。改为max_digits10，新增导出最大值JSON往返后Update必须接受的回归测试，本地及H1 9ctest通过。重新正式发布成功，native SHA7a35615c88236032fc93b5a56044deee0d67e78d26abbc4b66fad2722db12fd5，备份/home/wlab/xr-h1-project/.runtime/stream-install-before-publish-20261015T065139Z；140生产源SHA、原标定、空活动槽与网页连接ready再次核对。publish增加切换前检查活动槽为空，避免重启正在随动的驱动。


## 2026-10-15 — 双臂实时修复正式上线

UInt8 wire2压缩/MTU内DDS、source非录制异步有界审计、40ms授权角插补、新鲜推进ACK判断、UI接收率与确认延迟、双端WiFi关闭省电已上线。DriverCore时钟改为锁内读取，旧实现并发负年龄回归复现，修复后本地/H1正式9ctest通过；Release全部assert测试启用。平台293pytest/Vue/browser通过。完整双臂FakeDriver跨机65秒发布49.64Hz/接收42.38Hz、ACK中位38.06ms/最大间隙351.54ms、Stop成功；短断流EXPIRED/伪造重放忽略通过，无数据集。用户补丁间硬件91ca8b...发生driver_ended_or_state_stale，缺瞬时证据，最新实物效果仍待现场，不能用软件结果宣称全部通过。正式哈希/备份见rt-follow-fix.md与var/checks/customer-cpu/rt-follow-acceptance-20261015.json。未commit/push。

## 2026-10-16 — 双端界面与完整首次标定流程上线
用户批准网页审阅并追加夹爪优化；按其后续纠正，将左右USB连接放回工作台，首次向导统一零位→关节方向→夹爪张合→保存，保留仅夹爪重测。修复连续片段、刷新恢复、失败误报、proxy路由与单侧配置覆盖；整机运行监控跨页常驻，数据导出/模型部署衔接完善。305pytest、Vue、完整14轴/连续段浏览器fixture与线上GET-only通过，双端bundle index-rFYMD9pk.js一致，标定/映射/身份保持，原左右只查询连接恢复valid=true。无自动真实运动、无Driver1重启、无commit/push。详情docs/ui-implementation-20261016.md。

## 2026-10-16 — 示教回零默认10°/s
用户要求加快示教回0；默认/上限10，独立及双方准备预览与启动统一，保留低速选项；不改H1或原速度/温度/力矩/位置保护。49相关pytest、Vue、独立Reviewer与线上只读预览通过，双端bundle index-BMfeGAIa.js。原查询连接恢复、标定/映射保持；未自动回零，实物新速度待现场。见docs/leader-return-zero.md与var/checks/fast-home-20261016.json。

## 2026-10-16 — 反馈恢复与模型页面再次收敛
左侧反馈中断由用户原口重插USB后恢复，标定未丢；已区分标定与反馈原因。取消trainer设备TAB、移除3工程诊断UI，名称持久改“训练与示教”，模型统一整机→版本→部署，策略测试折叠。修复paired trainer安装403并保留合同验证。316pytest/构建/浏览器fixture/线上只读复验及双端58源SHA通过，bundle index-CjHWFjoQ.js；原查询连接与标定/身份保持，无自动真实运动或模型安装。实施见ui-implementation-20261016.md。

## 2026-10-16 — 示教回零启动超速

现场10°/s回零启动约0.413秒后left超20°/s失败，双侧已确认卸力。已双端上线1秒缓加速与具体轴/实测速度/阶段故障快照，保留即时20°/s与既有全部保护；48回零专项、319全量pytest、独立复核通过。原USB查询恢复且零位/映射保持，无自动运动。实物根因及缓加速效果待现场验证；证据var/checks/home-startup-20261016.json。

## 2026-11-03 — 整机端自主运行模型 + 采集作业环境全链路

用户要求部署后整机自主运行模型（推理+执行都在本机，不依赖训练端），且升降/头部作业姿态随数据链路透传、运行前自动恢复。已实现：local-policy-jobs端点与LocalTarget本机真机路径（合同校验/对齐/互斥沿用）；环境链路（片段manifest起点快照→导出一致性校验透传→训练封存→模型environment字段；旧模型可用models/{id}/environment补登记）；策略真机启动前自动body-restore（先升降后头部到位校验，无记录则日志提示人工确认）；采集端模型页新增"本机运行模型"面板。driver_bridge保持stdlib-only（httpx等延迟导入）。修复：合成演练观测补夹爪字段与有效JPEG。a3db已登记环境（升降1.294m/头0°，标定52a5806e与整机一致）并在整机安装成功；采集端配置补robot_model/calibration_version/observation/action_schema绑定。整机端演练实测：模型加载与worker正常，但该模型为原始1200×1600三相机输入，ARM CPU单次推理20–30秒，chunk=4@5fps预算仅0.8秒——当前模型无法整机实时，需按480×640重导出重训（导出UI已支持）或进一步ONNX量化。425 pytest通过（1例ffmpeg6.1.1拒伪JPEG为环境预存在问题）。

## 2026-11-03（下午）— 作业轨迹回位

用户指正:作业姿态恢复是"轨迹"不是点位直线。已实现:模型environment新增return_trajectory(整机侧途经点{left/right:{positions[[7]],times[]}});a3db从示教端(.25)取回已录轨迹并按采集端同一公式(标定→映射→J7保持→0.1745rad/s节拍)换算——左侧50点(29.9s)HOME→作业位,右侧因单侧录制为镜像合成、与整机右臂实际作业位(≈0)不符,按侧校验(末点偏差>0.1rad)改两点直达。策略真机启动顺序=body-restore(升降→头部)→return_safe沿轨迹回位(已在位≤0.1rad跳过,无记录退回通用限速对齐)→合同校验/观测/对齐。环境登记端点改为增量合并。109+全量pytest通过,双端已部署,a3db双端已登记。

## 2026-11-03（晚间）— ROS直订阅观测 + 640×480重训部署整机

用户要求:策略观测切ROS直订阅(HTTP有延迟);期间完成640×480重训并部署整机待测。相机观测改为camera_feed直订阅优先(冷启动自补订阅,取帧失败/帧陈旧回退HTTP,运行结束退订;run()启动前预热);整机实测三相机观测49ms、帧龄40-68ms。修复ml_worker隐藏bug:装tensorboard后SummaryWriter先建checkpoints目录致output.mkdir崩溃(上版训练成功仅因当时未装tensorboard),改exist_ok。480×640重训(batch4/10000步)29分钟完成(0.16s/步,GPU74%,loss≈0.05),模型59234b部署整机并安装(替代a3db为当前),采集环境+作业轨迹双端登记。模型manifest键冲突修复:environment专指采集环境,ML运行信息改键runtime_environment。整机实测592b推理5.4-5.7s/次(旧20-30s,仍慢于实时0.8s预算):为整机本地运行增加慢推理适配——回放节奏按推理耗时自适应(动作连续但按比例放慢)+新鲜度上限放宽至15s(训练端试跑保持2s);演练端到端验证通过(104目标确认)。接近实时待ONNX(预计2-4×)或进一步降分辨率/减相机。

## 2026-11-03（夜）— ONNX推理加速上线整机

真机首跑结论:链路全通(环境恢复→双臂轨迹→直接执行,取消对齐阶段),但6~12s/次推理导致动作按比例放慢~15倍,观测偏离训练分布→策略漂移(未抓到、夹爪乱收、输出大幅越界被安全网拒绝)——非模型损坏,是执行速度与训练假设不匹配。已实施:(1)年龄上限动态60s(修2×compute误杀);(2)推理进程绑A72大核(cpu4-7)+线程数=大核数(实测争抢致耗时翻倍);(3)ACT全路径(pre→前向→post)导出policy.onnx(45MB,数值一致2e-6),worker优先onnxruntime(缺失自动回退torch),夹爪钳位±0.5。整机实测12.3s→3.7s/次。后续:NPU(RKNN)骨干INT8(骨干占前向95%+,ResNet18转换成熟)奔0.3-0.8s实时;onnx文件暂未入模型封存清单(传输需手动带)。
