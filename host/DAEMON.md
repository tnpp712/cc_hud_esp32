# CC-HUD Daemon 使用指南(第 1 层地基)

> 第 1 层把主机侧从"无状态 hook 脚本"重构为常驻 daemon。本文是 daemon 的安装、运行、协议与排错说明。旧脚本(`cchud-hook.sh` 等)仍保留作回退,但新接入请用 daemon。

## 1. 架构一览

```
各客户端 hooks ──► cchud-emit.sh(瘦客户端,投递 JSON)
                       │ Unix domain socket (~/.cchud/daemon.sock)
                       ▼
              cchud-daemon(常驻 Python 进程)
               ├ AdapterRegistry → ClaudeAdapter   把原生 hook/statusline 规范化为 CcHudEvent
               ├ SessionStore     多会话状态 + TTL(300s)
               ├ QuotaTracker     额度按 resets_at 分窗取最大 + 30s 限频
               ├ Aggregator       聚合态(waiting>tool>thinking>idle)+ 去重
               └ BleLink          常驻 BLE 连接 + 串行发送 + v6/v7 编码
                       │ BLE
                       ▼
                   CC-HUD 设备(固件解析 v1-v7)
```

模块代码在 `host/cchud_daemon/`,每个文件单一职责;纯逻辑模块(codec/quota_tracker/aggregator/session_store)均有单测(`host/tests/`,`pytest` 全绿)。

## 2. 安装

> ⚠️ **Python 必须 ≥ 3.10**(推荐 3.12)。3.9 下 `asyncio.Queue/Event` 在 `BleLink.__init__`(`asyncio.run` 之前)绑死旧事件循环,daemon 一跑 BLE 全程 `got Future attached to a different loop`。重建 venv:`python3.12 -m venv host/.venv`。

```bash
# 1) 依赖(首次):bleak 给 daemon;构建固件还需 platformio
host/.venv/bin/python -m pip install bleak

# 2) 找设备地址(macOS 是 CoreBluetooth UUID),用环境变量注入(别改脚本里的默认地址)
host/.venv/bin/python host/push_quota.py --discover --verbose
echo 'export CCHUD_ADDR=<设备UUID>' >> ~/.zshrc && source ~/.zshrc

# 3) 一键装 hooks(按本机用到的工具各装一条;CCHUD_USE_V7=1 配 v7 固件)
CCHUD_ADDR=$CCHUD_ADDR CCHUD_USE_V7=1 host/.venv/bin/python -m cchud_daemon.cli install claude
CCHUD_ADDR=$CCHUD_ADDR CCHUD_USE_V7=1 host/.venv/bin/python -m cchud_daemon.cli install codex
CCHUD_ADDR=$CCHUD_ADDR CCHUD_USE_V7=1 host/.venv/bin/python -m cchud_daemon.cli install antigravity [--with-statusline]
```

`install claude` 会:
- 把 11 个 hook(SessionStart/UserPromptSubmit/PreToolUse/PostToolUse/PostToolUseFailure/PermissionRequest/PermissionDenied/Notification/Stop/StopFailure/SessionEnd)与 statusLine 写入 `~/.claude/settings.json`,**保留该事件下已有的第三方 hook**,仅首次写入 `settings.json.cchud-bak` 备份。
- 原有 statusLine 命令保存到 `~/.cchud/statusline-claude.cmd`,包装脚本先照常渲染原状态栏,再把 JSON 投递给 daemon。
- 项目名取 `CLAUDE_PROJECT_DIR`,会话名 / 模型 / 上下文 / 5H·7D 额度取 statusLine,公开进展与用户中断(Esc 不触发 Stop)由 daemon 只读增量读取 transcript。
- **不会**创建或启动 launchd 服务;常驻方式见 §3。
- ⚠️ 若你曾用过旧的 `cchud-hook.sh` 直推 hook,install **不会**自动删它(只识别 `cchud-emit.sh` 旧条目)→ 需手动从 `settings.json` 删掉含 `cchud-hook.sh` 的条目,否则新旧抢 BLE。

`install codex` 会:
- 写 `~/.codex/hooks.json`(5 个 `cchud-emit.sh codex` 事件,保留 ping-island/r2c 等第三方 hook)。
- ⚠️ **不要往 `~/.codex/config.toml` 写 `hooks = true`**——新版 Codex 报 `invalid type: boolean, expected struct HooksToml` 起不来。Codex **自动加载** `~/.codex/hooks.json`;**重启 Codex 后按提示 `Trust hooks`** 才生效(信任态由 Codex 自己写进 config.toml 的 `[hooks.state]`)。

`install antigravity` 会:
- 在 `~/.gemini/config/hooks.json`(App 与 CLI 共用的全局 hooks)增改 `cchud` 这一个 hook 名键,其余 hook 原样保留;**不改** `~/.gemini/settings.json`(Gemini CLI 自己的 hooks)。
- 加 `--with-statusline` 时另写 `~/.gemini/antigravity-cli/settings.json` 的 statusLine,补充模型、上下文与周额度;没有原 statusLine 时 CLI 状态栏留空。
- Antigravity hooks 没有审批事件:只有 `ask_question` / `ask_permission` 工具显示为等待;CLI statusLine 的 `tool_confirmation_pending` 为真时显示待审批(该字段尚未取得真实待审批样本)。

> statusLine 指向 `cchud-statusline.sh <client>`,优先执行安装前保存的原命令(`~/.cchud/statusline-<client>.cmd`),Claude 没有原命令时用 ccstatusline 渲染;后台把 JSON 投递给 daemon。

## 多主机共用一台设备

固件允许最多 2 台主机同时连接并按主机合并显示(新固件 `multi.*` 起)。每台 Mac 各自运行 daemon、各自配置 `CCHUD_ADDR`(macOS 的外设 UUID 每台不同,用 `push_quota.py --discover` 查)。

- daemon 首次启动生成 `~/.cchud/host_id`,所有 v7 帧携带 `HOST_ID(0xA2)`,工作帧另带主机短名 `HOST_NAME(0xA3)`(优先 `CCHUD_HOST_NAME`,其次 `~/.cchud/host_name`,缺省 `Mac-` 加 host_id 前 4 位);额度帧另带 `CLIENT_ID(0xA0)`,设备按来源工具分别保存额度。
- 工作页按「等待 > 工具 > 思考 > 空闲 > 历史」合并两台的会话,品牌、思考动画、`7D` 额度跟随当前会话的来源工具;灯环显示各来源中余量最低的一个。
- 一台断开 10 秒后其会话从设备清除;在线但 45 秒未刷新工作页快照的主机同样清除。完成脉冲只在两台都空闲时触发。
- 旧版 daemon(不带 `HOST_ID`)仍可连接,设备按连接句柄区分;额度视为 Codex。

## 3. 运行

两种方式任选其一,**同一台 Mac 只能跑一个 daemon**(进程锁 + 独占本机 BLE):

| 方式 | 开机自启 | 挂掉自动拉起 | 关终端 / 会话后 | 适用 |
|------|---------|-------------|----------------|------|
| launchd 服务(推荐) | ✅ | ✅(`KeepAlive`) | 继续运行 | 日常常驻 |
| 终端运行 | ❌ | ❌ | 随终端退出(`nohup` / tmux 可保活) | 调试、临时使用 |

> 手动起的 daemon 在 Mac 重启后不会恢复,HUD 会一直无反应,这是最常见的"设备没反应"原因。日常建议用 launchd 服务。

### 3.1 launchd 服务(推荐)

> 旧结论"launchd 进程拿不到蓝牙 TCC 授权"已不成立:2026-12-01 在一台 Mac 实测,给 launchd 拉起的 Python 授予蓝牙权限后能正常连接。`cchud install` 不会自动装服务,每台 Mac 需按下列步骤手动装一次。

**前置**:已建 `host/.venv`(Python ≥ 3.10),`host/.env` 中已写本机的 `CCHUD_ADDR`(每台 Mac 不同,用 `push_quota.py --discover` 查)与 `CCHUD_USE_V7=1`,并已按 §2 装好 hooks。

**1) 渲染 plist**(按模板 `host/io.cchud.daemon.plist` 填占位,与 `render_plist` 等价):

```bash
cd <仓库路径>/host
set -a; source .env; set +a
sed -e "s|__PYTHON__|$PWD/.venv/bin/python|" -e "s|__HOME__|$HOME|g" -e "s|__DAEMON__|$PWD|" \
    -e "s|__ADDR__|$CCHUD_ADDR|" -e "s|__USE_V7__|${CCHUD_USE_V7:-}|" \
    io.cchud.daemon.plist > ~/Library/LaunchAgents/io.cchud.daemon.plist
plutil -lint ~/Library/LaunchAgents/io.cchud.daemon.plist   # 应输出 OK
```

**2) 补充其他环境变量(可选)**:launchd **不读 `host/.env`、不继承 shell 环境**,模板只带 `CCHUD_ADDR` / `CCHUD_USE_V7`。`.env` 里若还有别的变量,需手动写进 plist:

```bash
P=~/Library/LaunchAgents/io.cchud.daemon.plist
/usr/libexec/PlistBuddy -c "Add :EnvironmentVariables:CCHUD_WEATHER_CITY string 杭州" "$P"   # 缺省为北京
```

主机短名建议用 `cchud_daemon.cli name <名称>` 写入 `~/.cchud/host_name`(launchd 也能读到),而不是 `CCHUD_HOST_NAME`。

**3) 停掉终端 daemon 并加载服务**:

```bash
pkill -f "cchud_daemon.cli daemon"
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/io.cchud.daemon.plist
```

**4) 验证**:

```bash
launchctl print gui/$(id -u)/io.cchud.daemon | grep -E "^\s*(state|pid) ="   # state = running
tail -f ~/.cchud/daemon.log    # launchd 下 stdout/stderr 都写这里
```

- 启动后约 20 秒内出现几条 `BLE 连接失败: Bluetooth device is turned off` 属正常(CoreBluetooth 尚未就绪),随后出现 `BLE 已连接：<UUID>` 即成功。
- 若出现 `BLE is not authorized`:在弹出的蓝牙授权框里点允许;没弹框就到「系统设置 → 隐私与安全性 → 蓝牙」打开 Python,然后 `launchctl kickstart -k gui/$(id -u)/io.cchud.daemon` 重启。
- 重建 venv 或升级 Homebrew Python 后解释器可能变化,若又出现 `not authorized` 就重新授权一次。

**日常操作**:

| 操作 | 命令 |
|------|------|
| 重启 | `host/start-hud.sh`(检测到服务时自动改用 `launchctl kickstart -k`) |
| 改了 plist(环境变量 / 路径) | `launchctl bootout gui/$(id -u)/io.cchud.daemon` 后重新 `bootstrap`(`kickstart` 不会重读 plist) |
| 换设备地址 | 改 `host/.env` 后重新执行步骤 1 → bootout → bootstrap |
| 卸载 | `launchctl bootout gui/$(id -u)/io.cchud.daemon && rm ~/Library/LaunchAgents/io.cchud.daemon.plist` |

### 3.2 终端运行

从有蓝牙权限的终端(Terminal/iTerm)启动,首次连接时 macOS 会弹蓝牙授权框,点允许。仅在未装 launchd 服务时使用,否则会和服务争抢进程锁与 BLE。

```bash
host/start-hud.sh    # 读 host/.env;可重复执行,会先停掉本机旧 daemon
# 或手动:cd host && CCHUD_ADDR=$CCHUD_ADDR CCHUD_USE_V7=1 .venv/bin/python -m cchud_daemon.cli daemon

# 查看实时状态(会话 / 设备回读)
host/.venv/bin/python -m cchud_daemon.cli status
```

| 环境变量 | 含义 |
|----------|------|
| `CCHUD_ADDR` | 设备 BLE 地址 / macOS 外设 UUID(必需) |
| `CCHUD_USE_V7` | `1` 时 quota 走 v7 TLV(`0x0B`),否则 v6(`0x0A`) |
| `CCHUD_WEATHER_CITY` | 空闲页天气城市,缺省 `北京` |
| `CCHUD_HOST_NAME` | 主机短名,优先于 `~/.cchud/host_name` |

## 4. 协议:v6 与 v7

- **v6(默认)**:固定布局 `0x0A` 帧,与旧 `push_quota.py` 字节一致。
- **v7(`CCHUD_USE_V7=1`)**:TLV 可扩展帧 `0x0B`,`[msg_type][flags][seq][total]` + 连续 `[tag][len][value]`。tag 表见 `docs/superpowers/specs/2026-06-24-cc-hud-roadmap-design.md` 7.4 节。固件未知 tag 跳过,`total!=1` 拒绝(分片留待第 4 层)。旧 v1–v6 路径在固件中原样保留。
- 两种编码表达同一份数据,设备显示等价(已真机验证)。

## 5. 排错

| 现象 | 原因 / 处理 |
|------|------------|
| 发了一帧但设备没更新 | **30s 限频**:`QuotaTracker` 同一窗口 30s 内只推一次。即时验证请等 30s 或临时停 daemon 直接用脚本推。 |
| 设备显示旧额度值 | 多半是限频拦了新帧,显示的是上次推送。等下一次 statusline 触发即可。 |
| ctx/成本/代码行"看不到" | 这些在 STATS 轮播页(stage 2/3),HUD 额度页只显示额度。等轮播或短按翻页。 |
| daemon 终端无日志 | 成功路径不打印,只有 BLE 连接/写入失败才 `warning`。属正常。 |
| 调试时连不上设备 | daemon 常驻独占 BLE 连接(macOS 单连接)。先停 daemon 再用 `push_*.py` 直连。 |
| daemon 起来但不推送 | 检查进程环境 `CCHUD_ADDR` 是否非空(launchd 不继承 shell 环境,靠 plist 的 `EnvironmentVariables`)。 |
| daemon 一跑 BLE 就 `attached to a different loop` | **Python 3.9 的坑**:升到 ≥3.10(`python3.12 -m venv host/.venv` 重建并装 `bleak`)。 |
| 设备完全没反应(重启 Mac 后) | daemon 没在跑。`pgrep -fl "cchud_daemon.cli daemon"` 确认;装 launchd 服务(§3.1)可避免。 |
| daemon `BLE is not authorized` | 进程没有蓝牙权限。launchd 服务到「系统设置 → 隐私与安全性 → 蓝牙」授权 Python 后 `kickstart -k`(见 §3.1);终端运行则换有蓝牙权限的终端。 |
| BLE 失败看不到日志 | launchd 服务的 stdout/stderr 都写 `~/.cchud/daemon.log`;终端运行时 warning 走 **stderr**,前台看终端,后台看重定向文件。 |
| Codex 启动报 `expected struct HooksToml` | config.toml 里写了 `hooks = true`,删掉。Codex 自动读 `~/.codex/hooks.json`,重启后 `Trust hooks` 即可。 |
| Codex 状态不上报 | 装完 hooks 后**没重启 Codex 或没 Trust hooks**。重启 Codex,按提示信任 hooks。 |

## 6. 已知限制(后续层处理)

- v7 `title` 用 UTF-8,固件 `title` 缓冲按字节截断,非 ASCII 标题可能截断;第 2 层引入非 ASCII 客户端名前需处理。
- BLE OTA 慢(实测约 2.7 KB/s);大固件建议用 WiFi OTA(`pio run -e esp32s3_nano_wifi -t upload`)。
