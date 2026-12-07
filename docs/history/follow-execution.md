> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# L08 软件闭环：连续跟随、动作采集与策略执行
Status: completed（E1–E6 软件实现与软件验收；物理验收 OPEN）
Owner: Codex
Updated: 2026-10-12

用户授权按顺序先完成全部代码，真机测试后置。本阶段不发送电机动作、不部署或重启 H1 Driver1/body-gateway。独立平台可更新并运行 fake driver 演练；两端真实执行配置默认关闭。沿用用户此前直接 Driver1、跳过几何检测的授权；保留标定、软限位、速度、温度/力矩检查与停止。

## 验收合同与实现

| ID | 可观察结果 | 软件证据 |
|---|---|---|
| E1 | Begin/Update/Finish 独占原侧命令槽；50Hz 控制循环限速；新序号续租，重复帧不续租，旧帧拒绝；断流保持最后有效输出；Heartbeat不能延长流 | Driver1 fake CAN执行真实daemon路径、D-Bus XML一致与9项ctest通过 |
| E2 | 双臂接受确认；一侧拒绝则Halt两侧；停止一侧失败仍尝试另一侧；会话owner/角色/幂等与重启不恢复 | 平台跟随专项测试；默认禁止实机，磁盘目录/写入失败均停止，停止失败不报成功 |
| E3 | 示教原始电机角/逻辑角、H1接受动作和实测反馈分别记录，图像序号/缓存年龄/接收估计保留；对齐帧不标专家动作；故障隔离、视频异步封存 | ActionRecorder测试；模拟/策略片段只能observation-only，故障quarantined |
| E4 | PC后台冻结示教标定/映射版本，起始对齐，持续发送到配对采集端；陈旧、版本变更、取消结束 | fake leader、假驱动、取消/故障集成；PC→H1软件演练另见progress |
| E5 | 严格导出至少两集原生LeRobot图像+14维state/action+task，episode分离；实时图像/状态/文字推理并反归一化后发送 | 两集人工fixture导出/读回，官方SmolVLA GPU两步实际更新、新进程重载；持续GPU worker→sender→fake driver成功10组角度 |
| E6 | 网页选择示教/策略与演练/真实模式，后台实时日志弹窗；真实默认禁用；独立导出面板 | Vue类型检查/生产构建，HTTP/API/角色测试；页面交互证据见progress |

## 代码与接口

ROS仓库：`src/xr_arm_driver/src/driver_daemon.cpp` 是唯一真实CAN写者，新增 `BeginJointStream(ssa(yddd)u)`、`UpdateJointStream(stad)`、`FinishJointStream(s)`，输出统一 `bss`；GetState新增 `stream_protocol=1`、实际加载的 `calibration_sha256`、`joint_stream/stream_sequence`。合同版本仍为3，采用能力位区分老驱动。部署新驱动前，真机流式接口会明确拒绝。

`xr_motion_guard` 仅对 Driver1 明确报告 `joint_stream=true` 的侧豁免运行时几何帷幕；普通控制台请求仍沿原关卡。混合运行时只Halt普通请求，不用global Stop误停另一侧流。用户显式Stop、硬件检查仍有效。本轮只本地构建，这项豁免尚未进入真机。

平台：`follow_execution.py` 会话和审计，`follow_driver.py` 假/真实后端隔离，`tools/driver_bridge.py` 系统Python/Gio D-Bus桥，`follow_sender.py` 示教/策略后台发送，`action_recording.py` 接受动作与视觉采集，`demonstrations.py` 严格验证，`exporting.py` 与 `tools/export_demonstrations.py` 原生导出，`tools/live_policy_worker.py` 驻留ML worker。agent不导入Torch，ML不占CAN/USB。

- collector `POST /api/v1/follow-sessions`：X-Idempotency-Key；mode=rehearsal/hardware、source=leader/policy、task、record、fps、cameras、ttl_ms、velocity、leader_profile_version、mapping_version；硬件还需confirm=true和匹配action_contract。
- `GET /follow-sessions/{id}`、`GET /follow-sessions/{id}/state`、`POST /follow-sessions/{id}/targets`、`POST /follow-sessions/{id}/stop`。目标需要seq、joint_names、position_rad、unit=rad、两个版本；phase=aligning/following。真实leader following还须附leader_observation的原始14轴/逻辑14轴/源序号/反馈年龄和整帧跨度；跨机单调时间不直接比较。
- collector `GET /follow-observation?mode=rehearsal|hardware&cameras=left,right,head`，软件模式明确synthetic且不打开系统驱动。hardware只读观测，需新驱动合同与新鲜图像/反馈。
- trainer `POST /follow-jobs`：source=synthetic/leader/policy，target_device_id可选；无目标只能本机演练且不录制。source=policy需SmolVLA model_id；硬件需配对collector、真实来源、confirm。沿用jobs的日志SSE、取消与清理。
- trainer `POST /dataset-exports`：dataset_ids至少2集。仅真实H1专家片段、相同标定/映射/fps/相机合同；校验全文件哈希，取各集最长连续有效区间，缺帧不压缩，原始集保留。

## 运行约束与使用顺序

PC「示教 → 双臂跟随与策略执行」默认本机演练，合成角度无需USB/GPU。选择模型则真正启动PC CUDA驻留worker，输入缓存图像/逻辑state/task，先验证首个chunk再创建执行会话。1个后台预取任务计算下一chunk，序列接受确认后才记action；过旧输出或watchdog超时终止，禁止静默重放。策略与训练/离线推理共享GPU排他。

真实角度固定为left_joint_1..7/right_joint_1..7、绝对逻辑rad，模型后处理反归一化，由Driver1按已加载标定换算电机角。模型合同不匹配、缺标定绑定/合成模型拒绝真机。夹爪独立，不包含在14维中。

速度1–10°/s，单次目标跳变≤0.35rad；开始先请求当前实测角，差异用同一驱动限速对齐。会话整体最多60秒，发送器最多59秒留收尾余量，起始对齐计入时长。TTL100–1000ms，只允许新目标续租；策略间隔需小于TTL并留余量。实际频率/网络延迟仍须现场测量，不能把50Hz驱动循环或PC期望发送频率当双端实测频率。

录制1–5Hz：action接收、feedback、图像均在H1本地估算时间。valid要求图像新序号、action年龄和保守对齐边界≤一个采样周期。缺传感器采样时间戳，所以不是硬件同步证明。只有真实leader来源且足够有效帧才候选trainable，导出仍复查连续性/文件/合同。policy rollout和rehearsal不作为专家数据。停止先结束驱动，再后台生成预览和封存；封存完成前禁止下一集。故障片段隔离，不自动恢复。

随后实际使用：接两USB-CAN并确认封装/失能反馈→左右独立42项标定与逐轴预览→部署已本地构建的新Driver1和gateway→现场验证后在H1 `config/local.json`显式设置 `allow_hardware_execution: true`→起始对齐/小幅双臂跟随/断线停止→两集真实图像与action→传PC/导出/训练→先演练策略再真机验证。当前配置保持false（缺省也为false）。

## 可复验命令与证据

- `.venv-agent/bin/python -m pytest tests -q`：平台完整回归。
- `cd frontend && npm run build`：Vue类型/构建。
- ROS本地 `colcon build --packages-select xr_arm_driver xr_motion_guard`，`ctest --test-dir build/xr_arm_driver --output-on-failure`；纯Python gate/curtain测试不需要rclpy。
- `.venv-lerobot/bin/python tools/check_follow_ml.py`：临时人工验证集、实际GPU更新/重载/worker；报告 `var/acceptance-follow-ml.json`。
- `.venv-agent/bin/python tools/check_follow_control.py`：重用上述临时checkpoint验证持续GPU调度，报告 `var/acceptance-follow-control.json`。数据位于var/checks，不能冒充真实H1示教。

真实USB反馈、物理标定与跟随、缓存时间精度/网络实时性、RK3588推理与任务成功均OPEN。当前推理在PC，H1接收角度与采集；新板依赖锁/源码支持迁移，首次物理安装仍需验收。rclpy在当前WSL Python不可导入，未运行需要ROS节点的全链路测试；本地包构建、fake CAN和纯逻辑测试不替代该验收。无commit/push。
