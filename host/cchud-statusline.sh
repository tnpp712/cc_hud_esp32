#!/usr/bin/env bash
# cchud-statusline.sh — Claude Code / Antigravity CLI statusLine 包装:渲染状态栏 + 把 JSON 投递给 daemon。
#
# 用法:cchud-statusline.sh [claude|antigravity](默认 claude)
# 双职责:(1) 渲染终端状态栏(优先沿用安装前的原 statusLine 命令;Claude 无原命令时用 ccstatusline,无 Node 再自行渲染);
# (2) 后台把 statusline JSON 透传给 cchud-emit.sh(采集模型、上下文、额度)。绝不阻塞、绝不弄坏状态栏。
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
CLIENT="${1:-claude}"
ORIG_FILE="${CCHUD_STATUSLINE_ORIG:-$HOME/.cchud/statusline-$CLIENT.cmd}"

# Claude 通过 stdin 把会话/额度 JSON 传进来,只读一次。
INPUT="$(cat)"

# 后台投递给 daemon(fire-and-forget,吞掉所有输出)。
printf '%s' "$INPUT" | "$HERE/cchud-emit.sh" "$CLIENT" Status >/dev/null 2>&1 &
disown 2>/dev/null || true

# 渲染真正的状态栏。
if [ -s "$ORIG_FILE" ]; then
  printf '%s' "$INPUT" | bash -c "$(cat "$ORIG_FILE")"
elif [ "$CLIENT" = claude ] && command -v npx >/dev/null 2>&1; then
  printf '%s' "$INPUT" | npx -y ccstatusline@latest
else
  # Antigravity CLI 接管前用内置状态栏（含额度）；Claude 无 Node 时同样兜底，自行渲染模型、上下文与额度。
  [ "$CLIENT" = antigravity ] && BRAND=Antigravity || BRAND="Claude Code"
  printf '%s' "$INPUT" | PYTHONPATH="$HERE" "$HERE/.venv/bin/python" -c '
import json,sys,importlib
try:
    print(importlib.import_module("cchud_daemon.adapters."+sys.argv[1]).render_statusline(json.load(sys.stdin)))
except Exception:
    print(sys.argv[2])' "$CLIENT" "$BRAND" 2>/dev/null || echo "$BRAND"
fi
