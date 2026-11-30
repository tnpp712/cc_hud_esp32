#pragma once
// 按来源工具（client_id：0=Claude Code 1=Codex 2=Antigravity）分别保存 7D 额度。
// 纯逻辑，便于 native 单测；完整额度快照由 main.cpp 按同一下标另存。
#include <cstdint>

namespace cc_hud {
constexpr uint8_t kMaxSources = 3;
constexpr uint8_t kPctUnknown = 255;

struct SourceQuota {
    bool used = false, alerted_7d = false;
    uint32_t host = 0;
    uint64_t update_ms = 0;
    uint8_t metrics_valid = 0;
    uint16_t used_7d = 0, limit_7d = 0;
};

struct QuotaApply { bool accepted = false, flash = false; };

inline uint8_t sourcePct(const SourceQuota& q) {
    if (!q.used || !(q.metrics_valid & 2) || q.limit_7d == 0) return kPctUnknown;
    const uint32_t pct = uint32_t(q.used_7d) * 100u / q.limit_7d;
    return pct > 100 ? 100 : static_cast<uint8_t>(pct);
}

// 写入一个来源的额度。另一台主机发来的「未知」帧不覆盖已有有效值，
// 否则没有该工具数据的主机会抹掉另一台的额度。7D 首次越过阈值时返回 flash。
inline QuotaApply applySourceQuota(SourceQuota* table, uint8_t client, uint32_t host, uint8_t metrics_valid,
                                   uint16_t used_7d, uint16_t limit_7d, uint64_t now, uint8_t threshold) {
    QuotaApply r;
    if (client >= kMaxSources) return r;
    SourceQuota& e = table[client];
    if (!(metrics_valid & 2) && e.used && (e.metrics_valid & 2) && e.host != host) return r;
    e.used = true; e.host = host; e.update_ms = now;
    e.metrics_valid = metrics_valid; e.used_7d = used_7d; e.limit_7d = limit_7d;
    const uint8_t pct = sourcePct(e);
    if (pct == kPctUnknown || pct < threshold) e.alerted_7d = false;
    else if (!e.alerted_7d) { e.alerted_7d = true; r.flash = true; }
    r.accepted = true;
    return r;
}

// 灯环 / 宠物用：已知来源中余量最低（已用最高）的一个；都未知时取最近更新的，-1 表示没有。
inline int displaySource(const SourceQuota* table) {
    int best = -1, recent = -1;
    for (int i = 0; i < kMaxSources; ++i) {
        if (!table[i].used) continue;
        if (recent < 0 || table[i].update_ms > table[recent].update_ms) recent = i;
        const uint8_t pct = sourcePct(table[i]);
        if (pct != kPctUnknown && (best < 0 || pct > sourcePct(table[best]))) best = i;
    }
    return best >= 0 ? best : recent;
}
}  // namespace cc_hud
