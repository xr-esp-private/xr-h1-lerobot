> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# 官方采集与现有H1坐标对齐比较、流程简化
Updated: 2026-10-14
Status: in-progress

用户报告右JOY始终0，并希望比较官方ROS2与当前真机工程，简化零位/采集流程。仅状态GET、文件核查，不运动、不回零、不改标定/固件。

## 已确认

- 客户.29左右串口持续回包，右ADC约1883（会变化）、JOY=0；fresh=true，14维raw_ready=true，active标定null。JOY0是回包中的数值，不代表数据不存在。未经人工操作验证，不能确定传感器故障或校准缺失。
- 官方arm_record_node：USB-CAN读motor.Get_Position()；ADC按`(clamp(adc1,0,4000)-2000)*.001`生成J7。源码未对发布输入执行网页式逐轴零位采集；Start触发enable/restore_arm移动到配置姿态，不等于修改编码器零点。
- 官方向ROS2 `/record_data`发布28值，布局left_q7,left_v7,right_q7,right_v7；另发布`/left/joint_states`、`/right/joint_states`。PC原LeRobot消费者也有`/left_joint_states`等不同话题版本，不能只凭相似名称直接替换。
- 现有xr-h1-ros2由Driver1独占CAN，calibration_profile/driver_daemon将motor↔logical转换，body-gateway发布`/xr/arm/joint_states`。采集端不得重启旧application或向旧record_data发布运动。
- 当前平台已匹配官方原始输入数值，但又要求手动标定才显示逻辑角；两种坐标混在默认页面是复杂来源。raw_ready可录制observation-only，已有实现并不要求先标定；不能把这些输入标成真实H1已执行动作。
- 前期H1.47不可达；本轮用户提供.3.32，已核对为原SSH身份并读取生效标定SHA270f655a3403。实际14轴反馈有效，但驱动缺stream_protocol和已加载标定哈希；主臂active=null，因此仍不宣称物理坐标已对齐。

## 本轮工作与验收

| ID | 工作与可验收结果 |
| --- | --- |
| WF1 | 官方输入与H1逻辑角明确分开，默认主流程连接→看官方输入→录制，不要求14零位/方向先完成 |
| WF2 | 高级标定/跟随/导出收起，原入口和标定数据保留；没有隐式应用或清空 |
| WF3 | 手持JOY显示0且有收到反馈，增加2秒min/max/变化观察，不把不变或0误报掉线 |
| WF4 | 显示官方ADC计算公式和单位、J7不是H1实测位置，逻辑角待对齐时明确说明 |
| WF5 | CPU平台源码/Vue/状态与网页验收，保留用户草稿，只固定状态查询重连，不运动 |

ROS2对齐方向：沿用现H1状态和驱动唯一写者；可在明确坐标合同后给主臂加命名独立的ROS2输入适配，但ROS2本身不解决零位。在线H1标定已读回；新增只读跨机对照，不启用新的ROS运动接口，不把官方原始角直接作为现H1逻辑目标。后续一次确认主臂厂商坐标与H1逻辑坐标的方向/零偏后保存设备适配，日常采集不再重复逐轴标定。

验收：WF1–5完成。209项平台测试、Vue类型/构建通过；.29/.32线上静态及源码哈希通过。真实浏览器高级区默认收起、未标定仍可官方输入录制、右JOY0明确已收到及2秒范围0–0；无页面错误/网页POST。实际未录制/未改零位/未卸力/未运动。详见teleop-link.md、progress.md。
