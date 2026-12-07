# XR H1 示教与训练

示教机上的网页、有线示教和训练。先装好官方 H1 环境，再把本包装进同一个 Python。不新建第二套环境，也不升级官方的 `torch`、`torchvision`、`lerobot`。

## 安装

官方环境在 `~/.venvs/h1-lerobot`，用 `source ~/h1_env.sh` 进入。版本是 torch 2.8、torchvision 0.23、lerobot 0.6.1。

```sh
curl -fsSL https://github.com/xr-esp-private/xr-h1-lerobot/releases/latest/download/install.sh | bash
```

这条命令安装 GitHub 上的最新标签，解到 `~/xr-h1-lerobot`，并启动用户服务。网页端口是 8092。

指定标签：

```sh
curl -fsSL https://github.com/xr-esp-private/xr-h1-lerobot/releases/latest/download/install.sh | bash -s -- --tag v1.2.3
```

只安装、不写 systemd、不启动时，在命令末尾加 `--no-service`。示教机需要有 `g++`，安装过程会编译示教臂协议库。

手动步骤和沿用旧配置见 [DEPLOY.md](DEPLOY.md)。

## 安装包里有什么

发布包是源码，加上 Actions 里已经构建好的网页。里面没有电机驱动的成品二进制。

示教臂协议随源码发布：

- `vendor/xr_arm_reference`：达妙电机协议和关节标定的 C++ 源码
- `tools/native/leader_core.cpp`：给 Python 调用的桥

`install.sh` 在示教机上用 `g++` 编译出 `var/native/leader-<哈希>.so`。压缩包排除了 `var/`，仓库里也没有预编译的 `tools/native/leader.so`。

整机上的 ROS 电机驱动不在这个包里，仍由原厂环境提供。有线示教连接固定地址 `10.42.0.2:7447`。

## 运行

解释器是 `~/.venvs/h1-lerobot/bin/python`。服务是用户级 systemd 单元 `xr-lerobot`。训练在这台示教机上跑，当前页面训练是 ACT 和 SmolVLA。

```sh
journalctl --user -u xr-lerobot
```

训练日志在 `var/jobs/<id>/output.log`，数据在 `var/`。`config/local.json` 不进 Git，也不进安装包。

## 架构与使用

这是单机平台，采集和训练不区分部署角色，整机无需安装本项目。

- [架构与模块边界](docs/architecture.md)
- [配置与旧配置迁移](docs/configuration.md)
- [有线示教采集](docs/handheld-capture-guide.md)
