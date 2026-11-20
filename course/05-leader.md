# 第 5 章：双臂示教工作台

> **本章目标**：读完能走通示教臂的"绑定 → 标定 → 示教采集"三步流程，看懂 14 轴动作契约，会用诊断页核对示教输入。
> **涉及文件**：`frontend/src/LeaderPage.vue`、`src/xr_lerobot/action_adapter.py`、`docs/leader-arm-guide.md`

## 工作台的三层结构

「示教工作台」从上到下分三层（`frontend/src/LeaderPage.vue:73-83`）：

```vue
<div class="section-title"><h3>{{title(s)}}示教臂</h3><span class="pill">{{state.arms[s]?.connected?'串口已连接':'等待连接'}}</span></div>
...
<LeaderSetupWizard :state="state" :calibration="calibration" @changed="refresh"/>
...
<LeaderFollowPanel v-show="view==='workspace'" :state="state" @data="($event)=>$emit('data',$event)"/>
```

1. **左右示教臂绑定**：选择 USB 串口并连接，pill 显示连接状态；
2. **首次对接与完整标定向导**（LeaderSetupWizard）：零位 → 关节方向 → 夹爪张合，一次走完；
3. **示教采集面板**（LeaderFollowPanel）：手柄驱动的跟随录制入口，含相机预览与作业姿态管理。

## 第一步：绑定示教臂

工作台顶部是左右两块绑定卡片：

![示教工作台顶部：左右示教臂等待连接、串口参数与卸力折叠项](screenshots/01-trainer-workbench.png)
*图 5-1：两块卡片各有一个「USB串口」下拉与「连接左/右臂示教臂」按钮。当前为「等待连接」——示教臂是物理 USB 设备，拔插后需重新选择串口，原标定仍然有效（面板提示："更换 USB 插口后，重新选择对应串口即可使用原标定"）。*

「串口参数与卸力」折叠项里是波特率选择与失能（卸力）按钮——**卸力是硬件动作**，仅在现场需要拖拽机械臂时由操作者使用。

## 第二步：标定向导

![首次对接与完整标定面板：零位 0/14 · 方向 0/14，三个入口按钮](screenshots/05-leader-follow-panel.png)
*图 5-2：「首次对接与完整标定」面板。整机已有标定时可继续使用；首次使用依次完成零位、关节方向和夹爪张合标定。三个入口分别是完整向导、仅测量夹爪张合、手柄按键标定。pill 标注「只记录输入 · 整机不运动」——标定过程不会驱动机器人。*

## 第三步：示教采集（手柄驱动）

向下滚动是示教采集主面板：

![示教采集·双臂面板：采集范围/名称、整机选择、固定作业姿态、录制相机、手柄操作图示](screenshots/05-leader-handheld.png)
*图 5-3：示教采集·双臂。采集名称（如"苹果按颜色分类"）、已配对整机、固定作业姿态（跟随调姿 → 拖到作业态 → 记录轨迹）、三路录制相机勾选；右侧是相机实时预览与左右手柄按键图（手柄未连接时显示默认按键位，去「首次对接与完整标定 → 手柄按键标定」完成标定）。*

流程语义：*先进入跟随调姿（示教臂自动回HOME）→ 拨切换键从HOME拖到作业姿态（自动录制轨迹）→ 长按保存作业姿态 → 按键录制；每段保存后自动返回固定作业姿态。跟随期间持续托住示教臂。*

无示教臂时可用「无示教臂联调」做本机合成 14 轴目标演练，不驱动机器人、不产生训练数据。

## 14 轴动作契约：示教的"语言"

示教输入最终要变成真机能执行的合同——左右臂各 7 关节的**绝对逻辑关节弧度**（不是电机原始角度，也不是增量）。这个契约在 `src/xr_lerobot/action_adapter.py:1-19` 里一锤定音：

```python
"""H1 logical-joint adapter. No geometry, ROS, CAN or motor writes here."""
...
JOINT_NAMES = [f"{side}_joint_{i}" for side in ("left", "right") for i in range(1, 8)]
...
def contract(profile_bytes):
    profile = json.loads(profile_bytes)
    if profile.get("applied") is not True:
        raise ValueError("只能使用已生效的标定")
    for name in JOINT_NAMES:
        j = profile.get("joints", {}).get(name, {})
        if j.get("direction") not in (-1, 1) or finite(j.get("joint_rad_per_motor_rad", 1)) <= 0:
            raise ValueError("关节方向/比例未标定")
    return {"version": 1, "robot_model": "xr-aih1", "coordinate_space": "logical_joint", "unit": "rad",
        "representation": "absolute", "joint_names": JOINT_NAMES, "gripper": "separate_opening_0_1",
        "calibration_sha256": hashlib.sha256(profile_bytes).hexdigest()}
```

要点：

- 契约里带了 `calibration_sha256`——模型必须绑定当前 H1 的标定哈希，标定一变，旧模型就不能直接上真机；
- `motor_to_logical()` 的注释明确写着 *"For converting historical raw observations, never for inventing action labels"*——历史数据换算是给观测用的，不是拿来伪造动作标签的。

## 用诊断页核对输入

![示教输入诊断：J1–J7 双臂读数表、0/14 维有效采集输入、J7 角度说明](screenshots/08-trainer-diagnostics.png)
*图 5-4：诊断页。示教臂未连接时 J1–J7 全部显示「未知 / 陈旧」，顶部实时显示 `0 / 14 维有效采集输入`。连接后这里会出现实时角度/速度/频率，是核对示教输入的第一现场。「J7 角度是怎么来的？」折叠项解释了 J7 用手持滚轮 ADC 换算的约定。*

## 动手试试

1. 在现场连接左右示教臂，观察两块绑定卡片的 pill 从「等待连接」变为「串口已连接」。
2. 打开诊断页，缓慢转动左臂 J1，确认表格中 J1 的角度与频率实时更新、其余轴保持稳定。
3. 阅读项目内 `docs/leader-arm-guide.md` 的接线与挂载部分，对照工作台的「示教臂回零与高级维护」折叠项（注意：回零会真实运动，须现场人员确认后再操作）。

## 小结

- 工作台三层：绑定串口 → 标定向导 → 手柄示教采集；标定与联调均"只记录输入，整机不运动"。
- 14 轴动作契约 = 左右 7 关节绝对逻辑弧度 + 独立夹爪开度 0–1，携带标定哈希。
- 诊断页是示教输入的第一现场，0/14 → 14/14 是连接成功的直观信号。
- 无示教臂可用合成目标联调，不出真机、不产数据。
