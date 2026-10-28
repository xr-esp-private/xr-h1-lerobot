# xr-h1-lerobot

与用户用中文沟通。独立的 H1 只读采集、数据传输与 PC 训练平台。
角色 collector/trainer 由配置指定。2026-10-10 用户批准 PC 示教臂接入：仅指定 USB-CAN 的查询/失能白名单，禁止使能/运动/固件归零。H1 执行 CAN 仍只由 Driver1 写入。用户于 2026-10-10 授权 VLA 通过现有 Driver1 直控、跳过几何检查；保留标定/软限位/限速/温度力矩门禁和停止。本轮训练/推理/适配验收不发送真实运动。
数据、身份密钥、模型、日志和环境不得入 Git。用户未明确要求时不得 commit/push。
当前双端部署/重启经相邻 xr-h1-ros2/tools/xrctl lerobot 子命令；干净的新板安装可用本项目 tools/setup.py 与 tools/service.py，不依赖当前机器的目录或身份。
计划见 docs/plan.md，实施证据见 docs/progress.md，交接见 docs/handoff.md。

2026-10-14 用户确认采用官方手持主臂采集：vendor-handheld-v1=6个达妙电机+CAN0x08手持ADC派生J7，JOY/按键仅记录。手持状态请求只允许固定[01,ff,ff,ff,ff,ff,ff,ff]（按原源码），不得把它替换成夹爪动作或转发按键。禁止旧arm_record_node启动使能/回零，默认query_only；参考docs/vendor-handheld-integration.md及用户操作手册。

2026-10-14 用户明确新增“示教臂回到已记录零位并卸力”：仅trainer绑定USB的J1–J6，可在操作者显式确认后运行受限回零使能/MIT位置/失能流程；默认连接仍只查询，禁止任意目标/任意CAN/固件归零，J7滚轮仅手动。此授权不包含本轮自动启动实物动作、不包含H1动作或旧arm_record_node。见docs/leader-return-zero.md。


<!-- code-compass:route -->
## Code Compass 路由

本仓库使用 `.ai/` 路由与记忆系统（本次只初始化，未提交 Git）。任何代码工作先按序读取：

1. `.ai/index/code-map.md` — 模块、入口、职责与处理的数据。
2. `.ai/memory/active.md` — 当前焦点、已完成工作与下一步；结合本会话授权继续，避免重复确认。
3. 按需查 `.ai/index/faq.md`、`.ai/memory/journal/`、`.ai/rules/` 与 `.ai/memory/decisions.md`。

先查地图，再定向读取代码；禁止全量读取仓库。修改前核对模块边界，新增/删除/重命名文件后更新地图。
任务状态变化及收尾时更新 journal 和 active；保留上面的既有工程约定，规则补充集中在 `.ai/rules/`。

2026-10-23 用户明确授权独立记录自定义起始姿态：示教J1–J6由Reader持有租约低速返回已记录姿态并保持，整机通过现有Driver1同sid返回对应14轴起点；每段保存后自动返回，回程不录制。此授权扩展旧“仅返回零位”约定，不改标定/固件零点、不开放任意CAN或外部原始目标；J7滚轮仍手动。 agent验收不自动触发实物动作。见docs/handheld-capture-guide.md。
