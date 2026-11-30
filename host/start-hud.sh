#!/usr/bin/env bash
# 从当前仓库启动；可通过 host/.env 设置设备地址和天气城市。
set -euo pipefail
cd "$(dirname "$0")"
if [ -f .env ]; then
    set -a
    source .env
    set +a
fi
# 可重复执行：先停掉已在运行的 daemon（等效 restart），最多等 5 秒让它释放单实例锁与 BLE 连接。
if pkill -f "cchud_daemon.cli daemon"; then
    echo "已停止旧的 HUD daemon，正在重启…"
    for _ in $(seq 1 50); do
        pgrep -f "cchud_daemon.cli daemon" >/dev/null || break
        sleep 0.1
    done
    pkill -9 -f "cchud_daemon.cli daemon" || true
fi
exec .venv/bin/python -m cchud_daemon.cli daemon
