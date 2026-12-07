> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# 双臂实时链路与平滑插补修复
Updated: 2026-10-15
State: deployed / physical-acceptance-pending

用户实测双臂同时运动有 ROS2 确认中断与顿挫。原实物日志约12–16Hz、最长0.57秒空档；绝对逻辑角坐标本身不要求阶梯运动。代码/部署已完成，不能据软件压测宣称实物全臂手感验收通过。

## 实现

- target/ack改为UInt8MultiArray压缩签名包，wire_version=2；HMAC校验原逻辑内容，解压65KB上限、损坏/截断拒绝，双方版本与实际DDS数据端点就绪后才连接。probe仍String。Cyclone MaxMessageSize1200B/FragmentSize1024B避免业务UDP超过MTU产生IP分片。
- 不录制source跟随使用内存会话+256帧有界后台审计，不逐帧读写SQLite或fsync；写盘失败/队列满结束跟随，先停驱动再封存日志，重启不恢复运动。录制和legacy仍同步持久，其性能需独立验收。
- native source stream增加40ms/最多16帧缓冲，50Hz在已收到的授权绝对角与速度之间插值；断流只保持最后目标，不外推新角。J7 hold、标定限位、温度力矩、TTL和人工停止保持。
- 去除“ACK落后30序号”停止条件；新鲜且序号推进的签名确认不因积累序号差结束。仍保留0.5秒无新确认停止，重复/重放不能刷新确认时间。
- 网页新增实际接收Hz、发送/确认序号和ACK往返延迟，错误显示确认年龄与序号。
- 两端WiFi原省电均开启；已将活动NetworkManager配置powersave设为2并即时关闭网卡省电，未重启网络/IP/SSID/AP。原值见var/checks/customer-cpu/wifi-power-20261015.json。
- DriverCore Joint/Gripper/Bus改为拿到状态锁后再采当前时间，防止并发反馈时间戳超前而出现负反馈年龄/无效状态。并发回归在旧实现稳定触发断言，修复后本地/H1通过；所有assert测试在Release构建保持启用。

## 验证与线上

平台293pytest；Vue类型/构建、fixture与真实网页只读连接通过；native本地/H1正式9ctest通过。两端当前bundle index-DI9lg-9s.js，SHA f206cfbfed6a88d3aabadb966069be1ef29f0ce001c3b29690a2acc0db90de6f；native正式binary SHA 6f961c1aefa3f602f4d68d8fecb7a1e89e16d01e0ec089c903e4c26155fc7f7f。

| 跨机FakeDriver完整双臂报文 | 65秒主动停止 | 150帧断流 |
| --- | --- | --- |
| 发布/接收Hz | 49.64 / 42.38 | 49.36 / 48.70 |
| ACK往返中位ms | 38.06 | 26.99 |
| 观察到的最大ACK间隙ms | 351.54 | 88.49 |
| 最终状态 | STOPPED | EXPIRED |

65秒发送3250帧/接收2775帧，最新ACK3250；完整包最大815B。伪造/重放忽略、无数据集。首次同长测试在停止前HTTP查询耗时导致已停输入后TTL到期，证据归档rt-full-payload-3250-harness-expiry-20261015.txt；修正工具先Stop后取统计，重测如上。初次ByteMultiArray字节布局不兼容已改UInt8与兼容解码，双端decode_errors=0。

用户在补丁期间自行发起硬件会话91ca8b...，约21秒后driver_ended_or_state_stale；该会话没有保存失败瞬间完整状态，不能证明就是时间戳竞争。已修复可复现的竞争，仍需现场复测实际停止原因与手感。未由代理启动本轮真实运动。无线仍有约0.35秒偶发ACK间隙，40ms插补不保证消除长空档。

正式服务/源码/静态哈希、标定不变、空活动槽及USB仅查询已核对。证据var/checks/customer-cpu/rt-follow-acceptance-20261015.json；Native备份/home/wlab/xr-h1-project/.runtime/stream-install-before-publish-20261015T080441Z。当前地址trainer192.168.3.49/collector192.168.3.53。无commit/push。

配置依据：[Cyclone DDS配置参考](https://cyclonedds.io/docs/cyclonedds/latest/config/config_file_reference.html)、[数据路径配置](https://cyclonedds.io/docs/cyclonedds/latest/config/data-path-config.html)。
