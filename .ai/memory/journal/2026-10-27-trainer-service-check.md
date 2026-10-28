# 示教采集端运行确认（10-27）

- intent: 用户要求把 xr-h1-lerobot 在示教采集端 192.168.3.49 上运行起来。
- result: 服务已在运行，无需重启或部署。HTTP 8092 与 HTTPS 8094 /api/v1/health 均 ok=true，role=trainer、capabilities 含 leader，discovery_error=null；线上 bundle index-GQ5KorLB.js 与本地 frontend/dist 一致；/api/v1/leader/devices 显示左右 USB 示教臂（ttyACM0/1）均在且绑定配置完好；leader/state 为未连接初始态（等待网页查询连接）。
- offline: 配对记录中 collector 为 192.168.3.23，10-23 18:23 后离线，.23/.53 均无响应；跟随录制/整机联动需先给 H1 上电，PC 纯示教片段不受影响。
- pitfalls: WSL SSH 公钥仍无 wlab@.49 授权，远程 systemctl 不可用；以 HTTP 判断服务状态。
- next: 浏览器打开 http://192.168.3.49:8092，网页内连接两侧示教臂后按 docs/handheld-capture-guide.md 操作。
- distilled: 2026-10-27
