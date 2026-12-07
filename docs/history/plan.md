> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# xr-h1-lerobot：采集、训练与部署平台完整开发规划

2026-10-10 用户调整：网页按要求使用 HTTP 8092，打开直接进入工作台，取消密码登录；设备之间仍使用 HTTPS 8094、证书绑定与配对令牌。网页可达者可操作该设备的平台功能；collector/trainer 角色限制、数据校验与禁止真实运动保持。以下关于“未配对拒绝”的标准仅适用于设备通道，网页入口不再要求登录。


Status: in-progress（核心链路已部署；尚有浏览器验收与现场网络限制，见 acceptance.md）
Owner: Codex
Updated: 2026-10-10

## 1. 需求与范围

用户确认双臂示教设备与 H1 结构相近，但当前暂缓示教控制。优先在现有项目上级目录建立独立 `xr-h1-lerobot`，H1 采集、当前 PC 训练；统一网页，设备自发现，区分采集/训练角色，一键传输数据，后续支持模型回部署。

本文件为平台一期主方案。[环境核查](../../../xr-h1-ros2/docs/plan/h1-lerobot-vla-setup.md) 与 [主从/VLA 方案](../../../xr-h1-ros2/docs/plan/h1-lerobot-vla-development.md) 保留为依据及后续阶段。2026-10-10 已获用户实施授权，创建独立项目并部署双端服务；没有真实运动。实测变更与未通过项见 [验收](acceptance.md)，不得把本文件中的目标当作已完成证据。

实施修订（2026-10-10）：现有相机缓存约 6.7Hz，首期只读采集冻结 1–5Hz，记录缓存时间与同步有效掩码；采集不生成 action。PC Windows 入口使用 localhost，数据发送增加 PC 主动拉取。双向 mDNS 公告已收到；H1 主动访问 PC 受 Hyper-V 防火墙限制，保留方向信息。ARM64 使用 torch 2.8 + PyAV 与显式 dataset 依赖，CUDA 端固定 torch 2.8+cu128；精确依赖见 config/locks。浏览器首次证书信任仍需操作者完成，相关验收保持开放。

一期交付：独立环境与双端服务；设备发现与配对；H1 只读采集与回看；一键发送/续传/校验入库；PC 训练任务与模型管理；模型包传输、兼容性检查、安装/回滚。

二期交付：双臂示教接入、主从映射、动作标签同步，形成真实可训练的 H1 数据。

三期交付：H1 数据微调、语言条件验证、影子运行、目标设备算力验收、低速真实执行。安装模型与真实执行分开，平台一期不启动策略运动。

“一键发送到本地后端”默认解释为上传并自动校验、导入训练端仓库。训练与模型回部署各有独立按钮和任务状态；后续可配置上传后自动训练，默认关闭。

## 2. 已核实基础

- 本机 ROS 仓库：`/home/ceoifung/work/xr-h1-project/workspace/xr-h1-ros2`。
- `.env.xr-sync` 是机器人地址/现有远端项目路径唯一来源，当前 H1 为 `192.168.5.47`。
- 远端代码实际直接位于 `/home/wlab/xr-h1-project`，console ExecStart 使用该目录的 install/setup.bash，不是本机 workspace 的完整镜像。
- H1 为 ARM64 / Ubuntu 24.04 / 约 8GB RAM，核心控制服务运行；home 所在文件系统约 22GB 可用，持久性/配额待部署前探针确认。
- PC WSL 可见 RTX 4060 Laptop / 8GB VRAM；WSL 网络模式、局域网入口和防火墙待核查。
- 同事案例默认 SO101 + ACT；固定其已检查提交作依赖参考，不能把其主臂/相机脚本直接用于 H1。

## 3. 目录和环境隔离

```text
本机 /home/ceoifung/work/xr-h1-project/workspace/
├── xr-h1-ros2/                    # 现有工程
└── xr-h1-lerobot/                 # 新独立项目，trainer
    ├── pyproject.toml
    ├── src/xr_lerobot/
    ├── frontend/                 # Vue 网页
    ├── vendor/lerobot/            # 固定版本源码
    ├── config/                   # 角色配置模板
    ├── tools/
    ├── tests/
    ├── docs/
    ├── .venv-agent/              # 平台服务环境
    ├── .venv-lerobot/            # 本机 CUDA / 远端 CPU
    └── var/                      # 不入 Git
        ├── identity/
        ├── db/
        ├── datasets/
        ├── models/
        ├── jobs/
        └── logs/

远端 /home/wlab/
├── xr-h1-project/                 # 现有 ROS 项目
└── xr-h1-lerobot/                 # 新项目，collector
```

两端共享代码，配置不同角色；独立 Python 环境、依赖锁、服务、数据与日志。H1 安装轻量平台/采集依赖和经 ARM64 验证的 LeRobot CPU/数据能力，禁用训练；PC 安装 CUDA、dataset、training、SmolVLA。固定同一 LeRobot 源码/数据合同，分别维护 ARM64 和 CUDA 锁文件，不复制一个平台的依赖锁到另一端。

平台环境不加载 Torch。Jazzy 观测接入优先复用窄只读接口；必须直接读取 ROS 时，使用兼容系统 Python 3.12 的专用桥进程，经本地 IPC 传给平台，避免 ML 的 NumPy/Torch 依赖污染 ROS 服务。

ARM64 视频或 ML 依赖不支持时提供实际诊断，允许轻量原始录制 + PC 导出路径；不能把空环境报为完整 LeRobot 安装成功。环境就绪等级区分 agent-ready / dataset-ready / training-ready。

## 4. 架构与技术建议

建议 FastAPI + Vue 3/TypeScript + SQLite。SQLite 保存任务、设备与索引，视频/权重放文件系统；长任务使用独立 worker，不阻塞 HTTP。固定版本后实施。

前端构建产物由后端提供，同源访问；建议应用端口 8092，安装前检查冲突。现有 8088 控制台继续使用。

```text
H1 网页：采集、回看、发送         PC 网页：设备、接收、训练、模型
           ↓ API/SSE                        ↓ API/SSE
H1 collector 后端 ←── 认证通信 ──→ PC trainer 后端
    ↓                    数据上传 →        ↓
观测桥 + recorder                      LeRobot CUDA worker
    ↓                    ← 模型包          ↓
本地封存 episode                        数据仓库/训练/模型
```

PC 网页可管理已配对 H1，由 PC 后端代理调用远端 API；浏览器不做 mDNS，不中转大文件，不保存 SSH 密钥，不提供任意 shell。H1 本地录制不依赖 PC 在线。

## 5. 角色、身份与自发现

| 角色/能力 | 默认设备 | 工作 |
| --- | --- | --- |
| collector | H1 | 观测采集、封存、上传；后期接收模型包 |
| trainer | PC | 接收/校验/转换数据、训练、模型发布 |
| inference capability | 后期验收设备 | 模型推理/影子；真实执行还需机器人门控 |

角色由配置显式启用、后端强制校验；发现 GPU 不自动授予角色。稳定 device_id 与安装身份绑定，重启/IP 改变不更换身份；克隆身份冲突需修复。

同一可达多播域使用 mDNS/DNS-SD，服务类型建议 `_xrlerobot._tcp.local.`，可采用 python-zeroconf。公告仅含 device_id、显示名、角色、端口和协议版本等摘要；发现后还要验证 API 可达性、协议兼容性和身份，不能将收到公告等同于设备可用。

首次使用短时、单次配对码绑定身份与角色；设备间 HTTPS 验证证书并使用设备令牌，敏感信息不放公告。未配对设备不能上传、训练或安装模型。建议每 5 秒应用心跳，15 秒连接异常、30 秒离线；这些 UI 阈值不是运动看门狗。

已配对设备离线保留历史，重连沿用身份。地址变化通过发现更新。PC 休眠时 H1 继续本地录制，上传排队，PC 恢复后续传。

网络边界：mDNS 不保证跨 VLAN/路由子网。当前 WSL 若为 NAT，不能假定局域网可直连/发现；优先评估 mirrored networking 与最小端口规则，不能自动重启 WSL 或改全局网络。条件不足时提供 Windows 发现代理方案或训练端地址登记，配对后自动注册/重连。TCP portproxy 不代理 UDP/mDNS。跨网段通过显式登记/中继实现，不承诺无配置发现所有设备。

## 6. 网页功能和操作流程

| 页面 | 核心功能 |
| --- | --- |
| 总览 | 本机角色、环境就绪程度、设备在线情况、CPU/GPU、磁盘、任务 |
| 设备 | 自动发现、角色标签、配对、连接测试、离线历史、地址登记 |
| 采集 | 选择 H1、相机、任务文本与频率；开始/保存/废弃；帧龄、丢帧、容量 |
| 数据集 | episode 视频/状态回看、类别/质量报告、选择训练端、一键发送 |
| 传输 | 百分比、已传字节、速率、目标、重试/续传/取消、校验状态 |
| 训练 | 数据/策略预设、资源检查、启动/取消、loss、显存、日志/checkpoint |
| 模型 | 数据与版本来源、评估、目标兼容性、发送/安装、历史/回滚 |
| 设置 | 名称/角色、存储、公告地址、配对设备、环境诊断 |

采集端界面不开放训练操作，后端同样拒绝。网页刷新不打断后台任务；重复点击以幂等键去重。采集开始不产生运动，一期不提供示教驱动或策略执行按钮。

日常流程：启动双端 → 发现与首次配对 → H1 或 PC 网页选择 H1 录制 → 封存回看 → 一键发送 PC → 校验入库 → 选择可训练数据训练 → 查看模型 → 选择兼容目标安装。

## 7. H1 采集与数据合同

现有示教记录未证明包含同步视觉/动作数据；现有相机订阅跟随预览启停。正式 recorder 必须独立管理订阅，优先共享 vendor 图像源，不再次打开已占用摄像头。ROS 图像使用 BEST_EFFORT；新增桥要核查 DDS 预算，不能每个网页新建 ROS 节点。

状态源需有来源时间戳与质量标志；缺失时增加窄只读桥，不能用 UI/SSE 接收时间当真实采样时间。双臂字段从 verified 配置取名称、顺序、单位和限位，不因结构相近硬编码映射。

数据分类：

- observation-only：图像/状态可用于平台验收和浏览，缺 action 时禁止默认模仿训练。
- trainable：同步有效 action、task、schema 与标定绑定齐全，校验后允许训练。
- quarantined：损坏、未恢复、同步超限等，保留原因。

暂缓示教控制时，真实 H1 采集先为 observation-only；PC 训练使用合法兼容样例并标明来源。二期接入映射后且被接受的动作目标才形成真实训练标签，不能把当前反馈静默当 action。

manifest 保存 dataset/episode/device ID、任务文本、成功/失败/废弃状态、数据类别、UTC/来源时钟、频率、关节顺序/单位、相机键、schema/模型/标定版本、文件清单与 SHA-256。逐帧记录来源/接收时间、序号、同步偏差、有效掩码；动作接入后关联 request_id、输入目标、接受/拒绝事件与反馈。

建议 10–20Hz、一路相机起步并支持多相机；配对偏差初步不超过一个采样周期，记录 p95/max，超限片段标记/隔离，不伪造重复帧。通过两集真实样本冻结频率、容差、码率和容量预算。

录制状态：PREPARING → RECORDING → FINALIZING → SEALED；异常 RECOVERABLE/QUARANTINED。临时文件与原子封存，只有 SEALED 可正常传输。网页关闭或 PC 离线不丢已写数据；磁盘不足停止新录制并说明原因，不影响现有控制服务。

## 8. 一键传输与入库

浏览器只创建任务，后端间分块 HTTPS 传输。按 manifest 创建 upload_id，记录文件哈希与已验证块，支持续传；单块/整文件校验，完成后原子入库。

状态：QUEUED → TRANSFERRING → VERIFYING → IMPORTING → READY。失败可重试，取消按保留策略清理临时块。

要求：重复发送同一 ID/哈希返回已存在；同 ID 不同内容拒绝覆盖。目标满盘、离线、证书失效或协议不兼容给明确原因。未入库不显示可训练；observation-only 入库后仍不可训练。仅允许 manifest 内相对路径，拒绝路径穿越、任意目标路径和超配额；不反序列化不可信 Python 对象。源数据默认保留，删除为独立操作。

后端重启后从持久索引恢复，不误报成功。接收时校验完整性、schema、动作字段和视频抽查解码；训练前再完成所需全量数据检查。

## 9. PC 训练和模型包

初版单 GPU 默认一个训练 worker。使用预设/白名单参数生成 argv，不开放任意命令。启动前检查数据类别、schema、解码、评估拆分、GPU、空间与环境。

ACT 可选基线，SmolVLA 为 VLA 路径；先小配置 smoke，8GB 显存是否够以实测为准。数据按 episode/批次拆分训练/评估，防止相邻帧泄漏。

状态：QUEUED → VALIDATING → RUNNING → SUCCEEDED/FAILED/CANCELLED。保存配置、数据版本、指标、日志与 checkpoint。API 重启要核实 worker 存活，不能盲目重复训练；取消终止进程组，保留有效 checkpoint。

模型包含权重、processor/tokenizer、归一化、Observation/Action schema、相机键、标定/模型绑定、数据版本、环境锁、评估报告与哈希。默认不上传 Hugging Face/W&B。

## 10. 模型回部署

界面区分传输完成、安装完成、推理验收通过与执行已授权。一期支持模型包 STAGED → VERIFIED → INSTALLED 与回滚，安装不产生运动；切换 active 前要求推理服务停止。错误 schema/架构/标定拒绝激活，旧版本保留。

RK3588 原生 VLA 后续独立测量内存、预处理+推理延迟、闭环频率和热稳定性。NPU 转换单独验收，不假设自动可用。未达标时保持本体原生部署未完成，提供 PC 推理或机载 GPU 选项。真实执行始终走 motion-guard / Driver1，停止责任留在机器人。

## 11. 模块和 API 草案

拟新增后端模块：api、identity、discovery、collector、datasets、transfers、trainer、models、jobs。SQLite 管理持久状态，独立 worker 执行采集/传输/训练，SSE 事件支持游标重连。

| API | 职责 |
| --- | --- |
| GET /api/v1/identity、/health、/capabilities | 身份、角色、环境就绪程度 |
| GET /api/v1/devices；POST /pairings | 发现与配对 |
| POST /api/v1/collections；POST /collections/{id}/stop、/discard | 采集生命周期 |
| GET /api/v1/datasets、/episodes/{id} | 数据/质量/回看 |
| POST /api/v1/transfers | 发送到指定训练端 |
| POST /api/v1/uploads；PUT /uploads/{id}/files/{file_id}/chunks/{index} | 分块接收 |
| POST /api/v1/uploads/{id}/commit | 校验与入库 |
| POST /api/v1/training-jobs | 训练任务 |
| GET /api/v1/jobs/{id}；POST /jobs/{id}/cancel | 状态/取消 |
| GET /api/v1/events | 任务事件 SSE |
| GET /api/v1/models；POST /model-installations | 模型与安装任务 |

API 通过 OpenAPI 固化版本。任务含 source/target device_id、request_id、状态版本、时间和错误码；重试幂等，提交/取消竞争按状态机裁决。

## 12. 分阶段任务和交付

| 阶段 | 工作内容 | 依赖 | 交付/验收 |
| --- | --- | --- | --- |
| P0 合同/探针 | 网络、持久磁盘、端口、ARM64 依赖；固定目录、角色、版本、manifest | 无 | 设备报告/配置模板，AC01 |
| P1 独立环境 | sibling 项目、双端环境、API/worker/日志、网页壳 | P0 | 环境可核验、双端网页，AC02–03 |
| P2 发现/配对 | mDNS、身份、角色、证书/令牌、心跳、WSL 兜底 | P1 | 设备列表/重连，AC04–06 |
| P3 只读采集 | 观测桥、相机配置、录制/封存/回看/质量 | P1；远端管理依赖 P2 | 两集真实 observation-only，AC07–09 |
| P4 上传入库 | 分块、续传、校验、幂等、数据索引 | P2、P3 | H1 → PC 完整链路，AC10–12 |
| P5 PC 训练 | LeRobot 导出、样例 smoke、任务/日志/取消、模型包 | P4 | 可复验训练/重载，AC13–15 |
| P6 平台交付 | 模型包安装/回滚、xrctl 集成、运维与端到端验收 | P5 | 一期交付，AC16–18 |
| P7 后续控制/VLA | 双臂主从、真实 action、微调、影子/实机/算力验收 | 一期；主臂资料 | 另按主从/VLA 方案冻结标准 |

P1 是首个安装交付点；P4 是首个真实采集上传闭环；P6 为一期平台完成。示教臂 SDK 不阻塞 P0–P6。P0 后依据实际依赖与网络再估工期，不把未经验证的安装时长当承诺。

## 13. 测试与验收标准

| ID | 场景 | 可检查的通过结果 |
| --- | --- | --- |
| AC01 | 部署探针 | 目录、存储持久性/容量、端口与网络有报告；现有机器人地址源仍为 .env.xr-sync |
| AC02 | 双端安装 | H1 dataset-ready、PC training-ready；H1 真实短视频读写、PC CUDA 短训练；ROS 系统依赖不变 |
| AC03 | 角色校验 | collector 调用训练 API 被拒；重启 identity 不变；页面角色/能力正确 |
| AC04 | 同多播域启动 | 建议 10 秒内发现并验证 API 可达；记录现场网络模式 |
| AC05 | 设备通道未配对/过期配对码 | 上传、训练、安装拒绝且无任务；配对后可用；身份变化重新配对 |
| AC06 | 离线/地址变化/WSL NAT | 历史保留、重连身份不变；兜底登记可达，不虚报多播成功 |
| AC07 | H1 两集录制/关网页 | 图像与双臂状态可恢复回看；无 action 标 observation-only；零运动写入 |
| AC08 | 缺项/同步超限 | 明确质量报告；无 action 数据拒绝默认模仿训练，不伪造标签 |
| AC09 | 强杀/满盘/断相机 | 已封存集完整，未封存可恢复或隔离，原因可见，核心控制正常 |
| AC10 | 重复发送 | 幂等去重；目标哈希与源一致；校验入库后才 READY |
| AC11 | 断传后重启 | 从已验证块续传；完整哈希一致，源未删除 |
| AC12 | 错哈希/越界路径/满盘 | 拒绝或隔离，仓库无部分提交、无任意文件写入 |
| AC13 | 合法 trainable 样例训练 | loss/梯度有限、checkpoint 可重载、记录 GPU/版本/数据来源；H1 训练待 P7 |
| AC14 | 重复启动/取消/API 重启 | 单 GPU 单任务，取消进程组，不重复训练，状态与 worker 一致 |
| AC15 | 模型包详情 | 权重/processor/归一化/schema/版本/哈希齐全，可离线重载 |
| AC16 | 安装/回滚 | 不兼容拒绝激活；旧版本哈希核验，安装无运动 |
| AC17 | 平台升级 | xrctl 明确路径部署；线上 health/version、静态特征/包哈希核验，原控制台正常 |
| AC18 | 双端重启后的端到端流程 | 身份/配对/索引恢复；采集→发送→入库→样例训练→模型安装证据完整 |

验证包括 manifest/角色/状态机/续传单测，双进程集成测试，浏览器关键流程，ARM64 编解码与 PC GPU smoke，以及离线/满盘/重启故障注入。文档阶段不执行实现测试。

## 14. 部署、运维与交接

安装/重启继续使用 `tools/xrctl` 唯一入口；实施时扩展 sibling component 显式源/目标与服务白名单。现有 xrctl 尚未证明支持新项目，不能直接套旧同步规则误删目录。建议双端服务名 `xr-lerobot.service`，配置决定角色；PC 使用可用 WSL systemd/user service，WSL 停止意味着训练端离线，首版不承诺 Windows 开机自启。

保留日志轮转、磁盘阈值、临时块清理、模型保留策略；数据、权重、日志、凭据不入 Git。取消任务与删除数据分开，不因传输成功自动清空源端。

主方案/进度/交接已迁移至新项目 docs，并建立独立 AGENTS.md，当前仓库保留跨项目索引。AC 实际状态以 acceptance.md 为准，仍有浏览器和现场条件未验，不把目标当作完成证据。未 commit/push。

## 15. 参考

- [LeRobot 分功能安装](https://huggingface.co/docs/lerobot/installation)
- [python-zeroconf](https://python-zeroconf.readthedocs.io/en/latest/)
- [Microsoft WSL 网络与多播](https://learn.microsoft.com/en-us/windows/wsl/networking)
- [同事案例](http://192.168.3.249:8081/linux/AIROBOT/lerobot)
- 当前仓库 AGENTS.md、.env.xr-sync、tools/xrctl、docs/architecture/motion-guard.md。

2026-10-10 范围扩展：按用户要求提前实现 VLA 权重训练与推理，并增加独立 Driver1 直控适配合同；详见 [VLA 实施](vla-implementation.md)。用户明确允许此通道跳过几何防碰撞，保留驱动硬件门禁。本轮不执行真实运动，原控制台通道保持。


## UI03 — 回看/日志弹窗与数据管理（2026-10-10）

用户要求回看和日志不再出现在列表下方，补齐数据集管理。有限范围：
- UI03.1：回看、日志/指标、推理结果使用居中模态弹窗，支持关闭按钮/Esc/键盘焦点；日志可刷新与下载，窄屏可用。
- UI03.2：本机与 PC 管理已配对 H1 均能在弹窗回看视频（转发 Range，避免整段视频下载）；代理仅开放明确的数据/日志资源。
- UI03.3：数据列表增加搜索、类别筛选、容量显示、删除确认；删除仅作用于当前设备，先入回收站，可恢复；永久删除另行输入完整 ID 确认并显示不可恢复与释放空间说明。
- UI03.4：服务器在同一锁内校验活动录制/样例/训练/推理/传输/上传和模型引用，拒绝使用中的数据；不修改已有训练产物或远端副本。重新上传不能静默复活已删除 ID；保留审计与重启后回收站。
- 验收：临时数据测试删除/恢复/清理、重复操作、并发任务冲突、路径越界和设备角色；浏览器验证弹窗/关闭/日志/筛选/本机删除恢复；真实 H1 数据只回看，不删除；部署后验证双端源码与静态资源哈希。无 commit/push。

## UI04 日志流与清理（2026-10-10）

- 数据集删除弹窗可选择完全删除，成功后不保留回收数据；版本/依赖/路径检查保留，失败可续清理。
- 结束的训练/推理/样例任务可仅清日志或删除任务工作目录，保留独立数据集和模型；活动任务和存活 worker 不可删除，重试不重新训练。
- 日志通过 SSE 增量推送、断线续接、UTF-8/游标重置、状态/步数/滚动，关闭窗口即断连接；worker 无缓冲输出。初始化加载期间显示状态。
- pytest 验证确认/依赖/幂等/权限/流式追加重连与删除，构建并部署双端，浏览器使用专用临时记录验收，不删除用户原始数据；验证线上哈希。

待续 VLA 直控链路工作仍保留，不因 UI04 标记完成。
