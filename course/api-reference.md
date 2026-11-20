# API 接口参考

> 本附录面向二次开发者与集成方。**所有示例均为真实调用与真实返回**，采集时间 2026-11-18，来源即课程两台参考设备（训练端 `192.168.1.5`、采集端 `192.168.1.100`）。会变更设备状态的写接口只给契约不给示例返回，理由见文末说明。

## 鉴权模型

| 入口 | 端口 | 鉴权 | 用途 |
| --- | --- | --- | --- |
| 局域网 HTTP | 8092 | 无需令牌，视为本机 admin | 人：网页 + 本课程全部示例 |
| 设备通道 HTTPS | 8094 | TLS 证书指纹 + 配对令牌（`Authorization: Bearer`） | 设备间：心跳、传输、跟随流 |

实现见 `src/xr_lerobot/app.py:151-165`：HTTP 且端口为 8092 → `{"role":"admin"}`；否则比对已配对 peer 的 `incoming_token`。角色闸门 `admin / collector / trainer` 决定每个端点的可见性（`app.py:167-185`）。

## HTTP 接口（只读，全部实测）

### `GET /api/v1/identity` — 设备身份

```bash
curl http://192.168.1.5:8092/api/v1/identity
```

```json
{
  "device_id": "a5c57929-b079-435f-b8fe-ee5ebd1f1ffb",
  "name": "H1 PC 训练端",
  "role": "trainer",
  "protocol": 1,
  "capabilities": ["trainer", "leader"],
  "version": "0.1.0",
  "url": "http://192.168.1.5:8092",
  "peer_url": "https://192.168.1.5:8094",
  "fingerprint": "ceb8776c5d702f694cfddfa37fdfd54b51d8b4238c32aa3d1fca04fcc495230f",
  "host_source": "autodetected"
}
```

`fingerprint` 是本机 TLS 证书指纹，配对时对端核对的就是它。

### `GET /api/v1/health` — 健康与版本（采集端实测）

```bash
curl http://192.168.1.100:8092/api/v1/health
```

```json
{
  "ok": true,
  "device_id": "866dd6ca-0ff9-4d0d-9fd8-7837f23b3a96",
  "name": "H1 双臂采集端",
  "role": "collector",
  "release_version": "0.1.1-rc.1",
  "build_id": "1382ff3e04861d322fd4aeb5e8c3e526134b8086fd31485557196c94705fcc6f",
  "service_instance": "a7dcfc4d67df12afa4070e7b6ba5b682",
  "discovery_error": null
}
```

### `GET /api/v1/capabilities` — 运行能力

训练端实测：`capabilities: ["trainer","leader"]`，并带 `ros_teleop` 通道状态（`ready: true`、`domain_id: 81`、`frequency_hz: 50`、`interface: enp2s0`）。采集端另带相机环境字段。部署排查先看这里。

### `GET /api/v1/datasets` — 数据集清单（采集端实测，节选）

```bash
curl http://192.168.1.100:8092/api/v1/datasets
```

```json
{
  "schema": "xr.episode/v1",
  "episode_id": "0c6e821e8cba44fe8df0e484fb18da85",
  "kind": "dataset",
  "state": "SEALED",
  "category": "trainable",
  "source_kind": "h1-follow",
  "provenance": "real H1 leader accepted actions",
  "task": "黑色色块分拣实验",
  "samples": 112,
  "fps": 5.0,
  "cameras": ["head", "left"],
  "joint_names": ["left_joint_1", "…", "right_joint_7"],
  "calibration_version": "52a5806e58447209d7508d3e3b17af0d89b9e29eee6f437903429276f5adf068",
  "quality": { "valid_fraction": 1.0, "alignment_bound_max_s": 0.02, "…": "…" }
}
```

参考机实测分布：36 条全部 `source_kind: h1-follow`（双臂跟随录制），35 条 `trainable`、1 条 `quarantined`。仅观测记录则 `category: observation-only`、`quality.timestamp_limitation: "… Never trainable."`。

### `GET /api/v1/observations` — 双臂实时状态（采集端实测，节选）

```bash
curl http://192.168.1.100:8092/api/v1/observations
```

```json
{
  "state": {
    "arms": { "age_seconds": 0.02,
      "arms": { "left": { "can": "can2",
        "gripper": { "adapter_id": "damiao-id8-v1", "opening": 0.968,
                     "mos_temperature_c": 40, "fresh": true, "…": "…" } } } }
  },
  "peripherals": { "…": "…" }
}
```

这是机器人控制台状态的平台侧镜像（`console_url` 指向本机 8088 控制台），14 轴 + 双夹爪。

### `GET /api/v1/devices` — 设备列表（采集端实测，节选）

```json
{ "name": "训练与示教", "role": "trainer", "url": "http://192.168.1.5:8092", "paired": true }
```

### `GET /api/v1/jobs` — 后台任务（训练端实测）

```json
{ "count": 3,
  "first": { "id": "71e14ce5d97a4ca1a95240bab6b5e783", "kind": "inference", "state": "SUCCEEDED" } }
```

### `GET /api/v1/jobs/{jid}/metrics` — 训练指标（训练端实测，节选）

```bash
curl http://192.168.1.5:8092/api/v1/jobs/a5fce2da476e4cd1855bacbb63433a77/metrics
```

```json
[
  { "step": 1, "loss": 0.7383829355239868, "step_s": 0.11498915799984388,
    "device": "cpu", "gpu_peak_bytes": null, "process_peak_rss_bytes": 736698368,
    "l1_loss": 0.7383829355239868 },
  { "step": 2, "loss": 0.5301805138587952, "step_s": 0.07312103599997499, "…": "…" }
]
```

### `GET /api/v1/jobs/{jid}/log` — 任务日志（训练端实测，首行节选）

```text
{"phase": "starting", "message": "正在启动 worker / 加载环境与数据", "at": "2026-11-18T02:54:43.833211+00:00"}
{"phase": "loading", "message": "正在准备训练环境与数据", "preset": "act-smoke"}
CUDA不可运行，自动使用CPU: CUDA不可用
```

### 流式端点

- `GET /api/v1/jobs/{jid}/log-stream`（SSE）：任务日志增量推送，网页日志弹窗的数据源；
- `GET /api/v1/events`（SSE）：任务/设备事件流；
- `GET /api/v1/cameras/{name}/stream.mjpeg`：相机 MJPEG 实时流（`left` / `right` / `head`）。

## 写接口契约（未实测，防误触）

以下接口会变更设备状态（录制、配对、传输、删除、重启服务），本课程**只列契约不贴示例返回**，避免任何真实设备被教程误触；字段与行为以 `src/xr_lerobot/app.py` 路由定义与 `tests/` 为准。

| 接口 | 语义 | 关键校验 |
| --- | --- | --- |
| `POST /api/v1/collections` | 开始仅观测录制 | 相机名 ∈ {left,right,head}；同时仅一条录制；支持 `X-Idempotency-Key` |
| `POST /api/v1/collections/{jid}/stop` / `discard` | 结束保存 / 废弃当前集 | 仅 RECORDING/QUEUED 状态可操作 |
| `POST /api/v1/pairing-code` | 生成 5 分钟单次配对码 | 仅 admin |
| `POST /api/v1/pairings/accept` | 对端凭码认领配对 | 码一次性；证书指纹核对 |
| `POST /api/v1/transfers` / `batch-pull` | 建立传输 / 批量拉取 | 接收端轮询领取，120s 租约 |
| `POST /api/v1/datasets/{did}/trash` / `restore` / `purge` | 回收站三步 | 活动任务/待续传/关联模型会阻止 |
| `POST /api/v1/jobs/{jid}/cancel` / `retry` / `delete` | 任务生命周期 | 仅已结束任务可删，运行中先取消 |
| `POST /api/v1/service/restart` | 受控重启本服务 | 须带 `X-XR-Service-Intent: restart` 且同源（`app.py:221-225`） |

错误语义全局统一：`ValueError` → **409**（冲突/校验失败，`detail` 为中文原因）、`FileNotFoundError` → **404**、未配对令牌 → **401**、角色不符 → **403**。

## 命令行（平台 CLI，实测 `--help`）

```text
$ xr-lerobot --help
usage: xr-lerobot [-h] [--root ROOT] [--role {trainer,collector}]
                  {init,serve,diagnose,wait}
```

| 命令 | 作用 |
| --- | --- |
| `xr-lerobot init --role trainer\|collector` | 角色模板 → `config/local.json`（已存在则跳过） |
| `xr-lerobot serve --root <dir>` | 启动服务（8092 + 8094），systemd 使用 |
| `xr-lerobot diagnose` | ML 环境探测（`XR_ML_DEVICE=auto\|cpu\|cuda`），写 `var/ml-status.json` |
| `xr-lerobot wait` | 等 8094 health 就绪，部署脚本用 |

## 配置项（`config/local.json`，由 init 生成）

采集端模板 `config/collector.json` 实际内容：

```json
{
  "role": "collector",
  "name": "H1 双臂采集端",
  "host": "192.168.5.47",
  "port": 8092,
  "console_url": "http://127.0.0.1:8088",
  "min_free_bytes": 2147483648,
  "peer_port": 8094,
  "allow_hardware_execution": false,
  "ml_device": "cpu",
  "ros_teleop_enabled": true,
  "ros_teleop_domain": 81
}
```

| 键 | 说明 |
| --- | --- |
| `role` / `name` | 角色与展示名（决定页签与能力） |
| `host` / `port` / `peer_port` | 网页地址与设备通道端口 |
| `console_url` | 机器人控制台地址（观测与相机帧的来源） |
| `min_free_bytes` | 磁盘预留阈值（默认 2GiB，`free_check` 用） |
| `allow_hardware_execution` | 是否允许真机执行（参考采集端为 `false`，网页勾选是二次确认） |
| `ml_device` / `ml_threads` | ML 设备选择（auto/cpu/cuda）与线程数 |
| `discovery_interface` | 多网卡时指定 mDNS/探测网卡 |
| `ros_teleop_enabled` / `ros_teleop_domain` | ROS 遥操作通道开关与 domain id |

## 示例：一轮只读巡检脚本

```bash
for dev in 192.168.1.5 192.168.1.100; do
  echo "== $dev =="
  curl -s "http://$dev:8092/api/v1/health" | python3 -c \
    "import json,sys;d=json.load(sys.stdin);print(d['role'],d['release_version'],'ok' if d['ok'] else 'DOWN','discovery:',d['discovery_error'])"
done
```

实测输出：

```text
== 192.168.1.5 ==
trainer 0.1.1-rc.1 ok discovery: None
== 192.168.1.100 ==
collector 0.1.1-rc.1 ok discovery: None
```

> 说明：写接口不贴示例返回是本课程的刻意选择——教程不该诱导读者对真机发状态变更请求。需要写接口的返回样例时，请阅读 `tests/` 中对应用例的断言，或在**自己的演练环境**里实验。
