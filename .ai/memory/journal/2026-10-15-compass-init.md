# 初始化 xr-h1-lerobot 的 Code Compass

- date: 2026-10-15
- intent: 用户要求“使用code-compass初始化上一级目录的xr-h1-lerobot”。
- files:
  - AGENTS.md: 原有文字逐字保留，仅追加code-compass路由。
  - .ai/index/code-map.md、faq.md: 模块/职责/数据入口与常问问题。
  - .ai/rules/: 工程、机器人执行与部署约定。
  - .ai/memory/: 当前焦点、设计理由、Stage0审计及任务记录。
  - README.md、docs/handoff.md、rt-follow-fix.md、progress.md: 补完当前部署交接并纠正过时IP/状态摘要。
- data: 只记录源码入口和已核实状态，不复制var、模型、环境或凭据。
- pitfalls: 原README混有早期IP/未部署描述；当前项目还不是独立Git仓库，不能套用模板“已提交git”的陈述。
- decision-links: D-001、D-005。
- follow-ups: 实物双臂跟随仍待现场验收，见active；本轮不commit/push。
- verification: 15模块entry路径全部存在、每模块≤8行、active15行；AGENTS原字节hash一致。独立Reviewer verdict=pass，P0/P1/P2均无。纯文档初始化未重跑产品测试或真实运动。

distilled: 2026-10-16
