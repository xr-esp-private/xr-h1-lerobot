# 第 6 章：数据传输与训练

> **本章目标**：读完能理解"H1 数据如何变成 PC 上的训练集"，会用训练表单的推荐参数，会读任务日志弹窗里的 loss 曲线。
> **涉及文件**：`src/xr_lerobot/training.py`、`src/xr_lerobot/transfers.py`、`frontend/src/App.vue`

## 传输：由接收端主导

传输页（训练端「传输任务」）把"从整机录制，到可以训练的数据"一条线管完：

![训练端传输任务页：从整机取回、生成训练集、进行中/需处理/已完成统计](screenshots/06-transfer-tasks.png)
*图 6-1：传输任务页当前为空（0 项）——历史传输已清理完毕。入口就两个：「从整机取回」（PC 主动拉取 H1 数据）与「生成训练集」（把已有示教录制整理成训练集）。*

方向设计值得注意：**当前网络由 PC 主动拉取**（README：网络由 PC 主动拉取；PC 未运行时 H1 保持等待）。H1 数据发送采用"接收端轮询、领取与 120 秒租约"，中断后自动重领已验证分块，原始文件在 H1 上始终保留。模型则反向：从 PC 主动发送 H1。

## 训练表单：推荐方案先行

「训练」页的表单会在选择数据后自动给出推荐方案：

![训练表单：已选 synthetic reach、ACT 示教训练、推荐方案卡片](screenshots/06-training-form.png)
*图 6-2：训练表单。选择 `synthetic reach` 后出现「推荐方案：批大小 1 · 训练步数 10000」，理由包括：数据集共 48 帧 / 3 个 episode、1 路相机（64×64）、未检测到独立 GPU 故按批大小 1 保守训练、10000 步 ≈ 208.3 遍全量样本。点「采用推荐值」一键填入。*

策略二选一：`ACT 示教训练` 或 `SmolVLA（语言＋视觉＋动作）`。训练设备自动选择：CUDA 可用用 GPU，否则 CPU（表单顶部实时显示当前设备）。

## 训练任务：worker 进程管理

训练任务由通用 worker 启动器托管（`src/xr_lerobot/training.py:11-32` 节选）：

```python
def worker(p, job, argv):
    folder = p.var / "jobs" / job["id"]
    folder.mkdir(exist_ok=True)
    atomic_json(folder / "request.json", {"spec": job["spec"], "argv": argv, "at": utc()})
    with (folder / "output.log").open("w") as log:
        ...
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "WANDB_MODE": "disabled", ...}
        env["XR_ML_DEVICE"]=os.environ.get("XR_ML_DEVICE",p.config.get("ml_device","auto"))
        ...
        proc = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, cwd=p.root, env=env, start_new_session=True)
        p.processes[job["id"]] = proc
        p.update_job(job["id"], state="RUNNING", pid=proc.pid)
```

- `XR_ML_DEVICE=auto|cpu|cuda` 环境变量决定 ML 设备（自动探测，可显式覆盖）；
- stdout/stderr 全部落到 `var/jobs/<id>/output.log`，网页日志弹窗通过 SSE 增量读取同一文件；
- 取消任务先 SIGTERM 进程组、10 秒不退再 SIGKILL；服务重启时未结束的任务标 `INTERRUPTED`，保留 checkpoint、**不自动重启**。

## 看效果：日志弹窗与 loss 曲线

任务卡片上点「查看日志」打开只读弹窗（参考设备上一次真实 ACT 训练）：

![任务日志与训练指标弹窗：SUCCEEDED、5/5 步、loss 曲线 0.738→0.4195、指标表](screenshots/06-training-log.png)
*图 6-3：`训练 · synthetic reach · ACT 样例` 任务日志。loss 从 0.738383（step 1，CPU）降到 0.4195（step 5，GPU——中途 CUDA 就绪自动切换），指标表逐行记录 Step / Loss / 运行设备 / 显存峰值 / 进程内存峰值。日志窗口 50,000 字符滚动保留，断线自动续接（「重新连接」按钮），可下载。*

弹窗里的按钮分两类：查看类（重新连接 / 下载日志）与清理类（清空日志 / 删除训练——仅已结束任务可删，运行中须先取消）。

## 数据流小结

```text
H1 录制（第4章）          训练端                 训练任务
┌──────────────┐   从整机取回/批量拉取   ┌──────────────┐   ACT / SmolVLA
│ 数据中心 36条 │ ───────────────────▶ │ 传输任务      │ ─────────────▶ var/jobs/<id>/
│ observation  │   分块校验·断点续传    │ 数据回看·质量  │   var/jobs/<id>/checkpoints/
└──────────────┘                      └──────────────┘
```

示教录制（第 5 章的带动作片段）走「选择示教录制 → 生成训练集」（训练端数据中心，见 4-3 图下半部分）：同一任务至少两条录制整理成一个训练集，原始录制保留。

## 动手试试

1. 在训练端传输页点「从整机取回」，选一台已配对整机的一批数据，观察任务卡片的状态流转（QUEUED → RUNNING → SUCCEEDED）与进度百分比。
2. 在「训练」页换不同数据集，观察推荐方案卡片理由的变化（帧数、episode 数、GPU 有无）。
3. 打开一次历史训练的日志弹窗，拖动到日志底部，体会"自动滚动到最新日志"开关与 SSE 增量接收。

## 小结

- 传输由接收端主导：PC 拉 H1 数据、PC 推模型到 H1，H1 原件永不因传输而删除。
- 训练参数交给推荐方案：设备（GPU/CPU）、批大小、步数都有理由可查。
- worker 把环境变量（XR_ML_DEVICE）、日志、checkpoint、取消/中断语义统一管理。
- 日志弹窗 = SSE 增量 + loss 曲线 + 资源峰值表，不用 SSH 就能判断训练健康度。
