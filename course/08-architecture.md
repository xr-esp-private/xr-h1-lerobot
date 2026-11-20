# 第 8 章：架构与核心代码走读

> **本章目标**：读完能画出平台的数据流图，说清"一个请求从网页到落盘"经过了哪些模块，并能自己跑通测试。
> **涉及文件**：`src/xr_lerobot/`（全目录）、`tests/`

## 目录地图

```text
src/xr_lerobot/
├── core.py          # Platform 组合根：SQLite、任务表、launch/stops、identity、free_check
├── app.py           # FastAPI 组合根：路由注册、鉴权、异常映射（ValueError→409 等）
├── cli.py           # init / serve / diagnose / wait 四个子命令
├── collector.py     # 观测采集循环 record()（第4章）
├── transfers.py     # 传输：接收端轮询、领取、120s 租约、分块校验
├── receiving.py     # 接收端落盘与续传
├── training.py      # 通用 worker 启动器（训练/样例/推理共用，第6章）
├── job_management.py# 任务生命周期：取消/重试/删除/清日志
├── dataset_management.py # 回收站、删除检查、永久删除墓碑
├── model_management.py   # 模型包 STAGED/安装/回滚
├── action_adapter.py     # 14 轴逻辑关节契约（第5/7章）
├── follow_driver.py      # Driver1 连续流驱动：SystemDriver（真机）/ FakeDriver（演练）
├── follow_execution.py   # 跟随与策略执行编排
├── leader_api.py         # 示教臂串口/标定/读数接口
├── discovery.py          # mDNS 广播与探测
├── camera_feed.py / camera_stream.py  # 相机缓存与 MJPEG
└── …（voice、handheld、teleop_link、ros_transport、work_trajectory 等）
frontend/src/         # Vue 3 单页工作台（App.vue 页签容器 + 各 Panel 组件）
config/               # trainer.json / collector.json 角色模板、locks/ 依赖快照、标定语义表
tools/                # acceptance*.py 验收脚本、install_ml.py、ros/ worker
tests/                # pytest 套件
var/                  # 运行时数据（db/ 数据集/ jobs/）——不入 Git
```

## 组合根：core.Platform 与 app 组装

一切从 `Platform` 开始（`src/xr_lerobot/core.py:157` 起的关键职责，签名节选）：

```python
class Platform:
    def identity(self): ...
    def free_check(self, extra=0): ...
    def new_job(self, kind, spec, key=None): ...
    def update_job(self, jid, **fields): ...
    def launch(self, job, fn): ...
```

`app.py` 在 lifespan 里组装平台并把子模块的路由挂上来（`src/xr_lerobot/app.py:187-198`）：

```python
from .leader_api import register as register_leader
register_leader(app, p, trainer)
from .follow_api import register as register_follow
register_follow(app, p, collector, trainer)
from .follow_execution_api import register as register_execution
register_execution(app,p,collector,trainer)
from .handheld_capture import register as register_handheld_capture
register_handheld_capture(app,p,trainer)
from .teleop_link import register as register_teleop_link
register_teleop_link(app,p,collector,trainer)
from .exporting import register as register_exports
register_exports(app,p,trainer)
```

每个子模块暴露一个 `register(app, p, guard)`，`guard` 是第 1 章见过的角色闸门（`admin/collector/trainer`）——**路由注册与权限声明在同一家**，不会出现"路由在某文件、权限在另一文件"的漂移。

异常映射也是全局的（`app.py:143-149`）：`ValueError` → 409、`FileNotFoundError` → 404（"文件或数据不存在"），业务代码只管抛语义错误。

## 任务系统：一切皆 job

采集、训练、传输、推理、跟随……所有后台工作都是 `job` 表里的一行 + `var/jobs/<id>/` 目录 + 一个 `threading.Event` 停止位（`p.stops[jid]`）：

```text
POST /api/v1/collections
  └─ p.new_job("collection", spec)         # 幂等键去重
      └─ p.launch(job, record)             # 线程启动
          ├─ update_job(state=RECORDING)   # 状态机推进
          ├─ p.stops[jid].wait(period)     # 每周期检查停止位
          └─ update_job(state=SUCCEEDED)   # 或 FAILED/CANCELLED
```

worker 进程型任务（训练等）走 `training.worker()`：Popen + 进程组信号（第 6 章）。**网页 3 秒轮询一次 `/api/v1/jobs`**（`App.vue:418` 的 `setInterval(()=>{void refresh()},3000)`），任务卡片与徽标全部由这张表驱动。

## 驱动层：真机与演练同一接口

`follow_driver.py` 把"驱动整机"抽象成两个可互换的实现：

```python
class SystemDriver:
    def begin(self,sid,positions,velocity,ttl_ms,dynamic=False):return self.call('stream_begin',id=sid,positions=positions,velocity=velocity,ttl_ms=ttl_ms,dynamic=dynamic)
    def update(self,sid,seq,positions,velocities=None,gripper=None): ...
    def finish(self,sid):return self.call('stream_finish',id=sid)

class FakeDriver:
    ...  # 同一 begin/update/finish 签名，但不碰任何硬件
```

`sid` 会话 + 序号 + `ttl_ms` 看门狗：示教跟随与 SmolVLA 策略输出共用这条持久会话通道（第 7 章的"软件演练"就是把 `SystemDriver` 换成 `FakeDriver`）。这就是"演练即彩排"的代码基础。

## 端到端数据流

```text
             mDNS 发现/配对(8094 TLS)                传输(领取/租约/分块)
  H1 整机 ──────────────────────────── PC 训练端 ───────────────────────▶ H1
  collector                              trainer
  ├─ camera_feed 缓存                    ├─ leader_api 示教臂串口
  ├─ collector.record() 采集             ├─ follow_driver(示教/策略共用)
  ├─ var/datasets/<id>/observations.jsonl├─ training.worker() → checkpoints/
  └─ model_management 安装/回滚          └─ var/jobs/<id>/output.log
```

单机上则是：FastAPI(8092/8094) → Platform(SQLite + jobs) → 各领域模块 → var/ 落盘，前端单页轮询 + SSE。

## 验证：测试与验收脚本

```bash
.venv-agent/bin/python -m pytest tests -q          # 平台单元/集成测试（不导入 Torch）
cd frontend && npm ci && npm run build             # 前端构建
```

`tools/acceptance*.py` 系列访问**真实设备**并保留证据（采集/训练/韧性/任务/VLA 各一份），`verify_deployment.py` 校验部署一致性。注意其中两个脚本的副作用（README 原文口径）：`acceptance_resilience.py` 会停止并启动**新平台 PC 服务**（不碰机器人控制服务）；`acceptance_jobs.py` 会启动并取消长训练验证任务。

## 动手试试

1. 跑一遍 `pytest tests -q`，找出你最想改的模块对应的测试文件。
2. 给 `/api/v1/health` 旁边加一个只读的 `GET /api/v1/ping`（返回 `{"pong": true}`）：在 `app.py` 仿照 `health` 注册，重启服务后 curl 验证。体会"路由+权限+异常映射"三件套。
3. 阅读 `follow_driver.py` 的 `FakeDriver._tick()`，回答：演练模式下 update 的位置序列是如何被模拟消费的？

## 小结

- 两个组合根：`core.Platform`（状态与任务）+ `app.py`（路由与权限）；子模块一律 `register(app, p, guard)`。
- 一切后台工作皆 job：同一张表、同一个停止位、同一种日志/检查点布局。
- 驱动抽象让"真机"与"演练"可互换，安全演练不是另外一条代码路径。
- 测试与验收分层：pytest 纯软件、acceptance 真机、两者都有证据留存。
