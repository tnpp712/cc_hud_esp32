"""只读增量读取 Claude Code transcript，补充公开进展、会话标题与用户中断；不读取思考内容。"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

from .activity import brief
from .event import CcHudEvent

_TAIL_BYTES = 256 * 1024          # 首次跟踪只读尾部，避免长会话全量解析
_INTERRUPT = "[Request interrupted by user"
_TITLE_TYPES = {"custom-title": ("customTitle", 3), "agent-name": ("agentName", 2), "ai-title": ("aiTitle", 1)}


def claude_projects_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser() / "projects"


def _timestamp(row) -> float | None:
    try:
        return datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")).timestamp()
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


class ClaudeTranscriptReader:
    def __init__(self, root: Path | None = None, now=time.time, client_id: int = 0):
        self.root = (root or claude_projects_dir()).expanduser()
        self.now = now
        self.client_id = client_id
        self.tracked: dict[Path, str] = {}       # 路径 -> 会话键
        self.offsets: dict[Path, int] = {}
        self.titles: dict[Path, tuple[int, str]] = {}

    def track(self, path, sid: str) -> None:
        if not isinstance(path, str) or not path:
            return
        candidate = Path(path).expanduser().resolve()
        try:
            if not candidate.is_relative_to(self.root.resolve()) or candidate.suffix != ".jsonl":
                return
        except OSError:
            return
        if candidate not in self.tracked:
            self.tracked[candidate] = sid
            if len(self.tracked) > 32:
                oldest = sorted(self.tracked, key=lambda p: p.stat().st_mtime if p.exists() else 0)[0]
                self.untrack(str(oldest))

    def untrack(self, path) -> None:
        if isinstance(path, str):
            candidate = Path(path).expanduser().resolve()
            for table in (self.tracked, self.offsets, self.titles):
                table.pop(candidate, None)

    def poll(self) -> list[CcHudEvent]:
        out: list[CcHudEvent] = []
        now = self.now()
        for path, sid in list(self.tracked.items()):
            try:
                size = path.stat().st_size
            except OSError:
                continue
            first = path not in self.offsets
            offset = max(0, size - _TAIL_BYTES) if first else self.offsets[path]
            if size < offset:
                offset = 0
            if size == offset:
                continue
            progress = title = None
            interrupted_at = None
            with path.open("rb") as source:
                source.seek(offset)
                if first and offset:
                    source.readline()            # 跳过尾部截断处的半行
                while True:
                    line = source.readline()
                    if not line or not line.endswith(b"\n"):
                        break
                    self.offsets[path] = source.tell()
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(row, dict) or row.get("isSidechain"):
                        continue
                    typ = row.get("type")
                    if typ in _TITLE_TYPES:
                        field, rank = _TITLE_TYPES[typ]
                        value = " ".join(str(row.get(field) or "").split())
                        if value and rank >= self.titles.get(path, (0, ""))[0]:
                            self.titles[path] = (rank, value)
                            title = value
                        continue
                    content = (row.get("message") or {}).get("content")
                    if not isinstance(content, list):
                        continue
                    texts = [x.get("text", "") for x in content if isinstance(x, dict) and x.get("type") == "text"]
                    if typ == "assistant" and texts:
                        progress = brief("\n".join(texts)) or progress
                    elif typ == "user" and any(t.startswith(_INTERRUPT) for t in texts):
                        ts = _timestamp(row)
                        if ts is not None and now - ts <= 60:
                            interrupted_at = ts
                            progress = None
                    elif typ == "user" and texts and not row.get("isMeta"):
                        progress = None          # 新一轮开始，旧进展作废
            self.offsets.setdefault(path, offset)   # 没读到完整行也记下起点，下次不再重新定位尾部
            if progress or title:
                out.append(CcHudEvent(self.client_id, sid, "metadata", progress=progress,
                                      session_title=title, ts=now))
            if interrupted_at is not None:
                out.append(CcHudEvent(self.client_id, sid, "state", state="idle", phase="idle",
                                      ended_at=interrupted_at, outcome=2, result="本轮已中断",
                                      pending_questions=0, question_ids=[], attention=""))
        return out

