# 当前工程 FAQ

按当前单机代码定位，历史结论由 Git 和 `.ai/memory/` 追溯。不要将已删除的双机组件或旧课程作为现行实现。

## 是否区分采集端和训练端？

不区分。示教、采集、数据管理、训练和模型运行都在示教机；整机只运行原厂ROS驱动。

- files: src/xr_lerobot/configuration.py、app.py；docs/architecture.md。

## 安装是否需要另一套Python或用户安装gh？

用户通过公开Release的install.sh安装进官方H1环境，不升级官方torch/torchvision/lerobot。用户端不需要gh。预发行版必须用对应tag的完整下载URL并传--tag；latest只包含正式发布。

- files: install.sh、tools/{setup,install_ml,service}.py；DEPLOY.md、docs/releases.md。

## 网页如何绑定左右USB？

工作台顶部引导拔两侧、只插左臂、再插右臂；不按tty编号或重复序列号猜左右。root拥有的受限socket助手随标准服务安装，网页保持普通用户权限。

- files: frontend/src/LeaderUsbBinding.vue；leader/serial_binding.py；tools/{map_leader_serial,leader_usb_helper,install_usb_mapping}.py。

## 换USB口为什么不应让姿态和标定失效？

操作者确认的物理左右臂是复用依据；旧USB路径仅作记录。原厂有线镜像按固定原厂MDH结构自动推导，不依赖人工标定；旧逻辑模式仍校验其标定。回零运行仍校验当次预览和连接。

- files: src/xr_lerobot/leader/{reader,calibration,homing}.py；capture_pose.py；handheld_capture.py。

## 快速摆动不同步先看哪里？

原厂位置流只接收每侧7轴位置，无速度前馈；步差比较上一成功发送目标而非实测角。看请求角、发布角、实测反馈、输入年龄、限幅和发布间隔；软件测试不证明实机手感。

- files: tools/ros/{wired_position,teleop_ros_worker}.py；src/xr_lerobot/{follow_sender,wired_teleop}.py；docs/wired-follow-timing.md。

## 训练设备与历史数据合同怎么处理？

auto/cpu/cuda只选择训练设备。旧数据和模型保留原engine、维度及关节/角度合同，不能靠重命名标签转换；检查任务日志、数据集和依赖资源后再处理错误。

- files: tools/{ml_runtime,ml_worker,smolvla_worker}.py；src/xr_lerobot/{training,official_contract,official_training}.py；docs/training.md。

## 标定和夹爪相关功能在哪？

按键、夹爪在示教工作台维护；关节适配和J7来源在leader模块。单侧保存应合并另一侧配置，关节映射更新应保留grippers。故障、停止和反馈保护不得被普通配置修改绕过。

- files: frontend/src/{LeaderPage,HandheldButtonCalibration,GripperCalibration}.vue；src/xr_lerobot/leader_api.py、leader/{calibration,mapping,handheld,capture_hold}.py。

## 文档与打包入口是什么？

用户入口README和docs/README；开发路由code-map。Release Action按tag触发、白名单打包，排除var、本机配置、环境、密钥和产物；安装包自带release.json版本回执。

- files: .github/workflows/release.yml；tools/build_release.py；tests/{test_workstation_install,test_release_install_script}.py；docs/releases.md。

## 升级能否复用原目录，服务安装失败先查什么？

install.sh复用原路径并保存旧代码和环境快照；WorkingDirectory是单值路径，不能套用ExecStart的外层引号。生成unit须真实用户级systemd校验，日志与健康检查核对实际源码和解释器，不能只看工作区或mock。

- files: tools/{install_release,service}.py；tests/test_install_transaction.py、test_workstation_install.py。

## vendor源码是否都能忽略，如何保证干净安装可用？

固定原厂协议源码vendor/xr_arm_reference参与目标机编译，必须跟踪并校验；可重建的上游依赖不等于这份源码。发布用干净检出构建，再解包验证API和native，避免工作区现成环境掩盖缺文件。

- files: tools/build_release.py；src/xr_lerobot/leader/native.py；tests/test_workstation_install.py。
