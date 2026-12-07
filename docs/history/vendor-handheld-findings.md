> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# 客户笔记本原有手持示教采集代码核查
Updated: 2026-10-14
Status: inspected（只读核查，尚未接入网页）

## 路径与代码证据

- `/home/wlab/robot_ws_24_04/start_arm_record.sh` 最终执行arm_record_node；目录是安装产物，不含src；install.zip未发现arm_record/damiao源码。
- 运行文件`/home/wlab/robot_ws_24_04/install/armcontrol/lib/armcontrol/arm_record_node`，SHA256 `88a1f0ec456057a0a1099938d9fbf20c08c4f93875a7e19de2592c76f5d3f63d`。仅file/nm/strings静态核查，包含GripperJoystick/GetAdc1/GetJoy/control_gripper_joystick符号，未执行。
- 可读参考源码`/home/wlab/robot_ws/src/armcontrol/src/arm_record_node.cpp`，协议`include/armcontrol/damiao.h`；源码与安装产物完整版本一致性尚未证明。
- `/home/wlab/woandatacollection` 是原有Web/LeRobot采集项目，start_arm_local.sh指向robot_ws_24_04；worobot/record.py、x1_record.py有录制实现。

## 关键更正

用户确认物理设备为6个关节加手持末端；不应据此断言无法产生整机7轴逻辑输入。参考arm_record_node.cpp在DTOF=7分支中用6个达妙电机反馈+GripperJoystick ADC生成7轴，夹爪输入独立。

- 源码165–168创建Gripper(0x07)与GripperJoystick(0x08)。这与整机输出夹爪CAN0x008不能直接混用。
- damiao.h676–698：手持模块反馈CAN ID=0x08；payload[0:2]大端adc1，payload[2:4]大端joy，byte4按键bit0–4，byte5 LED。
- arm_record_node.cpp439–444/529–534：adc1钳位0..4000，实际公式`(adc1-2000)*2/2000`产生约[-2,+2]rad，再填入J7；注释写±2.8798与实现不一致，接入时不能盲信注释。
- 580–604：输出角度用电机1..6加上述J7输入。左右各7维，夹爪另走joystick消息。
- 843–848：control_gripper_joystick发送CAN0x08的`[led,ff,ff,ff,ff,ff,ff,ff]`，不是整机夹爪位置命令。是否需要此请求才能回包待无运动诊断验证。
- 构造函数211–228会enable全部电机后再disable，因此禁止直接启动旧节点。原有XR-ARM enable/restore示例也未执行。

## 当前网页问题与下一步

现网页只支持达妙0x11..0x17反馈，J7还等待一个不存在/不响应的达妙电机；没有读取手持CAN0x08，所以双臂J7空，方向检测的14轴就绪门槛不满足。实测J1..6约46Hz、status0，部分拖动轴未稳定。

下一步用单独白名单读取器接手持反馈，分别展示adc1/joy/按键；检测有效、时序、回包布局，校准ADC中心/方向/比例并绑定J7输入，夹爪保持独立开合维度。仅参考解析/读状态，不复用初始化使能/运动/夹爪命令。方向按钮按当前检测范围显示具体原因，缺失轴不得冒充完整通过。

本轮开始的“仅6转轴”配置探索已保存var/checks/customer-cpu/source-topology-exploration，相关源码恢复线上原版本，未部署；不要继续把手持J7永久固定或补零。远端无配置/服务/脚本执行变化，没有电机发送。
