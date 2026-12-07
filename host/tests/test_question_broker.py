import asyncio
import struct
from cchud_daemon import ask_hook
from cchud_daemon.cli import merge_claude_settings
from cchud_daemon.codec import (decode_answer, encode_button_press, encode_question_clear,
                                encode_question_frames)
from cchud_daemon.question_broker import QuestionBroker
from cchud_daemon.registry import AdapterRegistry
from cchud_daemon.socket_server import SocketServer

HOST = 0x11223344


class SpyBle:
    def __init__(self, connected=True):
        self.sent = []
        self.connected = connected

    async def enqueue(self, payload):
        self.sent.append(bytes(payload))


def _tlvs(frame):
    out, pos = [], 4
    while pos < len(frame):
        tag, n = frame[pos], frame[pos + 1]
        out.append((tag, frame[pos + 2:pos + 2 + n]))
        pos += 2 + n
    return out


def _question(text="用哪个缓存？", labels=("Redis", "内存")):
    return {"question": text, "header": "缓存层", "multiSelect": False,
            "options": [{"label": l, "description": f"{l} 的说明"} for l in labels]}


def _answer(qid, index, host=HOST):
    return struct.pack("<BIIB", 1, host, qid, index)


async def _until(pred):
    for _ in range(200):
        if pred():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("条件未满足")


def _shown_qid(ble, start=0):
    for frame in reversed(ble.sent[start:]):
        for tag, value in _tlvs(frame):
            if tag == 0x48:
                return struct.unpack_from("<I", value)[0]
    return None


def test_question_frames_layout_and_truncation():
    frames = encode_question_frames(7, _question("题" * 100, ("长" * 30, "B")), HOST, seq=1, total=2)
    assert len(frames) == 3 and all(len(f) <= 244 for f in frames)
    head = dict(_tlvs(frames[0]))
    assert head[0xA2] == struct.pack("<I", HOST)
    qid, seq, total, count = struct.unpack_from("<IBBB", head[0x48])
    assert (qid, seq, total, count) == (7, 1, 2, 2)
    header_len = head[0x48][7]
    text_len = head[0x48][8 + header_len]
    assert header_len == len("缓存层".encode()) and text_len == 144   # 48 个汉字，按字符边界截断
    opt = dict(_tlvs(frames[1]))[0x49]
    assert opt[4] == 0 and opt[5] == 48                               # 16 个汉字
    assert opt[6:54].decode() == "长" * 16


def test_clear_press_and_answer_codec():
    assert dict(_tlvs(encode_question_clear(9, HOST)))[0x4A] == struct.pack("<I", 9)
    assert dict(_tlvs(encode_button_press("long", HOST)))[0x88] == b"\x02"
    assert decode_answer(_answer(5, 2)) == (HOST, 5, 2)


async def test_offline_device_returns_immediately():
    broker = QuestionBroker(SpyBle(connected=False), HOST)
    assert await broker.ask({"session_id": "s", "tool_input": {"questions": [_question()]}}) == {}


async def test_device_answer_becomes_permission_decision():
    ble = SpyBle()
    broker = QuestionBroker(ble, HOST)
    tool_input = {"questions": [_question()]}
    task = asyncio.create_task(broker.ask({"session_id": "s", "tool_input": tool_input}))
    await _until(lambda: _shown_qid(ble))
    qid = _shown_qid(ble)
    broker.on_uplink(_answer(qid, 1, host=0x99))      # 别的主机
    broker.on_uplink(_answer(qid + 1, 1))             # 别的题
    broker.on_uplink(_answer(qid, 5))                 # 越界
    await asyncio.sleep(0.02)
    assert not task.done()
    broker.on_uplink(_answer(qid, 1))
    out = await task
    decision = out["hookSpecificOutput"]["decision"]
    assert out["hookSpecificOutput"]["hookEventName"] == "PermissionRequest"
    assert decision["behavior"] == "allow"
    assert decision["updatedInput"]["answers"] == {"用哪个缓存？": "内存"}
    assert decision["updatedInput"]["questions"] == tool_input["questions"]
    assert dict(_tlvs(ble.sent[-1]))[0x4A] == struct.pack("<I", qid)   # 作答后撤题


async def test_multiple_questions_are_asked_in_order():
    ble = SpyBle()
    broker = QuestionBroker(ble, HOST)
    task = asyncio.create_task(broker.ask({"session_id": "s", "tool_input": {
        "questions": [_question("第一题", ("A", "B")), _question("第二题", ("C", "D", "E"))]}}))
    await _until(lambda: _shown_qid(ble))
    first = _shown_qid(ble)
    broker.on_uplink(_answer(first, 0))
    await _until(lambda: _shown_qid(ble) != first)
    broker.on_uplink(_answer(_shown_qid(ble), 2))
    out = await task
    assert out["hookSpecificOutput"]["decision"]["updatedInput"]["answers"] == {"第一题": "A", "第二题": "E"}


async def test_keyboard_answer_first_withdraws_question():
    ble = SpyBle()
    broker = QuestionBroker(ble, HOST)
    task = asyncio.create_task(broker.ask({"session_id": "s", "tool_input": {"questions": [_question()]}}))
    await _until(lambda: _shown_qid(ble))
    qid = _shown_qid(ble)
    broker.observe({"client": "claude", "event": "PostToolUse", "payload": {"session_id": "other",
                                                                          "tool_name": "AskUserQuestion"}})
    broker.observe({"client": "claude", "event": "PostToolUse", "payload": {"session_id": "s", "tool_name": "Bash"}})
    await asyncio.sleep(0.02)
    assert not task.done()
    broker.observe({"client": "claude", "event": "PostToolUse", "payload": {"session_id": "s",
                                                                          "tool_name": "AskUserQuestion"}})
    assert await task == {}
    assert dict(_tlvs(ble.sent[-1]))[0x4A] == struct.pack("<I", qid)
    broker.on_uplink(_answer(qid, 0))                 # 迟到的设备答案被忽略


async def test_timeout_withdraws_and_second_ask_waits_its_turn():
    ble = SpyBle()
    broker = QuestionBroker(ble, HOST)
    assert await broker.ask({"session_id": "s", "tool_input": {"questions": [_question()]}}, timeout=0.05) == {}
    assert 0x4A in dict(_tlvs(ble.sent[-1]))
    mark = len(ble.sent)
    first = asyncio.create_task(broker.ask({"session_id": "a", "tool_input": {"questions": [_question("A?")]}}))
    second = asyncio.create_task(broker.ask({"session_id": "b", "tool_input": {"questions": [_question("B?")]}}))
    await _until(lambda: _shown_qid(ble, mark))
    shown = _shown_qid(ble, mark)
    broker.observe({"client": "claude", "event": "Stop", "payload": {"session_id": "b"}})   # 排队中的也可撤
    assert await asyncio.wait_for(second, 1) == {}
    assert _shown_qid(ble, mark) == shown
    broker.on_uplink(_answer(shown, 0))
    assert (await asyncio.wait_for(first, 1))["hookSpecificOutput"]["decision"]["updatedInput"]["answers"] == {"A?": "Redis"}


async def test_resend_replays_current_question():
    ble = SpyBle()
    broker = QuestionBroker(ble, HOST)
    task = asyncio.create_task(broker.ask({"session_id": "s", "tool_input": {"questions": [_question()]}}))
    await _until(lambda: _shown_qid(ble))
    before = list(ble.sent)
    await broker.resend()
    assert ble.sent[len(before):] == before
    task.cancel()


async def test_ask_hook_roundtrip_over_socket(tmp_path):
    ble = SpyBle()
    broker = QuestionBroker(ble, HOST)
    path = str(tmp_path / "s.sock")

    async def on_events(_):
        pass
    server = SocketServer(path, on_events, AdapterRegistry(), on_ask=broker.ask)
    await server.start()
    try:
        payload = {"session_id": "s", "tool_name": "AskUserQuestion", "transcript_path": "/x",
                   "tool_input": {"questions": [_question()]}}
        hook = asyncio.create_task(asyncio.to_thread(ask_hook.request, payload, path, 5))
        await _until(lambda: _shown_qid(ble))
        broker.on_uplink(_answer(_shown_qid(ble), 0))
        out = await hook
        assert out["hookSpecificOutput"]["decision"]["updatedInput"]["answers"] == {"用哪个缓存？": "Redis"}
    finally:
        await server.stop()


def test_install_adds_ask_hook_once_and_keeps_third_party():
    third = {"matcher": "*", "hooks": [{"type": "command", "command": "other-tool"}]}
    merged = merge_claude_settings({"hooks": {"PermissionRequest": [third]}}, "/h/cchud-emit.sh")
    merged = merge_claude_settings(merged, "/h/cchud-emit.sh")
    groups = merged["hooks"]["PermissionRequest"]
    asks = [g for g in groups if g.get("matcher") == "AskUserQuestion"]
    assert third in groups and len(asks) == 1
    assert asks[0]["hooks"][0] == {"type": "command", "command": "/h/cchud-ask.sh", "timeout": 600}
    assert sum("cchud-emit.sh" in g["hooks"][0]["command"] for g in groups) == 1
