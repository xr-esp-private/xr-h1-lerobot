# 左右 USB 绑定

`tools/map_leader_serial.py` 只依赖 Linux 的 Python 3 标准库，可以单独复制运行，不需要网页、ROS 或 LeRobot 环境。它不打开串口、不发送查询或电机控制、不重启服务。

## 推荐：在示教工作台顶部操作

示教工作台最上方的“左右 USB 绑定”按拔两侧、插左臂、再插右臂引导操作。勾选已结束任务且双臂承托后点击开始，网页断开原有两侧读取连接；每一步检查通过才能继续。完成时自动备份并更新规则、核对别名、刷新左右连接选项，不自动连接或使能。动作姿态和标定保持不变。

USB 绑定助手随主安装和升级自动配置，无需单独运行脚本。正常执行 `install.sh` 时，`tools/service.py install` 会先安装或更新助手，再配置网页服务；按安装提示输入本机 sudo 密码即可。使用 `--no-service` 时暂不配置任何服务，之后执行标准服务安装会一起完成。

已有安装只需完成正常服务升级 `python3 tools/service.py install`，不需要另行初始化 USB 功能。助手安装只启用或更新受限服务，不改现有 USB 规则。刷新网页后即可全部通过网页操作。

网页服务继续以普通用户运行并保留 `NoNewPrivileges=true`。助手代码复制到 root 拥有的 `/usr/local/lib/xr-leader-usb/`，由 `xr-leader-usb.socket` 和 `xr-leader-usb@.service` 按需启动；本机 Unix socket 只允许指定用户连接，并核验对端 UID。助手只接受两个已枚举的原厂示教 USB 身份，自行生成固定左右规则，不接受网页传来的规则文本、文件路径或任意命令。修改助手代码后随标准服务升级更新 root 拥有的副本。

## 也可独立运行终端向导

在示教机终端执行：

在项目安装目录执行：

```bash
sudo python3 tools/map_leader_serial.py
```

也可以单独复制 `tools/map_leader_serial.py` 使用。不带参数默认进入交互向导：

1. 先停止示教/采集并承托双臂。拔掉两臂 USB，按回车，工具检查是否已拔干净；Hub 可以保留。
2. 只插左臂，按回车，工具自动识别并记住左臂位置。没有设备或插入多个时会要求重试。
3. 保持左臂连接，再插右臂，按回车，工具自动识别新增设备。左臂消失或出现多余设备时不会安装。
4. 工具自动备份旧规则、替换左右映射、重载并仅对这两个串口刷新 udev，核对两个别名正确后才显示成功。刷新网页串口列表即可。

不需要知道 `ttyACM0/1`、序列号或 USB 路径。向导只识别现场原厂 `2e88:4603` 适配器，其他设备不会被当作示教臂。两侧序列号重复、串口编号改变也按插入阶段和 USB 位置识别。向导过程中不要交换左右线材或移动 Hub；Ctrl+C 可退出，完成两侧识别前不写规则。

## 原厂映射方式

现场原厂 `~/robot_ws/tools/usbcan.rules` 使用 `KERNELS` 匹配 USB 拓扑位置，生成 `ttyMasterCANL/R` 别名。2026-12-07 检查示教机发现，`/etc/udev/rules.d/usbcan.rules` 指定 `3-9.1:1.0` 为左、`3-9.2:1.0` 为右；另外 `20-x1robot.rules` 也定义同名别名。这些是固定位置规则，不自动识别物理左右。

两个适配器报告相同序列号，不能仅凭序列号区分。工具沿用原厂 USB 位置映射，加上 VID/PID 检查，权限限制为 `dialout` 组可读写。换电脑接口、换 Hub 子口或交换两条线后应重新确认左右。端口过流、Hub 未枚举时，映射不能恢复设备。

## 高级用法：手动指定或只读检查

先停止示教/采集，承托双臂，再进行插拔。查看设备：

```bash
python3 tools/map_leader_serial.py --list
```

通过线材标识或只插一侧分别查看列表，确定物理左右；不要默认 `ttyACM0` 就是左臂。以下命令中的左右设备仅为示例，必须替换为确认后的设备。

```bash
# 默认仅预览，不写系统
python3 tools/map_leader_serial.py --left /dev/ttyACM0 --right /dev/ttyACM1
# 可选：只导出规则
python3 tools/map_leader_serial.py --left /dev/ttyACM0 --right /dev/ttyACM1 --output leader.rules
# 安装并重载规则；不触发当前设备、不自动重连网页
sudo python3 tools/map_leader_serial.py --left /dev/ttyACM0 --right /dev/ttyACM1 --install
```

如果提示已有旧规则，先检查列出的文件。确认要替换后，在安装命令末尾加 `--replace-existing`：工具会在原目录生成时间戳 `.bak`，仅移除其他 `.rules` 文件中定义 `ttyMasterCANL/R` 的有效行，保留整机 CAN、升降等其他映射。工具自己的规则也会备份后更新。不要并发运行安装。

如果旧映射采用反斜杠续行，工具会在任何写入前拒绝替换，需人工处理该完整规则，避免破坏其后其他设备的映射。

停止活动任务、承托双臂后重新插拔 USB，让新规则生效，然后检查：

```bash
ls -l /dev/ttyMasterCANL /dev/ttyMasterCANR
readlink -f /dev/ttyMasterCANL
readlink -f /dev/ttyMasterCANR
```

网页刷新串口列表后会优先采用左右别名。此操作不改关节、零位或夹爪标定。若需回退，把本次 `.bak` 恢复到原文件名，删除本次新建的 `99-xr-leader-serial.rules`（如原本存在则恢复其备份），再执行 `sudo udevadm control --reload-rules` 并按上述条件重新插拔。

标定和已保存姿态按操作者确认的实体左右臂复用，旧 USB 路径只是采集记录。换口后正确绑定左右，不需要因为 USB 路径变化重做标定；单侧调姿生成镜像轨迹时同样如此。原厂有线模式按固定原厂左右臂结构自动推导镜像，无需人工零位/方向适配；旧逻辑坐标模式仍使用其原有标定。
