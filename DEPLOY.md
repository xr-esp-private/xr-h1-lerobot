# 示教机安装与升级

先完成官方 H1 环境：`source ~/h1_env.sh`。解释器为 `~/.venvs/h1-lerobot/bin/python`，保留官方 torch 2.8、torchvision 0.23、lerobot 0.6.1，不另建训练环境。

```sh
curl -fsSL https://github.com/xr-esp-private/xr-h1-lerobot/releases/latest/download/install.sh | bash
```

指定标签加 `--tag v1.2.3`，只安装不启动加 `--no-service`。安装包沿用 `xr-h1-lerobot-trainer.tar.gz` 资产名以保持下载地址稳定；产品已无部署角色区分。

解压后或从源码安装：

```sh
source ~/h1_env.sh
cd ~/xr-h1-lerobot
bash install.sh --local --no-service
python tools/service.py install
```

源码没有构建好的网页时，先执行 `python tools/setup.py --device auto`；发布包已包含网页，安装脚本使用 `--skip-ui`。本机需要 g++，安装会编译示教 USB 协议库。

服务为用户级 `xr-lerobot`，网页在 `http://<示教机地址>:8092`：

```sh
python tools/service.py status
journalctl --user -u xr-lerobot
```

配置从单机默认值生成，连接原厂有线网卡和 `10.42.0.2:7447`。实际网卡不是 enp2s0 时，在安装前设置配置，或用 `python tools/setup.py --interface <有线网卡> --skip-ui`。参数详见 [配置说明](docs/configuration.md)。新安装默认关闭实体执行，需在现场核对坐标绑定和14轴限位后配置。

升级前结束录制、训练和执行，并将示教臂稳固承托。保留旧目录及其中 `config/local.json`、`var/`，下载新版本到独立目录；将配置和状态复制到新目录后安装、切换用户服务。不要覆盖正在运行的目录或删除原始数据。旧配置在显式 setup/init 时迁移为单机配置，保留标定、姿态和限位；旧 collector 配置不会自动带入已开启的执行开关。

服务重启后 USB 需重新以只查询方式连接。不要以服务健康或软件测试通过替代实机验收。整机原厂 ROS 驱动由官方环境提供，无需在整机安装本项目。

工作台顶部提供先左后右插入的 USB 绑定向导。主安装和升级调用 `tools/service.py install` 时，会一并安装或更新受限系统助手；按安装提示输入本机 sudo 密码即可，无需额外初始化步骤。`--no-service` 会推迟所有服务配置，之后执行标准的 `python tools/service.py install` 时一起完成。网页服务仍以普通用户运行，助手安装不会更改当前映射。详见 [串口绑定说明](docs/leader-serial-mapping.md)。

发布由标签触发 GitHub Actions，`tools/build_release.py` 按白名单打包源码、已构建网页、运行 worker、协议源码、必要配置及语音资源；排除数据、环境、旧部署工具和历史材料。产物 `release.json` 记录标签和提交号。
