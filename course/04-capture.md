# 第 4 章：整机采集与数据回看

> **本章目标**：读完能从采集端网页创建一条仅观测记录，看懂采集循环的质量门控逻辑，并知道为什么"观测记录不能直接拿去训练"。
> **涉及文件**：`src/xr_lerobot/app.py`、`src/xr_lerobot/collector.py`

## 创建一条观测记录

采集端「数据中心」→ 右上角「新建仅观测记录」，进入采集表单：

![采集表单：任务描述已填、时长 10 秒、5Hz、左侧相机勾选](screenshots/04-collector-capture-form.png)
*图 4-1：创建观测记录。表单说明写得很清楚：采集图像和双臂反馈，不驱动机器人；网页关闭后任务继续（录制在后台跑，关浏览器不影响）。*

表单提交后端入口有两条硬约束：相机名必须合法、同一时间只允许一条录制（`src/xr_lerobot/app.py:371-384`）：

```python
@app.post("/api/v1/collections", dependencies=[Depends(collector)])
def start_collection(body: Collection, x_idempotency_key: str | None = Header(None)):
    if len(set(body.cameras)) != len(body.cameras) or any(c not in ("left", "right", "head") for c in body.cameras):
        raise ValueError("相机配置错误")
    p.free_check()
    with p.lock:
        job, new = p.new_job("collection", body.model_dump(), x_idempotency_key)
        if new:
            if any(j["kind"] == "collection" and j["id"] != job["id"] and j["state"] in ("QUEUED", "RECORDING", "FINALIZING") for j in p.db.all("job")):
                p.update_job(job["id"], state="FAILED", error="已有录制任务")
                raise ValueError("已有录制任务")
            p.launch(job, lambda j: record(p, j))
        return job
```

`x_idempotency_key` 支持客户端重复提交不产生重复任务；`p.free_check()` 在启动前确认磁盘余量（预留 2GiB 阈值）。

## 采集循环与质量门控

录制主体在 `record()`（`src/xr_lerobot/collector.py:34-51` 节选）——每个采样周期从机器人控制台拉一次双臂状态与相机帧，并逐帧验证：

```python
while not stop.is_set() and time.monotonic() - began < spec["duration_s"]:
    p.free_check()
    sample = {"index": samples, "timestamp_s": time.monotonic() - began, "utc": utc(), "images": {}, "action": None}
    ...
    contract_valid = len(names) == 14 and len(set(names)) == 14 and all(...) and state.get("state_space") == "raw_motor"
```

三个值得注意的工程决策（都在 `collector.py`）：

1. **14 轴契约校验**：左右臂各 7 关节、名字唯一、数值有限、状态空间必须是 `raw_motor`，否则该样本标记为无效而不是悄悄丢弃；
2. **帧去重**：相机响应带 `X-XR-Frame-Sequence` 序号，重复帧记为 `duplicate_sequence` 无效，绝不伪造；
3. **JPEG 才是权威数据**：mp4 预览只是拼接出来给人看的，"videos are previews, never fake repeated frames"（`collector.py:102`）。

录制结束生成 `quality.json`，把"这批数据能不能用"量化（`collector.py:116-121`）：

```python
valid = sum(bool(row["state_valid"]) and all(i.get("valid", False) for i in row["images"].values()) for row in values)
...
quality = {"samples": samples, "valid_samples": valid, "invalid_samples": samples - valid, "camera_frames": {...},
    "gripper_valid_samples": {...},
    "alignment_p95_s": ..., "alignment_max_s": ...,
    "timestamp_limitation": "Only console cache receipt timing; no sensor acquisition stamp. Never trainable.", "errors": errors}
```

## 看效果：数据中心

录制完成后数据回到「数据中心」，本课程参考的 H1 上已有 36 条真实记录（黑色色块分拣实验，约 2.0 GB）：

![采集端数据中心：36 条录制与观测、按日期分组、回收站入口](screenshots/04-collector-datasets.png)
*图 4-2：采集端数据中心。列表按北京日期分组、新记录在前；支持任务/ID 搜索、类别筛选、批量删除（移入回收站）。*

训练端也能远程看采集端的数据：「数据中心」页顶部把「当前设备」切换到已配对的整机即可；回看弹窗可直接播放远端视频、拖进度、切相机。训练端本机目前只有一条合成样例：

![训练端数据中心：本机无录制记录、示教录制导出训练集面板、图像尺寸选择](screenshots/04-trainer-datasets.png)
*图 4-3：训练端数据中心。「选择示教录制」面板（下半部分）是第 5/6 章的伏笔：把同一任务的至少两条示教录制整理成训练集，原始录制会保留。*

## 观测记录 vs 跟随录制：谁不能训练

`record()` 写入的每条样本 `action` 恒为 `null`——**仅观测记录**只有观测、没有动作标签，`quality.json` 的 `timestamp_limitation` 直接写明 *"Never trainable"*。这是对"新建仅观测记录"这条流程的诚实边界。

但参考 H1 上现存的 36 条数据**不是**观测记录，而是**双臂跟随录制**的真实专家片段（`GET /api/v1/datasets` 实测：36 条 `source_kind` 全部为 `h1-follow`，`provenance: "real H1 leader accepted actions"`，35 条 `category: trainable`、1 条 `quarantined`，统一绑定标定哈希 `52a5806e…`）。带真实动作标签的片段经训练端「选择示教录制 → 生成训练集」整理后即可训练（第 5/6 章）。

两种数据一眼可辨：观测记录 `action_contract` 缺省、quality 带 `alignment_p95_s`；跟随录制带 `action_contract` 与标定哈希、quality 带 `valid_fraction`。

## 动手试试

1. 在采集端创建一条 10 秒、5Hz、勾选三路相机的观测记录，结束后在数据中心打开它的「质量报告」页签，对照 `valid_samples / samples` 与 `alignment_p95_s` 的含义。
2. 点一条记录的「数据回看」，切换 left / right / head 相机与进度条，观察视频与逐帧列表的对应关系。
3. 搜索框输入 `分拣`，体会任务名过滤；再把一条记录移入回收站并恢复，确认数据未丢。

## 小结

- 采集表单 → `POST /api/v1/collections` → 后台任务，网页可关、任务不停。
- 逐帧契约校验 + 帧序号去重 + JPEG 为权威数据，质量报告量化可用性。
- 仅观测记录 action 为 null、不可训练；跟随录制的专家片段（带动作与标定哈希）才是训练原料。
- 回收站先行，永久删除需输入完整 ID 且留墓碑，防误删防复活。
