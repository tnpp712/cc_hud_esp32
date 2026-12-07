// 在 ESP32-S3 上测 16kHz 单声道语音的 Opus 与 IMA-ADPCM 编码耗时。
// 输入为合成的类语音信号（变调谐波 + 噪声 + 音节包络），每帧 20ms = 320 样本。
// RTF = 每帧编码耗时 / 20ms；RTF < 1 才能实时，越小越省算力。
#include <Arduino.h>
#include <math.h>
#include "opus.h"

static constexpr int kRate = 16000, kFrame = 320, kFrames = 50, kLoops = 5;  // 1 秒信号循环 5 遍（整段 5 秒会挤占 Opus 所需的 60KB 伪栈）
static int16_t g_pcm[kFrame * kFrames];

static void synth() {
    uint32_t rng = 12345; float phase = 0;
    for (int i = 0; i < kFrame * kFrames; i++) {
        float t = (float)i / kRate;
        float f0 = 120 + 40 * sinf(2 * M_PI * 0.7f * t);          // 基频缓慢起伏
        phase += 2 * M_PI * f0 / kRate;
        float v = 0;
        for (int h = 1; h <= 12; h++) v += sinf(phase * h) / h;     // 谐波
        rng = rng * 1664525u + 1013904223u;
        v += ((int32_t)(rng >> 16) - 32768) / 32768.0f * 0.15f;   // 噪声
        float env = 0.5f + 0.5f * sinf(2 * M_PI * 4.0f * t);       // 约 4 音节/秒
        g_pcm[i] = (int16_t)(v * env * 6000);
    }
}

// IMA-ADPCM（4 bit/样本）
static const int kStep[89] = {7,8,9,10,11,12,13,14,16,17,19,21,23,25,28,31,34,37,41,45,50,55,60,66,73,80,88,97,107,118,130,143,157,173,190,209,230,253,279,307,337,371,408,449,494,544,598,658,724,796,876,963,1060,1166,1282,1411,1552,1707,1878,2066,2272,2499,2749,3024,3327,3660,4026,4428,4871,5358,5894,6484,7132,7845,8630,9493,10442,11487,12635,13899,15289,16818,18500,20350,22385,24623,27086,29794,32767};
static const int kIdx[16] = {-1,-1,-1,-1,2,4,6,8,-1,-1,-1,-1,2,4,6,8};
static void adpcm(const int16_t* in, uint8_t* out, int n, int& pred, int& idx) {
    for (int i = 0; i < n; i++) {
        int step = kStep[idx], diff = in[i] - pred, code = 0;
        if (diff < 0) { code = 8; diff = -diff; }
        int delta = step >> 3;
        if (diff >= step) { code |= 4; diff -= step; delta += step; } step >>= 1;
        if (diff >= step) { code |= 2; diff -= step; delta += step; } step >>= 1;
        if (diff >= step) { code |= 1; delta += step; }
        pred += (code & 8) ? -delta : delta;
        pred = pred > 32767 ? 32767 : (pred < -32768 ? -32768 : pred);
        idx += kIdx[code]; idx = idx < 0 ? 0 : (idx > 88 ? 88 : idx);
        if (i & 1) out[i >> 1] |= code << 4; else out[i >> 1] = code;
    }
}

static void bench(void*) {
    synth();
    Serial.printf("\n[bench] CPU %u MHz, 16kHz mono, 20ms 帧 x %d\n", getCpuFrequencyMhz(), kFrames * kLoops);
    {   // ADPCM
        uint8_t out[kFrame / 2]; int pred = 0, idx = 0;
        uint32_t t0 = micros();
        for (int l = 0; l < kLoops; l++) for (int f = 0; f < kFrames; f++) adpcm(g_pcm + f * kFrame, out, kFrame, pred, idx);
        float us = (micros() - t0) / (float)(kFrames * kLoops);
        Serial.printf("[bench] ADPCM            %7.0f us/帧  RTF=%.3f  %.1f KB/s\n", us, us / 20000, kFrame / 2 * 50 / 1024.0);
    }
    const int bitrates[] = {16000, 24000};
    const int complexities[] = {0, 3, 5, 8, 10};
    for (int br : bitrates) for (int cx : complexities) {
        int err = 0;
        OpusEncoder* enc = opus_encoder_create(kRate, 1, OPUS_APPLICATION_VOIP, &err);
        if (!enc) { Serial.printf("[bench] create err %d\n", err); continue; }
        opus_encoder_ctl(enc, OPUS_SET_BITRATE(br));
        opus_encoder_ctl(enc, OPUS_SET_COMPLEXITY(cx));
        opus_encoder_ctl(enc, OPUS_SET_SIGNAL(OPUS_SIGNAL_VOICE));
        uint8_t pkt[400]; uint32_t bytes = 0, worst = 0, t0 = micros();
        for (int l = 0; l < kLoops; l++) for (int f = 0; f < kFrames; f++) {
            uint32_t a = micros();
            int n = opus_encode(enc, g_pcm + f * kFrame, kFrame, pkt, sizeof(pkt));
            uint32_t d = micros() - a; if (d > worst) worst = d;
            if (n > 0) bytes += n;
        }
        float us = (micros() - t0) / (float)(kFrames * kLoops);
        Serial.printf("[bench] Opus %2dkbps cx=%-2d %7.0f us/帧  最差 %6u us  RTF=%.3f  %.1f KB/s\n",
                      br / 1000, cx, us, (unsigned)worst, us / 20000, bytes / 5.0 / 1024);
        opus_encoder_destroy(enc);
    }
    Serial.printf("[bench] free heap %u, 本任务栈余量 %u 字节\n[bench] DONE\n",
                  (unsigned)ESP.getFreeHeap(), (unsigned)uxTaskGetStackHighWaterMark(nullptr));
    for (;;) delay(1000);
}

void setup() {
    Serial.begin(115200);
    delay(3000);  // 等电脑打开串口
    xTaskCreatePinnedToCore(bench, "bench", 96 * 1024, nullptr, 1, nullptr, 1);
}
void loop() { delay(1000); }
