#!/usr/bin/env bash
# Claude Code PermissionRequest(AskUserQuestion) hook：在 HUD 设备上作答，键盘可并行作答。
set -u
PYBIN="$(dirname "$0")/.venv/bin/python"
[ -x "$PYBIN" ] || exit 0
PYTHONPATH="$(dirname "$0")${PYTHONPATH:+:$PYTHONPATH}" exec "$PYBIN" -m cchud_daemon.ask_hook
