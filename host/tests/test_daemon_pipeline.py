import pytest
from cchud_daemon.daemon import Daemon
from cchud_daemon.event import CcHudEvent


class SpyBle:
    def __init__(self): self.sent = []; self.use_v7 = False
    async def enqueue(self, payload): self.sent.append(bytes(payload))
    async def run(self): pass
    async def stop(self): pass


@pytest.mark.asyncio
async def test_state_event_pushes_0x07():
    ble = SpyBle()
    t = {"v": 1000.0}
    d = Daemon("addr", "/tmp/x.sock", ble=ble, now=lambda: t["v"])
    await d.on_events([CcHudEvent(0, "s1", "state", state="tool", detail="Bash")])
    assert ble.sent and ble.sent[0][0] == 0x07 and ble.sent[0][1] == 2


@pytest.mark.asyncio
async def test_quota_rate_limited():
    ble = SpyBle()
    t = {"v": 1000.0}
    d = Daemon("addr", "/tmp/x.sock", ble=ble, now=lambda: t["v"])
    q = CcHudEvent(0, "s1", "quota", five_h_used=40, five_h_resets_at=2000,
                   seven_d_used=28, seven_d_resets_at=9000, ctx_pct=65,
                   cost_usd=0.42, duration_s=23, lines_added=1, lines_removed=0,
                   title="Opus 4.8", mode="sub")
    await d.on_events([q])
    assert len(ble.sent) == 1                       # 首次推送
    t["v"] = 1010.0
    await d.on_events([q])
    assert len(ble.sent) == 1                       # 30s 内被限频
    t["v"] = 1040.0
    await d.on_events([q])
    assert len(ble.sent) == 2                       # 超 30s 再推


@pytest.mark.asyncio
async def test_stale_session_self_heals_to_idle():
    # 会话推 thinking 后静默结束(无 Stop);超 TTL 后周期 tick 应自愈为 idle
    ble = SpyBle()
    t = {"v": 1000.0}
    d = Daemon("addr", "/tmp/x.sock", ble=ble, now=lambda: t["v"])
    await d.on_events([CcHudEvent(0, "s1", "state", state="thinking")])
    assert ble.sent[-1][1] == 1          # 0x07: state=thinking
    t["v"] = 1400.0                       # 超 TTL(300s)
    await d._emit_state(t["v"])
    assert ble.sent[-1][1] == 0          # 自愈为 idle


@pytest.mark.asyncio
async def test_codex_completion_does_not_hide_another_busy_session():
    ble = SpyBle()
    d = Daemon("addr", "/tmp/x.sock", ble=ble)
    await d.on_events([CcHudEvent(1, "other", "state", state="thinking")])
    await d.on_events([CcHudEvent(1, "one", "state", state="idle", detail="turn-complete")])
    assert ble.sent[-1][1] == 1
    await d.on_events([CcHudEvent(1, "other", "state", state="idle", detail="turn-complete")])
    assert ble.sent[-1][1] == 4


@pytest.mark.asyncio
async def test_codex_missing_quota_does_not_reuse_claude_values():
    ble = SpyBle()
    ble.use_v7 = True
    t = {"v": 1000.0}
    d = Daemon("addr", "/tmp/x.sock", ble=ble, now=lambda: t["v"])
    await d.on_events([CcHudEvent(0, "old", "quota", five_h_used=99,
                                  five_h_resets_at=2000)])
    t["v"] += 40
    await d.on_events([CcHudEvent(1, "new", "quota", seven_d_used=7,
                                  metrics_valid=2, title="Codex")])
    data = ble.sent[-1]
    tags = {}
    i = 4
    while i < len(data):
        tag, size = data[i:i+2]
        tags[tag] = data[i+2:i+2+size]
        i += 2 + size
    assert 1 not in tags and 2 not in tags and tags[3] == b"\x07"
    assert tags[12] == b"\x02"


def _tags(data):
    tags, i = {}, 4
    while i < len(data):
        tag, size = data[i:i+2]
        tags[tag] = data[i+2:i+2+size]
        i += 2 + size
    return tags


@pytest.mark.asyncio
async def test_v7_frames_carry_host_and_client_ids():
    ble = SpyBle(); ble.use_v7 = True
    t = {"v": 1000.0}
    d = Daemon("addr", "/tmp/x.sock", ble=ble, now=lambda: t["v"], host_id=0x1234567)
    await d.on_events([CcHudEvent(0, "claude:s1", "state", state="tool", detail="Bash")])
    assert _tags(ble.sent[-1])[0xA2] == (0x1234567).to_bytes(4, "little")
    await d.on_events([CcHudEvent(0, "claude:s1", "quota", seven_d_used=8, metrics_valid=2)])
    tags = _tags(ble.sent[-1])
    assert tags[0xA0] == b"\x00" and tags[0xA2] == (0x1234567).to_bytes(4, "little") and tags[3] == b"\x08"


@pytest.mark.asyncio
async def test_rate_limited_quota_is_flushed_later_per_client():
    ble = SpyBle(); ble.use_v7 = True
    t = {"v": 1000.0}
    d = Daemon("addr", "/tmp/x.sock", ble=ble, now=lambda: t["v"], host_id=1)
    await d.on_events([CcHudEvent(0, "c", "quota", seven_d_used=1, metrics_valid=2)])
    await d.on_events([CcHudEvent(1, "x", "quota", seven_d_used=5, metrics_valid=2)])
    assert len(ble.sent) == 2                       # 不同来源各自限频
    t["v"] = 1010.0
    await d.on_events([CcHudEvent(0, "c", "quota", seven_d_used=2, metrics_valid=2)])
    assert len(ble.sent) == 2
    t["v"] = 1031.0
    await d._flush_quota(t["v"])
    assert len(ble.sent) == 3 and _tags(ble.sent[-1])[3] == b"\x02"


@pytest.mark.asyncio
async def test_resync_resends_quota_and_claude_sessions_get_short_id(tmp_path):
    ble = SpyBle(); ble.use_v7 = True
    d = Daemon("addr", str(tmp_path / "d.sock"), ble=ble, host_id=1)
    await d.on_events([CcHudEvent(1, "x", "quota", seven_d_used=5, metrics_valid=2)])
    await d.on_events([CcHudEvent(0, "claude:s1", "state", state="thinking")])
    ble.sent.clear()
    await d._resync()
    assert any(_tags(p).get(0xA0) == b"\x01" for p in ble.sent)
    assert d._store.work_rows(d._now())[0]["short_id"]
    for task in d._tasks: task.cancel()
