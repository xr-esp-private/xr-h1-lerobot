# 示教机部署

官方环境装好之后，一条命令安装本包。它进入 `~/.venvs/h1-lerobot`，不新建第二套环境，也不安装、不升级 `torch`、`torchvision`、`lerobot`。

```sh
curl -fsSL https://github.com/xr-esp-private/xr-h1-lerobot/releases/latest/download/install.sh | bash
```

不写标签时安装最新发布。指定标签：

```sh
curl -fsSL https://github.com/xr-esp-private/xr-h1-lerobot/releases/latest/download/install.sh | bash -s -- --tag v1.2.3
```

打上标签并推到 GitHub 后，Actions 会发布 `install.sh` 和 `xr-h1-lerobot-trainer.tar.gz`。

官方环境需要先在这台机器上存在。检查：

```sh
source ~/h1_env.sh
python -c 'import importlib.metadata as m; print(m.version("torch"), m.version("torchvision"), m.version("lerobot"))'
```

应看到 `2.8.0+cpu`（或 `2.8.0+cu128`）、`0.23.0` 开头的 torchvision，以及 `0.6.1`。没有这个环境时，先跑官方的 `setup_arm_env.sh`，不要自己创建 `.venv-lerobot`。

## 安装

在示教机上，把压缩包放到家目录后：

```sh
cd ~
tar -xzf xr-h1-lerobot-trainer.tar.gz
cd ~/xr-h1-lerobot
```

如果要沿用这次拆下来的网页配置和数据：

```sh
cp ~/xr-lerobot-kept/local.json ~/xr-h1-lerobot/config/local.json
rm -rf ~/xr-h1-lerobot/var
mv ~/xr-lerobot-kept/state ~/xr-h1-lerobot/var
```

不复制的话，安装会按训练端模板生成一份新的 `config/local.json`，有线地址和原来的设备身份不会自动回来。

然后安装本包并启动：

```sh
source ~/h1_env.sh
cd ~/xr-h1-lerobot
python tools/setup.py --role trainer --device auto --skip-ui
python -c 'import importlib.metadata as m; print(m.version("torch"), m.version("torchvision"), m.version("lerobot"))'
python tools/service.py install
```

`setup.py` 会把网页依赖补进官方环境，再用 `--no-deps -e .` 登记这个目录。装完再看一次版本，三个官方包应与安装前相同。`service.py install` 会写用户服务并启动。网页在 `http://<示教机>:8092`。

服务刚启动时示教臂的 USB 是断开的。在页面上重新连接，保持只查询，不要在这一步发关节目标。

## 环境不对时

- `未找到官方环境`：`~/h1_env.sh` 没装好，或 `~/.venvs/h1-lerobot/bin/python` 不存在。
- `pip check` 报 torch 或 lerobot 冲突：不要改约束去升级它们，把报错留下来。
- 版本从 `2.8.0+cpu` 变成别的：安装没有守住官方包，先停服务，不要继续训练。
- 不要执行 `pip install -r config/locks/*-ml.txt`，那些锁文件会把旧的 `vendor/lerobot` 装回来。
