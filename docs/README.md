# 文档索引

这些文档对应当前 `main` 的单机有线架构。安装入口始终使用 [最新正式版本](https://github.com/xr-esp-private/xr-h1-lerobot/releases/latest)，具体变更和版本范围见 [发布列表](https://github.com/xr-esp-private/xr-h1-lerobot/releases)。

| 文档 | 内容 |
| --- | --- |
| [官方 H1 环境](official-h1-environment.md) | 官方环境一键部署、激活，以及 CLI 遥操、数采、训练和 rollout |
| [安装与升级](../DEPLOY.md) | Release 一键安装、源码开发、服务管理、迁移与回退 |
| [示教采集](handheld-capture-guide.md) | 绑定、调姿、保存姿态、录制和回程 |
| [左右 USB 绑定](leader-serial-mapping.md) | 网页插拔向导、独立工具、映射与标定的关系 |
| [训练流程](training.md) | 本机数据导出、ACT/SmolVLA、模型检查与运行 |
| [配置说明](configuration.md) | 官方环境、有线地址、网卡和实体执行配置 |
| [排查指南](troubleshooting.md) | 串口消失、助手未就绪、有线反馈与姿态问题 |
| [架构](architecture.md) | 网页、USB、ROS、训练进程及本机数据职责 |
| [发布说明](releases.md) | 标签、Actions、白名单、校验和与版本回执 |
| [有线跟随合同](wired-follow-timing.md) | 原厂位置流、步差限幅、时序和验证边界 |

旧双机课程、交接快照、过期任务计划和已完成问题清单已移除，需追溯时查看 Git 历史。后续修改应更新对应现行文档，避免新增重复的部署手册或长期保留“已解决问题”清单。
