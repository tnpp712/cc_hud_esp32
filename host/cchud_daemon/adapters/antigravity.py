"""Antigravity（App / CLI）适配：hooks 驱动工作状态，CLI statusLine 补充模型、上下文与额度。

字段依据 Antigravity CLI 1.5.18 真实 hook / statusLine 样本。官方 hooks 没有审批事件，
不把 run_command 一律当成待审批；只有显式的 ask_permission / ask_question 工具才算等待。
"""
from __future__ import annotations
import json
import os
import sqlite3
import time
from pathlib import Path
from ..event import CcHudEvent
from ..activity import ActivityTracker, brief
from .base import HookSpec
from .codex import tool_phase

BRAND = "Antigravity"
_HOOK_EVENTS = ("SessionStart", "PreInvocation", "PreToolUse", "PostToolUse", "PostInvocation", "Stop")
# Antigravity 工具名 → HUD 通用工具名（决定阶段与图标）
_TOOL_NAMES = {"run_command": "Bash", "read_file": "Read", "view_file": "Read",
               "write_file": "Write", "write_to_file": "Write", "edit_file": "Edit",
               "replace_file_content": "Edit", "multi_replace_file_content": "Edit",
               "grep_search": "Grep", "find_by_name": "Glob", "list_dir": "Glob",
               "search_web": "WebSearch", "read_url_content": "WebFetch",
               "invoke_subagent": "Task", "update_steps": "update_plan"}
_WAIT_KIND = {"ask_question": "question", "ask_permission": "approval"}
_TAIL_BYTES = 128 * 1024


def gemini_home() -> Path:
    return Path(os.environ.get("CCHUD_GEMINI_HOME", "~/.gemini")).expanduser()


def session_key(conversation_id) -> str:
    return f"agy:{conversation_id or 'default'}"


def last_reply(path) -> str:
    """只读 transcript 尾部，取最近一条模型公开回复（不读思考内容）。"""
    if not isinstance(path, str):
        return ""
    try:
        candidate = Path(path).resolve()
        if not candidate.is_relative_to(gemini_home().resolve()):
            return ""
        with candidate.open("rb") as source:
            size = source.seek(0, os.SEEK_END)
            source.seek(max(0, size - _TAIL_BYTES))
            lines = source.read().splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") == "PLANNER_RESPONSE" and isinstance(row.get("content"), str):
            text = brief(row["content"])
            if text:
                return text
    return ""


def quota_pools(sl: dict) -> dict:
    """statusLine 的 quota 可能是 JSON 字符串或对象；解析失败返回空。"""
    raw = sl.get("quota")
    try:
        quota = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}
    return quota if isinstance(quota, dict) else {}


def pool_prefix(model: str) -> str:
    """按当前模型所属额度池取前缀：Gemini 模型用 gemini-*，其余用 3p-*。"""
    return "gemini" if "gemini" in model.lower() else "3p"


def render_statusline(sl: dict) -> str:
    """CLI 无原 statusLine 时的替代渲染：模型 · 上下文 · 5h / 周剩余额度。"""
    model = sl.get("model") or {}
    name = model.get("display_name") or model.get("id") or BRAND
    parts = [name]
    ctx = (sl.get("context_window") or {}).get("used_percentage")
    if isinstance(ctx, (int, float)):
        parts.append(f"上下文 {round(ctx)}%")
    pools, prefix = quota_pools(sl), pool_prefix(str(model.get("id") or name))
    for key, label in (("5h", "5h"), ("weekly", "周")):
        window = pools.get(f"{prefix}-{key}") or {}
        fraction = window.get("remaining_fraction")
        if isinstance(fraction, (int, float)) and window.get("reset_in_seconds"):
            parts.append(f"{label}剩 {round(fraction * 100)}%")
    return " · ".join(parts)


def conversation_title(conversation_id: str) -> str:
    """App 的会话标题在 conversation_summaries.db；只读打开，失败返回空。"""
    for name in ("antigravity", "antigravity-cli"):
        db = gemini_home() / name / "conversation_summaries.db"
        if not db.exists():
            continue
        try:
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=0.2) as connection:
                row = connection.execute("SELECT title FROM conversation_summaries WHERE conversation_id=?",
                                         (conversation_id,)).fetchone()
            if row and row[0]:
                return " ".join(row[0].split())
        except sqlite3.Error:
            continue
    return ""


class AntigravityAdapter:
    client_id = 2
    name = "antigravity"

    def __init__(self, *, now=time.time, title_resolver=conversation_title, reply_reader=last_reply):
        self._now = now
        self._title = title_resolver
        self._reply = reply_reader
        self._calls: dict[str, dict] = {}
        self._turns: dict[str, str] = {}
        self._work: dict[str, dict] = {}
        self._ended: set[str] = set()

    def normalize(self, raw: dict) -> list[CcHudEvent]:
        event, p = raw.get("event", ""), raw.get("payload") or {}
        if event == "Status":
            return self._from_statusline(p)
        if event not in _HOOK_EVENTS:
            return []
        conversation = p.get("conversationId") or "default"
        sid, now = session_key(conversation), self._now()
        if event == "PreInvocation" and p.get("invocationNum") == 0:
            # 每轮第一次模型调用即新一轮开始（hooks 没有单独的提交事件）
            self._turns[sid] = f"{conversation}:{int(now * 1000)}"
            self._calls[sid], self._work[sid] = {}, {"files": set(), "tests": []}
            self._ended.discard(sid)
        turn = self._turns.get(sid)
        if event == "PostToolUse" and sid in self._ended:
            return []
        calls = self._calls.setdefault(sid, {})
        work = self._work.setdefault(sid, {"files": set(), "tests": []})
        raw_tool = p.get("tool_name", "") or ""
        tool = _TOOL_NAMES.get(raw_tool, raw_tool)
        call_id = p.get("tool_use_id") or raw_tool or "unknown"
        state, detail, kind, phase = "thinking", "", None, "thinking"
        started = ended = outcome = result = plan = title = progress = None
        pending, attention = 0, ""

        if event == "SessionStart":
            state, phase = "idle", "idle"
        elif event == "PreInvocation":
            self._ended.discard(sid)
            if p.get("invocationNum") == 0:
                started = now
                title = self._title(conversation) or None
        elif event == "PreToolUse":
            self._ended.discard(sid)
            wait = _WAIT_KIND.get(raw_tool)
            calls[call_id] = (raw_tool, wait, wait) if wait else (tool, p.get("phase") or tool_phase(tool), None)
            if wait == "question":
                pending, attention = 1, p.get("attention") or "等待回答问题"
            if isinstance(p.get("plan"), list):
                plan = p["plan"]
            progress = p.get("progress")
        elif event == "PostToolUse":
            calls.pop(call_id, None)
            detail = tool
            ok = not p.get("error")
            if ok and isinstance(p.get("file"), str):
                work["files"].add(p["file"])
            if p.get("phase") == "test":
                work["tests"].append(ok)
        elif event == "PostInvocation":
            progress = self._reply(p.get("transcriptPath")) or None
        elif event == "Stop":
            if p.get("fullyIdle") is False:
                return []   # 仍有子任务在跑，本轮未真正结束
            calls.clear()
            self._ended.add(sid)
            state, phase, ended = "idle", "idle", now
            reason = str(p.get("terminationReason") or "").lower()
            failed = bool(p.get("error")) or reason in ("error", "max_steps_exceeded")
            if failed:
                outcome, result = 3, p.get("error") or "本轮执行失败"
            else:
                detail, outcome = "turn-complete", 1
                result = ActivityTracker._result({**work, "final": self._reply(p.get("transcriptPath"))}, BRAND)
            title = self._title(conversation) or None

        if calls and state != "waiting":
            pending_calls = list(calls.values())
            selected = (next((c for c in pending_calls if c[2] == "approval"), None)
                        or next((c for c in pending_calls if c[2] == "question"), None)
                        or pending_calls[-1])
            detail, phase, kind = selected
            state = "waiting" if kind else "tool"
            if kind == "approval":
                attention = "确认是否允许当前操作"
            elif kind == "question" and not pending:
                pending, attention = 1, attention or "等待回答问题"
        workspace = p.get("workspace") or p.get("cwd")
        out = CcHudEvent(self.client_id, sid, "state", state=state, detail=detail,
                         intervention_kind=kind, turn_id=turn,
                         project=Path(workspace).name or None if isinstance(workspace, str) and workspace else None,
                         model=p.get("modelName") if isinstance(p.get("modelName"), str) else None,
                         phase=phase, plan=plan, started_at=started, ended_at=ended,
                         pending_questions=pending, question_ids=[], attention=attention,
                         progress=progress, session_title=title, result=result, outcome=outcome)
        return [out]

    def _from_statusline(self, sl: dict) -> list[CcHudEvent]:
        sid, now = session_key(sl.get("conversation_id") or sl.get("session_id")), self._now()
        model = sl.get("model") or {}
        cw = sl.get("context_window") or {}
        ctx = cw.get("used_percentage")
        workspace = (sl.get("workspace") or {}).get("project_dir") or sl.get("cwd")
        out = [CcHudEvent(self.client_id, sid, "metadata",
                          model=model.get("display_name") or None,
                          effort=model.get("effort") if isinstance(model.get("effort"), str) else None,
                          ctx_pct=max(0, min(100, round(ctx))) if isinstance(ctx, (int, float)) else None,
                          project=Path(workspace).name or None if isinstance(workspace, str) and workspace else None,
                          ts=now)]
        # CLI 文档字段：等待工具确认时精确标记审批（尚未取得真实待审批样本，仅在字段为真时生效）
        if sl.get("tool_confirmation_pending") is True:
            out.append(CcHudEvent(self.client_id, sid, "state", state="waiting", detail="",
                                  intervention_kind="approval", phase="approval",
                                  attention="确认是否允许当前操作", pending_questions=0, question_ids=[]))
        quota = self._quota(sl, sid, now, str(model.get("id") or ""))
        if quota:
            out.append(quota)
        return out

    def _quota(self, sl: dict, sid: str, now: float, model: str) -> CcHudEvent | None:
        # 按当前模型所属额度池取周额度；重置时刻为 1970 表示该池未使用。
        window = quota_pools(sl).get(f"{pool_prefix(model)}-weekly") or {}
        fraction, reset_in = window.get("remaining_fraction"), window.get("reset_in_seconds")
        if not isinstance(fraction, (int, float)) or not reset_in:
            return None
        cw = sl.get("context_window") or {}
        ctx = cw.get("used_percentage")
        valid = 2 | (4 if isinstance(ctx, (int, float)) else 0)
        return CcHudEvent(self.client_id, sid, "quota", seven_d_used=max(0, min(100, round((1 - fraction) * 100))),
                          seven_d_resets_at=int(now + reset_in),
                          ctx_pct=max(0, min(100, round(ctx))) if isinstance(ctx, (int, float)) else 0,
                          title=(sl.get("model") or {}).get("display_name") or BRAND, mode="sub", metrics_valid=valid)

    def hook_spec(self) -> HookSpec:
        return HookSpec(events={name: f"antigravity {name}" for name in _HOOK_EVENTS},
                        statusline_wrapper="cchud-statusline.sh")
