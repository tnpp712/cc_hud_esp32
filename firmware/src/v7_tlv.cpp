#include "v7_tlv.h"
#include <cstring>

namespace cc_hud {

// 从小端字节序读 u32
static uint32_t rdU32(const uint8_t* p) {
    return uint32_t(p[0]) | (uint32_t(p[1]) << 8) |
           (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}

// 安全拷贝字符串,保证 null 终止
static void cpyStr(char* dst, size_t cap, const uint8_t* src, uint8_t len) {
    size_t n = len < cap - 1 ? len : cap - 1;
    std::memcpy(dst, src, n);
    dst[n] = '\0';
}

V7Result parseV7Tlv(const uint8_t* buf, size_t len, V7Fields& out) {
    // 帧头至少 4 字节:[msg_type, flags, seq, total]
    if (len < 4) return V7_ERR_LEN;
    // 本层只接受单片帧(total==1);分片需上层重组
    if (buf[3] != 1) return V7_ERR_FRAGMENT;

    size_t i = 4;
    while (i + 2 <= len) {
        uint8_t tag = buf[i];
        uint8_t l   = buf[i + 1];
        // 越界检测:value 区域必须完整在 buf 内
        if (i + 2 + l > len) return V7_ERR_LEN;
        const uint8_t* v = buf + i + 2;

        switch (tag) {
            case kV7TagHostId:
                if (l != 4) return V7_ERR_LEN;
                out.has_host_id = true; out.host_id = rdU32(v);
                break;
            case kV7TagHostName:
                if (l > 12) return V7_ERR_LEN;
                out.has_host_name = true; cpyStr(out.host_name, sizeof(out.host_name), v, l);
                break;
            case kV7TagClientId:
                if (l != 1) return V7_ERR_LEN;
                out.has_client_id = true; out.client_id = v[0];
                break;
            case kV7TagWorkGeneration:
                if (l != 4) return V7_ERR_LEN;
                out.has_work_generation = true; out.work_generation = rdU32(v);
                break;
            case kV7TagWorkCount:
                if (l != 1 || v[0] > kMaxWorkSessions) return V7_ERR_LEN;
                out.has_work_count = true; out.work_count = v[0];
                break;
            case kV7TagWorkNote: {
                if(l<16 || v[0]>=kMaxWorkSessions || v[5]<1 || v[5]>3 || v[6]>3 || v[15]>144 || l!=16+v[15])return V7_ERR_LEN;
                out.has_work_note=true;auto& n=out.note;
                n.index=v[0];n.key=rdU32(v+1);n.part=v[5];n.outcome=v[6];n.ended_at=rdU32(v+7);n.result_key=rdU32(v+11);
                cpyStr(n.text,sizeof(n.text),v+16,v[15]);break;
            }
            case kV7TagWorkEntry:
            case kV7TagWorkEntryV2:
            case kV7TagWorkEntryV3: {
                if (l < 21 || v[0] >= kMaxWorkSessions) return V7_ERR_LEN;
                WorkSession& w = out.work;
                w.index = v[0]; w.key = rdU32(v + 1); w.client_id = v[5];
                w.state = v[6]; w.kind = v[7]; w.phase = v[8]; w.flags = v[9];
                w.elapsed_s = rdU32(v + 10); w.plan_done = v[14]; w.plan_total = v[15];
                size_t offset = 16;
                char* dest[] = {w.project, w.model, w.effort, w.detail, w.step};
                const size_t caps[] = {sizeof(w.project), sizeof(w.model), sizeof(w.effort), sizeof(w.detail), sizeof(w.step)};
                for (uint8_t n = 0; n < 5; ++n) {
                    if (offset >= l) return V7_ERR_LEN;
                    const uint8_t size = v[offset++];
                    if (offset + size > l || size >= caps[n]) return V7_ERR_LEN;
                    cpyStr(dest[n], caps[n], v + offset, size); offset += size;
                }
                if (tag==kV7TagWorkEntryV2 || tag==kV7TagWorkEntryV3) {
                    if (offset+2>l || (v[offset]>100 && v[offset]!=255)) return V7_ERR_LEN;
                    w.ctx_pct=v[offset++];w.pending_questions=v[offset++];
                }
                if (tag==kV7TagWorkEntryV3) {
                    char* identity[] = {w.session_title, w.short_id};
                    const size_t sizes[] = {sizeof(w.session_title), sizeof(w.short_id)};
                    for (uint8_t n=0;n<2;++n) {
                        if (offset>=l) return V7_ERR_LEN;
                        const uint8_t size=v[offset++];
                        if (offset+size>l || size>=sizes[n]) return V7_ERR_LEN;
                        cpyStr(identity[n],sizes[n],v+offset,size);offset+=size;
                    }
                }
                if (offset != l || w.state > 4 || w.plan_done > w.plan_total) return V7_ERR_LEN;
                out.has_work_entry = true;
                break;
            }
            case kV7TagQuestionHeader: {
                // qid(4) seq total option_count header_len header text_len text
                if (l < 9) return V7_ERR_LEN;
                QuestionHeader& q = out.question;
                q.qid = rdU32(v); q.seq = v[4]; q.total = v[5]; q.option_count = v[6];
                if (q.total == 0 || q.seq >= q.total || q.option_count == 0 ||
                    q.option_count > kMaxQuestionOptions) return V7_ERR_LEN;
                size_t off = 7;
                char* dest[] = {q.header, q.text};
                const size_t caps[] = {sizeof(q.header), sizeof(q.text)};
                for (uint8_t n = 0; n < 2; ++n) {
                    if (off >= l) return V7_ERR_LEN;
                    const uint8_t size = v[off++];
                    if (off + size > l || size >= caps[n]) return V7_ERR_LEN;
                    cpyStr(dest[n], caps[n], v + off, size); off += size;
                }
                if (off != l) return V7_ERR_LEN;
                out.has_question_header = true;
                break;
            }
            case kV7TagQuestionOption: {
                // qid(4) index label_len label desc_len desc
                if (l < 7) return V7_ERR_LEN;
                QuestionOption& o = out.option;
                o.qid = rdU32(v); o.index = v[4];
                if (o.index >= kMaxQuestionOptions) return V7_ERR_LEN;
                size_t off = 5;
                char* dest[] = {o.label, o.desc};
                const size_t caps[] = {sizeof(o.label), sizeof(o.desc)};
                for (uint8_t n = 0; n < 2; ++n) {
                    if (off >= l) return V7_ERR_LEN;
                    const uint8_t size = v[off++];
                    if (off + size > l || size >= caps[n]) return V7_ERR_LEN;
                    cpyStr(dest[n], caps[n], v + off, size); off += size;
                }
                if (off != l || o.label[0] == '\0') return V7_ERR_LEN;
                out.has_question_option = true;
                break;
            }
            case kV7TagQuestionClear:
                if (l != 4) return V7_ERR_LEN;
                out.has_question_clear = true; out.clear_qid = rdU32(v);
                break;
            case kV7TagButtonPress:
                if (l != 1 || v[0] < 1 || v[0] > 2) return V7_ERR_LEN;
                out.has_button_press = true; out.button_press = v[0];
                break;
            case kV7TagFiveHUsedPct:
                if (l >= 1) { out.has_five_h_used = true; out.five_h_used = v[0]; }
                break;
            case kV7TagFiveHResetInS:
                if (l >= 4) { out.has_five_h_reset = true; out.five_h_reset_s = rdU32(v); }
                break;
            case kV7TagSevenDUsedPct:
                if (l >= 1) { out.has_seven_d_used = true; out.seven_d_used = v[0]; }
                break;
            case kV7TagSevenDResetInS:
                if (l >= 4) { out.has_seven_d_reset = true; out.seven_d_reset_s = rdU32(v); }
                break;
            case kV7TagContextUsedPct:
                if (l >= 1) { out.has_ctx = true; out.ctx_pct = v[0]; }
                break;
            case kV7TagCostMicroUsd:
                if (l >= 4) { out.has_cost = true; out.cost_micro_usd = rdU32(v); }
                break;
            case kV7TagDurationS:
                if (l >= 4) { out.has_duration = true; out.duration_s = rdU32(v); }
                break;
            case kV7TagLinesAdded:
                if (l >= 4) { out.has_lines_added = true; out.lines_added = rdU32(v); }
                break;
            case kV7TagLinesRemoved:
                if (l >= 4) { out.has_lines_removed = true; out.lines_removed = rdU32(v); }
                break;
            case kV7TagPlanMode:
                if (l >= 1) { out.has_mode = true; out.mode = v[0]; }
                break;
            case kV7TagMetricsValid:
                if (l == 1) { out.has_metrics_valid = true; out.metrics_valid = v[0]; }
                break;
            case kV7TagTitle:
                out.has_title = true;
                cpyStr(out.title, sizeof(out.title), v, l);
                break;
            case kV7TagAggState:
                if (l >= 1) { out.has_agg_state = true; out.agg_state = v[0]; }
                break;
            case kV7TagActiveToolName:
                out.has_tool = true;
                cpyStr(out.tool, sizeof(out.tool), v, l);
                break;
            case kV7TagTotalSessions:
                if (l >= 1) { out.has_total = true; out.total_sessions = v[0]; }
                break;
            case kV7TagBusySessions:
                if (l >= 1) { out.has_busy = true; out.busy_sessions = v[0]; }
                break;
            case kV7TagInterventionKind:
                if (l >= 1) { out.has_intervention = true; out.intervention_kind = v[0]; }
                break;
            case kV7TagSessionEntry:
                // entry: [idx][client_id][state][kind][title_len][title…]
                if (l >= 5 && out.session_count < kMaxV7Sessions) {
                    V7Session& s = out.sessions[out.session_count++];
                    s.idx = v[0]; s.client_id = v[1]; s.state = v[2]; s.kind = v[3];
                    uint8_t tl = v[4];
                    uint8_t avail = static_cast<uint8_t>(l - 5);
                    cpyStr(s.title, sizeof(s.title), v + 5, tl < avail ? tl : avail);
                }
                break;
                // 未知 tag:跳过 value 区域,保证前向兼容
                break;
        }
        i += 2 + l;
    }
    return V7_OK;
}

}  // namespace cc_hud
