from __future__ import annotations
import time
from pathlib import Path
from ..event import CcHudEvent
from ..activity import ActivityTracker
from .base import HookSpec
from .codex import tool_phase

BRAND = "Claude Code"

# 旧版 Notification 没有 notification_type 时，沿用关键词判断是否在等批准
_PERMISSION_HINTS = ("permission", "Permission", "approve", "Approve",
                     "needs your", "confirm", "Confirm")

_HOOK_EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse",
                "PostToolUseFailure", "PermissionRequest", "PermissionDenied",
                "Notification", "Stop", "StopFailure", "SessionEnd")


def render_statusline(sl: dict) -> str:
    """无原 statusLine 且无 npx 时的兜底状态栏：模型 · 上下文 · 5h/7d 已用。"""
    parts = [(sl.get("model") or {}).get("display_name") or BRAND]
    used = (sl.get("context_window") or {}).get("used_percentage")
    if isinstance(used, (int, float)):
        parts.append(f"上下文 {round(used)}%")
    limits = sl.get("rate_limits") or {}
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        used = (limits.get(key) or {}).get("used_percentage")
        if isinstance(used, (int, float)):
            parts.append(f"{label}已用 {round(used)}%")
    return " · ".join(parts)


def _fmt_ctx_size(n: int) -> str:
    if n >= 1_000_000:
        return f"{n // 1_000_000}M"
    if n >= 1000:
        return f"{n // 1000}K"
    return ""


def session_key(raw_sid) -> str:
    """Claude 会话 ID 加来源前缀，避免与 Codex / Antigravity 撞键。"""
    return f"claude:{raw_sid or 'default'}"


def _project(p: dict) -> str | None:
    path = p.get("project_dir") or p.get("cwd")
    return Path(path).name or None if isinstance(path, str) and path else None


class ClaudeAdapter:
    """按 tool_use_id 配对工具事件，行为与 CodexAdapter 对齐。"""
    client_id = 0
    name = "claude"

    def __init__(self, *, now=time.time):
        self._now = now
        self._calls: dict[str, dict] = {}
        self._turns: dict[str, str] = {}
        self._work: dict[str, dict] = {}
        self._ended: set[str] = set()

    def normalize(self, raw: dict) -> list[CcHudEvent]:
        event, p = raw.get("event", ""), raw.get("payload") or {}
        if event == "Status":
            return self._from_statusline(p)
        if event not in _HOOK_EVENTS or (event == "SessionStart" and p.get("source") == "compact"):
            return []   # 压缩后的 SessionStart 发生在轮次中途，不能把工作态改成空闲
        sid, now = session_key(p.get("session_id")), self._now()
        turn = p.get("prompt_id")
        if event == "UserPromptSubmit" and not turn:
            turn = f"t{int(now * 1000)}"   # 旧版没有 prompt_id 时按提交时刻生成轮次
        if turn and self._turns.get(sid) != turn:
            self._calls[sid], self._work[sid] = {}, {"files": set(), "tests": []}
            self._turns[sid] = turn
            self._ended.discard(sid)
        turn = self._turns.get(sid)
        if event in ("PostToolUse", "PostToolUseFailure") and sid in self._ended:
            return []
        calls = self._calls.setdefault(sid, {})
        work = self._work.setdefault(sid, {"files": set(), "tests": []})
        tool = p.get("tool_name", "") or ""
        call_id = p.get("tool_use_id") or tool or "unknown"
        state, detail, kind, phase = "thinking", "", None, "thinking"
        started = ended = outcome = result = plan = None
        pending = 0
        attention = ""

        if event == "SessionStart":
            state, phase = "idle", "idle"
        elif event == "UserPromptSubmit":
            self._ended.discard(sid)
            calls.clear()
            work.update(files=set(), tests=[])
            started = now
        elif event == "PreToolUse":
            self._ended.discard(sid)
            # 新工具开始说明此前的审批 / 提问已处理（允许或拒绝）
            for key in [k for k, c in calls.items() if c[2]]:
                del calls[key]
            if tool == "AskUserQuestion":
                calls[call_id] = (tool, "question", "question")
                pending = int(p.get("question_count") or 1)
                attention = p.get("attention") or ""
            else:
                calls[call_id] = (tool, p.get("phase") or tool_phase(tool), None)
        elif event in ("PostToolUse", "PostToolUseFailure"):
            for key in (call_id, f"perm:{call_id}", "notify"):
                calls.pop(key, None)
            detail = tool  # 思考时保留最近工具
            ok = event == "PostToolUse"
            if ok and isinstance(p.get("file"), str):
                work["files"].add(p["file"])
            if p.get("phase") == "test":
                work["tests"].append(ok)
            if ok and isinstance(p.get("plan"), list):
                plan = p["plan"]
        elif event == "PermissionRequest":
            if p.get("permission_mode") != "bypassPermissions":
                calls[call_id if call_id in calls else f"perm:{call_id}"] = (tool, "approval", "approval")
        elif event == "PermissionDenied":
            calls.pop(call_id, None)
            calls.pop(f"perm:{call_id}", None)
        elif event == "Notification":
            ntype, msg = p.get("notification_type"), p.get("message") or ""
            if ntype == "permission_prompt" or (ntype is None and any(h in msg for h in _PERMISSION_HINTS)):
                if not any(c[2] == "approval" for c in calls.values()):
                    calls["notify"] = ("", "approval", "approval")
            elif ntype == "elicitation_dialog":
                calls["notify"] = ("", "question", "question")
            else:
                return []   # idle_prompt 等提示不改变工作状态
        elif event in ("Stop", "StopFailure", "SessionEnd"):
            calls.clear()
            self._ended.add(sid)
            state, phase, ended = "idle", "idle", now
            if event == "Stop":
                detail, outcome = "turn-complete", 1
                result = ActivityTracker._result({**work, "final": p.get("last_assistant_message") or ""}, BRAND)
            elif event == "StopFailure":
                outcome = 3
                result = p.get("error") or "本轮执行失败"

        if calls and state != "waiting":
            pending_calls = list(calls.values())
            selected = (next((c for c in pending_calls if c[2] == "approval"), None)
                        or next((c for c in pending_calls if c[2] == "question"), None)
                        or pending_calls[-1])
            detail, phase, kind = selected
            state = "waiting" if kind else "tool"
            if kind == "question" and not pending:
                pending = 1
                attention = attention or "等待回答问题"
            if kind == "approval":
                attention = f"确认是否允许 {detail or '当前操作'}"
        if detail.startswith("mcp__"):
            detail = detail.rsplit("__", 1)[-1]
        effort = p.get("effort") if isinstance(p.get("effort"), str) else None
        out = CcHudEvent(self.client_id, sid, "state", state=state, detail=detail,
                         intervention_kind=kind, turn_id=turn, project=_project(p),
                         model=p.get("model") if event == "SessionStart" and isinstance(p.get("model"), str) else None,
                         effort=effort, phase=phase, plan=plan, started_at=started, ended_at=ended,
                         session_end=event == "SessionEnd", transcript_path=p.get("transcript_path"),
                         pending_questions=pending, question_ids=[], attention=attention,
                         result=result, outcome=outcome)
        if event == "SessionEnd":
            for table in (self._calls, self._turns, self._work):
                table.pop(sid, None)
            self._ended.discard(sid)
        return [out]

    def interrupt(self, sid: str) -> None:
        """transcript 发现用户中断（Claude 不发 Stop）：结束本轮，忽略迟到的工具结束事件。"""
        self._calls.pop(sid, None)
        self._ended.add(sid)

    def _from_statusline(self, sl: dict) -> list[CcHudEvent]:
        sid = session_key(sl.get("session_id"))
        model = (sl.get("model") or {}).get("display_name", "") or ""
        cw = sl.get("context_window") or {}
        ctx = cw.get("used_percentage")
        effort = (sl.get("effort") or {}).get("level") if isinstance(sl.get("effort"), dict) else None
        workspace = sl.get("workspace") or {}
        project = workspace.get("project_dir") or sl.get("cwd")
        title = sl.get("session_name")
        # 元数据不带轮次 ID：statusLine 可能滞后，不能用它驱动轮次重置
        meta = CcHudEvent(self.client_id, sid, "metadata", model=model or None,
                          ctx_pct=max(0, min(100, int(ctx))) if isinstance(ctx, (int, float)) else None,
                          effort=effort if isinstance(effort, str) else None,
                          project=Path(project).name or None if isinstance(project, str) and project else None,
                          session_title=" ".join(title.split()) if isinstance(title, str) and title.strip() else None,
                          transcript_path=sl.get("transcript_path"), ts=self._now())
        return [meta, self._quota_from_statusline(sid, sl)]

    def _quota_from_statusline(self, sid: str, sl: dict) -> CcHudEvent:
        rl = sl.get("rate_limits") or {}
        fh = rl.get("five_hour") or {}
        sd = rl.get("seven_day") or {}
        cw = sl.get("context_window") or {}
        cost = sl.get("cost") or {}
        model = (sl.get("model") or {}).get("display_name", "") or ""
        ctx_txt = _fmt_ctx_size(int(cw.get("context_window_size", 0) or 0))
        title = f"{model} ({ctx_txt} context)" if model and ctx_txt else (model or None)
        valid = 0
        for bit, present in ((1, "used_percentage" in fh), (2, "used_percentage" in sd),
                             (4, "used_percentage" in cw), (8, "total_cost_usd" in cost),
                             (16, "total_duration_ms" in cost), (32, "total_lines_added" in cost)):
            if present:
                valid |= bit
        return CcHudEvent(
            self.client_id, sid, "quota",
            five_h_used=int(fh.get("used_percentage", 0) or 0),
            five_h_resets_at=int(fh.get("resets_at", 0) or 0),
            seven_d_used=int(sd.get("used_percentage", 0) or 0),
            seven_d_resets_at=int(sd.get("resets_at", 0) or 0),
            ctx_pct=int(cw.get("used_percentage", 0) or 0),
            cost_usd=float(cost.get("total_cost_usd", 0) or 0),
            duration_s=int((cost.get("total_duration_ms", 0) or 0)) // 1000,
            lines_added=int(cost.get("total_lines_added", 0) or 0),
            lines_removed=int(cost.get("total_lines_removed", 0) or 0),
            title=title, mode="sub", metrics_valid=valid)

    def hook_spec(self) -> HookSpec:
        return HookSpec(events={name: f"claude {name}" for name in _HOOK_EVENTS},
                        statusline_wrapper="cchud-statusline.sh")
