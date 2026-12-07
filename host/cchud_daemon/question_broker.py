"""M0 硬件答题：把 AskUserQuestion 推到设备，等设备按键选定后回给 PermissionRequest hook。

键盘与设备并行作答，谁先答算谁：键盘先答时 Claude 发 PostToolUse，由 observe() 撤题并放行 hook。
设备一次只显示一道题，同一主机的多次提问按顺序排队。
"""
from __future__ import annotations
import asyncio
import logging
import time
from .codec import decode_answer, encode_question_clear, encode_question_frames

_log = logging.getLogger("cchud.question")
ASK_TIMEOUT_S = 590            # 比 hook 超时（600s）略短，保证先由 daemon 撤题
_CANCEL_EVENTS = {"PostToolUse", "PostToolUseFailure", "Stop", "StopFailure", "SessionEnd", "UserPromptSubmit"}


class _Ticket:
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.task: asyncio.Task | None = None


class QuestionBroker:
    def __init__(self, ble, host_id: int, *, now=time.time) -> None:
        self._ble = ble
        self._host_id = host_id
        self._lock = asyncio.Lock()
        self._tickets: list[_Ticket] = []
        self._qid = (int(now() * 1000) & 0xFFFFFFFF) or 1
        self._waiting: tuple[int, int, asyncio.Future] | None = None   # (qid, 选项数, 结果)
        self._frames: list[bytes] = []          # 当前在设备上的题，断线重连后重发

    def _next_qid(self) -> int:
        self._qid = (self._qid + 1) & 0xFFFFFFFF or 1
        return self._qid

    async def ask(self, payload: dict, timeout: float = ASK_TIMEOUT_S) -> dict:
        """返回 PermissionRequest hook 的 JSON 输出；{} 表示不作决定，交回终端对话框。"""
        tool_input = payload.get("tool_input")
        questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
        if not getattr(self._ble, "connected", False) or not isinstance(questions, list) or not questions:
            return {}
        ticket = _Ticket(str(payload.get("session_id", "")))
        ticket.task = asyncio.create_task(self._run(questions))
        self._tickets.append(ticket)
        try:
            done, _ = await asyncio.wait({ticket.task}, timeout=timeout)
            if not done:
                ticket.task.cancel()
                await asyncio.gather(ticket.task, return_exceptions=True)
                return {}
            if ticket.task.cancelled() or ticket.task.exception() is not None:
                return {}
            answers = ticket.task.result()
        finally:
            self._tickets.remove(ticket)
        return {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                       "decision": {"behavior": "allow",
                                                    "updatedInput": {**tool_input, "answers": answers}}}}

    async def _run(self, questions: list) -> dict:
        async with self._lock:
            answers = {}
            qid = 0
            try:
                for seq, question in enumerate(questions):
                    qid = self._next_qid()
                    self._frames = encode_question_frames(qid, question, self._host_id, seq, len(questions))
                    options = [o for o in question.get("options", []) if isinstance(o, dict)]
                    future = asyncio.get_running_loop().create_future()
                    self._waiting = (qid, len(self._frames) - 1, future)
                    for frame in self._frames:
                        await self._ble.enqueue(frame)
                    index = await future
                    answers[str(question.get("question", ""))] = str(options[index].get("label", ""))
                    self._frames = []
                    await self._ble.enqueue(encode_question_clear(qid, self._host_id))
                return answers
            finally:
                self._waiting = None
                if self._frames:            # 被撤销或超时：设备上的题一并撤下
                    self._frames = []
                    await self._ble.enqueue(encode_question_clear(qid, self._host_id))

    def on_uplink(self, data: bytes) -> None:
        """设备答案上行；只接受本主机、当前题目、范围内的选项。"""
        try:
            host, qid, index = decode_answer(bytes(data))
        except ValueError:
            return
        if host != self._host_id or self._waiting is None:
            return
        want, count, future = self._waiting
        if qid == want and index < count and not future.done():
            future.set_result(index)

    def observe(self, raw: dict) -> None:
        """Claude hook 事件：键盘已答 / 回合结束时放行该会话的等待中的提问。"""
        if raw.get("client") != "claude":
            return
        event = raw.get("event")
        payload = raw.get("payload") or {}
        if event not in _CANCEL_EVENTS:
            return
        if event.startswith("PostToolUse") and payload.get("tool_name") != "AskUserQuestion":
            return
        sid = str(payload.get("session_id", ""))
        for ticket in self._tickets:
            if ticket.session_id == sid and ticket.task and not ticket.task.done():
                _log.info("会话 %s 已在键盘作答或结束，撤下设备上的题目", sid[:8])
                ticket.task.cancel()

    async def resend(self) -> None:
        """BLE 重连后重推当前题目（设备断连会清空题目槽）。"""
        for frame in list(self._frames):
            await self._ble.enqueue(frame)
