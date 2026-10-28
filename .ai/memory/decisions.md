# 决策记录

## D-006 角色工作台与后台会话为状态来源（2026-10-16）
- decision: trainer默认示教工作台、collector默认运行监控；连接和首次标定保留在工作台，低频维护/配对折叠，移除3项工程工具UI。页面切换保留组件，刷新从job/session恢复目的和录制状态，双端跨页停止始终可访问。
- reason: 页面局部ref和重复入口无法反映后台仍在执行的真实状态，sealed/FAILED/超时不能统一显示成功。
- impact: App、LeaderPage、LeaderFollowPanel、RobotMonitor与follow-status白名单响应。

## D-007 独立夹爪标定与局部配置合并（2026-10-16）
- decision: JOY夹爪映射采用可复用左右两步采集组件，嵌入完整首次向导第三步；同时保留仅重测夹爪快捷入口。工作台直接连接双臂，不要求切设备页。单侧更新合并另一侧，停用也保留合法端点。J7当前mapped，覆盖D-003的初期hold状态。
- reason: 用户明确纠正首次连接/方向/夹爪不应拆散；维护夹爪又无需重做全部关节，复用同一向导兼顾完整流程与局部重测。
- impact: GripperCalibration、leader_api、mapping；不变更Driver1控制协议或本轮自动发运动。

## D-001 同源双角色与环境隔离（2026-10-15，既有设计审计）
- decision: collector/trainer共享平台代码，由配置区分；平台与ML分别使用虚拟环境，训练auto选择CPU/CUDA。
- reason: 新板可复用代码，ARM采集端与CPU/GPU训练端依赖各自锁定；无GPU不等于采集端。
- impact: core、discovery、training、tools/ml_runtime.py与config/locks。

## D-002 ROS目标流、HTTP生命周期与单CAN写者（2026-10-15，既有设计审计）
- decision: HTTP8092服务网页，配对TLS8094启停/密钥，ROS2独立domain81传位置/速度/签名ACK，Driver1 D-Bus负责CAN执行。
- reason: 连续目标不经每帧HTTP；复用已标定整机执行器，避免第二CAN控制栈。
- impact: ros_transport、follow_sender、follow_execution、tools/ros与driver_bridge；native在相邻仓库。

## D-003 绝对逻辑角、J7保持与持续原速（2026-10-15，用户追加要求）
- decision: 绝对角不保留双方起点offset；速度用映射后的反馈，不加网页速度/总时长选择；J7可冻结会话初始角。
- reason: 用户要求示教与整机角度对应且动态跟速，不使用末端滚轮映射。
- impact: leader/mapping、follow_sender、follow_execution；原有限模式继续兼容。

## D-004 实时路径不等待持久化（2026-10-15）
- decision: 非录制source内存会话+256项异步审计，停止先驱动Halt再封存；40ms授权目标插补、不外推。
- reason: 同步SQLite/fsync和无线目标间隔导致顿挫；仅插补已接受目标，保持TTL与故障停止。
- impact: follow_audit、follow_execution、native stream_trajectory；录制路径另行验收。

## D-005 记忆路由保留既有规则（2026-10-15）
- decision: AGENTS仅追加路由，规则/记忆分层，既有工程文字原样保留；不自动提交。
- reason: 用户明确要求初始化同级项目；既有权限与机器人协议不能被模板覆盖。
- impact: .ai及AGENTS，初始审计不将文档历史陈述当作当前运行证据。

## D-008 模型部署统一表单与精确跨机权限（2026-10-16）
- decision: trainer选择整机再选真实训练模型版本，单一部署操作按传输校验→安装执行；版本表只读，策略试跑收高级；synthetic/烟雾样例显式标注，不走主实机部署入口。
- reason: 用户明确反对每模型重复目标/部署控件；已配对trainer的TLS身份不是admin，后端必须明确允许collector安装/读取并保留合同验证，不能仅mock前端。
- impact: App、FollowControlPanel、app.py installation权限、TLS与部署fixture；名称变更只改config及同device_id显示元数据，身份/配对不变。

## D009 — 回零提速保留实际速度门禁（2026-10-16）
目标轨迹10°/s与实际速度20°/s是独立约束。启动超速后先平滑目标起步并补故障证据，保留即时实测保护；不能把合成位置跟随测试当作真实动力学证明，不能据笼统报警提高阈值。

## D010 — 取景预览独立于录制（2026-10-23）
- decision: 三路预览复用collector现有JPEG/ROS相机缓存，通过trainer配对只读代理；单路独立有界刷新，离屏/隐藏暂停，不开启录制或新增相机订阅。
- reason: 操作者佩戴示教臂前需要直接检查取景；不能为了看画面启动跟随/采集。前端预览频率独立于数据录制频率。
- impact: CaptureCameraPreview.vue、HandheldCapturePanel.vue及app.py精确相机GET代理。

## D011 — 首次准备后直接卸力跟随调整（2026-10-23，用户纠正）
- decision: 首次双方回零完成后提醒支撑并卸力，进入未录制的ADJUSTING实时跟随；J7滚轮与双方姿态差不得阻止该连续原速手柄会话的调整/开始录制。第一段按键只开录制；正常停止仍原位保持，后续开始提醒再卸力恢复同sid。
- reason: 滚轮当前角度未知且示教臂受力时整机手腕无法通过跟随调整，先要求调齐再卸力形成操作闭环死锁。替代先前“保持期间调滚轮、按开始前做全14姿态门槛”的实现。
- impact: handheld_capture、follow_execution的capture_control、HandheldCapturePanel与离线adjusting语音；反馈/版本/限位/TTL及故障停止保留。不能在HELD活动现场直接重启发布。

## D012 — 采集起始姿态独立于标定（2026-10-23，用户确认）
- decision: 人工摆位后保存独立起始姿态，绑定USB/标定/映射/目标整机合同；每轮准备和每段保存后双方5°/s受限返回并保持，按开始才卸力录制。返回沿用Reader保持租约及同一整机sid/ROS代次，不录回程；无有效姿态时禁止默认回0°。
- reason: 桌面环境中标准零位不便操作，用户明确改用自己设置的姿态。J7示教滚轮被动，仍手动且无一致性录制门槛。
- impact: capture_pose/handheld_capture/capture_hold/follow_execution及UI；扩展旧仅返回零位约定，不修改标定或新增CAN写者。新语音文件离线压扩限峰，播放流100%。

## D013 — 先真实跟随调姿，再记录起点（2026-10-23）
- 用户必须看到整机实物位置才能决定起点是否合适；已存姿态不能作为首次调姿入口前置条件。
- 显式setup_pose进入同sid不录制跟随；记录键先冻结示教源，等整机J1–J6持续到位并保持，保存双方实际姿态后进入可录制HOLDING。J7无差值门禁。
- 删除旧空闲盲存API路径，避免把尚未跟随验证的映射目标误当整机实际起点；既有有效起点仍可直接启用返回。


## D014 — 轨迹镜像=两侧标定逻辑角换算（2026-10-28，现场校正）
- decision: 删除猜测符号表MIRROR_SIGN；镜像=demo原始→逻辑角(减零位/乘方向)→对侧原始。唯一约定"对称姿态=两侧逻辑角相等"（J1外展实测确认）。零位偏差隐患同时消除。
- reason: 旧(-1,1,-1,..)符号表为纸面假设，现场右臂同向运动证伪；两侧标定已含全部所需信息。
- impact: handheld_capture._mirror_path、finish_trajectory；已存轨迹需按新算重算（.49已做）。

## D015 — 轨迹回放=倒带播放（2026-10-28，用户明确语义）
- decision: 回放按录制节拍(5Hz)倒放，相邻记录点线性插值50Hz连续推进；30°/s限速兜底；执行误差≥0.1rad暂停计时(反馈跟步)；仅末点整定。拒绝护送式逐点5°/s+整定。
- reason: 用户"回去=把轨迹从后往前播放就行"；匀速自走目标+0.15rad漂移保护曾致回放中途FAULT两次。
- impact: capture_hold.return_to_waypoints(period)/tick插值分支；正向GOING_SAFE与测试端点共用。

## D016 — 软限位=钳位语义（2026-10-28，用户决策，驱动侧）
- decision: xr-h1-ros2流目标超限钳位到限位继续跟随(不拒收不断流)；开流允许限位外起点(保留0.05rad对齐)；走廊并入限位带；开流目标同步钳位。反馈被外力顶出仍limit-hold受力冻结、回带自愈。
- reason: 用户"限位只是保证不超限制，超出=等于限制角度，不干扰正常运动"；此前stream_target_invalid拒收杀会话+限位外无法开流卡死。
- impact: driver_daemon.cpp 4处+step_policy放行；隔离构建ctest全过，上线需托臂确认。

## D017 — 架构选择必须先问用户（2026-10-28，ROS2/HTTP教训）
- decision: 跟随通道维持ros2；http校验保留放宽(ros2|http)但默认ros2。任何通道/架构级切换必须先给方案征得同意。
- reason: DDS数据面疑似断裂时我未询问即切HTTP，用户"你问过我了吗"。后续诊断证明robot-link兜底误读+CLI测试缺陷导致误判(数据面实际通畅)。
- impact: follow_execution校验、ros_transport AllowMulticast=spdp,asm；诊断教训入FAQ。
