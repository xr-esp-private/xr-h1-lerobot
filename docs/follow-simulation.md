# L08a：无示教臂的跟随协议联调

Status: completed（L08a 协议模拟验收；L08 真实跟随仍未完成）
Updated: 2026-10-12

用户暂未接示教臂，希望先进行下一阶段。本阶段开始时 Driver1 只有有界 MoveJoints，不能以高频重复调用代替连续跟随。2026-10-12 后续已完成流式执行、接受动作/视觉采集及策略软件闭环，见 [follow-execution.md](follow-execution.md)；真机驱动尚未更新，物理验收继续OPEN。先交付可独立验收的 L08a，不降低原 L08 的实机标准。

## 当前功能

PC **示教 → 无示教臂联调**：默认本机模拟接收端，无需 USB/H1/GPU；可选已配对 H1，通过固定证书 TLS8094 做相同协议联调。后台20个合成14维rad目标，重复发送验证去重，再检查显式停止和独立会话断流超时。日志弹窗显示进度/结果。关闭网页不取消；停止按钮取消任务并尝试结束会话，网络断开由接收端 watchdog 结束。

此功能没有真实运动开关，不调用 Driver1、ROS、CAN 或已有 VLA/actions，不生成数据集、模型或 trainable 标签。±1rad 是模拟测试范围，不代表 H1 软限位；profile/mapping 为明确 synthetic 版本，不代替两臂实测标定。

接收会话持久记录 ACTIVE/STOPPED/EXPIRED/INTERRUPTED；目标按14个名称重排、有限值/rad/序号/版本校验。同序号相同内容重试不重复接收且不延长watchdog；同序号不同内容/旧序号拒绝。新进程中旧ACTIVE变INTERRUPTED，不自动恢复。接收端使用自己的单调时钟超时，不比较跨主机单调时间。

接口：采集端 `/api/v1/follow-simulation` POST开始（必须X-Idempotency-Key、mode=simulation、unit=rad、ttl_ms100–3000、两个版本）；`/{id}` GET状态、`/{id}/targets` POST目标、`/{id}/stop` POST结束。仅collector本机管理员或已配对trainer，peer只能改自己会话。PC `/api/v1/follow-tests` 创建后台任务，target_device_id为空为本机；日志/取消/清理沿用jobs接口。

## 验收

| ID | 触发 | 可观察结果 | 证据 |
| --- | --- | --- | --- |
| L08a-1 | 无USB、无H1时本机联调 |20目标接收、重试去重、显式停止、断流超时通过；无驱动调用/数据集 |test_follow_simulation.py，线上本机任务 |
| L08a-2 |坏名称、NaN/bool、错单位/版本/乱序 |拒绝，接收计数不增加 |参数化测试 |
| L08a-3 |重复创建、结束后重试、重启 |复用原ID、不自动恢复，ACTIVE→INTERRUPTED |接收器测试 |
| L08a-4 |角色/其他owner调用 |拒绝越权与live/execute模式 |API/owner测试 |
| L08a-5 |已配对PC→H1 |相同序列/停止/断流通过，记录往返耗时 |PASS：2026-10-12 任务 ec8b7097d362491cafbd9ebfd5e7eda3；var/acceptance-follow-network.json |

测试：111平台测试（新增17项）通过，Vue类型检查/生产构建通过。实现 follow_simulation.py/follow_api.py/FollowTestPanel.vue。H1恢复后已apply remote；跨机任务ec8b7097d362491cafbd9ebfd5e7eda3成功，20目标/重试去重/STOPPED/EXPIRED均通过，execution=false。双端63个源码/配置/工具/静态文件哈希一致、原8088控制台健康。此结果验证跨机模拟协议，不代表实机跟随完成。

## 后续顺序

1. 已完成：H1恢复后 `tools/xrctl lerobot apply remote`，校验线上源码/static哈希并通过PC→已配对H1模拟网络验收。
2. 软件已完成（见follow-execution.md），物理部署/验收待后续：在Driver1单写者内实现双臂Begin/Update/Finish/Halt流式会话及watchdog/更新确认/控制权互斥，解决连续更新与有界命令槽冲突；用fake CAN验证，不启动第二CAN写入者。
3. 接真实示教臂，完成左右绑定与独立42项标定；完成起始对齐、断线停止和小幅真实跟随。
4. 保存H1实际接受动作、实测角及相机时间/缓存年龄，验证时序后导出真实trainable，再做任务训练与推理。
