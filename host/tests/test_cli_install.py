from cchud_daemon.cli import (merge_claude_settings, merge_codex_hooks,
                              render_plist)


def test_codex_merge_adds_events():
    root = merge_codex_hooks({}, "/x/cchud-emit.sh")
    assert "PreToolUse" in root["hooks"] and "PermissionRequest" in root["hooks"]
    cmd = root["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert cmd.endswith("cchud-emit.sh codex PreToolUse")
    assert root["hooks"]["PreToolUse"][0]["matcher"] == "*"


def test_codex_merge_preserves_third_party_and_idempotent():
    # 模拟你已有的 ping-island codex hook(不含 cchud-emit.sh)
    pi = {"matcher": "*", "hooks": [{"type": "command",
          "command": "/Users/x/.ping-island/bin/ping-island-bridge --source codex"}]}
    initial = {"hooks": {"PreToolUse": [pi]}}
    r1 = merge_codex_hooks(initial, "/x/cchud-emit.sh")
    cmds = [h["command"] for e in r1["hooks"]["PreToolUse"] for h in e["hooks"]]
    assert any("ping-island-bridge" in c for c in cmds)          # 第三方保留
    assert any("cchud-emit.sh codex PreToolUse" in c for c in cmds)  # cchud 追加
    r2 = merge_codex_hooks(r1, "/x/cchud-emit.sh")
    assert r1 == r2                                              # 幂等


def test_install_adds_hooks_and_statusline():
    s = merge_claude_settings({}, "/x/cchud-emit.sh")
    assert "Stop" in s["hooks"]
    cmd = s["hooks"]["Stop"][0]["hooks"][0]["command"]
    assert cmd.endswith("cchud-emit.sh claude Stop")
    # statusLine 指向渲染包装脚本(同目录),而非裸 emit
    assert s["statusLine"]["command"].endswith("cchud-statusline.sh")


def test_install_is_idempotent():
    s1 = merge_claude_settings({}, "/x/cchud-emit.sh")
    s2 = merge_claude_settings(s1, "/x/cchud-emit.sh")
    assert s1 == s2                              # 重复执行不增项


def test_install_preserves_third_party_hooks():
    """第三方 hook 在 merge 后应保留;cchud 项也被追加;幂等不重复。"""
    third_party_entry = {"hooks": [{"type": "command", "command": "/usr/local/bin/my-hook"}]}
    initial = {"hooks": {"Stop": [third_party_entry]}}

    s1 = merge_claude_settings(initial, "/x/cchud-emit.sh")

    stop_hooks = s1["hooks"]["Stop"]
    # 第三方 hook 仍在
    assert third_party_entry in stop_hooks, "第三方 hook 应被保留"
    # cchud hook 也加上了
    cchud_cmds = [
        h.get("command", "")
        for e in stop_hooks
        for h in e.get("hooks", [])
        if "cchud-emit.sh" in h.get("command", "")
    ]
    assert cchud_cmds, "cchud hook 应被追加"

    # 再次 merge 保持幂等
    s2 = merge_claude_settings(s1, "/x/cchud-emit.sh")
    assert s1 == s2, "重复 merge 不应增加重复条目"


def test_render_plist_substitutes_placeholders():
    """render_plist 应将所有占位符替换为实际值,无残留 __ 占位。"""
    template = (
        "<string>__PYTHON__</string>"
        "<string>__HOME__/.cchud/daemon.log</string>"
        "<string>__DAEMON__</string>"
        "<key>CCHUD_ADDR</key><string>__ADDR__</string>"
        "<key>CCHUD_USE_V7</key><string>__USE_V7__</string>"
    )
    result = render_plist(
        template,
        python="/usr/bin/python3",
        home="/Users/test",
        daemon_dir="/Users/test/host",
        addr="AA:BB:CC:DD:EE:FF",
        use_v7="1",
    )
    assert "/usr/bin/python3" in result
    assert "/Users/test/.cchud/daemon.log" in result
    assert "/Users/test/host" in result
    assert "AA:BB:CC:DD:EE:FF" in result
    assert "<string>1</string>" in result
    # 无残留占位符
    assert "__" not in result, f"仍有未替换的占位符:\n{result}"


def test_codex_merge_preserves_mixed_group():
    third = {"type": "command", "command": "/x/other-hook"}
    root = {"hooks": {"Stop": [{"hooks": [third, {
        "type": "command", "command": "/old/cchud-emit.sh codex Stop"}]}]}}
    result = merge_codex_hooks(root, "/new/cchud-emit.sh")
    assert third in result["hooks"]["Stop"][0]["hooks"]


def test_install_keeps_original_statusline_and_padding():
    from cchud_daemon.cli import original_statusline
    cur = {"statusLine": {"type": "command", "command": "bash ~/.claude/statusline-command.sh", "padding": 2}}
    assert original_statusline(cur) == "bash ~/.claude/statusline-command.sh"
    merged = merge_claude_settings(cur, "/x/cchud-emit.sh")
    assert merged["statusLine"]["command"] == "/x/cchud-statusline.sh" and merged["statusLine"]["padding"] == 2
    assert original_statusline(merged) is None       # 重复安装不会把包装脚本当成原命令


def test_claude_install_covers_full_lifecycle():
    events = merge_claude_settings({}, "/x/cchud-emit.sh")["hooks"]
    for name in ("SessionStart", "PermissionRequest", "PostToolUseFailure", "StopFailure", "SessionEnd"):
        assert events[name][0]["hooks"][0]["command"].endswith(f"cchud-emit.sh claude {name}")
