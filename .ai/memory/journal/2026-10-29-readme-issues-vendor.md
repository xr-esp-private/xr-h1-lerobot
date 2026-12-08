# Updating README, issue status, and vendor tracking

- date: 2026-10-29
- confirmed: 2026-10-29，用户确认文档符合预期，并确认两个问题均已实机验证
- intent: 更新 README、将已解决问题移除或标注完成，并确认 vendor 中的内容是否需要提交。
- files:
  - README.md：更新当前部署地址、问题状态与 vendor 依赖说明。
  - 已发现问题.md：将受力保持连接/跟随及起点头部/升降恢复标注为实机验证完成。
  - .gitignore、docs/new-device.md：仅忽略安装时获取的 vendor/lerobot；跟踪运行时编译必需的 vendor/xr_arm_reference 快照。
- data: 示教跟随门控、采集起点环境状态、固定 vendor 源码与 SHA256 清单。
- pitfalls: `vendor/` 不能作为整体忽略；LeRobot 上游检出可重建，但 xr_arm_reference 源码快照会被 native adapter 直接编译，干净克隆必须包含它。本次环境缺少项目虚拟环境与 FastAPI，针对性 pytest 未能重跑；Git 忽略规则和 diff 检查通过。
- follow-ups: 无。

distilled: 2026-12-08
