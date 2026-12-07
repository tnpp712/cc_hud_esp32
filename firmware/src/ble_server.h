// ble_server.h
// NimBLE GATT server for cc_hud.
//
// Exposes the well-known Service UUID with two characteristics:
//   * Quota  (write / write-no-response) — accepts the 9-byte structured
//     quota payload defined in config.h.
//   * State  (read / notify) — short ASCII status strings ("OK", "ERR len",
//     "ERR type") plus, on subscribe, a one-shot "READY".
//
// The server is callback-driven: when a valid quota write arrives, the
// caller-supplied `QuotaWriteHandler` is invoked from the BLE task. The
// handler is expected to be cheap (update an in-RAM snapshot, persist to
// NVS, mark a redraw flag).

#pragma once

#include <Arduino.h>

#include <functional>

#include "v7_tlv.h"   // V7Session(第 4 层会话列表)

#include "persistence.h"

namespace cc_hud {

// 多主机：host 为帧内 HOST_ID（旧主机按连接句柄派生，见 host_merge.h），
// client 为额度来源工具（0=Claude Code 1=Codex 2=Antigravity）。
using QuotaWriteHandler        = std::function<void(const QuotaSnapshot& parsed,
                                                    uint32_t host, uint8_t client)>;
using ConnectionChangeHandler  = std::function<void(bool connected, uint16_t conn)>;
// v4 idle write: host pushes wall clock + status string, no quota fields.
using IdleWriteHandler = std::function<void(uint32_t unix_ts,
                                            int16_t  utc_offset_min,
                                            uint64_t capture_ms,
                                            const char* idle_status)>;
// v7 app-state write: host (Claude Code hooks → statusline) pushes the
// current app state. `state` is one of AppState (config.h). `detail` is
// an ASCII tool name when state == kAppStateTool, empty otherwise.
// total_sessions / busy_sessions are 0 when the host didn't send the
// optional stage-3 session-count bytes.
using StateWriteHandler = std::function<void(uint32_t host, uint16_t conn,
                                             int8_t state, const char* detail,
                                             uint8_t total_sessions,
                                             uint8_t busy_sessions,
                                             uint8_t intervention_kind,
                                             const V7Session* sessions,
                                             uint8_t session_count)>;
// v9 WiFi-credentials write. Empty `ssid` means "clear creds / disable WiFi".
using WifiWriteHandler  = std::function<void(const char* ssid,
                                             const char* password)>;
using WorkWriteHandler = std::function<void(const V7Fields&, uint32_t host, uint16_t conn)>;
// 工作页回读按连接返回该主机自己发布的首条会话；note=true 时返回文字卡片。
using WorkReadbackProvider = std::function<size_t(uint16_t conn, bool note, uint8_t* out)>;
void bleSetWorkHandler(const WorkWriteHandler& handler, const WorkReadbackProvider& readback);
// M0 硬件答题：题目头 / 选项 / 撤题 / 虚拟按键帧交给该回调（NimBLE 任务内调用）。
using QuestionWriteHandler = std::function<void(const V7Fields&, uint32_t host, uint16_t conn)>;
void bleSetQuestionHandler(const QuestionWriteHandler& handler);
// 答案经 a7 特征值 notify 给所有已订阅主机，主机按 host_id 过滤。
void bleNotifyAnswer(const uint8_t* data, size_t len);

// Initialise NimBLE, build the quota GATT service, and configure advertising
// metadata. DOES NOT start advertising — that's separated out so additional
// services (e.g. OTA) can be registered before advertising goes live.
// Call bleStartAdvertising() once all services have been added.
void bleServerInit(const QuotaWriteHandler&       on_write,
                   const ConnectionChangeHandler& on_conn,
                   const IdleWriteHandler&        on_idle,
                   const StateWriteHandler&       on_state,
                   const WifiWriteHandler&        on_wifi);

// Begin BLE advertising. Must be called once, after every other service has
// been registered onto the server returned by bleGetServer().
void bleStartAdvertising();

// True while at least one central is connected.
bool bleIsConnected();

// Push a short ASCII status string to the State characteristic via notify.
// Safe to call from any task. Strings longer than 20 chars are truncated.
void bleNotifyState(const char* msg);

}  // namespace cc_hud

// Forward-declared in the global namespace to match NimBLE's headers.
class NimBLEServer;

namespace cc_hud {

// Returns the underlying NimBLE server pointer after bleServerInit() has run.
// Used by the OTA module to add a second GATT service onto the same server.
NimBLEServer* bleGetServer();

}  // namespace cc_hud
