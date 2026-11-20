# 第 2 章：部署形态与服务管理

> **本章目标**：读完能看懂两台参考设备的真实部署形态（systemd + 内容寻址版本目录），会用 `journalctl` 与 health 接口判断服务是否健康。
> **涉及文件**：`src/xr_lerobot/cli.py`、`config/locks/`、`docs/new-device.md`

## 服务是怎么跑起来的

平台自带一个极小的 CLI（`src/xr_lerobot/cli.py:39-58`），只有四个子命令，systemd 单元里用的就是 `serve`：

```python
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("init", "serve", "diagnose", "wait"))
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--role", choices=("trainer", "collector"))
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if (root / "config/leader-joint-semantics.json").is_file():
        os.environ["XR_LEROBOT_ROOT"] = str(root)
    if args.command == "init":
        target = root / "config/local.json"
        if not target.exists():
            if not args.role:
                parser.error("init requires --role")
            atomic_json(target, json.loads((root / f"config/{args.role}.json").read_text()))
```

- `init --role trainer|collector`：把角色模板复制成本机 `config/local.json`（已存在则不动）；
- `serve --root <目录>`：起 FastAPI 服务（8092 网页 + 8094 设备通道），systemd 拉起的就是它；
- `diagnose`：探测 ML 环境（自动 CPU/GPU 选择），结果写入 `var/ml-status.json`；
- `wait`：等 8094 health 就绪，部署脚本用它做就绪判断。

两把环境钥匙：`.venv-agent`（平台，不装 Torch）与 `.venv-lerobot`（ML，独立装 torch/训练栈）。精确依赖快照在 `config/locks/`，分 trainer/collector 两套，**不能跨架构混装**（PC x86_64 与 H1 ARM64）。

## 看效果：两台真实设备的服务状态

H1（192.168.1.100）是**系统级**服务，主进程 + 相机 worker + ROS 遥操作 worker 三个进程同组运行：

```text
$ ssh wlab@192.168.1.100
$ systemctl status xr-lerobot --no-pager -n 0
● xr-lerobot.service - XR H1 LeRobot platform
     Loaded: loaded (/etc/systemd/system/xr-lerobot.service; enabled; preset: enabled)
     Active: active (running) since Tue 2026-11-17 11:17:25 UTC; 3h 44min ago
   Main PID: 140668 (python)
      Tasks: 62 (limit: 9479)
     Memory: 147.6M (peak: 417.9M)
     CGroup: /system.slice/xr-lerobot.service
             ├─140668 ….venv-agent/bin/xr-lerobot serve --root …/current/app
             ├─140748 /usr/bin/python3 …/app/tools/ros/camera_worker.py --fd 10
             └─140916 /usr/bin/python3 …/app/tools/ros/teleop_ros_worker.py --fd 20
                       --role collector --device-id 866dd6ca-0ff9-…
```

PC（192.168.1.5）是**用户级**服务（`systemctl --user`），注意命令多一个 `--user`：

```text
$ ssh wlab@192.168.1.5
$ systemctl --user status xr-lerobot --no-pager -n 0
● xr-lerobot.service - XR H1 LeRobot platform
     Loaded: loaded (/home/wlab/.config/systemd/user/xr-lerobot.service; enabled; preset: enabled)
     Active: active (running) since Wed 2026-11-18 10:53:54 CST; 3h 24min ago
   Main PID: 9541 (python)
     CGroup: /user.slice/user-1000.slice/user@1000.service/app.slice/xr-lerobot.service
             ├─9541 ….venv-agent/bin/xr-lerobot serve --root …/current/app
             └─9606 /usr/bin/python3 …/app/tools/ros/teleop_ros_worker.py --fd 23
                       --role trainer --device-id a5c57929-b079-…
```

两个细节值得注意：

1. **可执行路径里有内容寻址的版本号**：真实进程跑在 `/home/wlab/.local/share/xr-lerobot/versions/<build-id>/…` 下，`current` 是指向当前版本的符号链接。这样升级/回滚就是切换链接，服务回滚不碰数据。
2. **worker 用 `--fd` 传 socket**：ROS worker 由主进程 fork 并直接继承文件描述符，权限与配置由主进程统一管理。

服务日志（真实输出，两个监听端口就绪才算起成功）：

```text
$ journalctl -u xr-lerobot --no-pager -n 8 -o short-iso
2026-11-17T11:17:25+00:00 systemd[1]: Started xr-lerobot.service - XR H1 LeRobot platform.
2026-11-17T11:17:29+00:00 xr-lerobot[140668]: INFO:     Started server process [140668]
2026-11-17T11:17:29+00:00 xr-lerobot[140668]: INFO:     Uvicorn running on http://0.0.0.0:8092 (Press CTRL+C to quit)
2026-11-17T11:17:29+00:00 xr-lerobot[140668]: INFO:     Uvicorn running on https://0.0.0.0:8094 (Press CTRL+C to quit)
```

最轻量的健康检查是 health 接口（真实返回，来自 1.5）：

```bash
curl http://192.168.1.5:8092/api/v1/health
```

```json
{
  "ok": true,
  "name": "H1 PC 训练端",
  "role": "trainer",
  "release_version": "0.1.1-rc.1",
  "build_id": "5c6a5a0f756f9270b7ac5cabb7c6abedda4c85604783e43a1adf4ea3f17bac6c",
  "discovery_error": null
}
```

`discovery_error: null` 说明 mDNS 自发现没有异常；若换网后对端找不到，先看这个字段。

## 关于统一入口 xrctl

项目 README 约定的运维入口是相邻 ROS 仓库的 `tools/xrctl`（`xrctl lerobot status|apply|restart|diagnose all`、`bootstrap all` 等）。注意两点：

- `xrctl` 是 ROS 仓库的工具，需要所在机器的 ROS 仓库里带有 `xr_lerobot_deploy` 模块。本课程两台参考设备上该模块不在 `xr-h1-project/tools/` 中，直接运行会报 `ModuleNotFoundError`——此时退回用 `systemctl` + `journalctl` 管理即可，效果等价。
- 重启平台服务**不会**重启机器人原控制服务；反向同理。这是刻意的安全隔离。

## 动手试试

1. 在你自己的训练端上执行 `journalctl --user -u xr-lerobot -n 20`，找到 `Uvicorn running on http://0.0.0.0:8092` 与 `https://0.0.0.0:8094` 两行——两行都出现才算完全就绪。
2. `curl http://<训练端IP>:8092/api/v1/health | python3 -m json.tool`，核对 `role`、`build_id`、`discovery_error` 三个字段。
3. 在训练端网页侧栏底部点「诊断」页签，对比网页显示的 ML 设备与 `curl http://<训练端IP>:8092/api/v1/capabilities` 返回是否一致。

## 小结

- 四个子命令 `init / serve / diagnose / wait` 支撑全部生命周期；部署只同步独立 sibling 目录，排除凭据/数据/环境。
- H1 系统级服务、PC 用户级服务；进程树里能同时看到相机与 ROS worker。
- 版本目录按 build-id 内容寻址，`current` 链接切换实现升级/回滚。
- health 接口是最快的"它还活着吗"探测点，`discovery_error` 是网络问题的第一线索。
