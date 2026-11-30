#!/usr/bin/env bash
# 从当前仓库启动；可通过 host/.env 设置设备地址和天气城市。
set -euo pipefail
cd "$(dirname "$0")"
if [ -f .env ]; then
    set -a
    source .env
    set +a
fi
# 已装 launchd 服务（KeepAlive）时交给 launchd 重启（地址与 Python 取自其 plist，不依赖 .env / .venv）；否则 pkill 后会被立即拉起，与新进程争抢进程锁和 BLE。
SERVICE="gui/$(id -u)/io.cchud.daemon"
if launchctl print "$SERVICE" >/dev/null 2>&1; then
    launchctl kickstart -k "$SERVICE"
    echo "已通过 launchd 重启 io.cchud.daemon（设备地址取自该服务 plist，日志见 ~/.cchud/daemon.log）。"
    exit 0
fi
# 先检查运行条件再停旧进程，避免新环境缺东西时把原本能用的 daemon 也停掉。
if ! .venv/bin/python -c 'import bleak, cchud_daemon.cli' 2>/dev/null; then
    echo "缺少 Python 环境或依赖，请在仓库根目录执行：" >&2
    echo "  uv venv host/.venv --python 3.13" >&2
    echo "  uv pip install --python host/.venv/bin/python -r host/requirements.txt" >&2
    exit 1
fi
if [ -z "${CCHUD_ADDR:-}" ]; then
    echo "缺少设备地址 CCHUD_ADDR。每台 Mac 的地址不同，请先执行：" >&2
    echo "  host/.venv/bin/python host/push_quota.py --discover" >&2
    echo "再把结果写入 host/.env（CCHUD_ADDR=<UUID> 与 CCHUD_USE_V7=1）。" >&2
    exit 1
fi
# 可重复执行（等效 restart）：先停掉本机已在运行的 daemon，含旧脚本 start-codex-hud.sh 启动的进程；最多等 5 秒释放进程锁与 BLE。
if pkill -f "cchud_daemon.cli daemon"; then
    echo "已停止旧的 HUD daemon，正在重启…"
    for _ in $(seq 1 50); do
        pgrep -f "cchud_daemon.cli daemon" >/dev/null || break
        sleep 0.1
    done
    pkill -9 -f "cchud_daemon.cli daemon" || true
fi
exec .venv/bin/python -m cchud_daemon.cli daemon
