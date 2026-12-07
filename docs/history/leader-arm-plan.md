> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# PC 双臂拖拽示教接口开发方案

Status: in-progress
Owner: Codex
Updated: 2026-10-10

## 用户目标与当前证据

示教双臂与 H1 使用相同电机产品，PC 接 USB-CAN。示教端默认卸力，用户手动拖拽，以 H1 现有校准逻辑的精简版完成标定、读数和动作输出接口；网页集成到具身智能平台。用户已批准实施首期 L01–L07；明确有两个同款 USB2CAN，每臂一个。H1 跟随仍属后续 L08。

已读代码：

- 相邻 ROS 项目 `src/xr_arm_core/src/damiao_protocol.cpp`：状态查询、失能帧、DM4340/DM4310 反馈解析；现配置每臂 slave ID 1–7、master ID 0x11–0x17。
- `src/xr_arm_core/src/joint_calibration.cpp`、`src/xr_arm_console/xr_arm_console/calibration.py`：参考点/方向/比例、左右臂语义端点和零位采集规则。
- `src/xr_arm_driver/src/driver_daemon.cpp`：现役 Driver1 直接绑定 left=can2、right=can1，不能原样运行在当前示教 USB 设备上；有界 MoveJoints 也不能直接当作 50Hz 连续跟随接口。
- 本项目 `collector.py`：当前 RAW motor、action=null、1–5Hz 控制台缓存图像、接收时间，固定 observation-only；不能只添加 action 字段就宣称可训练。

2026-10-10 实机 USB 检查结果：Windows usbipd-win 5.2.0、BUSID 7-1、VID:PID 2e88:4603、CDC Device/COM11；标准管理员授权 bind 后 attach 到 Ubuntu-24.04 成功。WSL kernel 6.6.87.2、cdc_acm 驱动、ttyACM0、dialout 读写权限正常。未打开串口、未发送任何 CAN/电机帧。USB 描述符不足以确定产品型号、CAN 封装协议或物理通道数。

## 架构与范围

```text
双臂示教臂（电源接通、关节失能）
  → USB-CAN（待确认串口封装协议/通道）
  → PC/WSL 示教后台读线程（每适配器独占）
  → 校准后的 14 维逻辑关节角
  → 具身智能网页：拖拽读数、标定、映射预览、示教片段
  → 后续独立跟随会话：PC 推送 H1 → Driver1 → H1 状态与相机同步采集
```

首期 L01–L07：USB 适配器、默认卸力、状态流、同逻辑独立标定、网页、标准动作合同、本地示教片段记录与无运动映射预览。先不依赖 H1 未完成的 VLA 直控链路。

后续 L08：H1 连续跟随和可训练数据闭环；仍是必要后续工作，不能以首期完成替代。训练、实时 VLA 推理及虚拟环境沿用现有计划。

示教端不接入 ROS 几何守卫、URDF 地面间隙、自碰撞、轨迹规划、机器人本体控制。保留的是读数完整性/新鲜度/关节映射校验及硬件失能事实，不复刻 H1 复杂运动流程。

## 硬件接入

1. 当前设备以 CDC 串口呈现，设计 `SerialCanTransport` 承载有边界、可校验的收发帧；不能把 8 字节电机载荷裸写进串口，也不能未经证实当 SLCAN。
2. 先通过厂商协议/实物信息和只读反馈核对封装、串口波特率、CAN 比特率、通道选择、DLC/帧 ID。候选 SDK 必须固定源码版本；不运行其默认 enable/归零/参数修改演示。
3. 唯一进程持有设备，按 USB 序列号的 by-id 路径识别，不固定 ttyACM0 号。断线清空本次反馈有效性，重连不自动开始跟随。
4. 现配置左右同 ID，需要两个独立 CAN 域；单个 ttyACM 并不能证明单通道，也不能证明双通道。若适配器只有单通道，先验证单臂，双臂需第二通道/第二适配器；不自动改电机 ID。
5. 不把示教 CAN 与 H1 执行 CAN 接到同一电气总线，H1 保持 Driver1 单写者。
6. 用户已授权挂载本设备，目前保持 attached；拔插后需重新识别并 attach。首次 bind 需 Windows 管理员权限，后续按官方 usbipd 流程操作，不自动改防火墙或刷适配器固件。

## 卸力与反馈

- 无 Enable、MIT 位置/力矩、保持、自动回零接口；后台训练或网页连接均不得使示教电机受力。
- 配置并明确识别为示教设备后，连接流程可定向发送失能命令、查询并验证电机状态；“卸力”按钮只作用于示教设备。缺失反馈显示未知，不能显示已卸力。
- 验证失能状态下电机仍响应状态查询。如果固件不支持，记录限制并确定厂商支持的反馈方式，不以使能电机替代只读模式。
- 发布 raw angle、logical angle、速度、力矩反馈、温度、错误码、反馈年龄和逐关节 valid。状态码 0（disabled）是预期状态，不当作故障。
- 初始目标采样 50Hz、网页状态 10Hz；均为待实测目标。报告每轴反馈频率、整帧跨度、p95 周期和丢帧。若硬件达不到，按实测降频并显示，不伪造重复采样。

## 同逻辑独立标定

复用 H1 公式：

```text
q = joint_reference_rad
  + direction * joint_rad_per_motor_rad * (motor_rad - motor_reference_rad)
```

- 标准名称 left_joint_1..7、right_joint_1..7，内部弧度；网页允许用角度显示，接口单位固定 rad。
- 复用 14 个零位、每关节两个语义端点（42 项）和方向判定规则。零位在稳定反馈窗口采集，记录统计范围；手动端点只作为允许行程，非要求撞到机械硬挡。
- 相同电机产品不代表安装零位/方向/减速比完全相同。示教臂与 H1 各自保存 profile，禁止直接复制 H1 当前校准值作为示教实测值。
- profile 保存草稿、应用版、历史版，原子保存、可回滚；应用前完整性校验，录制中禁止应用新标定。未完成时允许看 RAW，不输出有效标准动作。
- 同一关节语义对齐后默认绝对关节角 1:1；机械结构/传动比例差异由明确 mapping 处理，不做两次方向翻转、不用电机 RAW 直接控制 H1。
- 夹爪按实际硬件能力扩展：有反馈时采集两端点并输出 opening 0=闭/1=开；没有手动可读输入时标为不支持，不捏造开合标签、不默认使用 H1 夹爪协议。

## 网页与接口草案

现有 PC 仍为 trainer，增加 `leader` 能力和已连接双臂状态，不引入第三套登录或另一个重型 Web 平台。H1 为 collector。设备发现继续区分主机角色和能力。

示教页采用简单流程：连接设备 → 确认卸力反馈 → 完成校准 → 拖拽预览/记录。左右 7 轴实时表、方向/角度、USB/总线/有效轴数、标定进度；零位可按左/右/双臂采集，端点逐轴点击。历史、报告、片段回看用弹窗。已有数据管理和任务日志交互复用。

| 草案接口 `/api/v1/leader` | 用途 |
| --- | --- |
| GET `/devices` | 枚举候选适配器和已验证配置，不写电机 |
| POST `/connect`、`/disconnect` | 连接指定设备/通道，断开读数会话 |
| GET `/state`、`/events` | 快照与状态流，包含 session/seq/单调时间/逐轴有效性 |
| POST `/release` | 对已配置示教端定向失能并返回确认状态 |
| GET `/calibration` | 草稿、应用版和缺项 |
| POST `/calibration/zero`、`/endpoint` | 复用零位/语义端点采集 |
| POST `/calibration/apply`、`/rollback` | 应用/回滚本示教设备 profile |
| GET/POST `/mapping` | 14 轴对应关系及无运动映射预览 |
| POST `/sessions`、`/{id}/stop`、`/{id}/discard` | 后台记录示教片段，浏览器关闭不使电机受力 |

任何接口不能接受任意 CAN payload/任意串口命令，不能借 leader 命名空间调用 H1 电机。修改操作保留明确目标与 confirm，UI 不增加多级评审。

输出合同：device_id、session_id、seq、monotonic timestamp、14 joint_names/position_rad、每轴 feedback_age、frame_span、valid、leader_profile_version；H1 映射预览另带 follower_profile_version 和 mapping_version。

## 后续 H1 跟随与数据标签

- PC 经已有配对通道主动推送到 H1，沿用已验证 PC→H1 网络方向；不依赖当前受限的 H1→PC 主动连接。
- 连续跟随需要在现有 Driver1 单写者内设计可更新/可取消的有界会话。不能每 20ms 重发有界 MoveJoints 抢同一命令槽，也不能用绕开 Driver1 的第二个 CAN 写入进程。
- 首次跟随前显示两臂当前差值，以受限速度完成起始对齐；后续目标跳变、源数据陈旧、USB/网络断开结束跟随并停止在最后有效目标，禁止断线自动恢复运动。
- 目标经过已批准的关节映射与限速后，记录 H1 实际接受的命令序号、目标角和接收时间作为 action；单独保存 leader 原始读数/目标和 follower 实测角。不能把 follower 实测值冒充专家动作。
- H1 侧统一对齐命令接收、逻辑关节状态与相机时间。跨机单调时钟不能直接比较；保留本地接收时间、RTT/时钟偏差不确定度、图像缓存年龄与序号。
- 现相机 1–5Hz 缓存接口上限及缺少硬件采样时间限制需单独验证/改进。只有动作合同、时间对齐和有效性满足明确标准才能导出 LeRobot trainable；单纯 PC 拖拽片段仍是 leader-only，不能声称具备机器人视觉动作示教数据。
- 数据元信息固定 leader/follower 两份标定版本和映射版本；版本改变结束当前集，拒绝混写。

## 验收合同

| ID | 输入/触发 | 可观察结果 | 验证方法与通过条件 |
| --- | --- | --- | --- |
| L01 | 插入已识别 USB-CAN、WSL attach | 稳定 by-id、驱动/权限和正确通道配置 | 当前仅 USB 枚举通过；厂商封装与反馈待硬件测试 |
| L02 | 启动/网页刷新/录制/断线重连 | 无 enable/MIT/零位写入；失能反馈或明确未知 | fake transport 检查发送帧白名单，实机记录 status0 和可拖动情况 |
| L03 | 手动逐轴拖拽 | RAW/逻辑状态连续、左右与轴号正确、采样真实 | 逐轴记录；报告周期/丢帧/整帧跨度；不以目标频率替代实测 |
| L04 | 零位、端点、应用与回滚 | 同 H1 公式、独立文件、不完整不能应用 | 固定输入与既有实现交叉测试，硬件重复参考位检查 |
| L05 | 对称/反向、乱序、非有限、陈旧帧 | 名称重排正确，坏帧不输出有效动作 | 自动测试与逐轴映射预览，H1 不动作 |
| L06 | PC 网页连接/采集/查看报告 | 流程简单、后台持续、弹窗与错误清晰 | 浏览器实测；卸力状态来自反馈 |
| L07 | 保存/废弃/重启 | leader-only 标识、标定版本、可回看、无伪 trainable | 临时片段/哈希/重启/完整性测试，原 H1 数据不变 |
| L08（后续） | 显式 H1 跟随、断线与双臂采集 | 正确小幅跟随、取消/失联停止、动作-图像对齐 | 完成单独的执行通道和时序验收后，才允许标记真实 trainable |

## 开发任务与代码位置（实施记录见末尾）

| 任务 | 候选文件/职责 | 依赖 | 验收 |
| --- | --- | --- | --- |
| T1 适配器协议确认 | `tools/leader_probe.py`、本机 ignored USB 配置 | USB 实物/厂商协议 | L01 |
| T2 卸力读数进程 | `src/xr_lerobot/leader/transport.py`、`reader.py`；独立轻量进程 | T1 | L02、L03 |
| T3 标定与映射 | `leader/calibration.py`、`mapping.py`，复用/提取现有纯逻辑 | T2 | L04、L05 |
| T4 网页/API/片段 | `leader_api.py`、前端示教页、记录/质量报告 | T2、T3 | L06、L07 |
| T5 硬件与部署验收 | 假适配器测试、真 USB 拖拽、网页、线上资源校验 | T1–T4 | L01–L07 |
| T6 跟随与 LeRobot 导出 | 独立 Driver1 更新会话、H1 采集器与动作时间合同 | T5 + H1 执行链路 | L08 |

现有 `xr_arm_core` 不依赖 ROS 的协议部分可独立构建；具体复用采用固定版本依赖/共享源提取，避免形成长期维护的第二套未校验协议副本，不复制整套 ROS 控制台。新增 serial 依赖与进程配置固定版本并纳入独立安装脚本；设备路径、标定、原始记录均留在 ignored var/local config。

## 尚待确认

1. 适配器准确封装协议和通道数：当前 USB 枚举不能定论；没有验证前不猜发数据。
2. 两臂实际 CAN ID/比特率及夹爪反馈方式，失能时是否持续可读。
3. 两臂是否物理同构及参考姿态一致；电机同产品已由用户确认，机械对应仍需逐轴检查。

## 参考

- 现有项目标定与协议源码（本页“证据”列明）。
- Microsoft WSL USB 官方说明：https://learn.microsoft.com/en-us/windows/wsl/connect-usb 。已按现机 usbipd 5.2.0 实际帮助与枚举执行 bind/attach。
- 达妙候选 SDK 文档（是否匹配本适配器仍待证实）：https://github.com/dmBots/motor-sdk/blob/main/Python%E4%BE%8B%E7%A8%8B/u2can/USAGE.md 。不凭 USB VID/PID 直接认定硬件型号。

## 2026-10-10 实施记录

用户批准 L01–L07，确认两个同款 USB2CAN、一臂一个。已实现 transport/native core/reader/calibration/API/示教页/leader-only 片段；具体接口见 leader-arm-guide.md（使用统一 calibration/capture 取代草案零位与端点独立路由）。

架构调整：当前平台两个 HTTP/TLS 监听本就共用一个进程/应用生命周期，故每臂用独占后台读线程，与网页连接和 ML 子进程解耦，以串口 exclusive 锁防双开，不增加额外 IPC/常驻 ROS 节点。保持只有查询/失能白名单，不削弱验收合同。

硬件验收未完成：目前只枚举到一个适配器，921600 被动 2 秒无反馈（TX=0），不能据此确认封装或卸力。L01–L05 的真实硬件部分和 L06/L07 的真实双臂片段仍 OPEN；模拟运输/API/记录验收已完成。L08 继续后续。

## 2026-10-12 L08软件实现

用户要求代码先完成、上机测试后置。已完成Driver1连续独占会话、双臂确认/失败停止、PC示教/SmolVLA统一发送、起始对齐、H1动作/状态/图像记录、原生LeRobot多episode导出和网页实时日志。范围、接口、软件证据与现场待验收清单见 [follow-execution.md](follow-execution.md)。不更改上述L01–L08物理验收标准；两USB-CAN实物反馈与42项标定仍未完成，无真实H1动作。
