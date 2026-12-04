# XR H1 具身智能

当前状态（2026-10-29）：双臂实时跟随修复已上线，软件闭环通过，最新实物手感仍待现场验收。示教臂受力保持不再阻断连接或开启跟随；采集起点现在可绑定升降与头部环境，并在启用已保存起点时先恢复环境。上述两项已完成实机验证；其他完整跟随流程仍按 [交接](docs/handoff.md) 跟进。最新依据为 [实时修复记录](docs/rt-follow-fix.md) 与 [交接](docs/handoff.md)；早期验收记录不能当作当前设备状态。

独立的 H1 采集、双臂示教与 PC 训练平台。FastAPI + Vue 3，数据/任务持久化，设备配对，分块校验与续传。已新增 PC 双 USB-CAN 卸力拖拽示教接口（实机反馈待验收）；已接入 SmolVLA 权重微调、实时视觉/状态/文字推理和统一连续角度执行接口，软件闭环已验，真实策略运动尚未验收。

## 已部署入口

| 设备 | 地址 | 角色 | 项目目录 |
| --- | --- | --- | --- |
| 客户 Ubuntu 笔记本 | http://192.168.3.12:8092 | trainer · CPU | `/home/wlab/xr-h1-lerobot` |
| 当前 Windows PC | http://localhost:8092 | trainer | WSL `/home/ceoifung/work/xr-h1-project/workspace/xr-h1-lerobot` |
| H1 | http://192.168.3.13:8092 | collector | `/home/wlab/xr-h1-lerobot` |

打开地址即可进入工作台，无需密码登录，也无需安装浏览器证书。网页/API 使用 HTTP 8092；后台设备通信使用独立 HTTPS 8094，并保留配对令牌与证书校验。

## 使用流程

1. 打开 PC 网页。「设备」中已保存 H1 的配对；首次新装时，在 H1 生成 5 分钟单次配对码，在 PC 填 H1 地址和配对码。
2. 选择 H1 →「管理采集」。填写任务、相机、时长、频率，开始录制。关闭网页不影响后台录制；可结束保存或废弃当前集。
3. 在「数据集」查看质量，点击「发送到训练端」。当前网络由 PC 主动拉取；PC 未运行时 H1 保持等待。原始文件保留。
4. 在 PC 本机「数据集」回看视频与质量。H1 本机网页也可以回看。PC 管理 H1 时也可在回看弹窗直接播放远端视频、拖动进度和切换相机。
5. 「训练」→ 创建验收样例 → 选择可训练样例 → ACT 环境验收。日志含 loss/显存，模型与 checkpoint 保留。可取消，重复请求和同时占用 GPU 会受校验。
6. 「模型」选择 H1 发送。H1 检查模型、标定、观测/动作 schema；未绑定的合成模型只到 STAGED，不能安装。安装与回滚均不启动推理和运动。

目前实际 H1 数据为 observation-only，action 为 null。不能选择它们训练。采样限定 1–5Hz，基于现有相机缓存约 6.7Hz 的实测限制；时间是缓存接收时间，不能当作传感器硬件同步时间。新增跟随录制已支持真实接受动作与标定绑定；真实片段和传感器时间精度待现场验收。

## PC 示教臂

PC 网页新增“示教”：左右 USB-CAN 独立绑定、失能反馈、同 H1 逻辑独立标定、映射预览、后台片段记录与弹窗回看。单独录制PC示教角度时为observation-only。新增“双臂跟随与策略执行”后台任务，默认假驱动演练，示教/策略共用Driver1流式角度接口。接线/挂载/标定见 [示教使用说明](docs/leader-arm-guide.md)，范围与硬件待验收项见 [开发计划](docs/leader-arm-plan.md)。

手柄采集连接及开启跟随时，示教臂处于正常受力保持状态不再作为阻断条件；回零中、保持故障、已有跟随或录制等真实冲突仍会阻止操作。保存的采集起点可记录升降高度和头部角度；开始新轮次时按升降、头部顺序尝试恢复，再校验起点并恢复机械臂轨迹。头部/升降作为固定采集环境，不作为训练动作数据。上述连接、跟随与环境恢复已完成实机验证。

无示教臂时可先用 **示教 → 无示教臂联调**：本机合成14轴目标测试会话、去重、停止和断流；不驱动机器人，不产生训练数据。H1在线后可选择配对通道联调，见 [模拟跟随说明](docs/follow-simulation.md)。

## 环境与 CUDA

- LeRobot 固定案例提交 `5e0d14b4244264187964f39540823d46d4014f72`，版本 0.5.2；`vendor/lerobot` 由安装流程按 `config/source.json` 获取，不提交上游源码目录。示教适配器所需的 `vendor/xr_arm_reference` 固定核心快照及哈希清单则需要随项目提交。
- 示教机只用官方环境 `~/.venvs/h1-lerobot`（`source ~/h1_env.sh`）。torch 2.8.0、torchvision 0.23.0、lerobot 0.6.1 由官方安装提供；本仓库只把网页依赖补进同一个环境。
- PC：Python 3.12、torch 2.8.0+cu128、torchvision 0.23.0、torchcodec 0.7.0，RTX 4060 Laptop。已完成 CUDA ACT 训练、按 episode 分开的样例评估和 checkpoint 重载。
- H1：Python 3.12、torch 2.8.0+cpu，PyAV；显式安装 dataset 依赖，避开 ARM64 torchcodec 对新版 torch 的要求。
- `work/microduck/sources/microduck_rl/.venv` 的 torch 2.9.1+cu128 可用，原环境未修改。新项目复用现有 WSL GPU 驱动及包缓存，保持依赖隔离；没有重装系统 CUDA。
- SmolVLA：已校验官方固定版本权重，RTX4060 完成 5 步微调、权重更新、独立进程离线重载与语言/视觉/状态推理，输出 `[1,4,14]`。这是合成样例的链路验收，真实 H1 任务效果与 RK3588 推理性能待验证。

精确安装快照在 `config/locks/`，分别保存 collector/trainer 的平台与 ML 依赖。从项目根目录使用对应平台的文件，不能跨架构混装：

```bash
python3 -m pip --python .venv-agent install -r config/locks/trainer-agent.txt
python3.12 tools/install_ml.py --role trainer --device auto
```

## 客户笔记本 CPU 验证

昭阳悦 Pro15 IRL / i7-13620H / 16GB / Ubuntu24.04.3 已实测本机 CPU SmolVLA 微调：5 个优化步、保存和新进程离线推理成功；平均约2.08秒/步、训练/重载进程树峰值4.93GiB、CPU推理约1.65秒/次（4×14输出）。冻结视觉/语言主体、batch1，使用合成样例，不代表真实任务训练完成或实时控制达标。

SmolVLA worker 新增 `XR_ML_DEVICE=auto|cpu|cuda` 与 `XR_ML_THREADS`。客户正式平台已部署在 `/home/wlab/xr-h1-lerobot`，原验证目录保留。安装器、诊断、ACT/SmolVLA训练和离线推理均已接入自动CPU/GPU选择；网页显示实际设备与内存，默认批大小1。CPU与GPU实际训练/重载通过；客户示教臂和H1配对已接入。详见 [自动训练适配](docs/auto-training.md)，首轮性能数据见 [CPU验证记录](docs/cpu-validation.md)。

## 新板安装与同源代码

两端共用源码，通过角色配置和各自的依赖锁区分运行职责。新板安装入口、Git 提交范围、身份和权重处理见 [新设备部署](docs/new-device.md)。当前项目是 ROS 仓库同级目录，单独提交 ROS 仓库不会带上本项目。

## 部署与服务

所有安装/启停通过相邻 ROS 仓库的统一入口。在 `xr-h1-ros2` 目录运行：

```bash
tools/xrctl lerobot status all
tools/xrctl lerobot apply all
tools/xrctl lerobot restart remote
tools/xrctl lerobot diagnose all
```

首次安装：`bootstrap all` 安装平台，`bootstrap-ml all` 安装 ML，构建新项目 frontend 后 `apply all`。部署只同步独立 sibling 路径，不用 `--delete`；排除凭据/数据/环境/local.json。`apply/start/restart` 等待 HTTP 网页与 HTTPS 设备通道 health 同时就绪。

PC 为 systemd user `xr-lerobot.service`，H1 为系统服务同名；WSL 停止或电脑休眠时训练端离线，没有配置 Windows 开机启动或 WSL linger。现有机器人服务仍由原工程管理。

日志：PC `journalctl --user -u xr-lerobot`；H1 `journalctl -u xr-lerobot`。训练 stdout 在 `var/jobs/<id>/output.log`，有效 checkpoint 在该任务的 `checkpoints/`。SQLite 在 `var/db/`。重启后未封存录制隔离、训练标 INTERRUPTED，不自动重复启动；分块保留可续传。

## 网络说明

采集端和训练端自动选择局域网网卡，运行中换 IP 时重新发布 `_xrlerobot._tcp.local.`。多网卡可在本机配置中指定 `discovery_interface`，已有的 `host` 在仍有效时作为选择提示。

后端启动、换网或连续两次心跳失败时主动探测，平时每 30 秒补扫一轮。探测使用当前网卡所属 IPv4 子网的 HTTPS `8094/api/v1/identity`，最多扫描 1,022 个地址。更大子网使用邻居表与 mDNS。已配对设备需要实际 TLS 证书指纹和原令牌共同验证，验证后更新设备页地址并沿用原配对。新设备进入「待配对」，仍使用短时码。

当前 WSL mirrored 网络的 Hyper-V 防火墙阻止 H1→PC TCP 8094，Windows 用 localhost 访问；PC→H1 可达。没有关闭防火墙或修改管理员规则。H1 数据发送采用接收端轮询、领取与 120 秒租约；中断后自动重领已验证分块。模型从 PC 主动发送 H1。H1 设备页区分 PC 反向接收连接与主动访问异常。

已实测两端都收到对端 mDNS 公告并识别角色；10 秒内全方向 API 可达尚未通过，H1 主动访问 PC 仍受防火墙限制。首次配对仍需操作者输入短时码，之后自动重连与接收。

## 回看、日志和数据管理

回看、训练日志/指标与推理结果在弹窗打开，支持关闭按钮和 Esc，训练/跟随任务日志通过SSE实时更新并可下载。数据列表支持任务/ID 搜索、类别筛选、容量查看。

「删除」会确认当前设备与使用关系，再移入回收站；回收站可恢复，或输入完整 ID 永久删除以释放空间。不会连带删除其他设备的副本。活动任务、待续传/上传及关联模型会阻止删除；当前离线推理仍需源数据集，因此已关联模型的数据暂不能删除。训练产物与任务日志保留。

回收站和删除记录在 var，重启后保留。永久删除的 ID 保留墓碑，重新上传不能静默复活；回收站中先恢复再发送，永久删除后重新采集使用新 ID。

## VLA 与角度适配

PC「训练」创建 VLA 样例，选择 SmolVLA 开始微调；「模型」输入文字指令运行离线推理，结果在训练任务详情查看。先运行 `.venv-agent/bin/python tools/prepare_vla.py` 准备固定权重和 tokenizer。模型包包含本地 VLM 配置/tokenizer 与归一化参数，重载不依赖训练时的绝对目录。

真机动作合同是左臂 7 关节、右臂 7 关节的**绝对逻辑关节弧度**，不是原始电机角度，也不是角度增量。推理结果先反归一化，再按模型保存的关节名称重排；Driver1 按当前标定完成电机换算。夹爪独立处理。模型须绑定当前 H1 标定哈希，合成模型禁止发到真机。

新增Driver1连续Begin/Update/Finish与watchdog，示教与实时SmolVLA输出共用同一持久会话。运行时几何帷幕对明确joint_stream侧豁免，连续原速跟随驱动已正式部署；完整实物验收仍待完成。网页“示教”提供软件演练、模型选择和实时日志；真实执行默认禁用，不会自动运动。真实H1专家片段可在PC“示教数据导出训练集”选择至少两集导出后训练。详见 [连续跟随与策略执行](docs/follow-execution.md)。

## 验证与后续

```bash
.venv-agent/bin/python -m pytest tests -q
cd frontend && npm ci && npm run build
```

下列验收脚本访问真实设备、保留证据和测试数据。`acceptance_resilience.py` 会停止并启动 **新平台 PC 服务**，不重启机器人控制服务；`acceptance_jobs.py` 会启动并取消长训练验证任务：

```bash
.venv-agent/bin/python tools/acceptance.py
.venv-agent/bin/python tools/acceptance_training.py
.venv-agent/bin/python tools/acceptance_resilience.py
.venv-agent/bin/python tools/acceptance_jobs.py
.venv-agent/bin/python tools/acceptance_vla.py
.venv-agent/bin/python tools/verify_deployment.py
```

数据/模型/密钥/环境不入 Git，传输和取消不会自动删除源数据。预留 2GiB 磁盘阈值；满盘通过故障注入测试，未真的填满机器人分区。清理数据和孤立上传暂需人工核对，没有自动删除策略。

完整状态见 [验收记录](docs/acceptance.md)、[实施进度](docs/progress.md)、[交接](docs/handoff.md)、[主方案](docs/plan.md)。当前没有 commit/push。

网页训练日志通过 SSE 增量更新，启动训练自动打开日志窗口，断线自动续接，可关闭自动滚动。数据集删除默认移入回收站，也可勾选完全删除；受模型/活动任务依赖保护。训练列表及日志弹窗提供独立“删除训练”（样例/推理为“删除记录”）和“清空日志”按钮，点击直接弹窗确认。仅已结束任务可删除；运行中先取消。删除记录与工作目录包含 checkpoint，独立数据集和模型包保留。删除任务工作目录会清理其 checkpoint，必要时先下载日志或保留模型包。
