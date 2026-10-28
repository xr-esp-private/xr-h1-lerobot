# 训练端示教入口检查

- intent: 用户要求启动192.168.3.49训练端的示教程序。
- result: HTTP首页200，/api/v1/health返回ok=true，identity确认name=训练与示教、role=trainer、capabilities含leader；现有服务已运行，无需重启。已请求在Codex打开网页，工具返回queued。
- pitfalls: WSL和Windows默认SSH密钥均未获wlab授权；SSH失败不能视为网页服务停止，应先检查HTTP。未发送运动或回零请求。
- next: 直接访问http://192.168.3.49:8092进入默认示教工作台。
- distilled: 2026-10-23（本次入口检查已记入active）
