"""只保留 HUD 需要的事件元数据，避免把命令正文或输出送入 socket。"""
from __future__ import annotations
import re
from .activity import brief

_TEST_COMMAND = re.compile(r"(?:^|[\s;&|/])(pytest|ctest|jest|vitest)(?:\s|$)|\b(?:npm|pnpm|cargo|pio)\s+test\b")
_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def compact_payload(payload: dict) -> dict:
    keep = ("session_id", "turn_id", "transcript_path", "tool_name", "tool_use_id",
            "permission_mode", "approvals_reviewer", "cwd", "model")
    out = {key: payload[key] for key in keep if key in payload}
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}
    if isinstance(tool_input.get("justification"), str):
        out["attention"] = brief(tool_input["justification"])
    # 只有结构化计划才进入步骤信息，命令字符串不进入上报。
    if str(payload.get("tool_name", "")).split(".")[-1] == "update_plan":
        plan = tool_input.get("plan")
        if isinstance(plan, list):
            out["plan"] = [{"step": str(p.get("step", ""))[:80], "status": {"inProgress": "in_progress"}.get(p.get("status"), p.get("status"))}
                           for p in plan[:50] if isinstance(p, dict)]
    command = tool_input.get("command", tool_input.get("cmd", ""))
    if isinstance(command, str) and _TEST_COMMAND.search(command):
        out["phase"] = "test"
    return out


def compact_claude_payload(payload: dict, project_dir: str | None = None) -> dict:
    """Claude Code hook 瘦身：去掉 tool_response 与文件正文，只留状态推断所需的元数据。"""
    keep = ("session_id", "transcript_path", "cwd", "permission_mode", "tool_name", "tool_use_id",
            "prompt_id", "model", "source", "reason", "notification_type", "hook_event_name")
    out = {key: payload[key] for key in keep if key in payload}
    if project_dir:
        out["project_dir"] = project_dir
    effort = payload.get("effort")
    if isinstance(effort, dict) and isinstance(effort.get("level"), str):
        out["effort"] = effort["level"]
    for key in ("message", "last_assistant_message", "error"):
        if isinstance(payload.get(key), str):
            out[key] = brief(payload[key])
    tool = payload.get("tool_name", "")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}
    if tool == "TodoWrite" and isinstance(tool_input.get("todos"), list):
        out["plan"] = [{"step": str(t.get("activeForm") if t.get("status") == "in_progress" and t.get("activeForm")
                                    else t.get("content", ""))[:80], "status": t.get("status")}
                       for t in tool_input["todos"][:50] if isinstance(t, dict)]
    if tool == "AskUserQuestion" and isinstance(tool_input.get("questions"), list):
        questions = [q for q in tool_input["questions"] if isinstance(q, dict)]
        out["question_count"] = len(questions)
        if questions:
            out["attention"] = brief(str(questions[0].get("question", "")), 144)
    if tool in _EDIT_TOOLS:
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if isinstance(path, str):
            out["file"] = path
    command = tool_input.get("command")
    if isinstance(command, str) and _TEST_COMMAND.search(command):
        out["phase"] = "test"
    return out


_AGY_EDIT_TOOLS = {"write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content"}


def compact_antigravity_payload(payload: dict) -> dict:
    """Antigravity hook 瘦身：不转发 lastUserInput、文件内容与命令输出。"""
    keep = ("conversationId", "cwd", "transcriptPath", "modelName", "stepIdx", "invocationNum",
            "terminationReason", "fullyIdle", "hookEventName")
    out = {key: payload[key] for key in keep if key in payload}
    paths = payload.get("workspacePaths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str):
        out["workspace"] = paths[0]
    if isinstance(payload.get("error"), str) and payload["error"]:
        out["error"] = brief(payload["error"])
    call = payload.get("toolCall")
    if isinstance(call, dict):
        name, args = call.get("name", ""), call.get("args") if isinstance(call.get("args"), dict) else {}
        out["tool_name"], out["tool_use_id"] = name, call.get("id")
        if name in _AGY_EDIT_TOOLS and isinstance(args.get("Path"), str):
            out["file"] = args["Path"]
        if name == "update_focus" and isinstance(args.get("focus"), str):
            out["progress"] = brief(args["focus"])
        if name == "update_steps" and isinstance(args.get("steps"), list):
            out["plan"] = [{"step": str(s.get("title", ""))[:80], "status": s.get("status")}
                           for s in args["steps"][:50] if isinstance(s, dict)]
        if name == "ask_question":
            text = next((v for k, v in args.items() if "question" in k.lower() and isinstance(v, str)), "")
            out["attention"] = brief(text, 144)
        command = args.get("CommandLine")
        if isinstance(command, str) and _TEST_COMMAND.search(command):
            out["phase"] = "test"
    return out


def compact_antigravity_status(payload: dict) -> dict:
    """Antigravity CLI statusLine：去掉账号邮箱等身份信息，只留状态、模型、上下文与额度。"""
    keep = ("session_id", "conversation_id", "cwd", "transcript_path", "agent_state",
            "tool_confirmation_pending", "pending_input_count", "context_window", "model", "workspace", "quota")
    return {key: payload[key] for key in keep if key in payload}
