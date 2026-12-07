// BLE notify 吞吐量测速：电脑写入 1 字节秒数 N 后，设备以最大速率连续 notify N 秒。
// 每包前 4 字节为递增序号，供电脑端统计丢包。
#include <Arduino.h>
#include <NimBLEDevice.h>

static const char* kSvc  = "7a1e0000-1111-2222-3333-444455556666";
static const char* kData = "7a1e0001-1111-2222-3333-444455556666";
static const char* kCtrl = "7a1e0002-1111-2222-3333-444455556666";

static NimBLECharacteristic* g_data = nullptr;
static volatile uint16_t g_conn = BLE_HS_CONN_HANDLE_NONE;
static volatile uint32_t g_run_ms = 0;

class SrvCb : public NimBLEServerCallbacks {
    void onConnect(NimBLEServer*, ble_gap_conn_desc* d) override {
        g_conn = d->conn_handle;
        ble_gap_set_prefered_le_phy(d->conn_handle, BLE_GAP_LE_PHY_2M_MASK,
                                    BLE_GAP_LE_PHY_2M_MASK, 0);
        ble_gap_set_data_len(d->conn_handle, 251, 2120);
    }
    void onDisconnect(NimBLEServer*) override {
        g_conn = BLE_HS_CONN_HANDLE_NONE; g_run_ms = 0;
        NimBLEDevice::startAdvertising();
    }
};
class CtrlCb : public NimBLECharacteristicCallbacks {
    void onWrite(NimBLECharacteristic* c) override {
        std::string v = c->getValue();
        if (!v.empty()) g_run_ms = static_cast<uint8_t>(v[0]) * 1000u;
    }
};

void setup() {
    Serial.begin(115200);
    NimBLEDevice::init("CC-HUD-TPUT");
    NimBLEDevice::setMTU(247);
    NimBLEDevice::setPower(ESP_PWR_LVL_P9);
    ble_gap_set_prefered_default_le_phy(BLE_GAP_LE_PHY_2M_MASK, BLE_GAP_LE_PHY_2M_MASK);
    auto* srv = NimBLEDevice::createServer();
    srv->setCallbacks(new SrvCb());
    auto* svc = srv->createService(kSvc);
    g_data = svc->createCharacteristic(kData, NIMBLE_PROPERTY::NOTIFY);
    svc->createCharacteristic(kCtrl, NIMBLE_PROPERTY::WRITE)->setCallbacks(new CtrlCb());
    svc->start();
    auto* adv = NimBLEDevice::getAdvertising();
    adv->addServiceUUID(kSvc);
    adv->start();
    Serial.println("[tput] advertising as CC-HUD-TPUT");
}

void loop() {
    if (g_conn == BLE_HS_CONN_HANDLE_NONE || g_run_ms == 0) { delay(20); return; }
    const uint16_t mtu = ble_att_mtu(g_conn);
    const uint16_t len = (mtu > 3 ? mtu - 3 : 20);
    uint8_t buf[244] = {0};
    const uint32_t start = millis(), dur = g_run_ms;
    uint32_t seq = 0, fails = 0;
    while (g_conn != BLE_HS_CONN_HANDLE_NONE && millis() - start < dur) {
        memcpy(buf, &seq, 4);
        os_mbuf* om = ble_hs_mbuf_from_flat(buf, len);
        if (!om) { fails++; delay(1); continue; }
        if (ble_gattc_notify_custom(g_conn, g_data->getHandle(), om) == 0) seq++;
        else { fails++; delay(1); }   // 缓冲满：稍等再发
    }
    Serial.printf("[tput] sent=%lu pkts len=%u fails=%lu in %lu ms -> %.1f KB/s\n",
                  (unsigned long)seq, len, (unsigned long)fails, (unsigned long)dur,
                  seq * len / 1024.0 / (dur / 1000.0));
    g_run_ms = 0;
}
