# 官方 H1 环境安装（Onero Lerobot）

示教机先完成本页，再安装本项目网页。网页安装见 [README 一键安装](../README.md#一键安装)。

适用于 Ubuntu 24.04 + ROS 2 Jazzy（x86_64）。完成后可直接使用 CLI 进行遥操、数采、训练和 rollout。

pi0.5 需要 `google/paligemma-3b-pt-224` 的 tokenizer，不必下载完整模型。从本项目 Release 安装到 `~/.cache/huggingface/hub`，目录与示教机上的 Hugging Face 缓存一致：`models--google--paligemma-3b-pt-224`，快照文件用符号链接指向 `blobs`。

```bash
curl -fsSL https://github.com/xr-esp-private/xr-h1-lerobot/releases/download/v0.2.6/install_paligemma_tokenizer.sh | bash
```

直连困难时换国内入口，脚本仍会下载同一个 Release 文件：

```bash
curl -fsSL https://ghfast.top/https://github.com/xr-esp-private/xr-h1-lerobot/releases/download/v0.2.6/install_paligemma_tokenizer.sh | bash
```

脚本校验 `paligemma_tokenizer_cache.tar.gz` 后解压，只写入这一份 tokenizer，不删除缓存里的其他模型。推理的时候记得选择离线：

```bash
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
```

## 1. 前置条件

- Ubuntu 24.04、Python 3.12+、x86_64；ROS 2 Jazzy 未安装时脚本会自动安装。
- NVIDIA Turing 及以上 GPU（无 GPU 自动使用 CPU，遥操/数采可用，训练不建议）。
- PC 与机器人网线直连。
  - 先确保机器人和 PC 网线直连上。
  - 在设置中找到网络，并点击有线右边小齿轮进入有线设置。
  - 选择上方的 IPv4。
  - 最后设置 IPv4 的方式为“与其他计算机共享”，最后点击应用生效即可。
- 左右主臂的 USB-CAN 线。

> 遥操、录制、回放和 rollout 会真实控制机器人，请清空工作区并保持急停可用。

## 2. 一键部署

```bash
curl -fsSL https://raw.githubusercontent.com/xr-esp-private/Onero_Lerobot_setup/main/install.sh | bash
```

按终端提示完成操作即可。部署前请确认部署机可以访问 GitHub（适配器从 GitHub 源码安装）。

> 部署完成后建议**新开一个终端**，再执行第 4 节的环境激活命令。

## 3. 部署结果检查

部署结束时脚本会自动自检，逐项输出 `OK / WARN / FAIL` 并给出结论，无需手动检查。自检覆盖：

- ROS 2、`rmw_zenoh_cpp` 环境是否生效
- `zenoh-router` 服务与 7447 端口
- 机器人 `10.42.0.2:7447` 连通性
- USB-CAN udev 规则与 `/dev/ttyMasterCANL/R`
- `~/.local/bin/arm_record_node`
- LeRobot、适配器、CLI、`transformers`（pi0.5）、MuJoCo
- PyTorch、CUDA 是否可用、GPU 型号与显存

## 4. 环境激活

每个新终端执行：

```bash
source ~/h1_env.sh
```

该脚本由部署流程生成，已包含 ROS 2 环境、虚拟环境和数据集路径，并会加载 `~/.bashrc`。

默认数据集路径为 `~/lerobot_datasets`；需要改用其他目录时，source 之后再 export 即可：

```bash
source ~/h1_env.sh
export HF_LEROBOT_HOME=/data/lerobot_datasets
```

验证：

```bash
python3 -c "from onero_h1_lerobot import OneroH1Config, OneroH1Robot; print('IMPORT_OK')"
```

## 5. 功能使用

> **安全提示**

- 遥操、录制、回放和 rollout 启动时会自动进入遥操状态（原生 `lerobot-replay` 除外，见 5.3），请确认机械臂周围没有人员或物体遮挡。
- 结束时机械臂保持当前姿势。
- 下一次启动新任务时，会自动调整到遥操起始姿态。
- 各功能按 `Ctrl+C` 结束；录制也可用 `Esc` 或 `q` 停止并保存。

本节命令均使用原生 `lerobot-*`；适配器提供的等价命令统一放在 5.8。

数据格式统一为 **16 维布局**：

```text
left_joint_1..7.pos, left_gripper.pos, right_joint_1..7.pos, right_gripper.pos
```

不含 lift、速度、头部、底盘等额外通道；底层 ROS 硬件名由适配器自动转换。

这套数据既可用于训练 pi0.5（`--policy.type=pi05`），也可用于训练 ACT（`--policy.type=act`）；策略只要求数据的维度与顺序一致。

训练和推理必须使用同一维度与顺序的数据，维度不一致时不可混用。

### 5.1 遥操作

```bash
lerobot-teleoperate \
  --robot.type=onero_h1 --robot.id=h1 \
  --robot.use_cameras=true \
  --robot.camera_names='["head", "left", "right"]' \
  --teleop.type=onero_h1_ros_joint --teleop.id=exo \
  --teleop.left_arm_topic=/left/joint_states \
  --teleop.right_arm_topic=/right/joint_states \
  --display_data=false
```

### 5.2 录制

```bash
lerobot-record \
  --robot.type=onero_h1 --robot.id=h1 \
  --robot.use_cameras=true \
  --robot.camera_names='["head", "left", "right"]' \
  --teleop.type=onero_h1_ros_joint --teleop.id=exo \
  --dataset.repo_id=my/test \
  --dataset.single_task="Flatten and fold the cloth precisely, then stack them properly." \
  --dataset.num_episodes=1 \
  --dataset.episode_time_s=30 \
  --dataset.reset_time_s=10 \
  --dataset.fps=30 \
  --dataset.push_to_hub=false
```

- 默认 30 fps，可用 `--dataset.fps` 修改。
- 默认在 `--repo-id` 后追加时间戳，实际 ID 以启动日志和结尾 `Dataset:` 为准。
- 回放、可视化、训练都要使用实际 ID。
- `--dataset.push_to_hub=false` 只写本地，不上传 Hub。

> 保存 episode（统计图像、编码视频）需要几秒，**保存过程中不要使用 Ctrl+C 打断**，否则会中断保存并导致该 episode 丢失。

`--robot.send_action=false` 表示只录制：LeRobot 只采集数据、不下发控制指令，主臂程序仍以 `record` 模式直接带动从臂；不加时为主动遥操录制（由 LeRobot 下发动作，主臂自身的输出被重映射）。

```bash
# 持续录制，在前台终端按 Esc 或 q 停止
lerobot-record \
  --robot.type=onero_h1 --robot.id=h1 \
  --robot.use_cameras=true \
  --robot.camera_names='["head", "left", "right"]' \
  --teleop.type=onero_h1_ros_joint --teleop.id=exo \
  --dataset.repo_id=my/test \
  --dataset.single_task="Flatten and fold the cloth precisely, then stack them properly." \
  --dataset.num_episodes=999 \
  --dataset.episode_time_s=60 \
  --dataset.reset_time_s=10 \
  --dataset.fps=30 \
  --dataset.push_to_hub=false
```

> 按 `Esc` 或 `q` 结束并保存当前 episode 后退出；每段之间会有 `reset_time_s` 秒不录制的时间，用于手动把场景恢复到初始状态。

> 需要一整段不切分时，改为 `--dataset.num_episodes=1 --dataset.episode_time_s=3600`。

停止与退出方式：

| 操作 | 效果 |
| --- | --- |
| `Esc` 或 `q` | 停止录制，保存当前 episode 后退出 |
| `→` | 提前结束当前 episode 并保存，继续下一段 |
| `←` | 放弃当前 episode，重录 |
| `Ctrl+C` | 中断；适配器会尝试保存当前 episode，若正好在保存过程中按下则会丢失 |

在上面的录制命令基础上追加参数：

- 被动录制（只采集、不下发动作）：`--robot.send_action=false`
- 不发布夹爪指令：`--robot.send_gripper_action=false`
- 继续录制已有数据集：`--resume=true`
- 保持原始 ID（目录已存在会报错）：`--dataset.no_stamp=true`

### 5.3 回放（会控制真机）

```bash
# 查看本地已有数据集 ID
ls "$HF_LEROBOT_HOME/my"

# 替换为录制结束时打印的实际 ID；同一终端内直接赋值即可，不需要 export
DATASET_REPO_ID=my/test_20261119_153000

lerobot-replay \
  --robot.type=onero_h1 --robot.id=h1 \
  --dataset.repo_id="$DATASET_REPO_ID" \
  --dataset.root="$HF_LEROBOT_HOME/$DATASET_REPO_ID" \
  --dataset.episode=0 \
  --robot.send_action=true
```

- 回放频率等于数据集 fps。
- 会启动主臂（`record` 模式），但不会自动进入遥操状态；不加 `--robot.send_action=true` 时只遍历数据集，从臂不会动。
- **回放前先让机器进入遥操状态**，两种方式任选：用 H1 手柄按 start；或在终端手动发送一次握手消息：

```bash
ros2 topic pub --once /joystick_info std_msgs/msg/Int32 "{data: 20}"
```

确认机械臂已进入遥操状态后，再执行上面的回放命令。

> 按数据集频率（默认 30 Hz）回放时，机械臂可能出现抖动，属于帧率限制导致的正常现象。

### 5.4 可视化（离线）

需先按 5.3 设置 `DATASET_REPO_ID`，或直接替换为实际数据集 ID。

```bash
lerobot-dataset-viz \
  --repo-id "$DATASET_REPO_ID" \
  --root "$HF_LEROBOT_HOME/$DATASET_REPO_ID" \
  --episode-index 0 --mode local --save 0
```

保存为 rrd 文件：加 `--save 1 --output-dir ./output`。
按 `Ctrl+C` 退出（关闭 Rerun 窗口后若进程未退出，同样用 `Ctrl+C`）。

### 5.5 训练

```bash
# 查看本地可用数据集
ls "$HF_LEROBOT_HOME/my"

DATASET_REPO_ID=my/test_20261119_153000

lerobot-train \
  --dataset.repo_id="$DATASET_REPO_ID" \
  --dataset.root="$HF_LEROBOT_HOME/$DATASET_REPO_ID" \
  --policy.type=act \
  --policy.device=cuda \
  --policy.push_to_hub=false \
  --steps=100000 \
  --save_freq=20000 \
  --batch_size=8 \
  --output_dir=outputs/train/act_h1
```

- 训练 pi0.5：把 `--policy.type=act` 换成 `--policy.type=pi05`，`--output_dir` 改为 `outputs/train/pi05_h1`。pi0.5 有约 4.1B 参数，**单卡 32 GB 显存无法全量微调**（第一步 AdamW 初始化就会 OOM），必须加 `--policy.train_expert_only=true`（冻结 VLM，只训 action expert），并同时加 `--policy.dtype=bfloat16 --policy.gradient_checkpointing=true --batch_size=1`。
- 显存不足：先加 `--policy.train_expert_only=true`；仍不够再降 `--batch_size`，或设 `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` 减少显存碎片；无 GPU 可改 `--policy.device=cpu` 只验证流程。
- 只验证链路：把 `--steps` 和 `--save_freq` 一起降到 500 左右（`save_freq` 不要大于 `steps`，否则中途不保存，只在训练结束时存一次）。
- 输出目录已存在会报 `FileExistsError`：换新目录，或加 `--resume=true` 续训。
- 正常跑完会在最后一轮额外保存一次；按 `Ctrl+C` 中断则未到 `--save_freq` 的进度不保存。

#### 微调已有权重

ACT 和 pi0.5 的微调命令相同，只是部分参数取值不同。用 `--policy.path` 指向已有的 `pretrained_model` 目录即可，权重里的 type 会自动读取，不需要再写 `--policy.type`：

```bash
lerobot-train \
  --dataset.repo_id=my/new_dataset \
  --dataset.root="$HF_LEROBOT_HOME/my/new_dataset" \
  --policy.path=<已有权重的 pretrained_model 目录> \
  --policy.device=cuda \
  --batch_size=2 \
  --policy.push_to_hub=false \
  --steps=20000 \
  --save_freq=5000 \
  --output_dir=outputs/train/ft
```

参数按策略调整：

- ACT：显存充足时可把 `--batch_size` 调回 8；没有 `dtype` 参数，不要加 `--policy.dtype`。
- pi0.5：单卡 32 GB 必须加 `--policy.train_expert_only=true`，否则全量微调会 OOM；并追加 `--policy.dtype=bfloat16`、保持小 batch，仍不够时再加 `--policy.gradient_checkpointing=true`。

通用注意事项：

- 特征必须兼容：相机名、16 维状态/动作顺序与旧权重一致；相机名不同可用 `--rename_map`。
- 归一化统计按新数据集重新计算，新旧数据量纲差别大时效果可能变差。
- pi0.5 首次训练需要 `google/paligemma-3b-pt-224` 的 tokenizer。离线环境按文首从 Release 安装，不要临时访问 Hugging Face。
- 每个 pi0.5 checkpoint 约 9–10 GB，`--save_freq` 不要设得太小。

`--policy.path` 与 `--resume=true` 的区别：

- `--policy.path`：用旧权重初始化，开始一次**新训练**，步数和优化器状态重新开始。
- `--resume=true`：在同一 `--output_dir` 上**接着上次训练**，保留步数和优化器状态。

### 5.6 策略部署 / Rollout

`outputs` 是训练时的相对目录，若换了执行目录，请用实际权重路径替换。

```bash
# 查看已训练完成的权重目录
ls outputs/train/act_h1/checkpoints
ls outputs/train/pi05_h1/checkpoints
```

ACT 权重（`--policy.type=act` 训练得到）：

```bash
lerobot-rollout \
  --strategy.type=base \
  --policy.path=outputs/train/act_h1/checkpoints/last/pretrained_model \
  --robot.type=onero_h1 --robot.id=h1 \
  --device=cuda
```

pi0.5 权重（`--policy.type=pi05` 训练得到）：

```bash
lerobot-rollout \
  --strategy.type=base \
  --policy.path=outputs/train/pi05_h1/checkpoints/last/pretrained_model \
  --robot.type=onero_h1 --robot.id=h1 \
  --task="<训练时的 single_task>" \
  --device=cuda
```

`--task` 就是录制时填的 `--dataset.single_task`，训练命令本身不需要、也没有这个参数。

查之前先把 `DATASET_REPO_ID` 换成**实际训练用的那份数据集 ID**（录制默认会在 ID 后追加时间戳，`my/test` 下可能有多份，注意不要指错目录）：

```bash
DATASET_REPO_ID=my/test_20261119_153000   # 必须换成实际训练用的数据集 ID

python3 -c "
import pandas as pd
print(pd.read_parquet('$HF_LEROBOT_HOME/$DATASET_REPO_ID/meta/tasks.parquet'))
"
```

输出文本原样填入 `--task`，大小写、空格和标点都要一致。

本机训练的权重不需要额外指定相机参数：

- `--robot.camera_names`、`--robot.camera_shapes`、`--rename_map` 使用默认值即可，与录制时一致。
- `--task`：pi0.5 必须与训练数据集的 `single_task` 完全一致；ACT 不依赖任务文本，可省略。
- `--policy.type` 由 `--policy.path` 自动读取，不用手写。
- 只有训练时改过 `camera_shapes`（如 168×224）才需要在这里传同样的值。
- 需要更稳的实时性时，可加 `--inference.type=rtc --inference.queue_threshold=5`。

### 5.7 使用现成权重（非本机训练）

用别人训练好的权重时，下面每一项都要和训练时一致，否则效果会明显变差：

- **策略类型**：只传 `--policy.path=<权重目录>`，type 由权重里的 `config.json` 读取，不要另外写 `--policy.type`。
- **特征维度与顺序**：命令行无需设置（适配器已固定为 16 维：左7 + 左夹爪 + 右7 + 右夹爪）；权重的 `input_features` / `output_features` 必须与之一致，否则说明权重和本机硬件不兼容。
- **任务描述**：`--task="<训练数据集里的 single_task>"`，必须逐字一致。
- **相机数量与名称**：`--robot.camera_names='["head", "left", "right"]'`，按权重训练时的相机数量配置。
- **图像分辨率**：`--robot.camera_shapes='{"head":[168,224,3],"left":[168,224,3],"right":[168,224,3]}'`，比例必须与训练一致（如 168×224，不能写成 224×224）。
- **相机名映射**：`--rename_map='{"observation.images.head":"observation.images.base_0_rgb", ...}'`，目标名先从权重的 `config.json` 查：

```bash
WEIGHTS=$HOME/models/step-151290/pretrained_model
python3 -c "
import json
cfg = json.load(open('$WEIGHTS/config.json'))
print([k for k in cfg['input_features'] if k.startswith('observation.images')])
"
```

- 输出什么，`--rename_map` 的目标就写什么；与 `--robot.camera_names` 一致时省略该参数。
- **归一化统计**：`--policy.path` 会自动加载权重目录自带的 `policy_preprocessor.json` / `policy_postprocessor.json`，不要换成其他数据集目录。
- **控制频率**：`--fps=30`，与训练时的 `--dataset.fps` 保持一致。
- **先验证**：加 `--robot.send_action=false`，确认推理输出正常后再放开动作。

完整示例里，`--policy.path` 换成实际权重目录（例如 `$HOME/models/step-151290/pretrained_model`），`--task` 换成训练数据集里的 `single_task`。下面第一条把权重目录放在 `ONERO_POLICY_PATH`，第二条使用现场目录 `/home/xrrobot/work/h1-folding`。

```bash
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1

lerobot-rollout \
  --strategy.type=base \
  --policy.path="$ONERO_POLICY_PATH" \
  --robot.type=onero_h1 \
  --robot.id=a1 \
  --robot.use_lift=false \
  --robot.policy_feature_layout=interleaved \
  --robot.send_action=true \
  --robot.use_cameras=true \
  --robot.fill_missing_images=false \
  --robot.shutdown_rclpy_on_disconnect=true \
  --robot.camera_shapes='{"head":[168,224,3],"left":[168,224,3],"right":[168,224,3]}' \
  --rename_map='{"observation.images.head":"observation.images.base_0_rgb","observation.images.left":"observation.images.left_wrist_0_rgb","observation.images.right":"observation.images.right_wrist_0_rgb"}' \
  --inference.type=rtc \
  --inference.rtc.enabled=true \
  --device=cuda \
  --fps=30 \
  --task="Flatten and fold the cloth precisely, then stack them properly." \
  --display_data=false \
  --return_to_initial_position=false \
  --robot.action_filter=kalman \
  --robot.action_filter_fps=30  \
  --robot.require_ready_observations=true \
  --robot.auto_start_arm_node=false \
  --duration=0
```

```bash
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1

lerobot-rollout \
  --strategy.type=base \
  --policy.path=/home/xrrobot/work/h1-folding \
  --robot.type=onero_h1 \
  --robot.id=a1 \
  --robot.use_lift=false \
  --robot.policy_feature_layout=interleaved \
  --robot.send_action=true \
  --robot.use_cameras=true \
  --robot.fill_missing_images=false \
  --robot.shutdown_rclpy_on_disconnect=true \
  --robot.camera_shapes='{"head":[168,224,3],"left":[168,224,3],"right":[168,224,3]}' \
  --rename_map='{"observation.images.head":"observation.images.base_0_rgb","observation.images.left":"observation.images.left_wrist_0_rgb","observation.images.right":"observation.images.right_wrist_0_rgb"}' \
  --inference.type=rtc \
  --inference.rtc.enabled=true \
  --device=cuda \
  --fps=30 \
  --task="Flatten and fold the cloth precisely, then stack them properly." \
  --display_data=false \
  --return_to_initial_position=false \
  --robot.action_filter=kalman \
  --robot.action_filter_fps=30  \
  --robot.require_ready_observations=true \
  --robot.auto_start_arm_node=false \
  --duration=0
```

### 5.8 自研命令汇总（可选）

适配器提供了一组等价命令，参数与原生基本一致；没有特殊需求时用前面的原生命令即可。以下为完整示例。

**观测**（只读，不控制机器人）：

```bash
onero-h1-print-observation --no-cameras --count 3
onero-h1-print-observation --count 3          # 带三路相机
```

**遥操**：

```bash
onero-h1-lerobot-teleoperate \
  --robot.type=onero_h1 --robot.id=h1 \
  --robot.use_cameras=true \
  --robot.camera_names='["head", "left", "right"]' \
  --teleop.type=onero_h1_ros_joint --teleop.id=exo \
  --teleop.left_arm_topic=/left/joint_states \
  --teleop.right_arm_topic=/right/joint_states \
  --display_data=false
```

**录制**（录制 1 个 30 秒 episode）：

```bash
onero-h1-record-episode --repo-id my/test --task "pick cup" --duration 30
```

持续录制，按 `Ctrl+C` 停止并保存：

```bash
onero-h1-record-episode --repo-id my/test --task "teleoperation"
```

**回放**：

```bash
DATASET_REPO_ID=my/test_20261119_153000

onero-h1-replay-episode --repo-id "$DATASET_REPO_ID" --episode 0
```

**Rollout**（ACT 权重；pi0.5 权重另加 `--task="<训练时的 single_task>"`）：

```bash
onero-h1-lerobot-rollout \
  --strategy.type=base \
  --policy.path=outputs/train/act_h1/checkpoints/last/pretrained_model \
  --robot.type=onero_h1 --robot.id=h1 \
  --device=cuda
```

```bash
onero-h1-lerobot-rollout \
  --strategy.type=base \
  --policy.path=/home/xrrobot/work/h1-folding \
  --robot.type=onero_h1 --robot.id=h1 \
  --device=cuda
```

与原生命令的差异：

- **录制退出**：`Ctrl+C` 保存当前 episode 后退出；不支持 `Esc`/`q`。
- **回放**：会自动发 `20`、自动进入遥操、不启动主臂，默认下发动作直接控制从臂；支持不回放夹爪或使用 movej 模式：

```bash
onero-h1-replay-episode --repo-id "$DATASET_REPO_ID" --episode 0 --no-gripper
onero-h1-replay-episode --repo-id "$DATASET_REPO_ID" --episode 0 --arm-command-mode movej
```

录制常用开关：

```bash
# 被动录制：只采集，不下发动作
onero-h1-record-episode --repo-id my/test --task "passive" --duration 20 --passive

# 不发布夹爪指令
onero-h1-record-episode --repo-id my/test --task "pick cup" --no-gripper-action

# 继续录制已有数据集
onero-h1-record-episode --repo-id my/test_20261119_153000 --task "pick cup" --resume

# 保持原始 ID，目录已存在会报错
onero-h1-record-episode --repo-id my/test --task "pick cup" --no-stamp
```

## 6. 目录说明

| 路径 | 作用 |
| --- | --- |
| `~/.venvs/h1-lerobot` | Python 虚拟环境 |
| `~/h1_env.sh` | 环境激活脚本（`source ~/h1_env.sh`） |
| `~/lerobot_datasets` | 默认数据集目录 |
| `~/robot-h1/install` | 主臂运行时 |
| `~/.local/bin/arm_record_node` | 主臂程序入口 |
| `/etc/udev/rules.d/usbcan.rules` | 左右臂 USB-CAN 规则 |
| `/dev/ttyMasterCANL`、`/dev/ttyMasterCANR` | 左右臂固定端口 |
