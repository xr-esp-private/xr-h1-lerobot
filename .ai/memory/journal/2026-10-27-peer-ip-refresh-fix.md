# 对端 IP 变化不自动刷新的修复（10-27）

- intent: 用户报告整机端 IP 变化后示教端不刷新，怀疑地址写死。
- root-cause: 两级失效。① 各端 config/local.json 的 host 是部署时人工写死的 IP；整机端 DHCP 从 .23 变到 .20 后，其 Zeroconf(interfaces=[旧IP]) 绑定报 Errno 19，mDNS 完全不公告，identity.url 仍是 .23。② trainer 心跳只探测已存 peer_url，等不到公告就永远超时。该网段 IP 已三变（.53→.23→.20）。
- recovery: SSH 可达 wlab@192.168.3.20（WlabRobot，密钥有效）；无活动任务，改 config host 为 .20 并重启 xr-lerobot 后，trainer .49 收到公告自动把配对记录刷新为 .20，connection=online。
- fix: core.interface_ipv4/detect_lan_host——配置 host 不在网卡上时优先取同 /24 候选，其次 192.168/16、10/8，排除 lo/docker/veth 等虚拟口；Platform 覆盖 host、记 host_autodetected 事件，identity 增 host_source；探测失败则 host_is_real=False 仅监听不公告（防止把死地址灌给对端）。discovery 绑定失败回退全接口；update_service 用公告的 peer_port；新增 resolve_peer（显式 mDNS 查询指定配对设备），心跳每 6 轮（约 30 秒）及探测失败时重查，指纹一致即刷新 peer 地址。
- verification: 新增 tests/test_discovery.py 10 用例；全量 375 通过（test_leader shutdown 用例全量下偶发一次抖动，复跑通过，与本改动无关的本机时序问题）。本机 WSL trainer 实测：配置 .41 不在网卡，重启后自动变 .11、host_source=autodetected、discovery_error=null。整机端 .20 已 rsync 同规则部署并重启，health 正常、trainer 仍 online。
- deploy-gap: trainer .49 SSH 公钥未授权，代码未上；需在现场执行 tar-over-ssh + sudo systemctl restart（见 active）。.49 上线前，整机端再换 IP 时 trainer 仍不能自愈（但整机端自己已会公告真实 IP，旧 trainer 也能靠公告更新，缺口仅剩"错过公告"场景）。
- pitfalls: mDNS 公告/重查都不过路由器，跨 /24 两端互相发现不了（现有设计）；AP 隔离组播会同时废掉公告与重查，那需要主动扫网，本轮未做。.env.xr-sync 仍指向 Mac/.23，与 lerobot 部署无关，未动。
- distilled: 2026-10-27
