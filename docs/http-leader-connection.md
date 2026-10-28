# 局域网 HTTP 示教连接修复
Updated: 2026-10-14
Status: in-progress（代码与接口验证完成，浏览器点击验收 OPEN）

用户报告192.168.3.29网页点击连接左臂仍未连接；继承禁止机械臂运动要求，本轮只允许被动读取，不自动卸力/查询。

| 验收 | 预期 | 证据 |
| --- | --- | --- |
| WEB1 | HTTP下请求生成不依赖randomUUID | 改用现有platform-api.key；Node VM只有getRandomValues时POST构造通过；Vue类型/构建通过 |
| WEB2 | API默认passive_only=true，确认协议/匹配反馈后仍零TX，release拒绝 | 3项新增回归+全套156 pytest通过 |
| WEB3 | 客户双串口可通过网页所用API打开 | 双路connected=true、passive_only=true、error=null；3秒seq=0；随后全部disconnect |
| WEB4 | 线上资源是新产物、IP公告正确 | 6文件哈希一致；HTTP JS哈希/特征通过；host=.29，discovery_error=null |
| WEB5 | 浏览器按钮实际点击、卡片显示和报错可见 | CUA创建页超时，尚未完成；用户刷新后复验，仅接收模式 |

不改硬件参数/标定、不使能/失能/查询，不启动H1控制。真实电机反馈仍待供电/CAN/协议确认。测试绑定参考用户截图9.1左/9.2右，仅软件标签，尚无物理左右验证。
