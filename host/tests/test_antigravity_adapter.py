import json
from pathlib import Path
from cchud_daemon.adapters.antigravity import AntigravityAdapter, last_reply, render_statusline
from cchud_daemon.cli import merge_antigravity_hooks
from cchud_daemon.hook_payload import compact_antigravity_payload, compact_antigravity_status

FIXTURES = Path(__file__).parent / "fixtures" / "antigravity"


def replay(adapter, rows):
    out = []
    for row in rows:
        payload = compact_antigravity_payload(row["payload"])
        out.extend(adapter.normalize({"client": "antigravity", "event": row["event"], "payload": payload}))
    return out


def test_real_turn_maps_to_hud_states():
    """Antigravity CLI 1.5.18 真实样本：读文件 → 运行命令 → 回复 → Stop。"""
    rows = json.loads((FIXTURES / "turn_read_and_command.json").read_text())
    t = {"v": 100.0}
    a = AntigravityAdapter(now=lambda: t["v"], title_resolver=lambda cid: "探针会话",
                           reply_reader=lambda path: "已读取 note.txt 并执行命令")
    evs = replay(a, rows)
    states = [(e.state, e.detail, e.phase) for e in evs]
    assert states[0][0] == "idle"                                  # SessionStart
    assert ("tool", "Read", "read") in states and ("tool", "Bash", "command") in states
    first = evs[1]
    assert first.started_at == 100.0 and first.session_title == "探针会话"
    assert first.session_id == "agy:12b5534d-2c79-481b-9a33-26e651513b35" and first.client_id == 2
    assert first.project == "agy-probe" and first.model == "gemini-4-neon-high"
    stop = evs[-1]
    assert stop.state == "idle" and stop.detail == "turn-complete" and stop.outcome == 1
    assert stop.result == "已读取 note.txt 并执行命令"
    assert "lastUserInput" not in compact_antigravity_payload(rows[0]["payload"])


def test_question_plan_focus_and_errors():
    a = AntigravityAdapter(title_resolver=lambda cid: "", reply_reader=lambda path: "")
    base = {"conversationId": "c1", "workspacePaths": ["/repo"], "modelName": "m"}
    def ev(event, **extra):
        return a.normalize({"event": event, "payload": compact_antigravity_payload({**base, **extra})})
    ev("PreInvocation", invocationNum=0)
    [e] = ev("PreToolUse", toolCall={"id": "s", "name": "update_steps",
                                      "args": {"steps": [{"title": "检查环境", "status": "in_progress"}]}})
    assert e.plan == [{"step": "检查环境", "status": "in_progress"}]
    [e] = ev("PreToolUse", toolCall={"id": "f", "name": "update_focus", "args": {"focus": "Reading docs"}})
    assert e.progress == "Reading docs"
    [e] = ev("PreToolUse", toolCall={"id": "q", "name": "ask_question", "args": {"Question": "选哪个？"}})
    assert e.state == "waiting" and e.intervention_kind == "question" and e.attention == "选哪个？"
    [e] = ev("PostToolUse", toolCall={"id": "q", "name": "ask_question", "args": {}}, error="")
    assert e.state == "tool" and e.pending_questions == 0          # update_* 调用尚未结束
    ev("PreToolUse", toolCall={"id": "t", "name": "run_command", "args": {"CommandLine": "pytest -q"}})
    ev("PostToolUse", toolCall={"id": "t", "name": "run_command", "args": {"CommandLine": "pytest -q"}}, error="exit 1")
    assert ev("Stop", fullyIdle=False, terminationReason="NO_TOOL_CALL") == []
    [e] = ev("Stop", fullyIdle=True, terminationReason="error", error="boom")
    assert e.outcome == 3 and e.result == "boom"


def test_statusline_metadata_quota_and_privacy():
    raw = json.loads((FIXTURES / "statusline.json").read_text())
    raw["email"] = "someone@example.com"
    status = compact_antigravity_status(raw)
    assert "email" not in status
    evs = AntigravityAdapter(now=lambda: 1000.0).normalize({"event": "Status", "payload": status})
    meta, quota = evs
    assert meta.kind == "metadata" and meta.model == "Gemini 4 Neon (High)" and meta.effort == "high"
    assert meta.ctx_pct == 1 and meta.project == "agy-probe"
    assert quota.kind == "quota" and quota.seven_d_used == 10 and quota.seven_d_resets_at == 1000 + 525723
    assert quota.metrics_valid == 6
    pending = AntigravityAdapter().normalize({"event": "Status", "payload": {**status, "tool_confirmation_pending": True}})
    assert any(e.kind == "state" and e.intervention_kind == "approval" for e in pending)


def test_last_reply_reads_only_gemini_home(tmp_path, monkeypatch):
    monkeypatch.setenv("CCHUD_GEMINI_HOME", str(tmp_path))
    log = tmp_path / "brain" / "c" / "transcript_full.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in [
        {"type": "PLANNER_RESPONSE", "content": "## 第一段"},
        {"type": "GENERIC", "content": "工具输出"},
        {"type": "PLANNER_RESPONSE", "thinking": "内部", "tool_calls": "[]"},
        {"type": "PLANNER_RESPONSE", "content": "**完成**：已删除文件"}]) + "\n")
    assert last_reply(str(log)) == "完成：已删除文件"
    assert last_reply("/etc/hosts") == ""


def test_install_merges_own_key_and_keeps_others():
    other = {"my-linter": {"PostToolUse": [{"matcher": "write_file", "hooks": [{"type": "command", "command": "lint"}]}]}}
    merged = merge_antigravity_hooks(other, "/x/cchud-emit.sh")
    assert merged["my-linter"] == other["my-linter"]
    hook = merged["cchud"]
    assert hook["enabled"] is True
    assert hook["PreToolUse"][0]["matcher"] == "*"
    assert hook["Stop"][0]["command"] == "/x/cchud-emit.sh antigravity Stop"
    assert merge_antigravity_hooks(merged, "/x/cchud-emit.sh") == merged


def test_render_statusline_without_original_command():
    raw = json.loads((FIXTURES / "statusline.json").read_text())
    assert render_statusline(raw) == "Gemini 4 Neon (High) · 上下文 1% · 5h剩 100% · 周剩 90%"
    raw["quota"] = json.dumps(raw["quota"])   # CLI 也可能把 quota 作为 JSON 字符串传入
    assert render_statusline(raw).endswith("周剩 90%")
    assert render_statusline({}) == "Antigravity"
