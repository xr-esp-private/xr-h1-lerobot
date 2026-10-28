# 双臂确认中断与顿挫修复

- date: 2026-10-15
- intent: 用户反馈“两个手臂一起控制，ROS2目标确认中断，结束跟随”，绝对逻辑角“一卡一卡”。
- files:
  - src/xr_lerobot/ros_transport.py、tools/ros/: wire2 UInt8压缩签名、MTU、实际端点就绪、重放拒绝、统计。
  - src/xr_lerobot/follow_sender.py、follow_execution.py、follow_audit.py: 新鲜推进ACK、非录制source内存会话/异步有界审计。
  - frontend/src/LeaderFollowPanel.vue: 实际接收Hz、ACK往返与序号。
  - tools/check_ros_follow.py: 完整尺寸双臂FakeDriver压测，Stop先于HTTP统计。
  - 相邻xr-h1-ros2/src/xr_arm_driver: 40ms授权角插补，DriverCore锁内采时钟、优化构建测试断言启用。
- data: 左右逻辑q/v、签名目标/ACK、诊断JSONL；H1原标定与J7hold不改。
- verification: 293pytest、Vue构建/browser、9native本地/H1正式通过；65秒软件发布49.64Hz/接收42.38Hz，ACK中位38.06ms，Stop/断流通过。
- pitfalls: ByteMultiArray在部分ROS构建返回list[bytes]，改UInt8并兼容解码；仅序号落后误停；逐帧fsync阻塞；测试先HTTP GET再Stop使输入停止后TTL过期；RelWithDebInfo默认NDEBUG会屏蔽assert；时钟锁外读取可让新反馈年龄为负。
- decision-links: D-002、D-003、D-004。
- follow-ups: 用户硬件91ca8b...在竞争补丁前driver_ended_or_state_stale，未捕获瞬时状态，不能确定根因；最新实物与录制性能另验，无线仍有长间隙。

distilled: 2026-10-16
