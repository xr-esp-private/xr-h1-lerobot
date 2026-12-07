> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# 示教速度未就绪与卸力阻塞（2026-11-05）

只读诊断，未重启、未卸力、未发送运动。

示教机.29任务d45d4230ecad40f2b518fe1cd3343e61于北京时间17:23:38 CANCELLED，error=示教逻辑速度尚未就绪，末ROS发布seq11684/ack11679。逻辑速度来自reader最近.12秒历史均值，但position raw_valid反馈新鲜度允许.2秒；因此存在位置有效而速度None的窗口。mapping.preview_velocity任何活动映射速度None立即抛ValueError，sender adaptive分支直接调用、未按瞬态反馈缺失处理，导致任务异常结束。未记录具体缺失轴/年龄，不能断言本次唯一触发就是120..200ms间隙；也可能valid/标定状态失效，需补该上下文。

状态接口：capture enabled=false/stateDISABLED，holding HELD仅right，unpower.error=请先等待双方示教臂保持确认；leader.following/recording均None。disable路径单臂模式发现有return_trajectory后调用hold.return_to_waypoints，而后者要求左右两侧均HELD，半保持状态被拒绝；Leader.busy又以capture_hold.active拒绝disconnect/connect，形成恢复阻塞。应支持部分保持下的显式托住卸力，不强迫先跑双侧轨迹；断开后残留租约应有独立故障恢复，不把失去反馈等同已卸力。

内核17:25:48 USB Hub及两个CAN断连、17:25:53重枚举；用户明确这是因UI无法恢复而手动拔CAN，发生在故障后，不能当作原始原因。当前两侧arm.connected=false/EIO是拔线后的状态。保留源错误及段a9c71cf6551e4816809ceabbba18d2ab，不将其当完整示教成功。

修复方向：补速度未就绪轴/年龄日志；位置有效但短暂缺速度时安全保持并有界等待，不凭空填速度继续动态跟随；真正断联仍停跟随。部分保持卸力从正常双臂回程分离，恢复入口不依赖双侧HELD。现场支撑确认前不执行失能或服务重启。

证据var/checks/teacher-velocity-fault-20261105.log、teacher-velocity-fault-state-20261105.json；后续补查unpower.error见本报告。状态diagnosed-not-fixed。
