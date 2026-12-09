# 单机配置

默认值见 `config/default.json`，设备覆盖配置为 `config/local.json`，不提交Git。运行时归一化旧配置；显式setup/init才写回迁移结果。

下表同时列出默认配置和运行入口的回退值。运行入口不会因为换USB口改写关节标定；USB绑定、关节标定与作业姿态是独立记录。

| 配置 | 默认值 | 含义 |
| --- | --- | --- |
| name / port | H1 示教与训练 / 8092 | 网页名称与HTTP端口 |
| bind_host | 0.0.0.0 | 网页监听地址 |
| host | 自动检测 | 网页显示的本机IPv4，不决定角色 |
| min_free_bytes | 2147483648 | 数据和训练的磁盘保留量 |
| ml_device | auto | auto / cpu / cuda，与采集能力无关 |
| leader_layout | 安装时写入 vendor-handheld-v1 | 原厂六电机加手持ADC输入 |
| ros_teleop_enabled | true | 是否启动本机ROS通信worker |
| ros_direct_interface | auto | 自动选择可达的物理有线网卡；也可手动填写网卡名 |
| ros_direct_local_ip | 10.42.0.1 | 多地址时优先选择提示；自动模式使用网卡实际同网段地址 |
| ros_direct_robot_ip | 10.42.0.2 | 原厂Zenoh整机地址，端口7447 |
| ros_direct_device_id | wired-h1 | 固定连接对象ID |
| allow_hardware_execution | true | 工作站默认开放真机执行入口，仍须操作者手动启动；显式 false 保留 |

本机不校验关节软限位，也不保存任何限位表：位置流按原厂关节顺序直接发布，越界由原厂驱动自身保护。旧配置中的 `ros_direct_joint_limits`（手工限位）、`ros_direct_calibration_sha256`（本项目自造的“坐标绑定哈希”）已废弃，归一化时移除；从整机 `/robot_description` 读取限位的做法也已撤除。

ROS域固定0，RMW固定rmw_zenoh_cpp，不再设置CycloneDDS XML或静态配对peer。USB设备、按键/夹爪标定、作业姿态和轨迹继续由 `var/` 中的既有记录管理，不复制到默认模板。

网页USB向导和系统助手随标准服务安装配置，不增加部署角色或另一套配置文件。需要换口时通过 [左右USB绑定](leader-serial-mapping.md) 重新确认物理左右；系统助手未就绪时走标准服务安装流程。

旧配置的role、peer_port、console_url、discovery_interface、ros_teleop_domain、ros_direct_wired、camera_ros_feed及旧网关准备路径在迁移中移除。有线是唯一硬件路径，无需开关选择。旧collector配置迁移时强制关闭实体执行，避免误把旧整机安装变成控制端。

`H1_LEROBOT_VENV`可覆盖官方环境目录。`XR_ML_DEVICE`可覆盖单次worker训练设备选择。不要通过安装旧锁文件、vendor/lerobot或另一套venv改变运行环境。
