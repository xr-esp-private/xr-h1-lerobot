# xr-h1-lerobot

与用户用中文沟通。单机有线示教、采集、数据管理、训练与模型运行平台。

先读 `.ai/index/code-map.md` 和 `.ai/memory/active.md`，再按职责定位代码。规则在 `.ai/rules/`。

- 运行环境为官方 `~/.venvs/h1-lerobot`；网页不导入 Torch，训练和策略通过同一解释器的子进程运行。
- 通过原厂 ROS2 Jazzy / Zenoh 域0连接整机；本项目不在整机安装服务、不写执行 CAN、不依赖相邻 ROS 仓库部署。
- 示教 USB 由 Reader 独占，连接默认 query_only。固定手持查询载荷 `[01,ff,ff,ff,ff,ff,ff,ff]`，不启动旧 arm_record_node 的自动使能或回零。
- 保留零重力、保持、保存作业姿态、原轨迹回放、单侧镜像、按键和夹爪标定。J7 滚轮按原厂公式处理，镜像原始档案不得静默改写。
- 实体动作只从操作者明确触发的流程进入；自动验收不得发送真机目标、启用实机补偿或重启现场服务。
- 反馈/限位/坐标绑定、控制权检测、租约停止和人工停止必须保留；双臂一侧失败停止两侧，重启不自动恢复动作。
- 数据、身份、密钥、模型、日志、环境和 local.json 不入 Git。未明确要求不得 commit/push。
- 文档入口：README.md、DEPLOY.md、docs/architecture.md、docs/configuration.md、docs/handheld-capture-guide.md。
- 部署到 3.32：先读 [DEPLOY.md 的“给维护 AI：现场源码补丁部署到 3.32”](DEPLOY.md#给维护-ai现场源码补丁部署到-332)，按实际改动使用 `tools/deploy_patch.py`；含 WSL/SSH、备份、校验、服务健康检查和回滚步骤。
