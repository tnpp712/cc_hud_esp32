// question_state.h — M0 硬件答题的纯状态逻辑（不依赖 Arduino / LVGL，可 native 单测）。
// 设备同一时刻只显示一道题：新题目头整体替换旧题；选项逐帧到齐后才可作答。
// 短按在选项间循环移动高亮，长按确认并产生一次答案；确认后等主机撤题，超时自行撤下。
#pragma once
#include <cstdint>
#include <cstring>
#include "v7_tlv.h"

namespace cc_hud {

constexpr uint32_t kQuestionSentHoldMs = 8000;   // 确认后等撤题的最长时间
constexpr uint8_t  kQuestionNotSent    = 0xFF;

enum QuestionPress : uint8_t { kQuestionPressShort = 1, kQuestionPressLong = 2 };

struct QuestionAnswer {
    bool     ready = false;
    uint32_t host = 0, qid = 0;
    uint8_t  index = 0;
};

struct QuestionSlot {
    bool           active = false;
    uint32_t       host = 0;
    uint16_t       conn = 0xFFFF;
    QuestionHeader head;
    QuestionOption options[kMaxQuestionOptions];
    uint8_t        received = 0;            // 已到选项的位图
    uint8_t        highlight = 0;
    uint8_t        sent = kQuestionNotSent; // 已确认的选项序号
    uint32_t       sent_at = 0;

    bool ready() const {
        return active && head.option_count > 0 &&
               received == static_cast<uint8_t>((1u << head.option_count) - 1u);
    }

    void acceptHeader(uint32_t from_host, uint16_t from_conn, const QuestionHeader& h) {
        *this = QuestionSlot();
        active = true; host = from_host; conn = from_conn; head = h;
    }

    void acceptOption(uint32_t from_host, const QuestionOption& o) {
        if (!active || from_host != host || o.qid != head.qid || o.index >= head.option_count) return;
        options[o.index] = o;
        received |= static_cast<uint8_t>(1u << o.index);
    }

    // qid == 0 撤下该主机的任何题目
    void clear(uint32_t from_host, uint32_t qid) {
        if (active && from_host == host && (qid == 0 || qid == head.qid)) *this = QuestionSlot();
    }

    void dropConn(uint16_t lost_conn) {
        if (active && conn == lost_conn) *this = QuestionSlot();
    }

    // 返回 true 表示题目被按键消费（调用方不再执行原有按键功能）。
    bool press(QuestionPress kind, uint32_t now_ms, QuestionAnswer& out) {
        out = QuestionAnswer();
        if (!active) return false;
        if (!ready() || sent != kQuestionNotSent) return true;   // 选项未到齐或已发送：吞掉按键
        if (kind == kQuestionPressShort) {
            highlight = static_cast<uint8_t>((highlight + 1) % head.option_count);
        } else {
            sent = highlight; sent_at = now_ms;
            out.ready = true; out.host = host; out.qid = head.qid; out.index = highlight;
        }
        return true;
    }

    void expire(uint32_t now_ms) {
        if (active && sent != kQuestionNotSent && now_ms - sent_at > kQuestionSentHoldMs) *this = QuestionSlot();
    }
};

// 答案上行帧：[0x01][host u32 LE][qid u32 LE][index]，共 10 字节。
constexpr uint8_t kAnswerFrameType = 0x01;
constexpr size_t  kAnswerFrameLen  = 10;
inline void encodeAnswer(const QuestionAnswer& a, uint8_t* out) {
    out[0] = kAnswerFrameType;
    for (int i = 0; i < 4; ++i) out[1 + i] = static_cast<uint8_t>(a.host >> (8 * i));
    for (int i = 0; i < 4; ++i) out[5 + i] = static_cast<uint8_t>(a.qid >> (8 * i));
    out[9] = a.index;
}

}  // namespace cc_hud
