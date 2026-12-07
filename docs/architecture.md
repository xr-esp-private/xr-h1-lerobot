# 单机有线架构

本项目只安装在示教机：一个网页服务负责示教采集、数据管理、导出、训练和模型运行。整机运行原厂驱动，通过有线 ROS 提供关节、相机和控制话题。录制与训练是同一平台的功能，不是两个设备角色。

```text
浏览器 → FastAPI / 任务与数据中心
                ├─ USB Reader → 示教臂反馈、补偿、保持与轨迹
                ├─ USB 绑定助手 → 本机受限系统服务 / 固定左右别名
                ├─ ROS 子进程 → Zenoh / 域0 / 有线整机
                └─ ML 子进程  → 官方 LeRobot / 本机模型
```

| 边界 | 入口 | 职责 |
| --- | --- | --- |
| 安装与配置 | install.sh、tools/setup.py、configuration.py | 官方环境安装、单机默认值、旧配置迁移 |
| 服务与任务 | cli.py、app.py、core.py、job_management.py | 单个HTTP监听、SQLite、后台任务和恢复 |
| 示教输入 | leader/、leader_api.py | 独占USB、原厂协议、标定、零重力和保持 |
| USB 绑定 | leader/serial_binding.py、tools/leader_usb_helper.py | 网页插拔向导、系统规则和别名核验，不发送电机指令 |
| 采集流程 | handheld_capture.py、work_trajectory.py | 按键、调姿、作业姿态、片段与联动回HOME |
| 原厂连接 | ros_transport.py、wired_teleop.py、tools/ros/ | 有线Zenoh、反馈、位置发布、控制权与停止 |
| 执行 | follow_execution.py、follow_sender.py | 本地会话、租约、录制和策略调度；软件演练使用FakeDriver |
| 数据 | action_recording.py、demonstrations.py、exporting.py、dataset_management.py | 本机采集、质检导出、回收站和引用保护 |
| 训练与模型 | training.py、model_management.py、tools/*worker.py | ACT/SmolVLA、续训、检查点、离线检查及本机运行 |

训练和实时策略使用同一官方解释器，网页进程不导入Torch。ROS worker由系统Jazzy解释器运行，通过IPC与平台交换消息。硬件目标只经WiredTarget进入原厂位置话题；LocalTarget仅用于软件演练。

现有数据和模型保留原合同。旧逻辑数据与官方 interleaved 16维数据不能仅通过改标签互换，official_contract/official_training等合同适配仍按产物engine分流。历史数据兼容与旧设备部署链是两件事。

网页监听HTTP 8092，有线ROS通过固定端点连接整机。数据、导出产物和模型在本机管理，数据库中的旧设备与任务记录仅作为历史数据保留。

USB系统助手随标准服务安装或升级配置，网页仍以普通用户运行并保留NoNewPrivileges。助手只接受已枚举的原厂示教USB身份，通过本机Unix socket核验调用者后生成固定左右映射；标定和姿态按操作者确认的物理左右臂复用，不与旧USB插口绑定。

保留所有现场数据、模型、标定、姿态和原始轨迹。软件测试只证明对应软件边界；真实示教手感、回放与断线停止由操作者现场验收。

有线位置流的真实速度能力、限幅和时序见[跟随时序与驱动合同](wired-follow-timing.md)。
