"""PermissionRequest(AskUserQuestion) hook：把题目交给 daemon，阻塞等设备作答。

键盘与设备并行，谁先答算谁。daemon 不在、设备未连或出错时不输出任何内容，交回终端对话框。
"""
from __future__ import annotations
import json
import os
import socket
import sys

SOCK = os.environ.get("CCHUD_SOCKET", os.path.expanduser("~/.cchud/daemon.sock"))


def request(payload: dict, path: str = SOCK, timeout: float = 600) -> dict:
    keep = {k: payload[k] for k in ("session_id", "tool_use_id", "tool_input") if k in payload}
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout)
        s.connect(path)
        s.sendall(json.dumps({"op": "ask", "payload": keep}, ensure_ascii=False).encode() + b"\n")
        data = b""
        while not data.endswith(b"\n"):
            part = s.recv(65536)
            if not part:
                break
            data += part
    reply = json.loads(data) if data.strip() else {}
    return reply if isinstance(reply, dict) else {}


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        if payload.get("tool_name") != "AskUserQuestion":
            return 0
        reply = request(payload)
    except (OSError, ValueError):
        return 0
    if reply:
        print(json.dumps(reply, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
