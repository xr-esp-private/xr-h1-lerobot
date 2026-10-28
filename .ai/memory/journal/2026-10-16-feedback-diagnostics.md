# 左侧示教反馈中断与提示修复

- date: 2026-10-16
- intent: 用户反馈遥控中断并出现未标定等叠加提示，随后要求去掉设备与标定TAB。
- evidence: 左J1–J7约670秒无反馈，右约16ms；active适配及USB匹配。串口重开6秒无效；用户将左USB插回原口后1秒恢复14轴valid=true。具体电气原因未确定。
- files: reader.py新增calibration_ready/readiness_errors；mapping.py与follow_sender.py精确报错；teleop_link.py缺输入只报本地原因/现场提示改warnings/设备信息白名单；App/LeaderPage/LeaderFollowPanel/RobotLinkPanel去设备TAB、维护回工作台、同值刷新不清确认、恢复只GET重检。
- verification: 此阶段315pytest、Vue、浏览器恢复/同值确认fixture、独立Reviewer pass，双端上线且查询连接保留；最终版本由后续models-ui记录覆盖。
- pitfalls: valid=false不等于未标定；connected与TX增长不等于CAN回包；watch返回新数组会重复清确认；peer数据库对象含凭据不能直接返回浏览器。
- follow-ups: 若断流复发需继续区分适配器/线缆/CAN/供电；仅确认原口重插恢复。未自动运动/commit/push。

distilled: 2026-10-23
