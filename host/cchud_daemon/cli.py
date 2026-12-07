from __future__ import annotations
import asyncio
import json
import os
import sys
import shlex
import logging
import fcntl
from pathlib import Path
from .daemon import Daemon
from .adapters.claude import ClaudeAdapter
from .adapters.codex import CodexAdapter
from .adapters.antigravity import AntigravityAdapter


def render_plist(template: str, *, python: str, home: str,
                 daemon_dir: str, addr: str, use_v7: str) -> str:
    """纯函数:将 plist 模板中的占位符替换为实际值。

    @param template  plist 模板字符串(含 __PYTHON__ 等占位)
    @param python    Python 解释器路径
    @param home      用户 HOME 目录
    @param daemon_dir  host 目录绝对路径(WorkingDirectory)
    @param addr      CCHUD_ADDR 环境变量值
    @param use_v7    CCHUD_USE_V7 环境变量值
    @return 替换完毕的 plist 字符串
    """
    return (template
            .replace("__PYTHON__", python)
            .replace("__HOME__", home)
            .replace("__DAEMON__", daemon_dir)
            .replace("__ADDR__", addr)
            .replace("__USE_V7__", use_v7))

HOME = os.path.expanduser("~")
SOCK = os.environ.get("CCHUD_SOCKET", os.path.join(HOME, ".cchud", "daemon.sock"))
LOG = os.path.join(HOME, ".cchud", "daemon.log")


ASK_HOOK = "cchud-ask.sh"
ASK_TIMEOUT_S = 600


def _is_cchud(entry: dict) -> bool:
    return any(name in h.get("command", "") for h in entry.get("hooks", [])
               for name in ("cchud-emit.sh", ASK_HOOK))


def merge_claude_settings(settings: dict, emit_path: str) -> dict:
    """纯函数:把 ClaudeAdapter 的 hook_spec 合并进 settings 字典并返回新字典。

    幂等:重复调用不产生重复项。
    statusLine 命令由 emit_path 同目录的 statusline_wrapper 推算。
    """
    s = dict(settings)
    hooks = dict(s.get("hooks", {}))
    spec = ClaudeAdapter().hook_spec()
    for event, args in spec.events.items():
        command = f"{shlex.quote(emit_path)} {args}"
        entry = {"hooks": [{"type": "command", "command": command}]}
        # 保留该 event 下不指向 cchud-emit.sh 的第三方条目,去掉旧的 cchud 条目,再追加新 cchud 条目
        existing = hooks.get(event, [])
        third_party = [e for e in existing if not _is_cchud(e)]
        hooks[event] = third_party + [entry]
    # 硬件答题：AskUserQuestion 的权限请求阻塞等设备作答，与终端对话框并行。
    ask = os.path.join(os.path.dirname(emit_path), ASK_HOOK)
    hooks["PermissionRequest"] = hooks["PermissionRequest"] + [
        {"matcher": "AskUserQuestion",
         "hooks": [{"type": "command", "command": shlex.quote(ask), "timeout": ASK_TIMEOUT_S}]}]
    s["hooks"] = hooks
    if spec.statusline_wrapper:
        wrapper = os.path.join(os.path.dirname(emit_path), spec.statusline_wrapper)
        old = s.get("statusLine") if isinstance(s.get("statusLine"), dict) else {}
        s["statusLine"] = {"type": "command", "command": shlex.quote(wrapper),
                           "padding": old.get("padding", 0)}
    return s


def original_statusline(settings: dict) -> str | None:
    """返回用户原有的 statusLine 命令；已是 cchud 包装或不存在时返回 None。"""
    line = settings.get("statusLine")
    command = line.get("command") if isinstance(line, dict) else None
    if isinstance(command, str) and command.strip() and "cchud-statusline.sh" not in command:
        return command
    return None


def merge_codex_hooks(root: dict, emit_path: str) -> dict:
    """纯函数:把 CodexAdapter 的 hook_spec 合并进 ~/.codex/hooks.json 的 dict。

    保留各事件下的第三方 hook(如 ping-island、r2c),仅去重/更新 cchud 条目。幂等。
    Codex 条目结构与 Claude 略不同:matcher 在外层。
    """
    out = dict(root)
    hooks = dict(out.get("hooks", {}))
    spec = CodexAdapter().hook_spec()
    for event, args in spec.events.items():
        command = f"{shlex.quote(emit_path)} {args}"
        entry = {"matcher": "*",
                 "hooks": [{"type": "command", "command": command, "timeout": 3}]}
        existing = hooks.get(event, [])
        third_party = []
        for group in existing:
            remaining = [h for h in group.get("hooks", [])
                         if "cchud-emit.sh" not in h.get("command", "")]
            if remaining:
                third_party.append({**group, "hooks": remaining})
        hooks[event] = third_party + [entry]
    out["hooks"] = hooks
    return out


AGY_HOOK_KEY = "cchud"
_AGY_TOOL_EVENTS = ("PreToolUse", "PostToolUse")


def merge_antigravity_hooks(root: dict, emit_path: str) -> dict:
    """纯函数:在 ~/.gemini/config/hooks.json 中增改本项目的 hook 名键,其余 hook 原样保留。幂等。

    Antigravity 的顶层键是 hook 名;工具事件需 matcher 包装,其余事件直接是处理器列表。
    """
    out = dict(root)
    entry: dict = {"enabled": True}
    for event, args in AntigravityAdapter().hook_spec().events.items():
        handler = {"type": "command", "command": f"{shlex.quote(emit_path)} {args}", "timeout": 5}
        entry[event] = [{"matcher": "*", "hooks": [handler]}] if event in _AGY_TOOL_EVENTS else [handler]
    out[AGY_HOOK_KEY] = entry
    return out


def merge_statusline(settings: dict, wrapper: str, client: str) -> dict:
    """纯函数:把 statusLine 指向包装脚本(带来源参数),保留 padding 等其余字段。"""
    s = dict(settings)
    old = s.get("statusLine") if isinstance(s.get("statusLine"), dict) else {}
    s["statusLine"] = {**old, "type": "command", "command": f"{shlex.quote(wrapper)} {client}"}
    return s


def _save_original_statusline(settings: dict, client: str) -> None:
    original = original_statusline(settings)
    if original:
        path = os.path.join(HOME, ".cchud", f"statusline-{client}.cmd")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(original + "\n")
        print(f"已保留原 statusLine 命令到 {path}")


def _backup_once(path: str) -> None:
    """仅当目标存在且备份不存在时,原样复制一份 .cchud-bak 备份。"""
    bak = path + ".cchud-bak"
    if os.path.exists(path) and not os.path.exists(bak):
        with open(path) as f:
            content = f.read()
        with open(bak, "w") as f:
            f.write(content)


def _written(cfg: str) -> str:
    """安装提示：只在确实留有备份时提到备份，原文件不存在（工具未装过）时说明为新建。"""
    bak = cfg + ".cchud-bak"
    return f"已写入 {cfg}(原配置备份在 {bak})" if os.path.exists(bak) else f"已新建 {cfg}(此前无配置，无需备份)"


def _write_json_config(cfg: str, merged: dict) -> None:
    os.makedirs(os.path.dirname(cfg), exist_ok=True)
    with open(cfg, "w") as f:
        json.dump(merged, f, indent=2)


def _install_plist(host_dir: str) -> None:
    """渲染并写入 launchd plist(通用:一个 daemon 服务所有客户端)。"""
    with open(os.path.join(host_dir, "io.cchud.daemon.plist")) as f:
        tpl = f.read()
    rendered = render_plist(
        tpl, python=sys.executable, home=HOME, daemon_dir=host_dir,
        addr=os.environ.get("CCHUD_ADDR", ""),
        use_v7=os.environ.get("CCHUD_USE_V7", ""))
    launch_agents = os.path.join(HOME, "Library", "LaunchAgents")
    os.makedirs(launch_agents, exist_ok=True)
    plist_dest = os.path.join(launch_agents, "io.cchud.daemon.plist")
    with open(plist_dest, "w") as f:
        f.write(rendered)
    print(f"已写入 plist:{plist_dest}")
    print(f"启动服务请执行:launchctl load {plist_dest}")


def _install(client: str, options: tuple[str, ...] = ()) -> int:
    """安装指定客户端的 hook 配置 + 通用 launchd plist。"""
    host_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    emit = os.path.join(host_dir, "cchud-emit.sh")
    if client == "claude":
        cfg = os.path.join(HOME, ".claude", "settings.json")
        cur = json.load(open(cfg)) if os.path.exists(cfg) else {}
        _backup_once(cfg)
        _save_original_statusline(cur, "claude")   # 包装脚本先渲染用户原状态栏，再投递 daemon
        _write_json_config(cfg, merge_claude_settings(cur, emit))
        print(_written(cfg))
    elif client == "codex":
        cfg = os.path.join(HOME, ".codex", "hooks.json")
        cur = json.load(open(cfg)) if os.path.exists(cfg) else {}
        _backup_once(cfg)
        _write_json_config(cfg, merge_codex_hooks(cur, emit))
        print(_written(cfg))
        print("重启 Codex 后按提示 Trust hooks 生效;勿往 config.toml 写 hooks=true(新版报错)")
    elif client == "antigravity":
        # App 与 CLI 共用全局 hooks;不改 ~/.gemini/settings.json(Gemini CLI 的第三方 hooks)。
        cfg = os.path.join(HOME, ".gemini", "config", "hooks.json")
        cur = json.load(open(cfg)) if os.path.exists(cfg) else {}
        _backup_once(cfg)
        _write_json_config(cfg, merge_antigravity_hooks(cur, emit))
        print(_written(cfg))
        if "--with-statusline" in options:
            # 可选:CLI statusLine 提供模型、上下文与周额度;未保留原命令时状态栏留空。
            cli_cfg = os.path.join(HOME, ".gemini", "antigravity-cli", "settings.json")
            cur = json.load(open(cli_cfg)) if os.path.exists(cli_cfg) else {}
            _backup_once(cli_cfg)
            _save_original_statusline(cur, "antigravity")
            wrapper = os.path.join(host_dir, "cchud-statusline.sh")
            _write_json_config(cli_cfg, merge_statusline(cur, wrapper, "antigravity"))
            print(f"已写入 {cli_cfg} 的 statusLine")
        print("新开的 Antigravity 会话生效;CLI 可用 /hooks 查看已加载的 hook")
    else:
        print(f"未知客户端: {client}(支持 claude / codex / antigravity)", file=sys.stderr)
        return 2
    # macOS 的 launchd 通常没有 BLE 权限；由已授权终端启动常驻进程。
    print("请从具有蓝牙权限的终端运行 daemon。")
    return 0


def _status() -> int:
    """读取 daemon 的实时会话与设备回读，不把旧日志当成当前状态。"""
    import socket
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(2)
            client.connect(SOCK)
            client.sendall(b'{"op":"status"}\n')
            data = b""
            while b"\n" not in data and len(data) < 65536:
                part = client.recv(4096)
                if not part:
                    break
                data += part
        print(json.dumps(json.loads(data), ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(f"无法读取 HUD 实时状态：{exc}", file=sys.stderr)
        return 1


def _daemon() -> int:
    """读取 CCHUD_ADDR 环境变量,建 Daemon,asyncio.run 常驻。"""
    addr = os.environ.get("CCHUD_ADDR", "")
    if not addr:
        print("缺少 CCHUD_ADDR，请先发现并指定 HUD 地址。", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    os.makedirs(os.path.dirname(SOCK), exist_ok=True)
    lock = open(os.path.join(os.path.dirname(SOCK), "daemon.lock"), "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("已有 HUD daemon 在运行，请先停止原进程。", file=sys.stderr)
        lock.close()
        return 2
    use_v7 = os.environ.get("CCHUD_USE_V7", "1") == "1"
    from .ble_link import BleLink
    ble = BleLink(addr, use_v7=use_v7)
    d = Daemon(addr, SOCK, ble=ble)

    async def _run():
        try:
            await d.start()
            while True:
                await asyncio.sleep(3600)
        finally:
            await d.stop()

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass
    finally:
        lock.close()
    return 0


def _name(args: list[str]) -> int:
    """查看或设置本机在设备上的短名（显示在项目行前）。"""
    from .host_identity import clean_host_name, host_name, load_host_id
    path = Path(SOCK).with_name("host_name")
    if not args:
        print(host_name(load_host_id(Path(SOCK).with_name("host_id")), path))
        return 0
    name = clean_host_name(" ".join(args))
    if not name:
        print("名称不能为空", file=sys.stderr)
        return 2
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(name + "\n")
    if name != " ".join(" ".join(args).split()):
        print(f"超过 12 字节，已截为：{name}")
    if os.environ.get("CCHUD_HOST_NAME"):
        print("注意：当前环境变量 CCHUD_HOST_NAME 优先于此设置。")
    print(f"本机名称已设为「{name}」，执行 host/start-hud.sh 重启 daemon 后生效。")
    return 0


def _press(args: list[str]) -> int:
    """虚拟按键：short 切换选项，long 确认（设备没有可用实体按键时用）。"""
    import socket
    kind = args[0] if args else ""
    if kind not in ("short", "long"):
        print("usage: cchud press short|long", file=sys.stderr)
        return 2
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(2)
            client.connect(SOCK)
            client.sendall(json.dumps({"op": "press", "kind": kind}).encode() + b"\n")
        return 0
    except OSError as exc:
        print(f"无法连接 daemon：{exc}", file=sys.stderr)
        return 1


def main(argv: list[str]) -> int:
    """CLI 入口:子命令 daemon / install <client> / status / name。"""
    if not argv:
        print("usage: cchud {daemon|install <claude|codex|antigravity> [--with-statusline]|status|name [名称]|press short|long}", file=sys.stderr)
        return 2
    cmd = argv[0]
    if cmd == "daemon":
        return _daemon()
    if cmd == "install":
        return _install(argv[1] if len(argv) > 1 else "", tuple(argv[2:]))
    if cmd == "status":
        return _status()
    if cmd == "name":
        return _name(argv[1:])
    if cmd == "press":
        return _press(argv[1:])
    print(f"未知命令: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
