#!/usr/bin/env bash
# 关闭整机 WiFi 省电模式(新机器人部署时执行一次)。
# 背景:RK板WiFi省电会把帧攒批发送,遥测/观测传输出现百毫秒到秒级抖动
# (2026-11-03 实测:单帧320KB从0.13~3.4s波动降到稳定0.08~0.12s)。
# 幂等:重复执行无害。用部署清单已放行的 sudo install/systemctl,无需密码。
set -euo pipefail

UNIT=/etc/systemd/system/xr-wifi-nosave.service
IW=$(command -v iw || echo /usr/sbin/iw)
[ -x "$IW" ] || { echo "[wifi-nosave] 缺少 iw 工具" >&2; exit 1; }

# 收集存在的 wlan 接口,逐个生成 ExecStart
EXECS=""
for dev in $($IW dev | awk '/Interface/{print $2}'); do
    EXECS="${EXECS}ExecStart=-$IW dev $dev set power_save off\n"
done
[ -n "$EXECS" ] || { echo "[wifi-nosave] 未发现无线接口"; exit 1; }

printf '[Unit]\nDescription=Disable WiFi power save (robot telemetry latency)\nAfter=network.target\n\n[Service]\nType=oneshot\n%bRemainAfterExit=yes\n\n[Install]\nWantedBy=multi-user.target\n' "$EXECS" > /tmp/xr-wifi-nosave.service

sudo -n /usr/bin/install -m 0644 /tmp/xr-wifi-nosave.service "$UNIT"
sudo -n /usr/bin/systemctl daemon-reload
sudo -n /usr/bin/systemctl enable --now xr-wifi-nosave
sleep 1
for dev in $($IW dev | awk '/Interface/{print $2}'); do
    echo "[wifi-nosave] $dev: $($IW dev "$dev" get power_save)"
done
echo "[wifi-nosave] 完成(重启后由 systemd 自动生效)"
