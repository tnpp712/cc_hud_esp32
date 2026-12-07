from __future__ import annotations
import struct

# ── v7 tag 常量(对照路线图 7.4)────────────────────────────────────────
TAG_FIVE_H_USED_PCT      = 0x01
TAG_FIVE_H_RESET_IN_S    = 0x02
TAG_SEVEN_D_USED_PCT     = 0x03
TAG_SEVEN_D_RESET_IN_S   = 0x04
TAG_CONTEXT_USED_PCT     = 0x05
TAG_COST_MICRO_USD       = 0x06
TAG_DURATION_S           = 0x07
TAG_LINES_ADDED          = 0x08
TAG_LINES_REMOVED        = 0x09
TAG_PLAN_MODE            = 0x0A
TAG_TITLE                = 0x0B
TAG_AGG_STATE            = 0x20
TAG_ACTIVE_TOOL_NAME     = 0x21
TAG_TOTAL_SESSIONS       = 0x22
TAG_BUSY_SESSIONS        = 0x23
# 介入域(0x40-0x5F,第 3 层)
TAG_INTERVENTION_KIND    = 0x40
TAG_INTERVENTION_TOOL    = 0x41
TAG_INTERVENTION_TEXT    = 0x42
TAG_ALERT_CHANNELS       = 0x45
# 会话列表域(0x60-0x7F,第 4 层)
TAG_SESSION_LIST_COUNT   = 0x60
TAG_SESSION_ENTRY        = 0x61
TAG_UNIX_TS              = 0x80
TAG_UTC_OFFSET_MIN       = 0x81
TAG_STATUS_STRING        = 0x84
# 客户端 / 主机域(0xA0-0xBF):多主机共用设备时按主机合并、按来源存额度
TAG_CLIENT_ID            = 0xA0
TAG_HOST_ID              = 0xA2
TAG_HOST_NAME            = 0xA3   # 主机短名，只随工作帧发送

MSG_V7_TLV = 0x0B

# 状态码(与固件一致)
STATE_CODE = {"idle": 0, "thinking": 1, "tool": 2, "waiting": 3, "done": 4}
# 介入类型码
KIND_CODE = {"none": 0, "approval": 1, "question": 2, "error": 3}


def encode_quota_v6(*, mode, h5_used, h5_limit, d7_used, d7_limit,
                    h5_reset_s, d7_reset_s, cost_micro_usd, duration_s,
                    ctx_pct, lines_added, lines_removed, title) -> bytes:
    """v6 编码 (0x0A, 36 + title_len 字节)，与 push_quota.py:_pack_payload_v6 字节级一致"""
    title_b = title.encode("ascii", errors="replace")[:32]
    fixed = struct.pack(
        "<BBHHHHIIIIBIIB",
        0x0A, mode & 0xFF,
        h5_used, h5_limit, d7_used, d7_limit,
        h5_reset_s, d7_reset_s,
        cost_micro_usd, duration_s,
        max(0, min(100, ctx_pct)),
        max(0, lines_added), max(0, lines_removed),
        len(title_b),
    )
    return fixed + title_b


def encode_time_v4(unix_ts: int, utc_offset_min: int, status: str = "") -> bytes:
    """v4 时间帧(0x04),与 push_idle.py:_pack_v4 字节级一致。
    设备据此校准 RTC + 空闲页显示时钟与天气状态串。
    status 用 UTF-8(中文天气),按字节安全截断到 32 字节(不切断 CJK 字符)。"""
    s = status or ""
    b = s.encode("utf-8", errors="replace")
    while len(b) > 32:
        s = s[:-1]
        b = s.encode("utf-8", errors="replace")
    return (struct.pack("<BIhB", 0x04, unix_ts & 0xFFFFFFFF,
                        utc_offset_min, len(b)) + b)


def encode_state_0x07(state_code: int, detail: str, total: int, busy: int) -> bytes:
    """0x07 状态编码，与 push_state.py:pack_state 字节级一致"""
    d = detail.encode("ascii", errors="replace")[:15]
    base = struct.pack("<BBB", 0x07, state_code, len(d)) + d
    base += struct.pack("<BB", min(255, max(0, total)), min(255, max(0, busy)))
    return base


def host_fields(host_id: int | None) -> list[tuple[int, bytes]]:
    """主机 ID 字段；None 表示不带(兼容旧调用)。"""
    return [] if host_id is None else [tlv_u32(TAG_HOST_ID, host_id)]


def encode_v7_state(state_code: int, detail: str, total: int, busy: int,
                    kind: str = "none", sessions=None, host_id: int | None = None) -> bytes:
    """v7 状态帧:AGG_STATE + 工具名 + 会话计数 + 介入类型(第 3 层)。

    取代旧 0x07,让状态/介入信息也走统一 TLV 帧。kind 为介入类型字符串。
    """
    fields = host_fields(host_id) + [
        tlv_u8(TAG_AGG_STATE, state_code),
        tlv_u8(TAG_TOTAL_SESSIONS, min(255, max(0, total))),
        tlv_u8(TAG_BUSY_SESSIONS, min(255, max(0, busy))),
    ]
    if detail:
        fields.append(tlv_str(TAG_ACTIVE_TOOL_NAME, detail))
    kind_code = KIND_CODE.get(kind or "none", 0)
    if kind_code != 0:
        fields.append(tlv_u8(TAG_INTERVENTION_KIND, kind_code))
        if detail:
            fields.append(tlv_str(TAG_INTERVENTION_TOOL, detail))
    # 第 4 层:会话列表(sessions 为 (client_id, state_code, kind_code, title) 列表)
    if sessions:
        fields.append(tlv_u8(TAG_SESSION_LIST_COUNT, min(255, len(sessions))))
        for idx, (cid, st_code, k_code, title) in enumerate(sessions):
            tb = (title or "").encode("utf-8", errors="replace")[:20]
            fields.append((TAG_SESSION_ENTRY,
                           bytes([idx & 0xFF, cid & 0xFF, st_code & 0xFF,
                                  k_code & 0xFF, len(tb)]) + tb))
    return encode_v7(fields)


def tlv_u8(tag: int, v: int) -> tuple[int, bytes]:
    """TLV 辅助: 8 位无符号整数"""
    return tag, struct.pack("<B", v & 0xFF)


def tlv_u16(tag: int, v: int) -> tuple[int, bytes]:
    """TLV 辅助: 16 位无符号整数"""
    return tag, struct.pack("<H", v & 0xFFFF)


def tlv_u32(tag: int, v: int) -> tuple[int, bytes]:
    """TLV 辅助: 32 位无符号整数"""
    return tag, struct.pack("<I", v & 0xFFFFFFFF)


def tlv_str(tag: int, s: str) -> tuple[int, bytes]:
    """TLV 辅助: UTF-8 字符串"""
    return tag, s.encode("utf-8", errors="replace")


def encode_v7(fields: list[tuple[int, bytes]]) -> bytes:
    """v7 TLV 组帧: 帧头 [0x0B, flags=0, seq=0, total=1] + 连续 [tag][len][value]"""
    out = bytearray([MSG_V7_TLV, 0, 0, 1])      # msg_type, flags, seq, total
    for tag, value in fields:
        if len(value) > 255:
            raise ValueError(f"tag 0x{tag:02X} value too long: {len(value)}")
        out += bytes([tag & 0xFF, len(value)]) + value
    return bytes(out)

# 工作页扩展；每条会话独立成帧，最多 8 条，以代次号原子替换。
TAG_WORK_ENTRY = 0x62
TAG_WORK_GENERATION = 0x63
TAG_WORK_COUNT = 0x64
TAG_WORK_ENTRY_V2 = 0x65
TAG_WORK_ENTRY_V3 = 0x66
TAG_WORK_NOTE = 0x67
PHASE_CODE = {"idle": 0, "thinking": 1, "command": 2, "edit": 3,
              "read": 4, "search": 5, "mcp": 6, "tool": 7,
              "approval": 8, "question": 9, "test": 10, "plan": 11, "review": 12, "unknown": 13}


def utf8_bytes(value: str, limit: int) -> bytes:
    return (value or "").encode("utf-8", errors="replace")[:limit].decode("utf-8", errors="ignore").encode("utf-8")


def encode_work_frames(rows: list[dict], generation: int, host_id: int | None = None,
                       host_name: str = "") -> list[bytes]:
    rows = rows[:8]
    # 代次号必须在最前：BleLink 依据帧头后 0x63 判断是否回读。
    name = utf8_bytes(host_name, 12)
    common = ([tlv_u32(TAG_WORK_GENERATION, generation)] + host_fields(host_id) +
              ([(TAG_HOST_NAME, name)] if name else []) + [tlv_u8(TAG_WORK_COUNT, len(rows))])
    overhead = 4 + sum(2 + len(v) for _, v in common) + 2
    if not rows:
        return [encode_v7(common)]
    frames = []
    for index, row in enumerate(rows):
        flags = int(bool(row.get("time_known"))) | (int(bool(row.get("plan_known"))) << 1)
        flags |= 8
        if row.get("history"): flags |= 16
        ctx = row.get("ctx_pct")
        if ctx is not None: flags |= 4
        value = struct.pack("<BIBBBBBIBB", index, row["key"], row.get("client_id", 1),
                            STATE_CODE.get(row["state"], 0), KIND_CODE.get(row.get("kind"), 0),
                            PHASE_CODE.get(row.get("phase"), 7), flags,
                            min(0xFFFFFFFF, row.get("elapsed", 0)),
                            min(255, row.get("plan_done", 0)), min(255, row.get("plan_total", 0)))
        for key, limit in (("project", 48), ("model", 32), ("effort", 12), ("detail", 24), ("step", 48)):
            text = utf8_bytes(row.get(key, ""), limit)
            value += bytes([len(text)]) + text
        value += bytes([max(0,min(100,ctx)) if ctx is not None else 255,
                        min(255,max(0,row.get("pending_questions",0)))])
        short_id = utf8_bytes(row.get("short_id", ""), 12)
        # 保留已有字段容量，标题使用当前 BLE 帧剩余空间，UTF-8 边界截断。
        title_budget = min(144, 244 - overhead - len(value) - 2 - len(short_id))
        title = utf8_bytes(row.get("session_title", ""), title_budget)
        for text in (title, short_id):
            value += bytes([len(text)]) + text
        frame = encode_v7(common + [(TAG_WORK_ENTRY_V3, value)])
        assert len(frame) <= 244
        frames.append(frame)
        for part,name in enumerate(('progress','attention','result'),1):
            text = utf8_bytes(row.get(name,'') or '',144)
            note = struct.pack('<BIBBII',index,row['key'],part,min(3,max(0,row.get('outcome') or 0)),
                               max(0,min(0xFFFFFFFF,int(row.get('ended_at') or 0))),row.get('result_key',0))
            frames.append(encode_v7(common+[(TAG_WORK_NOTE,note+bytes([len(text)])+text)]))
    return frames


def decode_work_readback(data: bytes) -> dict:
    if data == b'\x00': return {'count': 0}
    if len(data) < 19: raise ValueError('设备工作回读长度不足')
    count,state,phase,done,total,flags,key,elapsed = struct.unpack_from('<BBBBBBII',data)
    result=dict(count=count,state=state,phase=phase,plan_done=done,plan_total=total,flags=flags,key=key,elapsed=elapsed)
    pos=14
    for name in ('project','model','effort','detail','step'):
        if pos>=len(data): raise ValueError('设备工作回读字段缺失')
        n=data[pos];pos+=1
        if pos+n>len(data): raise ValueError('设备工作回读字段越界')
        result[name]=data[pos:pos+n].decode('utf8');pos+=n
    result.update(ctx_pct=None,pending_questions=0,session_title="",short_id="")
    if len(data)>=pos+2:
        result.update(ctx_pct=data[pos] if data[pos]<=100 else None,pending_questions=data[pos+1])
        pos+=2
    if pos < len(data):
        for name in ('session_title', 'short_id'):
            if pos >= len(data): raise ValueError('设备会话标识字段缺失')
            n = data[pos]; pos += 1
            if pos+n > len(data): raise ValueError('设备会话标识字段越界')
            result[name] = data[pos:pos+n].decode('utf8'); pos += n
    if pos!=len(data): raise ValueError('设备工作回读尾部异常')
    return result


def decode_note_readback(data: bytes) -> dict:
    if data==b'\x00': return {}
    if len(data)<17: raise ValueError('设备卡片回读长度不足')
    count,key,outcome,ended_at,result_key=struct.unpack_from('<BIBII',data)
    result=dict(key=key,outcome=outcome,ended_at=ended_at,result_key=result_key)
    pos=14
    for name in ('progress','attention','result'):
        if pos>=len(data): raise ValueError('设备卡片字段缺失')
        n=data[pos];pos+=1
        if pos+n>len(data): raise ValueError('设备卡片字段越界')
        result[name]=data[pos:pos+n].decode('utf8');pos+=n
    if pos!=len(data): raise ValueError('设备卡片尾部异常')
    return result


# ── M0 硬件答题 ──────────────────────────────────────────────────────────
TAG_QUESTION_HEADER = 0x48
TAG_QUESTION_OPTION = 0x49
TAG_QUESTION_CLEAR = 0x4A
TAG_BUTTON_PRESS = 0x88
MAX_QUESTION_OPTIONS = 4
ANSWER_FRAME_TYPE = 0x01


def _sized(text: str, limit: int) -> bytes:
    b = utf8_bytes(text, limit)
    return bytes([len(b)]) + b


def encode_question_frames(qid: int, question: dict, host_id: int | None,
                           seq: int = 0, total: int = 1) -> list[bytes]:
    """一道 AskUserQuestion 题目 → 题目头帧 + 每个选项一帧；字段上限与固件结构一致。"""
    options = [o for o in question.get("options", []) if isinstance(o, dict)][:MAX_QUESTION_OPTIONS]
    if not options:
        raise ValueError("题目没有选项")
    common = host_fields(host_id)
    head = (struct.pack("<IBBB", qid, seq, max(1, total), len(options)) +
            _sized(str(question.get("header", "")), 24) + _sized(str(question.get("question", "")), 144))
    frames = [encode_v7(common + [(TAG_QUESTION_HEADER, head)])]
    for index, option in enumerate(options):
        label = str(option.get("label", "")) or f"选项{index + 1}"
        value = (struct.pack("<IB", qid, index) + _sized(label, 48) +
                 _sized(str(option.get("description", "")), 120))
        frames.append(encode_v7(common + [(TAG_QUESTION_OPTION, value)]))
    return frames


def encode_question_clear(qid: int, host_id: int | None) -> bytes:
    """撤题；qid=0 撤下本主机的任何题目。"""
    return encode_v7(host_fields(host_id) + [tlv_u32(TAG_QUESTION_CLEAR, qid)])


def encode_button_press(kind: str, host_id: int | None) -> bytes:
    """虚拟按键：short=1 long=2。"""
    code = {"short": 1, "long": 2}[kind]
    return encode_v7(host_fields(host_id) + [tlv_u8(TAG_BUTTON_PRESS, code)])


def decode_answer(data: bytes) -> tuple[int, int, int]:
    """设备答案上行帧 [0x01][host u32][qid u32][index] → (host_id, qid, index)。"""
    if len(data) != 10 or data[0] != ANSWER_FRAME_TYPE:
        raise ValueError("答案帧格式错误")
    host, qid, index = struct.unpack_from("<IIB", data, 1)
    return host, qid, index
