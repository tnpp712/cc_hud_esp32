#pragma once
// 多主机合并：每台主机（Mac 上的 daemon）一个槽位，各自组装工作页快照与聚合态，
// 显示前按优先级合并。纯逻辑，不依赖 Arduino / NimBLE，便于 native 单测。
#include <cstdint>
#include <cstdio>
#include <cstring>
#include "work_snapshot.h"

namespace cc_hud {
constexpr uint8_t  kMaxHosts      = 2;            // 两台 Mac；每槽约 12.8 KB 静态内存，满员时优先淘汰已断连槽位
constexpr uint32_t kHostGraceMs   = 10000;        // 断连宽限：macOS 快速重连可无缝接上
constexpr uint32_t kHostStaleMs   = 45000;        // v7 主机至少每 10 s 重推快照，超时视为失联
constexpr uint32_t kLegacyHostBit = 0x80000000u;  // 不带 HOST_ID 的旧主机按连接句柄派生

// 帧内带 HOST_ID 用其值（屏蔽最高位）；否则按连接句柄派生，旧主机之间也不互相覆盖。
inline uint32_t hostKey(bool has_host_id, uint32_t host_id, uint16_t conn) {
    return has_host_id ? (host_id & ~kLegacyHostBit) : (kLegacyHostBit | conn);
}

struct HostSlot {
    bool used = false, has_work = false;
    uint32_t host = 0;
    uint16_t conn = 0xFFFF;
    uint64_t capture_ms = 0, seen_ms = 0, gone_ms = 0;   // gone_ms=0 表示在线
    WorkAssembler assembler;
    WorkSession rows[kMaxWorkSessions];
    uint8_t count = 0;
    int8_t app_state = -1;                               // -1 = 该主机未推过状态
    uint8_t kind = 0, total = 0, busy = 0;
    char detail[16] = {};
    char name[13] = {};                                  // 主机短名（HOST_NAME），旧主机为空
};

// 聚合优先级与主机侧 aggregator 一致：等待(错误再高一级) > 工具 > 思考 > 空闲。
inline int aggPriority(int8_t state, uint8_t kind) {
    if (state == 3) return kind == 3 ? 4 : 3;
    if (state == 2) return 2;
    if (state == 1) return 1;
    return state == 0 ? 0 : -1;
}

inline int rowRank(const WorkSession& s) {
    if (s.flags & 16) return -1;                          // 历史结果卡最先被挤掉
    if (s.pending_questions || s.state == 3) return 3;
    return s.state == 2 ? 2 : s.state == 1 ? 1 : 0;
}

class HostTable {
public:
    HostSlot slots[kMaxHosts];

    // 找到（或分配）主机槽位并刷新在线信息；满员时淘汰最久未见的槽位，已断连者优先。
    HostSlot& slotFor(uint32_t host, uint16_t conn, uint64_t now) {
        HostSlot* pick = nullptr;
        for (auto& s : slots) if (s.used && s.host == host) { pick = &s; break; }
        if (!pick) for (auto& s : slots) if (!s.used) { pick = &s; break; }
        if (!pick) {
            for (auto& s : slots) {
                if (!pick) { pick = &s; continue; }
                const bool gone = s.gone_ms != 0, pick_gone = pick->gone_ms != 0;
                if ((gone && !pick_gone) || (gone == pick_gone && s.seen_ms < pick->seen_ms)) pick = &s;
            }
        }
        if (!pick->used || pick->host != host) { reset(*pick); pick->used = true; pick->host = host; }
        pick->conn = conn; pick->seen_ms = now; pick->gone_ms = 0;
        return *pick;
    }

    const HostSlot* byConn(uint16_t conn) const {
        for (auto& s : slots) if (s.used && s.gone_ms == 0 && s.conn == conn) return &s;
        return nullptr;
    }

    void disconnected(uint16_t conn, uint64_t now) {
        for (auto& s : slots) if (s.used && s.gone_ms == 0 && s.conn == conn) s.gone_ms = now ? now : 1;
    }

    // 断连超过宽限期、或在线但工作页快照长时间未刷新的主机整槽清除。
    void expire(uint64_t now) {
        for (auto& s : slots) {
            if (!s.used) continue;
            const bool gone = s.gone_ms && now - s.gone_ms > kHostGraceMs;
            const bool stale = s.has_work && now - s.capture_ms > kHostStaleMs;
            if (gone || stale) reset(s);
        }
    }

    void setName(HostSlot& s, const char* name) {
        std::snprintf(s.name, sizeof(s.name), "%s", name ? name : "");
    }

    // 多主机时卡片上显示的主机标签：优先主机短名；旧 daemon 不发名称，显示「旧主机」。
    static void label(const HostSlot& s, char* out, size_t cap) {
        if (s.name[0]) std::snprintf(out, cap, "%s", s.name);
        else if (s.host & kLegacyHostBit) std::snprintf(out, cap, "旧主机");
        else std::snprintf(out, cap, "Mac-%04X", unsigned(s.host >> 16));
    }

    bool acceptWork(HostSlot& s, uint32_t generation, uint8_t count, const WorkSession* entry,
                    const WorkNote* note, uint64_t now) {
        if (!s.assembler.accept(generation, count, entry, s.rows, s.count, note)) return false;
        s.has_work = true; s.capture_ms = now;
        return true;
    }

    // 记录某主机的聚合态；返回该主机这次是否报告了完成（state=4），完成后按空闲处理。
    bool setState(HostSlot& s, int8_t state, uint8_t kind, const char* detail, uint8_t total, uint8_t busy) {
        const bool done = state == 4;
        s.app_state = done ? 0 : state; s.kind = done ? 0 : kind; s.total = total; s.busy = done ? 0 : busy;
        std::strncpy(s.detail, detail ? detail : "", sizeof(s.detail) - 1);
        s.detail[sizeof(s.detail) - 1] = '\0';
        return done;
    }

    // 完成脉冲只在所有主机都空闲时触发，不能盖过另一台主机的工作或等待状态。
    bool allIdle() const {
        for (auto& s : slots) if (s.used && (s.busy || aggPriority(s.app_state, s.kind) > 0)) return false;
        return true;
    }

    // 合并各主机工作页：按优先级稳定排序（同级保持主机内原顺序），截取前 8 条并补算耗时。
    uint8_t mergeWork(uint64_t now, WorkSession* out) const {
        uint8_t order[kMaxHosts * kMaxWorkSessions][2];
        uint8_t n = 0;
        for (uint8_t h = 0; h < kMaxHosts; ++h)
            if (slots[h].used) for (uint8_t i = 0; i < slots[h].count; ++i) { order[n][0] = h; order[n][1] = i; ++n; }
        for (uint8_t i = 1; i < n; ++i) {                 // 插入排序：稳定且条目极少
            uint8_t cur[2] = {order[i][0], order[i][1]};
            const int rank = rowRank(slots[cur[0]].rows[cur[1]]);
            int j = i - 1;
            while (j >= 0 && rowRank(slots[order[j][0]].rows[order[j][1]]) < rank) {
                order[j + 1][0] = order[j][0]; order[j + 1][1] = order[j][1]; --j;
            }
            order[j + 1][0] = cur[0]; order[j + 1][1] = cur[1];
        }
        const uint8_t count = n < kMaxWorkSessions ? n : kMaxWorkSessions;
        uint8_t hosts_with_rows = 0;
        for (auto& s : slots) if (s.used && s.count) ++hosts_with_rows;
        for (uint8_t i = 0; i < count; ++i) {
            const HostSlot& s = slots[order[i][0]];
            out[i] = s.rows[order[i][1]];
            out[i].index = i;
            if (hosts_with_rows > 1) label(s, out[i].host, sizeof(out[i].host));
            else out[i].host[0] = '\0';
            // 各主机快照时刻不同：先折算到当前时刻，调用方再以 now 作为统一捕获时刻。
            if ((out[i].flags & 1) && out[i].state != 0 && now > s.capture_ms)
                out[i].elapsed_s += static_cast<uint32_t>((now - s.capture_ms) / 1000);
        }
        return count;
    }

    // 合并聚合态：取最高优先级主机的状态 / 介入类型 / 工具名，会话计数求和。
    void mergeAgg(int8_t& state, uint8_t& kind, char* detail, size_t cap, uint8_t& total, uint8_t& busy) const {
        int best = -1; const HostSlot* winner = nullptr;
        unsigned t = 0, b = 0;
        for (auto& s : slots) {
            if (!s.used) continue;
            t += s.total; b += s.busy;
            const int p = aggPriority(s.app_state, s.kind);
            if (p > best) { best = p; winner = &s; }
        }
        state = winner && best >= 0 ? winner->app_state : -1;
        kind = winner && best >= 0 ? winner->kind : 0;
        std::strncpy(detail, winner && best >= 0 ? winner->detail : "", cap - 1);
        detail[cap - 1] = '\0';
        total = t > 255 ? 255 : static_cast<uint8_t>(t);
        busy = b > 255 ? 255 : static_cast<uint8_t>(b);
    }

private:
    static void reset(HostSlot& s) {
        s.used = s.has_work = false; s.host = 0; s.conn = 0xFFFF;
        s.capture_ms = s.seen_ms = s.gone_ms = 0;
        s.assembler.clear();
        s.count = 0; s.app_state = -1; s.kind = s.total = s.busy = 0; s.detail[0] = s.name[0] = '\0';
    }
};
}  // namespace cc_hud
