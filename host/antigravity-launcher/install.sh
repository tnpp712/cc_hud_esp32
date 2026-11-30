#!/bin/bash
# 生成 ~/Applications/Antigravity HUD.app：点击即运行同目录 launch.sh（App 内保存一份副本，更新后重新执行本脚本）。
# 只覆盖本脚本生成过的同名启动器，不碰 /Applications/Antigravity.app 本身。
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC_APP=/Applications/Antigravity.app
DEST="$HOME/Applications/Antigravity HUD.app"
BUNDLE_ID=local.antigravity-hud.launcher
PLIST="$DEST/Contents/Info.plist"

[ -d "$SRC_APP" ] || { echo "未找到 $SRC_APP，请先安装 Antigravity。" >&2; exit 1; }
if [ -e "$DEST" ]; then
  current="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$PLIST" 2>/dev/null || true)"
  [ "$current" = "$BUNDLE_ID" ] || { echo "$DEST 已存在且不是本启动器，未覆盖。" >&2; exit 1; }
  rm -rf "$DEST"
fi
mkdir -p "$HOME/Applications"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
echo 'do shell script quoted form of (POSIX path of (path to resource "launch.sh")) & " >/dev/null 2>&1 &"' > "$tmp/main.applescript"
/usr/bin/osacompile -o "$DEST" "$tmp/main.applescript"
install -m 755 "$HERE/launch.sh" "$DEST/Contents/Resources/launch.sh"
# 沿用 Antigravity 图标；删掉 applet 自带的 Assets.car 与 CFBundleIconName，否则 Finder 仍显示脚本图标。
cp "$SRC_APP/Contents/Resources/icon.icns" "$DEST/Contents/Resources/applet.icns"
rm -f "$DEST/Contents/Resources/Assets.car"
/usr/libexec/PlistBuddy -c 'Delete :CFBundleIconName' "$PLIST" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier $BUNDLE_ID" "$PLIST" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleIdentifier string $BUNDLE_ID" "$PLIST"
/usr/libexec/PlistBuddy -c 'Set :CFBundleName Antigravity HUD' "$PLIST"
/usr/bin/codesign --force --deep -s - "$DEST" >/dev/null 2>&1
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$DEST"
echo "已生成 $DEST"
if /bin/launchctl print "gui/$(id -u)/com.elviscjn.antigravity-context-meter" >/dev/null 2>&1; then
  echo "检测到 antigravity-context-viewer watcher：启动器会带调试端口打开并拉起 watcher（顶栏额度）。"
else
  echo "未检测到 antigravity-context-viewer watcher：启动器按普通方式打开，不开放调试端口。"
fi
