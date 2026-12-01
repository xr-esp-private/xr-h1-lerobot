# 交接：官方ROS本机采集工作流
Updated: 2026-12-01
State: awaiting-confirmation
Plan: [plan.md](plan.md)

## 完整目标

直接官方遥操/录制/训练，保留原网页大体结构可适配；在哪台后台启动就在当地ROS订阅和落盘，取消固定整机HTTP录制。用户已授权改代码；不缩减为仅合同/预检。原数据/模型保留、独立0.6.1环境；开发不自动实物动作。

## 当前代码与证据

T01–T04：已实现会话、lease/互斥/恢复、官方Robot/Teleop独立worker、控制与录制分离、真实Parquet/MP4校验及封存重试。
T05：已实现 `src/xr_lerobot/official_training.py`、`src/xr_lerobot/official_policy.py`、`tools/official_ml_worker.py`、`tools/official_policy_worker.py`，并在 `training.py` / `model_management.py` / `app.py` 接入 `onero-official-0.6.1` 原生训练、离线推理、安装与策略运行（`var/checks/official-training-061/latest-acceptance.json` `ok: true`）。
T06：已完成 `OfficialWorkflowPanel.vue`、`OfficialPolicyPanel.vue` 与 `App.vue` 适配。2026-12-01 补齐 `OfficialWorkflowPanel.vue` 的 `CaptureCameraPreview` 相机预览（支持 collector 本机或选择已配对整机），以及 `App.vue` 数据中心/模型列表的 `[官方]` 与所属主机标记。
T07/配置：`tools/release/build_release.py` 已补齐 `official_*.py` worker 与 `official-runtime.example.json` 打包；本机 `config/local.json` 已更新为 `192.168.3.46` / `eth5` 并配置 `official_runtime` 与 `official_ml`（`.venv-official`）。

本轮验证：
- `.venv-agent/bin/python -m pytest tests/test_official_*.py tests/test_platform.py tests/test_leader.py tests/test_follow_execution.py tests/test_ros_release.py tests/test_bridge_isolation.py -q` → **251 passed, 1 warning (67.29s)**。
- `npm --prefix frontend run build` (`vue-tsc --noEmit && vite build`) 通过。
- `tools/official_runtime_probe.py` 实测 `ok: true`, `environment_verified: true`, `lerobot: 0.6.1`, `lerobot_robot_onero_h1: 0.2.5`。

## 遗留与现场部署前置条件

- `tools/official_ros_acceptance.py` 在当前 WSL2 环境 loopback 上因跨进程 8KB `CompressedImage` UDP 分片未送达而超时（100B 可达），需在真实 Ubuntu 环境或实机网络复验。
- 整机 `192.168.3.51` 当前 `8092` 仍运行旧版 collector（`/api/v1/official/status` 返回 404），`7447` Zenoh 端口未开放，且本机无 `wlab@192.168.3.51` 免密 SSH 权限。
- 本机无 `arm_record_node` 可执行文件，若在本机发起 `homogeneous` 遥操需先配置 `official_runtime.arm_node_executable` 与 `arm_node_sha256`（或在示教电脑/整机上部署并配置）。
