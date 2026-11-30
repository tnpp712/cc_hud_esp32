#!/bin/bash
# Antigravity HUD 启动器：带 CDP 调试端口打开 Antigravity，并拉起 antigravity-context-viewer 的 watcher（顶栏额度）。
# 未安装 watcher 时按普通方式打开，不开放调试端口；已在运行但未带端口时不强制重启，避免打断当前会话。
PORT=58321
APP=/Applications/Antigravity.app
AGENT="gui/$(id -u)/com.elviscjn.antigravity-context-meter"
LOG="$HOME/Library/Logs/antigravity-hud-launcher.log"

cdp_up() { /usr/bin/curl -sf -m 1 "http://127.0.0.1:$PORT/json/version" >/dev/null; }
app_running() { /usr/bin/pgrep -f "^$APP/Contents/MacOS/Antigravity" >/dev/null; }
watcher_installed() { /bin/launchctl print "$AGENT" >/dev/null 2>&1; }
watcher_running() { /bin/launchctl print "$AGENT" 2>/dev/null | /usr/bin/grep -q "state = running"; }
start_watcher() { watcher_running || /bin/launchctl kickstart "$AGENT" >>"$LOG" 2>&1; }

if ! watcher_installed; then
  # 调试端口允许本机任何进程以已登录身份操控 App，没有 watcher 使用就不开。
  /usr/bin/open -a "$APP"
  echo "$(date '+%F %T') 未安装 watcher，按普通方式打开" >>"$LOG"
  exit 0
fi
if cdp_up; then
  /usr/bin/open -a "$APP"
  start_watcher
elif app_running; then
  /usr/bin/open -a "$APP"
  /usr/bin/osascript -e 'display notification "当前窗口启动时未带调试端口，顶栏额度不可用。退出 Antigravity 后再用本启动器打开即可。" with title "Antigravity HUD"'
else
  /usr/bin/open -a "$APP" --args --remote-debugging-port=$PORT
  for _ in $(seq 1 40); do cdp_up && break; sleep 0.5; done
  start_watcher
fi
echo "$(date '+%F %T') cdp=$(cdp_up && echo up || echo down) watcher=$(watcher_running && echo running || echo stopped)" >>"$LOG"
