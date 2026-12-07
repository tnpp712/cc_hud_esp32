from __future__ import annotations
import asyncio
import json
import os
from typing import Awaitable, Callable
from .event import CcHudEvent
from .registry import AdapterRegistry

OnEvents = Callable[[list[CcHudEvent]], Awaitable[None]]


class SocketServer:
    """监听 Unix domain socket,把 hook 投递的 JSON 规范化为事件。"""

    def __init__(self, path: str, on_events: OnEvents, registry: AdapterRegistry, on_status=None,
                 on_ask=None, on_press=None, on_raw=None) -> None:
        self._path = path
        self._on_events = on_events
        self._registry = registry
        self._on_status = on_status
        self._on_ask = on_ask          # 阻塞式：等设备作答后回写 hook 输出
        self._on_press = on_press      # 虚拟按键
        self._on_raw = on_raw          # 规范化前观察原始 hook 事件（撤题用）
        self._server: asyncio.AbstractServer | None = None

    async def _handle(self, reader: asyncio.StreamReader,
                      writer: asyncio.StreamWriter) -> None:
        try:
            line = await reader.readline()
            if not line:
                return
            raw = json.loads(line.decode("utf-8"))
            if raw.get("op") == "status" and self._on_status:
                writer.write((json.dumps(self._on_status(), ensure_ascii=False) + "\n").encode())
                await writer.drain()
                return
            if raw.get("op") == "ask" and self._on_ask:
                reply = await self._on_ask(raw.get("payload") or {})
                writer.write((json.dumps(reply, ensure_ascii=False) + "\n").encode())
                await writer.drain()
                return
            if raw.get("op") == "press" and self._on_press:
                await self._on_press(str(raw.get("kind", "")))
                return
            if self._on_raw:
                self._on_raw(raw)
            evs = self._registry.normalize(raw)
            if evs:
                await self._on_events(evs)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            pass                                  # 脏行或超长行忽略,不崩溃
        finally:
            writer.close()
            await writer.wait_closed()

    async def start(self) -> None:
        if os.path.exists(self._path):
            os.unlink(self._path)
        parent = os.path.dirname(self._path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        # 默认 64 KiB 行上限会丢弃大 payload；hook 已瘦身，此处仍放宽兜底。
        self._server = await asyncio.start_unix_server(self._handle, path=self._path, limit=4 * 1024 * 1024)

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
        if os.path.exists(self._path):
            os.unlink(self._path)
