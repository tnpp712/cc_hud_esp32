# CC HUD · AI 编码工具桌面状态屏

把 Claude Code、Codex、Antigravity（App 与 CLI）的运行状态、额度、上下文和会话统计显示在 ESP32-S3 桌面设备上。每台 Mac 运行一个 daemon 通过 BLE 常驻连接，最多 2 台 Mac 同时连接同一台设备，固件按主机合并显示；驱动 240×240 彩屏和 24 颗灯环。

基于 [uk0/cc_hud_esp32](https://github.com/uk0/cc_hud_esp32) 的 fork，2026-10-23 将默认客户端改为 Codex，2026-11 起同时支持 Claude Code 与 Antigravity，品牌文字、配色与思考动画随当前会话的工具切换。按用户要求移除 5H 额度及相关预警。原有 BLE UUID、NVS 命名空间、WiFi 配置与 `cc-hud.local` 地址保持兼容；旧协议中的 5H 字段仅作为兼容占位，不参与显示、预警、灯环或宠物状态。

## 功能

| 功能 | 行为 |
|---|---|
| 多工具 / 多主机 | Claude Code（橙色星形）、Codex（青绿光标）、Antigravity（蓝色轨道）会话混排；两台 Mac 的会话按等待 > 工具 > 思考 > 空闲合并排序，一台断开 10 秒后其会话自动移除，完成脉冲在两台都空闲时才触发 |
| 工作页 | 项目名称、会话标题、模型、思考强度、每会话上下文已用比例、待回答数量、当前阶段、工具、结构化计划步骤、本轮耗时与会话计数（同一行，正文最多 3 行）；项目行前标明主机名 |
| 多会话 | 人工等待优先；自动详情至少停留 8 秒，手动选择保持不被抢走；直接浏览最多 8 条会话详情与结果，不再设置总览页 |
| 时钟页 | 全部空闲 3 分钟后显示时钟、天气和字符宠物；新任务开始返回工作页 |
| 灯环 | 工作柔和青绿、待处理琥珀呼吸、明确错误红闪、结束单次绿脉冲、低电提示；空闲时亮灯颗数表示各工具中最低的 7D 剩余额度 |
| 按钮 | 短按直接切换到下一个会话或结果，最后进入时钟；时钟再短按返回会话并恢复自动选择；长按约 0.8 秒调暗／恢复 |
| 网页面板 | 保留 7D 精确用量、重置信息、上下文、费用与行数；翻页、调暗和灯环亮度控制 |
| 升级 | WiFi OTA 与 BLE OTA；支持版本和已接收工作信息的只读回读 |
| 兼容 | 旧 v1–v6 与 v7 保留；工作页元数据使用 v7 扩展，旧协议状态仍能显示 |

5H 及其预警已移除。屏幕不再轮播额度和重置页；额度精确值在网页查询，余量用灯环表达。未知额度时空闲灯环熄灭，避免把未知显示为满额。

### 数据含义

各工具的数据来源：

| 工具 | 状态来源 | 额度来源 |
|---|---|---|
| Codex | hooks + `~/.codex/sessions` 会话日志 | 会话日志中的 7D 窗口 |
| Claude Code | hooks + `~/.claude/projects` transcript（标题、公开进展、中断） | statusLine 的 `rate_limits.seven_day` |
| Antigravity | `~/.gemini/config/hooks.json`（App 与 CLI 共用） | 仅 CLI statusLine 的周额度；App 无公开额度来源 |

额度按工具分别保存：工作页模型行末尾显示当前会话所属工具的 7D 已用比例，设备重启后显示 `--` 直到主机重新推送。以下细节以 Codex 为例。

- 大字显示本机 Codex 侧边栏的会话名称，优先读取索引的 `threads.name`；无名称或旧索引缺少此字段时回退 `title`，两者均缺失时显示“未命名会话”。小字显示 Codex 项目名称，优先按会话的项目归属读取，兼容新 SQLite 项目记录与旧本机项目配置；无归属时按最长且无歧义的项目根目录匹配，仍无法确认才回退目录名。名称检查间隔约 30 秒。
- 屏幕不再显示固定短编号，原编号仅保留在内部状态与协议兼容字段中。右上角的 `2/3` 只表示浏览位置。
- 模型、思考强度、上下文比例与 7D 额度合并为一行，例如 `gpt-6-astra / high / 42% / 7D 37%`，放不下时依次改用空格分隔、省去思考强度，避免整行滚动；比例表示上下文已用。标题最多两行静态显示，过长时省略。普通进展取公开 `commentary`，不展示推理内容；结构化计划仍独立显示，没有数据时不编造进度。
- 待处理卡展示尚未回答的问题或人工审批的操作说明，保留实际工作状态；回答后立即清除。结束后展示结果摘要与耗时，普通情况下自动停留 20 秒；手动选择和待处理事项优先。最近 3 条结果在当前 daemon 运行期间保留 30 分钟，可随按钮回看，不计入忙碌会话。
- 需要用户处理时，大字明确显示“待回答”“待审批”或“执行失败”，真实工作阶段与本轮耗时放在下方小字行；异步问题不会把仍在执行的工作伪装成停止。顶部与手动时钟页分别列出待回答问题数、待审批会话数和错误会话数，不再统称“待处理”。未知的旧协议等待状态显示“需查看”，不猜测类型。
- 结果摘要来自公开最终回复，不代表额外生产验收；文件数量只计结构化成功 `FileChange`，测试命令统计只计结构化命令结束记录，不从助手文案推算。重复的同轮结束 hook 不重复触发完成脉冲；为保留其它会话的工作和待处理状态，完成灯只在全部空闲时触发。
- 长标题横向滚动；BLE 每帧上限为 244 字节，标题使用原有字段之后的剩余空间，最多 144 字节，按完整 UTF-8 字符截断。主机状态保留完整标题。
- 额度与上下文来自本机 `CODEX_HOME/sessions` 下的会话日志，默认 `~/.codex/sessions` 。通过只读会话索引和 hook 登记发现活跃日志，支持几天前创建、今天仍在工作的会话；索引不可用时降级扫描近两天目录。日志增量读取。
- 只采集 `window_minutes=10080` 的 7D 额度，不再采集或展示 5H。无论该窗口出现在 `primary` 还是 `secondary` 都能识别。
- 工作页上下文使用该会话最近一次请求的 token 数与其上下文窗口计算，表示已用比例；思考强度取真实会话元数据，缺失时显示 `--`。
- 异步问题确认入队后显示“待回答 N”，同时保留实际工作阶段。按问题 ID 接收回答，全部回答后清除提醒；工具返回“已接受”不会当作已回答。普通用户消息开启新一轮对话时，上一轮提醒退出；同轮追问、环境更新和带 ID 的部分回答不会清掉其余问题。中断、会话关闭和提交失败也会清除对应提醒，普通工具完成不会误清除。
- 行数在网页展示，只统计日志中成功的 `FileChange`，不包括 shell 或外部编辑器写入，也不是当前 Git 净差异。
- 项目和模型来自真实 hook 与会话元数据；步骤只来自 `PostToolUse` 中的结构化 `update_plan` 信息。没有计划数据时隐藏步骤行。
- 使用 `tool_use_id` 配对并行工具，自动审批不清除正在运行的工具；中断或结束后的迟到工具结果不重新点亮工作状态。内部 `codex-auto-review` 会话不计入用户工作会话。
- 订阅日志没有实际美元账单；费用显示“未提供”。缺失的额度、上下文、行数显示未知，不冒充零，也不沿用 Claude 数据。
- 旧数据按原有时效提示显示过期。费用与其它指标仍可通过旧通用协议推送。

## 本机启动

本机原有 `io.cchud.daemon` 已迁移到当前仓库，保留登录启动与自动保活，并已实测 BLE 连接成功。服务运行时不要重复启动终端 daemon。以下命令用于首次配置或手动调试。

依赖 Python 3.13。首次配置：

```bash
uv venv host/.venv --python 3.13
uv pip install --python host/.venv/bin/python -r host/requirements.txt pytest pytest-asyncio
host/.venv/bin/python host/push_quota.py --discover
```

将设备地址保存到不提交 Git 的 `host/.env` ：

```bash
CCHUD_ADDR=你的设备UUID
CCHUD_USE_V7=1
# 可选：CCHUD_WEATHER_CITY=杭州
```

安装状态 hooks（按实际使用的工具选择，可重复执行；没装的工具跳过对应命令即可，daemon 不依赖任何一个工具存在）：

```bash
cd host
.venv/bin/python -m cchud_daemon.cli install codex
.venv/bin/python -m cchud_daemon.cli install claude
.venv/bin/python -m cchud_daemon.cli install antigravity --with-statusline
```

`install claude` 会把原有 statusLine 命令另存到 `~/.cchud/statusline-claude.cmd` 并继续由包装脚本渲染；Claude 原先没有 statusLine 时用 `ccstatusline`，机器上没有 Node（`npx`）则自行渲染模型、上下文与额度；Antigravity CLI 原先没有自定义 statusLine 时，包装脚本自行渲染模型、上下文与剩余额度。

Antigravity App 顶栏额度依赖第三方 [antigravity-context-viewer](https://github.com/elviscjn-cjn/antigravity-context-viewer) 的 watcher，需要 App 带 CDP 调试端口启动。可生成一个启动器 `~/Applications/Antigravity HUD.app`，以后用它代替原 App 打开：

```bash
host/antigravity-launcher/install.sh
```

启动器在已安装 watcher 时带端口 `58321` 打开 App 并拉起 watcher；未安装时按普通方式打开，不开放调试端口（该端口允许本机任何进程以已登录身份操控 App）。App 已在运行但未带端口时只提示，不强制重启。日志在 `~/Library/Logs/antigravity-hud-launcher.log`。修改 `launch.sh` 后重新执行 `install.sh` 生效。

安装会保留第三方 hooks。Codex 要求用户信任新 hook 定义：重启后按提示确认，或在 CLI 中用 `/hooks` 审阅。不要设置 `hooks = true`，也不要绕过信任校验。行为依据 [OpenAI 官方 Hooks 文档](https://developers.openai.com/codex/hooks) 。

从有蓝牙权限的终端启动（可重复执行：会先停止本机已在运行的 daemon 再启动，等效重启；缺少 `.venv` 依赖或 `CCHUD_ADDR` 时直接提示补齐步骤并退出，不会停掉正在运行的 daemon；已装 `io.cchud.daemon` launchd 服务时改为 `launchctl kickstart -k` 重启该服务，避免与 KeepAlive 争抢；旧名称 `start-codex-hud.sh` 保留为兼容入口）：

```bash
./host/start-hud.sh
```

需要后台运行时：

```bash
mkdir -p .local-backup
nohup ./host/start-hud.sh > .local-backup/daemon.log 2>&1 &
```

每台 Mac 只运行一个 daemon（启动会申请进程锁），另一台 Mac 的 daemon 可同时连接同一设备；首次启动生成 `~/.cchud/host_id` 供设备区分主机。调试或 OTA 前，先停止本机明确属于该项目的 daemon。手动起的 daemon 在 Mac 重启后不会恢复；推荐每台 Mac 装一次 `io.cchud.daemon` launchd 服务（开机自启、挂掉自动拉起，需给 Python 授予蓝牙权限），安装器不会自动创建，步骤见 [host/DAEMON.md](host/DAEMON.md) §3.1 。

给每台 Mac 起一个短名，设备会在项目行前显示，如 `公司 · cc_hud_esp32`：

```bash
host/.venv/bin/python -m cchud_daemon.cli name 公司    # 不带名称则查看当前值
./host/start-hud.sh                                    # 重启后生效
```

名称写入 `~/.cchud/host_name`，终端启动与 launchd 服务都能读到；最长 12 字节（约 4 个汉字），中文需在设备字库内，字库外的字会显示为方框。也可在 `host/.env` 设 `CCHUD_HOST_NAME`（优先，仅对终端启动生效）。未设置时显示 `Mac-` 加 `host_id` 前 4 位，旧版 daemon 显示「旧主机」。

## 固件构建与升级

```bash
cd firmware
pio test -e native
pio run -e esp32s3_nano
# USB 首刷（连不上时的处理见 CLAUDE.md「USB 刷机连不上」）
pio run -e esp32s3_nano -t upload
# 已配 WiFi 时
pio run -e esp32s3_nano_wifi -t upload
```

BLE OTA：

```bash
host/.venv/bin/python host/ota.py \
  --address 你的设备UUID \
  --firmware firmware/.pio/build/esp32s3_nano/firmware.bin \
  --chunk 244 --verbose
```

OTA 必须收到设备 `OK` 才记为传输成功；重启后读取 `12345678-aaaa-bbbb-cccc-1234567890a3` 固件版本，再进行真机验收。保留原始固件用于回滚，勿以“全部字节已发送”替代升级成功。

## 开发与验证

```bash
cd host
.venv/bin/python -m pytest -q
```

图标为代码生成的终端风格资源：

```bash
uv pip install --python host/.venv/bin/python pillow
host/.venv/bin/python firmware/tools/generate_hud_assets.py
```

中文字体的可复现 `lv_font_conv` 参数保存在 `firmware/src/font_cn_20.c` 文件头。小字项目行与步骤的完整中文子集通过 `firmware/tools/generate_session_font.py` 生成，使用压缩字库并启用 LVGL 解码。新增屏幕文字时必须同步字体子集。

| 目录 | 内容 |
|---|---|
| `host/antigravity-launcher/` | Antigravity 带调试端口启动器（顶栏额度用），`install.sh` 生成 App |
| `host/cchud_daemon/` | Claude Code / Codex / Antigravity 适配、会话聚合、额度采集、BLE 连接 |
| `firmware/src/` | LVGL 界面、协议、灯环、电池、按钮、WiFi 和 OTA |
| `firmware/tools/` | 图标生成脚本与预览 |
| `docs/build-guide.html` | 原有硬件制作与接线指南；其中 Claude 安装说明属于历史版本 |
| `AGENTS.md` | 当前项目开发约定 |

硬件仍为 ESP32-S3-Nano、1.54 英寸 ST7789、24 位 WS2812B 灯环；可选电池监测和按钮。接线与电源要求未改变。

## 实时状态与界面验证

```bash
cd host
.venv/bin/python -m cchud_daemon.cli status
```

输出包括主机会话信息与 `device_work`，后者是设备实际已接收的首个会话快照，不能等同用户手动选中的页面。工作快照按代次完整替换，尚未发送的快照只保留最新一份。

可以直接编译实际 LVGL 代码进行离屏渲染，不用另做近似网页：

```bash
cmake -S firmware/tools/ui-preview -B /tmp/cchud-ui-preview -DCMAKE_BUILD_TYPE=Release
cmake --build /tmp/cchud-ui-preview -j 8
cd /tmp/cchud-ui-preview
./hud-preview
```

输出工作、等待、多会话与时钟的 PPM 图像，使用示例数据验证布局。主字体包含约 3758 个常用中文字形，罕用字需扩充字库。
