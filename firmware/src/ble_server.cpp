// ble_server.cpp
// NimBLE GATT server implementation. The BLE stack runs on its own FreeRTOS
// task; callbacks below are invoked from that task, so the user-supplied
// handlers must avoid blocking and must protect their own shared state.

#include "ble_server.h"

#include <NimBLEDevice.h>
#include <esp_system.h>

extern "C" {
#include <nimble/nimble/host/include/host/ble_gap.h>  // ble_gap_set_prefered_le_phy
}

#include <cstring>
#include <cstddef>

#include "config.h"
#include "host_merge.h"
#include "v7_tlv.h"

namespace cc_hud {

namespace {

// Cached handler pointers, set once by bleServerInit.
QuotaWriteHandler       g_on_write;
ConnectionChangeHandler g_on_conn;
IdleWriteHandler        g_on_idle;
StateWriteHandler       g_on_state;
WifiWriteHandler        g_on_wifi;
WorkWriteHandler        g_on_work;
WorkReadbackProvider    g_on_readback;
QuestionWriteHandler    g_on_question;

// Handles owned by the NimBLE stack. We keep raw pointers to push notifies.
NimBLEServer*         g_server      = nullptr;
NimBLECharacteristic* g_quota_char  = nullptr;
NimBLECharacteristic* g_state_char  = nullptr;
NimBLECharacteristic* g_work_readback = nullptr;
NimBLECharacteristic* g_note_readback = nullptr;
NimBLECharacteristic* g_answer_char = nullptr;

// Tracks whether at least one central is currently connected. Updated from
// the server callbacks, read by the rest of the firmware via bleIsConnected.
volatile bool g_connected = false;

// ----------------------------------------------------------------- helpers --
//
// Little-endian readers. Bounds validated by callers (we only enter the
// parse path after length+msg_type validation).
inline uint16_t leU16(const uint8_t* buf, size_t offset) {
    return static_cast<uint16_t>(buf[offset]) |
           (static_cast<uint16_t>(buf[offset + 1]) << 8);
}
inline uint32_t leU32(const uint8_t* buf, size_t offset) {
    return  static_cast<uint32_t>(buf[offset]) |
           (static_cast<uint32_t>(buf[offset + 1]) << 8) |
           (static_cast<uint32_t>(buf[offset + 2]) << 16) |
           (static_cast<uint32_t>(buf[offset + 3]) << 24);
}

// --------------------------------------------------------------- callbacks --
class QuotaCallbacks final : public NimBLECharacteristicCallbacks {
public:
    void onWrite(NimBLECharacteristic* chr, ble_gap_conn_desc* desc) override {
        // 写入来源连接：v7 帧以 HOST_ID 识别主机，其余旧协议按连接句柄派生主机号。
        const uint16_t conn   = desc ? desc->conn_handle : 0xFFFF;
        const uint32_t legacy = hostKey(false, 0, conn);
        const std::string& value = chr->getValue();
        const size_t        len   = value.length();
        const auto*         data  = reinterpret_cast<const uint8_t*>(value.data());

        Serial.printf("[BLE] write %u bytes", static_cast<unsigned>(len));
        if (len > 0) {
            Serial.printf(" msg_type=0x%02X", data[0]);
        }
        Serial.println();

        // Route by (length, msg_type).
        //   v1 (9 bytes, 0x01)  : used+limit only.
        //   v2 (17 bytes, 0x02) : v1 + 2× u32 reset_in_seconds.
        //   v3 (>=27 bytes, 0x03): v2 + mode + cost + duration + title.
        //   v4 (>=8 bytes, 0x04) : idle/time push (unix_ts + tz + status).
        const bool is_v1 = (len == kQuotaPayloadLenV1) &&
                           (data[0] == kQuotaMsgTypeV1);
        const bool is_v2 = (len == kQuotaPayloadLenV2) &&
                           (data[0] == kQuotaMsgTypeV2);
        bool is_v3 = false;
        size_t title_len = 0;
        if (len >= kQuotaPayloadLenV3Base && data[0] == kQuotaMsgTypeV3) {
            title_len = data[26];
            if (len == kQuotaPayloadLenV3Base + title_len && title_len <= kTitleMaxLen) {
                is_v3 = true;
            }
        }
        bool is_v5 = false;
        if (len >= kQuotaPayloadLenV5Base && data[0] == kQuotaMsgTypeV5) {
            title_len = data[27];
            if (len == kQuotaPayloadLenV5Base + title_len && title_len <= kTitleMaxLen) {
                is_v5 = true;
            }
        }
        bool is_v6 = false;
        if (len >= kQuotaPayloadLenV6Base && data[0] == kQuotaMsgTypeV6) {
            title_len = data[35];
            if (len == kQuotaPayloadLenV6Base + title_len && title_len <= kTitleMaxLen) {
                is_v6 = true;
            }
        }
        bool is_v4 = false;
        size_t v4_status_len = 0;
        if (len >= kQuotaPayloadLenV4Base && data[0] == kQuotaMsgTypeV4) {
            v4_status_len = data[7];
            if (len == kQuotaPayloadLenV4Base + v4_status_len &&
                v4_status_len <= kIdleStatusMaxLen) {
                is_v4 = true;
            }
        }

        // v4 path: idle/time push — dispatch and return.
        if (is_v4) {
            uint32_t unix_ts   = leU32(data, 1);
            int16_t  utc_off   = static_cast<int16_t>(leU16(data, 5));
            char     status[kIdleStatusMaxLen + 1] = {0};
            if (v4_status_len > 0) {
                std::memcpy(status, data + 8, v4_status_len);
            }
            status[v4_status_len] = '\0';
            Serial.printf("[BLE] idle write ts=%lu tz=%d status=%s\n",
                          static_cast<unsigned long>(unix_ts),
                          static_cast<int>(utc_off), status);
            if (g_on_idle) {
                g_on_idle(unix_ts, utc_off,
                          static_cast<uint64_t>(millis()), status);
            }
            bleNotifyState(kStateOk);
            return;
        }

        // App-state push (msg_type 0x07, ≥3 bytes).
        if (len >= 3 && data[0] == kQuotaMsgTypeState) {
            const uint8_t st = data[1];
            const uint8_t dl = data[2];
            if (len < 3 + dl) {
                bleNotifyState(kStateErrLen);
                return;
            }
            char detail[kAppStateDetailMaxLen + 1] = {0};
            const size_t copy_n =
                dl < kAppStateDetailMaxLen ? dl : kAppStateDetailMaxLen;
            if (copy_n > 0) std::memcpy(detail, data + 3, copy_n);
            detail[copy_n] = '\0';
            // Optional stage-3 session-count bytes after the detail string.
            uint8_t total_sessions = 0, busy_sessions = 0;
            if (len >= static_cast<size_t>(3 + dl + 2)) {
                total_sessions = data[3 + dl];
                busy_sessions  = data[3 + dl + 1];
            }
            Serial.printf("[BLE] state=%u detail=%s sess=%u/%u\n",
                          static_cast<unsigned>(st), detail,
                          static_cast<unsigned>(busy_sessions),
                          static_cast<unsigned>(total_sessions));
            if (g_on_state) g_on_state(legacy, conn, static_cast<int8_t>(st), detail,
                                       total_sessions, busy_sessions,
                                       /*intervention_kind=*/0,
                                       /*sessions=*/nullptr, /*count=*/0);  // 旧 0x07 无介入/列表
            bleNotifyState(kStateOk);
            return;
        }

        // WiFi-credentials push (msg_type 0x09, ≥3 bytes):
        //   [0]=0x09 [1]=ssid_len [2..]=ssid [+]=pwd_len [+]=pwd
        if (len >= 3 && data[0] == kQuotaMsgTypeWifi) {
            const uint8_t ssid_len = data[1];
            if (ssid_len == 0 || ssid_len > kWifiSsidMaxLen ||
                len < static_cast<size_t>(2u + ssid_len + 1u)) {
                bleNotifyState(kStateErrLen);
                return;
            }
            const uint8_t pwd_len = data[2 + ssid_len];
            if (pwd_len > kWifiPwdMaxLen ||
                len != static_cast<size_t>(3u + ssid_len + pwd_len)) {
                bleNotifyState(kStateErrLen);
                return;
            }
            char ssid[kWifiSsidMaxLen + 1] = {0};
            char pwd [kWifiPwdMaxLen  + 1] = {0};
            std::memcpy(ssid, data + 2, ssid_len);
            ssid[ssid_len] = '\0';
            if (pwd_len > 0) {
                std::memcpy(pwd, data + 3 + ssid_len, pwd_len);
            }
            pwd[pwd_len] = '\0';
            // Don't log the password — only SSID and length.
            Serial.printf("[BLE] wifi creds: ssid=%s pwd_len=%u\n",
                          ssid, static_cast<unsigned>(pwd_len));
            if (g_on_wifi) g_on_wifi(ssid, pwd);
            bleNotifyState(kStateOk);
            return;
        }

        // Force-idle toggle (msg_type 0x05, 2 bytes total).
        if (len == 2 && data[0] == kQuotaMsgTypeForceIdle) {
            const bool enter_idle = (data[1] != 0);
            Serial.printf("[BLE] force-idle cmd: %s\n",
                          enter_idle ? "ENTER" : "LEAVE");
            // The force-idle command piggy-backs on the idle handler:
            // call it with unix_ts=0 / status="" to mean "don't touch
            // time fields", and set g_force_idle separately via a NULL-
            // pointer flag-only marker — see main.cpp's onIdleWrite.
            if (g_on_idle) {
                // Use a sentinel: utc_offset_min = -32768 means "this
                // is a force-idle command, not a time push". main.cpp
                // catches this and sets/clears g_force_idle accordingly.
                g_on_idle(enter_idle ? 1u : 0u,
                          /*utc_offset_min=*/-32768,
                          static_cast<uint64_t>(millis()),
                          /*status=*/"");
            }
            bleNotifyState(kStateOk);
            return;
        }

        // v7 TLV 统一帧(msg_type 0x0B):解析后按已知字段分发。
        if (len >= 4 && data[0] == kQuotaMsgTypeV7Tlv) {
            // NimBLE 在同一任务中串行调用写入回调，复用缓冲以避免大栈帧。
            static V7Fields f;
            std::memset(&f,0,sizeof(f));
            f.metrics_valid=0x3F;f.work.ctx_pct=255;f.work.client_id=1;f.client_id=1;
            V7Result rc = parseV7Tlv(data, len, f);
            if (rc != V7_OK) {
                // 分片(V7_ERR_FRAGMENT)与越界(V7_ERR_LEN)均报长度错误;
                // 第 4 层引入分片重组后可为 fragment 单列状态码。
                bleNotifyState(kStateErrLen);
                return;
            }
            const uint32_t host = hostKey(f.has_host_id, f.host_id, conn);
            // 额度/成本类 → QuotaSnapshot
            if (f.has_work_generation && f.has_work_count && g_on_work) g_on_work(f, host, conn);
            if ((f.has_question_header || f.has_question_option || f.has_question_clear ||
                 f.has_button_press) && g_on_question) g_on_question(f, host, conn);
            if (f.has_five_h_used || f.has_seven_d_used || f.has_title || f.has_cost || f.has_metrics_valid) {
                QuotaSnapshot q;
                q.metrics_valid = f.metrics_valid;
                q.mode           = f.has_mode ? f.mode : kSnapshotModeSubscription;
                q.used_5h        = f.five_h_used;  q.limit_5h = (f.metrics_valid & 1) ? 100 : 0;
                q.used_7d        = f.seven_d_used; q.limit_7d = (f.metrics_valid & 2) ? 100 : 0;
                q.reset_in_s_5h  = f.five_h_reset_s;
                q.reset_in_s_7d  = f.seven_d_reset_s;
                q.cost_micro_usd = f.cost_micro_usd;
                q.duration_s     = f.duration_s;
                q.ctx_pct        = f.ctx_pct;
                q.lines_added    = f.lines_added;
                q.lines_removed  = f.lines_removed;
                std::strncpy(q.title, f.has_title ? f.title : "",
                             sizeof(q.title) - 1);
                q.title[sizeof(q.title) - 1] = '\0';
                q.last_update_ms = static_cast<uint64_t>(millis());
                if (g_on_write) g_on_write(q, host, f.client_id);
            }
            // 状态类 → g_on_state
            if (f.has_agg_state) {
                if (g_on_state) g_on_state(host, conn, static_cast<int8_t>(f.agg_state),
                                           f.tool, f.total_sessions, f.busy_sessions,
                                           f.intervention_kind,
                                           f.sessions, f.session_count);
            }
            bleNotifyState(kStateOk);
            return;
        }

        if (!is_v1 && !is_v2 && !is_v3 && !is_v5 && !is_v6) {
            // Distinguish "wrong length" from "wrong msg_type" for the host.
            if (data[0] == kQuotaMsgTypeV1 || data[0] == kQuotaMsgTypeV2 ||
                data[0] == kQuotaMsgTypeV3 || data[0] == kQuotaMsgTypeV4 ||
                data[0] == kQuotaMsgTypeV5 || data[0] == kQuotaMsgTypeV6) {
                bleNotifyState(kStateErrLen);
            } else {
                bleNotifyState(kStateErrType);
            }
            return;
        }

        QuotaSnapshot parsed;

        if (is_v3 || is_v5 || is_v6) {
            parsed.mode           = data[1];
            parsed.used_5h        = leU16(data, 2);
            parsed.limit_5h       = leU16(data, 4);
            parsed.used_7d        = leU16(data, 6);
            parsed.limit_7d       = leU16(data, 8);
            parsed.reset_in_s_5h  = leU32(data, 10);
            parsed.reset_in_s_7d  = leU32(data, 14);
            parsed.cost_micro_usd = leU32(data, 18);
            parsed.duration_s     = leU32(data, 22);
            // v5 inserts ctx_pct at 26 (title @28). v6 additionally inserts
            // two u32 line counters at 27..34 (title @36).
            size_t title_off = 27;
            if (is_v5) { parsed.ctx_pct = data[26]; title_off = 28; }
            if (is_v6) {
                parsed.ctx_pct       = data[26];
                parsed.lines_added   = leU32(data, 27);
                parsed.lines_removed = leU32(data, 31);
                title_off            = 36;
            }
            // Copy ASCII title (already length-bounded above).
            if (title_len > 0) {
                std::memcpy(parsed.title, data + title_off, title_len);
            }
            parsed.title[title_len] = '\0';
        } else {
            // v1 / v2 layout. Default mode = subscription, default title.
            parsed.mode    = kSnapshotModeSubscription;
            parsed.title[0] = '\0';
            parsed.used_5h        = leU16(data, 1);
            parsed.limit_5h       = leU16(data, 3);
            parsed.used_7d        = leU16(data, 5);
            parsed.limit_7d       = leU16(data, 7);
            if (is_v2) {
                parsed.reset_in_s_5h = leU32(data, 9);
                parsed.reset_in_s_7d = leU32(data, 13);
            }
        }

        parsed.last_update_ms = static_cast<uint64_t>(millis());

        if (g_on_write) {
            g_on_write(parsed, legacy, /*client=*/1);
        }
        bleNotifyState(kStateOk);
    }
};

// 工作页 / 卡片回读：按发起读取的连接返回该主机自己发布的数据，多主机互不串读。
class ReadbackCallbacks final : public NimBLECharacteristicCallbacks {
public:
    explicit ReadbackCallbacks(bool note) : note_(note) {}
    void onRead(NimBLECharacteristic* chr, ble_gap_conn_desc* desc) override {
        static uint8_t data[464];   // NimBLE 任务串行调用，复用缓冲避免大栈帧
        data[0] = 0;
        size_t size = 1;
        if (g_on_readback) size = g_on_readback(desc ? desc->conn_handle : 0xFFFF, note_, data);
        chr->setValue(data, size);
    }
private:
    bool note_;
};

class ServerCallbacks final : public NimBLEServerCallbacks {
public:
    void onConnect(NimBLEServer* server, ble_gap_conn_desc* desc) override {
        const uint16_t conn = desc->conn_handle;
        g_connected = true;
        Serial.printf("[BLE] connected conn=%u total=%u\n", static_cast<unsigned>(conn),
                      static_cast<unsigned>(server->getConnectedCount()));

        // 按本次连接句柄申请 DLE（251 字节 LL 包）与 LE 2M PHY；macOS 一般接受。
        int rc = ble_gap_set_data_len(conn, 251, 2120);
        Serial.printf("[BLE] set_data_len rc=%d\n", rc);
        rc = ble_gap_set_prefered_le_phy(conn, BLE_GAP_LE_PHY_2M_MASK, BLE_GAP_LE_PHY_2M_MASK, 0);
        Serial.printf("[BLE] request 2M PHY rc=%d (0 = OK, peer may decline)\n", rc);

        if (g_on_conn) {
            g_on_conn(true, conn);
        }
        // 多主机共用：连接数未满时继续广播，让另一台 Mac 也能发现并连接。
        if (server->getConnectedCount() < CONFIG_BT_NIMBLE_MAX_CONNECTIONS) {
            NimBLEDevice::startAdvertising();
        }
    }

    void onDisconnect(NimBLEServer* server, ble_gap_conn_desc* desc) override {
        g_connected = server->getConnectedCount() > 0;
        Serial.printf("[BLE] disconnected conn=%u remain=%u\n", static_cast<unsigned>(desc->conn_handle),
                      static_cast<unsigned>(server->getConnectedCount()));
        if (g_on_conn) {
            g_on_conn(false, desc->conn_handle);
        }
        // 库在断开后自动恢复广播（advertiseOnDisconnect 默认开启）。
    }
};

// 只读健康信息用于排查重启与任务栈余量，不进入用户界面。
class HealthCallbacks final : public NimBLECharacteristicCallbacks {
public:
    void onRead(NimBLECharacteristic* chr) override {
        char text[160];
        std::snprintf(text,sizeof(text),"{\"uptime_ms\":%lu,\"reset_reason\":%d,\"free_heap\":%u,\"stack_margin\":%u,\"conns\":%u}",
                      static_cast<unsigned long>(millis()),static_cast<int>(esp_reset_reason()),
                      static_cast<unsigned>(ESP.getFreeHeap()),static_cast<unsigned>(uxTaskGetStackHighWaterMark(nullptr)),
                      static_cast<unsigned>(g_server ? g_server->getConnectedCount() : 0));
        chr->setValue(reinterpret_cast<const uint8_t*>(text),std::strlen(text));
    }
};
HealthCallbacks g_health_cb;
QuotaCallbacks  g_quota_cb;
ReadbackCallbacks g_work_readback_cb(false), g_note_readback_cb(true);
ServerCallbacks g_server_cb;

}  // namespace

// ---------------------------------------------------------------- public API
void bleServerInit(const QuotaWriteHandler&       on_write,
                   const ConnectionChangeHandler& on_conn,
                   const IdleWriteHandler&        on_idle,
                   const StateWriteHandler&       on_state,
                   const WifiWriteHandler&        on_wifi) {
    g_on_write = on_write;
    g_on_conn  = on_conn;
    g_on_idle  = on_idle;
    g_on_state = on_state;
    g_on_wifi  = on_wifi;

    NimBLEDevice::init(kBleDeviceName);
    NimBLEDevice::setMTU(247);   // 提高单包阈值,配合 DLE/2M PHY
    NimBLEDevice::setPower(ESP_PWR_LVL_P9);

    // Just-Works pairing: bonding optional, no MITM, no IO capability.
    NimBLEDevice::setSecurityAuth(/*bonding=*/false,
                                  /*mitm=*/false,
                                  /*sc=*/true);
    NimBLEDevice::setSecurityIOCap(BLE_HS_IO_NO_INPUT_OUTPUT);

    g_server = NimBLEDevice::createServer();
    g_server->setCallbacks(&g_server_cb);

    NimBLEService* service = g_server->createService(kBleServiceUuid);

    g_quota_char = service->createCharacteristic(
        kBleQuotaCharUuid,
        NIMBLE_PROPERTY::WRITE | NIMBLE_PROPERTY::WRITE_NR);
    g_quota_char->setCallbacks(&g_quota_cb);

    g_state_char = service->createCharacteristic(
        kBleStateCharUuid,
        NIMBLE_PROPERTY::READ | NIMBLE_PROPERTY::NOTIFY);
    g_state_char->setValue("READY");

    // 只读版本回读，不依赖 WiFi，便于 BLE OTA 后确认实际启动的固件。
    auto* version = service->createCharacteristic(
        "12345678-aaaa-bbbb-cccc-1234567890a3", NIMBLE_PROPERTY::READ);
    version->setValue(reinterpret_cast<const uint8_t*>(kFirmwareVersion),
                      std::strlen(kFirmwareVersion));
    g_work_readback = service->createCharacteristic(
        "12345678-aaaa-bbbb-cccc-1234567890a4", NIMBLE_PROPERTY::READ);
    const uint8_t empty = 0;
    g_work_readback->setValue(&empty, 1);
    g_work_readback->setCallbacks(&g_work_readback_cb);
    g_note_readback=service->createCharacteristic("12345678-aaaa-bbbb-cccc-1234567890a5",NIMBLE_PROPERTY::READ);
    g_note_readback->setValue(&empty,1);
    g_note_readback->setCallbacks(&g_note_readback_cb);
    auto* health=service->createCharacteristic("12345678-aaaa-bbbb-cccc-1234567890a6",NIMBLE_PROPERTY::READ);
    health->setCallbacks(&g_health_cb);
    g_answer_char = service->createCharacteristic("12345678-aaaa-bbbb-cccc-1234567890a7",
                                                  NIMBLE_PROPERTY::READ | NIMBLE_PROPERTY::NOTIFY);
    g_answer_char->setValue(&empty, 1);

    service->start();

    // Configure advertising metadata, but DON'T start it yet — the OTA module
    // needs to register its service on the same GATT server first, and NimBLE
    // does not allow service definitions to be added once advertising is up.
    NimBLEAdvertising* adv = NimBLEDevice::getAdvertising();
    adv->addServiceUUID(kBleServiceUuid);
    adv->setScanResponse(true);
    adv->setMinPreferred(0x06);
    adv->setMinPreferred(0x12);

    Serial.println("[BLE] services registered, waiting for advertising start");
}

void bleStartAdvertising() {
    NimBLEDevice::startAdvertising();
    Serial.println("[BLE] adv started");
}

void bleSetWorkHandler(const WorkWriteHandler& handler, const WorkReadbackProvider& readback) {
    g_on_work = handler;
    g_on_readback = readback;
}

void bleSetQuestionHandler(const QuestionWriteHandler& handler) {
    g_on_question = handler;
}

void bleNotifyAnswer(const uint8_t* data, size_t len) {
    if (g_answer_char == nullptr || data == nullptr || len == 0) return;
    g_answer_char->setValue(data, len);
    g_answer_char->notify();
}

bool bleIsConnected() {
    return g_connected;
}

NimBLEServer* bleGetServer() {
    return g_server;
}

void bleNotifyState(const char* msg) {
    if (g_state_char == nullptr || msg == nullptr) {
        return;
    }
    // Clamp to a generous safe length so we never blow past MTU expectations
    // on a default 23-byte ATT MTU.
    constexpr size_t kMaxLen = 20;
    char buf[kMaxLen + 1];
    std::strncpy(buf, msg, kMaxLen);
    buf[kMaxLen] = '\0';

    g_state_char->setValue(reinterpret_cast<const uint8_t*>(buf), std::strlen(buf));
    g_state_char->notify();
}

}  // namespace cc_hud
