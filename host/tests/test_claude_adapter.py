from cchud_daemon.adapters.claude import ClaudeAdapter
from cchud_daemon.hook_payload import compact_claude_payload

# 字段取自 Claude Code 2.1.332 真实 hook / statusLine 样本（已脱敏）
BASE = {"session_id": "s1", "transcript_path": "/home/u/.claude/projects/p/s1.jsonl",
        "cwd": "/repo/host", "prompt_id": "p1", "permission_mode": "default",
        "effort": {"level": "high"}}


def hook(adapter, event, **extra):
    payload = compact_claude_payload({**BASE, "hook_event_name": event, **extra}, "/repo")
    evs = adapter.normalize({"client": "claude", "event": event, "payload": payload})
    return evs[0] if evs else None


def test_pretooluse_maps_to_tool_with_identity():
    e = hook(ClaudeAdapter(), "PreToolUse", tool_name="Bash", tool_use_id="t1",
             tool_input={"command": "ls"})
    assert e.state == "tool" and e.detail == "Bash" and e.phase == "command"
    assert e.session_id == "claude:s1" and e.client_id == 0
    assert e.project == "repo" and e.effort == "high" and e.turn_id == "p1"


def test_parallel_tool_end_keeps_running_tool():
    a = ClaudeAdapter()
    hook(a, "PreToolUse", tool_name="Bash", tool_use_id="t1", tool_input={"command": "sleep 9"})
    hook(a, "PreToolUse", tool_name="Read", tool_use_id="t2", tool_input={"file_path": "/a"})
    e = hook(a, "PostToolUse", tool_name="Read", tool_use_id="t2", tool_response={"x": "y" * 100000})
    assert e.state == "tool" and e.detail == "Bash"


def test_permission_request_waits_and_clears_after_tool():
    a = ClaudeAdapter()
    hook(a, "PreToolUse", tool_name="Bash", tool_use_id="t1", tool_input={"command": "rm x"})
    e = hook(a, "PermissionRequest", tool_name="Bash", tool_use_id="t1")
    assert e.state == "waiting" and e.intervention_kind == "approval" and "Bash" in e.attention
    e = hook(a, "PostToolUse", tool_name="Bash", tool_use_id="t1")
    assert e.state == "thinking" and e.attention == ""


def test_bypass_permission_request_is_not_waiting():
    a = ClaudeAdapter()
    hook(a, "PreToolUse", tool_name="Bash", tool_use_id="t1")
    e = hook(a, "PermissionRequest", tool_name="Bash", tool_use_id="t1", permission_mode="bypassPermissions")
    assert e.state == "tool"


def test_notification_permission_prompt_and_idle_prompt():
    a = ClaudeAdapter()
    e = hook(a, "Notification", notification_type="permission_prompt",
             message="Claude needs your permission to use Bash")
    assert e.state == "waiting" and e.intervention_kind == "approval"
    assert hook(a, "Notification", notification_type="idle_prompt",
                message="Claude is waiting for your input") is None
    e = hook(a, "PostToolUse", tool_name="Bash", tool_use_id="t1")
    assert e.state == "thinking"


def test_ask_user_question_counts_pending_and_clears():
    a = ClaudeAdapter()
    e = hook(a, "PreToolUse", tool_name="AskUserQuestion", tool_use_id="q1",
             tool_input={"questions": [{"question": "用哪种架构？", "options": []}, {"question": "b"}]})
    assert e.state == "waiting" and e.intervention_kind == "question"
    assert e.pending_questions == 2 and e.attention == "用哪种架构？"
    e = hook(a, "PostToolUse", tool_name="AskUserQuestion", tool_use_id="q1")
    assert e.state == "thinking" and e.pending_questions == 0


def test_todowrite_becomes_plan():
    e = hook(ClaudeAdapter(), "PostToolUse", tool_name="TodoWrite", tool_use_id="t1",
             tool_input={"todos": [{"content": "写测试", "status": "completed", "activeForm": "写测试中"},
                                   {"content": "改固件", "status": "in_progress", "activeForm": "正在改固件"}]})
    assert e.plan == [{"step": "写测试", "status": "completed"},
                      {"step": "正在改固件", "status": "in_progress"}]


def test_turn_timing_result_and_completion_pulse():
    t = {"v": 100.0}
    a = ClaudeAdapter(now=lambda: t["v"])
    e = hook(a, "UserPromptSubmit", prompt="hi")
    assert e.started_at == 100.0 and e.state == "thinking"
    hook(a, "PreToolUse", tool_name="Edit", tool_use_id="e1", tool_input={"file_path": "/repo/a.py"})
    hook(a, "PostToolUse", tool_name="Edit", tool_use_id="e1", tool_input={"file_path": "/repo/a.py"})
    hook(a, "PreToolUse", tool_name="Bash", tool_use_id="b1", tool_input={"command": "cd host && pytest -q"})
    hook(a, "PostToolUseFailure", tool_name="Bash", tool_use_id="b1", tool_input={"command": "cd host && pytest -q"})
    t["v"] = 160.0
    e = hook(a, "Stop", last_assistant_message="## 完成\n已修复多主机合并。")
    assert e.state == "idle" and e.detail == "turn-complete" and e.outcome == 1 and e.ended_at == 160.0
    assert e.result == "变更 1 个文件；测试命令 0/1 成功；完成 已修复多主机合并。"
    # Stop 之后迟到的工具结束事件不能把状态拉回思考
    assert hook(a, "PostToolUse", tool_name="Bash", tool_use_id="b1") is None


def test_stop_failure_and_session_end():
    a = ClaudeAdapter()
    e = hook(a, "StopFailure", error="rate limit")
    assert e.outcome == 3 and e.result == "rate limit"
    assert hook(a, "SessionEnd", reason="exit").session_end


def test_compact_session_start_is_ignored():
    assert hook(ClaudeAdapter(), "SessionStart", source="compact") is None
    e = hook(ClaudeAdapter(), "SessionStart", source="startup", model="claude-opus-5-5")
    assert e.state == "idle" and e.model == "claude-opus-5-5"


def test_compact_payload_drops_tool_response():
    out = compact_claude_payload({**BASE, "tool_name": "Read", "tool_input": {"file_path": "/a"},
                                  "tool_response": {"file": {"content": "x" * 200000}}})
    assert "tool_response" not in out and "tool_input" not in out and len(str(out)) < 1000


STATUS = {"session_id": "s1", "transcript_path": "/home/u/.claude/projects/p/s1.jsonl",
          "cwd": "/repo/host", "prompt_id": "p1", "effort": {"level": "high"},
          "session_name": "multi-host-hud-support",
          "model": {"id": "claude-opus-5-5", "display_name": "Opus 5.5"},
          "workspace": {"current_dir": "/repo/host", "project_dir": "/repo"},
          "cost": {"total_cost_usd": 8.3, "total_duration_ms": 2254594,
                   "total_lines_added": 88, "total_lines_removed": 0},
          "context_window": {"context_window_size": 1000000, "used_percentage": 16},
          "rate_limits": {"five_hour": {"used_percentage": 58, "resets_at": 1795776000},
                          "seven_day": {"used_percentage": 8, "resets_at": 1796148000}}}


def test_statusline_metadata_and_quota():
    meta, q = ClaudeAdapter().normalize({"event": "Status", "payload": STATUS})
    assert meta.kind == "metadata" and meta.session_id == "claude:s1" and meta.turn_id is None
    assert (meta.model, meta.ctx_pct, meta.effort, meta.project, meta.session_title) == \
        ("Opus 5.5", 16, "high", "repo", "multi-host-hud-support")
    assert q.kind == "quota" and q.five_h_used == 58 and q.seven_d_used == 8 and q.ctx_pct == 16
    assert q.title == "Opus 5.5 (1M context)" and q.metrics_valid == 63


def test_statusline_title_variants_and_missing_metrics():
    def quota(payload):
        return ClaudeAdapter().normalize({"event": "Status", "payload": payload})[1]
    assert quota({"model": {"display_name": "Sonnet 4.5"},
                  "context_window": {"context_window_size": 200000}}).title == "Sonnet 4.5 (200K context)"
    assert quota({"model": {"display_name": "Haiku 3.5"}, "context_window": {}}).title == "Haiku 3.5"
    q = quota({"rate_limits": {}})
    assert q.title is None and q.metrics_valid == 0


def test_render_statusline_fallback_without_npx():
    from cchud_daemon.adapters.claude import render_statusline
    sl = {"model": {"display_name": "Opus 5.5"}, "context_window": {"used_percentage": 9.4},
          "rate_limits": {"five_hour": {"used_percentage": 12}, "seven_day": {"used_percentage": 21.6}}}
    assert render_statusline(sl) == "Opus 5.5 · 上下文 9% · 5h已用 12% · 7d已用 22%"
    assert render_statusline({}) == "Claude Code"
