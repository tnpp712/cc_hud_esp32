import json
from datetime import datetime, timezone
from cchud_daemon.claude_transcript import ClaudeTranscriptReader


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace('+00:00', 'Z')


def write(path, rows):
    with path.open('a') as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')


def test_progress_title_and_interrupt(tmp_path):
    root = tmp_path / 'projects'; (root / 'p').mkdir(parents=True)
    path = root / 'p' / 's1.jsonl'
    t = {'v': 1000.0}
    reader = ClaudeTranscriptReader(root, now=lambda: t['v'])
    write(path, [{'type': 'ai-title', 'aiTitle': '自动标题'},
                 {'type': 'assistant', 'message': {'content': [{'type': 'thinking', 'thinking': '内部推理'}]}},
                 {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': '## 先跑测试\n确认基线'}]}},
                 {'type': 'assistant', 'isSidechain': True, 'message': {'content': [{'type': 'text', 'text': '子代理'}]}}])
    reader.track(str(path), 'claude:s1')
    reader.track('/etc/passwd', 'x')                   # 目录外路径不跟踪
    [meta] = reader.poll()
    assert meta.session_title == '自动标题' and meta.progress == '先跑测试 确认基线'
    assert reader.poll() == []                          # 增量读取，无新行不重复上报
    write(path, [{'type': 'custom-title', 'customTitle': '我的标题'},
                 {'type': 'ai-title', 'aiTitle': '新自动标题'}])
    assert reader.poll()[0].session_title == '我的标题'   # 自定义标题优先
    write(path, [{'type': 'user', 'timestamp': iso(995),
                  'message': {'content': [{'type': 'text', 'text': '[Request interrupted by user for tool use]'}]}}])
    [state] = reader.poll()
    assert state.kind == 'state' and state.state == 'idle' and state.outcome == 2 and state.pending_questions == 0
    write(path, [{'type': 'user', 'timestamp': iso(10),
                  'message': {'content': [{'type': 'text', 'text': '[Request interrupted by user]'}]}}])
    assert reader.poll() == []                          # 过旧的中断不再触发


def test_first_read_only_scans_tail(tmp_path):
    root = tmp_path / 'projects'; root.mkdir()
    path = root / 's.jsonl'
    write(path, [{'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'x' * 1000}]}}] * 600)
    write(path, [{'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': '最新进展'}]}}])
    reader = ClaudeTranscriptReader(root)
    reader.track(str(path), 'claude:s')
    assert reader.poll()[0].progress == '最新进展'
