#include <unity.h>
#include <cstdint>
#include <cstddef>
#include <utility>
#include "v7_tlv.h"
#include "quota_gauge.h"
#include "work_navigation.h"
#include "attention_view.h"
#include "led_policy.h"
#include "work_frame_fixture.h"
#include "host_merge.h"
#include "source_quota.h"
#include "host_frame_fixture.h"

using namespace cc_hud;

void test_parse_known_tags() {
    // 头 + TAG_FIVE_H_USED_PCT(0x01)=40 + TAG_TITLE(0x0B)="Hi"
    const uint8_t buf[] = {0x0B,0,0,1, 0x01,1,40, 0x0B,2,'H','i'};
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_OK, parseV7Tlv(buf, sizeof(buf), f));
    TEST_ASSERT_TRUE(f.has_five_h_used);
    TEST_ASSERT_EQUAL_UINT8(40, f.five_h_used);
    TEST_ASSERT_EQUAL_STRING("Hi", f.title);
}

void test_unknown_tag_skipped() {
    // 未知 tag 0xC0 len=2,后跟已知 AGG_STATE(0x20)=2
    const uint8_t buf[] = {0x0B,0,0,1, 0xC0,2,0xAA,0xBB, 0x20,1,2};
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_OK, parseV7Tlv(buf, sizeof(buf), f));
    TEST_ASSERT_TRUE(f.has_agg_state);
    TEST_ASSERT_EQUAL_UINT8(2, f.agg_state);
}

void test_len_overflow_errors() {
    const uint8_t buf[] = {0x0B,0,0,1, 0x01,9,40};   // len=9 越界
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_ERR_LEN, parseV7Tlv(buf, sizeof(buf), f));
}

void test_fragment_rejected() {
    const uint8_t buf[] = {0x0B,0,0,2, 0x01,1,40};   // total=2
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_ERR_FRAGMENT, parseV7Tlv(buf, sizeof(buf), f));
}

void test_parse_intervention_kind() {
    // 头 + AGG_STATE(0x20)=3(waiting) + INTERVENTION_KIND(0x40)=2(question)
    const uint8_t buf[] = {0x0B,0,0,1, 0x20,1,3, 0x40,1,2};
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_OK, parseV7Tlv(buf, sizeof(buf), f));
    TEST_ASSERT_TRUE(f.has_agg_state);
    TEST_ASSERT_EQUAL_UINT8(3, f.agg_state);
    TEST_ASSERT_TRUE(f.has_intervention);
    TEST_ASSERT_EQUAL_UINT8(2, f.intervention_kind);
}

void test_parse_session_list() {
    // 头 + SESSION_LIST_COUNT=2 + 2 条 SESSION_ENTRY
    const uint8_t buf[] = {0x0B,0,0,1,
        0x60,1, 2,
        0x61,5, 0,0,1,0,0,                       // idx0 client0 state1 kind0 title""
        0x61,10, 1,1,3,2,5,'c','o','d','e','x'};  // idx1 client1 state3 kind2 "codex"
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_OK, parseV7Tlv(buf, sizeof(buf), f));
    TEST_ASSERT_EQUAL_UINT8(2, f.session_count);
    TEST_ASSERT_EQUAL_UINT8(1, f.sessions[1].client_id);
    TEST_ASSERT_EQUAL_UINT8(3, f.sessions[1].state);
    TEST_ASSERT_EQUAL_UINT8(2, f.sessions[1].kind);
    TEST_ASSERT_EQUAL_STRING("codex", f.sessions[1].title);
}

void test_metrics_valid_and_legacy_default() {
    const uint8_t buf[] = {0x0B,0,0,1, 0x0C,1,22, 0x03,1,7};
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_OK, parseV7Tlv(buf, sizeof(buf), f));
    TEST_ASSERT_TRUE(f.has_metrics_valid);
    TEST_ASSERT_EQUAL_UINT8(22, f.metrics_valid);
    TEST_ASSERT_EQUAL_UINT8(7, f.seven_d_used);
    V7Fields legacy{};
    TEST_ASSERT_EQUAL_UINT8(63, legacy.metrics_valid);
}

void test_work_frames_are_atomic_and_metadata_matches() {
    V7Fields a{},b{};
    TEST_ASSERT_EQUAL(V7_OK,parseV7Tlv(kWorkFrame0,sizeof(kWorkFrame0),a));
    TEST_ASSERT_EQUAL(V7_OK,parseV7Tlv(kWorkFrame1,sizeof(kWorkFrame1),b));
    TEST_ASSERT_EQUAL_STRING("项目",a.work.project);
    TEST_ASSERT_EQUAL_STRING("model",a.work.model);
    TEST_ASSERT_EQUAL_STRING("检查",a.work.step);
    TEST_ASSERT_EQUAL_UINT32(65,a.work.elapsed_s);
    WorkAssembler assembler; WorkSession rows[kMaxWorkSessions]; uint8_t count=0;
    TEST_ASSERT_FALSE(assembler.accept(42,2,&b.work,rows,count));
    TEST_ASSERT_EQUAL_UINT8(0,count);
    TEST_ASSERT_TRUE(assembler.accept(42,2,&a.work,rows,count));
    TEST_ASSERT_EQUAL_UINT8(2,count);
    TEST_ASSERT_EQUAL_UINT32(17,rows[0].key);
    TEST_ASSERT_EQUAL_UINT8(3,rows[1].state);
    TEST_ASSERT_FALSE(assembler.accept(42,2,&a.work,rows,count));
    TEST_ASSERT_TRUE(assembler.accept(43,0,nullptr,rows,count));
    TEST_ASSERT_EQUAL_UINT8(0,count);
}
void test_work_rejects_truncated_fields_and_mixed_generation() {
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_ERR_LEN,parseV7Tlv(kWorkFrame0,sizeof(kWorkFrame0)-1,f));
    WorkAssembler assembler; WorkSession rows[kMaxWorkSessions],a,b; uint8_t count=0;
    a.index=0;a.key=100;b.index=1;b.key=200;
    TEST_ASSERT_FALSE(assembler.accept(1,2,&a,rows,count));
    TEST_ASSERT_FALSE(assembler.accept(2,2,&b,rows,count));
    TEST_ASSERT_EQUAL_UINT8(0,count);
    a.key=300;
    TEST_ASSERT_TRUE(assembler.accept(2,2,&a,rows,count));
    TEST_ASSERT_EQUAL_UINT32(300,rows[0].key);
}
void test_gauge_means_remaining() {
    TEST_ASSERT_EQUAL_UINT8(24,remainingPixels(0,24));
    TEST_ASSERT_EQUAL_UINT8(18,remainingPixels(25,24));
    TEST_ASSERT_EQUAL_UINT8(0,remainingPixels(100,24));
    TEST_ASSERT_EQUAL_UINT8(0,remainingPixels(255,24));
}
void test_work_v2_keeps_activity_and_pending_separate() {
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_OK,parseV7Tlv(kWorkFrameV2,sizeof(kWorkFrameV2),f));
    TEST_ASSERT_EQUAL_UINT8(2,f.work.state);
    TEST_ASSERT_EQUAL_UINT8(2,f.work.phase);
    TEST_ASSERT_EQUAL_UINT8(37,f.work.ctx_pct);
    TEST_ASSERT_EQUAL_UINT8(2,f.work.pending_questions);
    uint8_t data[200];size_t size=workReadback(&f.work,1,data);
    TEST_ASSERT_EQUAL_UINT8(37,data[size-4]);
    TEST_ASSERT_EQUAL_UINT8(2,data[size-3]);
}
void test_work_v2_rejects_invalid_context() {
    uint8_t data[sizeof(kWorkFrameV2)];
    std::memcpy(data,kWorkFrameV2,sizeof(data));data[sizeof(data)-2]=101;
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_ERR_LEN,parseV7Tlv(data,sizeof(data),f));
}

void test_work_v3_identity_and_truncation() {
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_OK,parseV7Tlv(kWorkFrameV3,sizeof(kWorkFrameV3),f));
    TEST_ASSERT_EQUAL_STRING("修复待回答提醒",f.work.session_title);
    TEST_ASSERT_EQUAL_STRING("A7C2",f.work.short_id);
    TEST_ASSERT_EQUAL_UINT8(37,f.work.ctx_pct);
    uint8_t data[384];size_t size=workReadback(&f.work,1,data);
    TEST_ASSERT_TRUE(size<sizeof(data));
    TEST_ASSERT_EQUAL_MEMORY("A7C2",data+size-4,4);
    TEST_ASSERT_EQUAL(V7_ERR_LEN,parseV7Tlv(kWorkFrameV3,sizeof(kWorkFrameV3)-1,f));
}

void test_experience_requires_all_note_parts_and_roundtrips() {
    V7Fields base{},p{},a{},r{};
    TEST_ASSERT_EQUAL(V7_OK,parseV7Tlv(kExperienceFrame0,sizeof(kExperienceFrame0),base));
    TEST_ASSERT_EQUAL(V7_OK,parseV7Tlv(kExperienceFrame1,sizeof(kExperienceFrame1),p));
    TEST_ASSERT_EQUAL(V7_OK,parseV7Tlv(kExperienceFrame2,sizeof(kExperienceFrame2),a));
    TEST_ASSERT_EQUAL(V7_OK,parseV7Tlv(kExperienceFrame3,sizeof(kExperienceFrame3),r));
    WorkAssembler assembler;WorkSession rows[kMaxWorkSessions];uint8_t count=0;
    TEST_ASSERT_FALSE(assembler.accept(100,1,nullptr,rows,count,&a.note));
    TEST_ASSERT_FALSE(assembler.accept(100,1,&base.work,rows,count));
    TEST_ASSERT_FALSE(assembler.accept(100,1,nullptr,rows,count,&r.note));
    TEST_ASSERT_TRUE(assembler.accept(100,1,nullptr,rows,count,&p.note));
    TEST_ASSERT_EQUAL_STRING("确认发布范围",rows[0].attention);
    TEST_ASSERT_EQUAL_STRING("核对指标口径",rows[0].progress);
    TEST_ASSERT_EQUAL_UINT32(456,rows[0].result_key);
    uint8_t data[464];auto size=noteReadback(rows,count,data);
    TEST_ASSERT_TRUE(size<sizeof(data));TEST_ASSERT_EQUAL_UINT8(1,data[5]);
    TEST_ASSERT_FALSE(assembler.accept(100,1,nullptr,rows,count,&p.note));
}
void test_navigation_holds_manual_and_auto_selection() {
    WorkSession rows[3];rows[0].key=10;rows[0].state=2;rows[1].key=20;rows[1].state=1;rows[2].key=30;rows[2].flags=16;
    WorkNavigation nav;
    TEST_ASSERT_EQUAL(0,nav.update(rows,3,1000,false));
    std::swap(rows[0],rows[1]);
    TEST_ASSERT_EQUAL(1,nav.update(rows,3,2000,false));
    TEST_ASSERT_EQUAL(0,nav.update(rows,3,10000,false));
    nav.advance(rows,3,11000);TEST_ASSERT_EQUAL(kPageDetail,nav.page);
    TEST_ASSERT_EQUAL_UINT32(rows[1].key,nav.key);TEST_ASSERT_TRUE(nav.manual);
    rows[0].pending_questions=1;
    TEST_ASSERT_EQUAL(1,nav.update(rows,3,90000,false));
    nav.advance(rows,3,91000);TEST_ASSERT_EQUAL_UINT32(rows[2].key,nav.key);
    nav.advance(rows,3,92000);TEST_ASSERT_EQUAL(kPageClock,nav.page);
    nav.advance(rows,3,93000);TEST_ASSERT_FALSE(nav.manual);TEST_ASSERT_EQUAL(kPageDetail,nav.page);
    TEST_ASSERT_EQUAL(0,nav.update(rows,3,93001,false));
}
void test_direct_navigation_empty_removed_and_idle_result() {
    WorkSession rows[1];rows[0].key=10;rows[0].flags=16;
    WorkNavigation nav;nav.advance(rows,0,1000);TEST_ASSERT_EQUAL(kPageClock,nav.page);
    nav.advance(rows,1,2000);TEST_ASSERT_EQUAL(0,nav.update(rows,1,2001,true));
    TEST_ASSERT_EQUAL(kPageDetail,nav.page);
    nav.manual=true;nav.key=99;
    TEST_ASSERT_EQUAL(0,nav.update(rows,1,4000,false));
    TEST_ASSERT_EQUAL_UINT32(10,nav.key);
    nav.update(rows,0,5000,true);TEST_ASSERT_EQUAL(kPageClock,nav.page);
}
void test_attention_labels_separate_questions_approvals_and_errors() {
    WorkSession rows[3];rows[0].state=2;rows[0].phase=2;rows[0].pending_questions=2;
    rows[1].state=3;rows[1].kind=1;rows[2].state=3;rows[2].kind=3;
    TEST_ASSERT_EQUAL_STRING("待回答",attentionTitle(attentionKind(rows[0])));
    TEST_ASSERT_EQUAL_UINT8(2,rows[0].state);
    TEST_ASSERT_EQUAL_STRING("待审批",attentionTitle(attentionKind(rows[1])));
    TEST_ASSERT_EQUAL_STRING("执行失败",attentionTitle(attentionKind(rows[2])));
    auto counts=attentionCounts(rows,3);char text[128];counts.format(text,sizeof(text));
    TEST_ASSERT_EQUAL_STRING("错误 1  待审批 1  待回答 2",text);
    rows[0].pending_questions=0;
    TEST_ASSERT_EQUAL(kAttentionNone,attentionKind(rows[0]));
    TEST_ASSERT_EQUAL_UINT32(0,attentionCounts(rows,3).questions);
    rows[0].state=3;TEST_ASSERT_EQUAL_STRING("需查看",attentionTitle(attentionKind(rows[0])));
}
void test_result_card_is_shown_once_and_waiting_has_priority() {
    WorkSession rows[2];rows[0].key=1;rows[0].state=2;rows[1].key=2;rows[1].outcome=1;rows[1].ended_at=123;rows[1].result_key=456;
    WorkNavigation nav;
    TEST_ASSERT_EQUAL(1,nav.update(rows,2,1000,false));
    TEST_ASSERT_EQUAL(1,nav.update(rows,2,10000,false));
    TEST_ASSERT_EQUAL(0,nav.update(rows,2,22000,false));
    TEST_ASSERT_EQUAL(0,nav.update(rows,2,23000,false));
    rows[1].pending_questions=1;TEST_ASSERT_EQUAL(1,nav.update(rows,2,24000,false));
}
void test_led_waiting_error_and_normal_states_are_distinct() {
    TEST_ASSERT_EQUAL(kLedModeWaiting,ledRingModeForAppState(3,2));
    TEST_ASSERT_EQUAL(kLedModeWaiting,ledRingModeForAppState(3,1));
    TEST_ASSERT_EQUAL(kLedModeError,ledRingModeForAppState(3,3));
    TEST_ASSERT_EQUAL(kLedModeWorking,ledRingModeForAppState(2,0));
    TEST_ASSERT_EQUAL(kLedModeIdleDone,ledRingModeForAppState(0,0));
}

// ── 多主机合并 ─────────────────────────────────────────────────────────────
static bool feed(HostTable& t, const uint8_t* buf, size_t len, uint16_t conn, uint64_t now) {
    static V7Fields f; f = V7Fields{};
    if (parseV7Tlv(buf, len, f) != V7_OK || !f.has_work_generation) return false;
    HostSlot& s = t.slotFor(hostKey(f.has_host_id, f.host_id, conn), conn, now);
    return t.acceptWork(s, f.work_generation, f.work_count, f.has_work_entry ? &f.work : nullptr,
                        f.has_work_note ? &f.note : nullptr, now);
}

void test_two_hosts_interleaved_frames_both_publish() {
    static HostTable t;
    t = HostTable{};
    bool a = false, b = false;
    for (int i = 0; i < 4; ++i) {   // 交错到达：单暂存区实现会让两边都凑不齐
        a = feed(t, kHostAFrames[i], kHostAFrameLens[i], 1, 1000) || a;
        b = feed(t, kHostBFrames[i], kHostBFrameLens[i], 2, 1000) || b;
    }
    TEST_ASSERT_TRUE(a); TEST_ASSERT_TRUE(b);
    TEST_ASSERT_EQUAL_UINT32(0x11111111, t.slots[0].host);
    static WorkSession out[kMaxWorkSessions];
    TEST_ASSERT_EQUAL_UINT8(2, t.mergeWork(4000, out));
    TEST_ASSERT_EQUAL_UINT32(0xB1, out[0].key);          // 待审批优先
    TEST_ASSERT_EQUAL_UINT8(1, out[0].client_id);
    TEST_ASSERT_EQUAL_UINT32(0xA1, out[1].key);
    TEST_ASSERT_EQUAL_UINT8(0, out[1].client_id);
    TEST_ASSERT_EQUAL_UINT8(1, out[1].index);
    TEST_ASSERT_EQUAL_UINT32(5 + 3, out[1].elapsed_s);   // 折算 3 秒快照时差
    TEST_ASSERT_EQUAL_STRING("主机A", out[1].session_title);
    TEST_ASSERT_TRUE(t.byConn(2) == &t.slots[1]);
}

void test_host_name_parse_and_length_limit() {
    static V7Fields f; f = V7Fields{};
    const uint8_t ok[] = {0x0B, 0, 0, 1, 0xA3, 4, 'W', 'o', 'r', 'k'};
    TEST_ASSERT_EQUAL(V7_OK, parseV7Tlv(ok, sizeof(ok), f));
    TEST_ASSERT_TRUE(f.has_host_name);
    TEST_ASSERT_EQUAL_STRING("Work", f.host_name);
    uint8_t too_long[4 + 2 + 13] = {0x0B, 0, 0, 1, 0xA3, 13};
    f = V7Fields{};
    TEST_ASSERT_EQUAL(V7_ERR_LEN, parseV7Tlv(too_long, sizeof(too_long), f));
}

// 主机标签只在两台主机同时有会话时出现；未发名称的新主机用主机号前缀，旧主机显示「旧主机」。
void test_host_label_only_when_two_hosts_have_rows() {
    static HostTable t;
    static WorkSession out[kMaxWorkSessions];
    t = HostTable{};
    for (int i = 0; i < 4; ++i) feed(t, kHostAFrames[i], kHostAFrameLens[i], 1, 1000);
    TEST_ASSERT_EQUAL_UINT8(1, t.mergeWork(1000, out));
    TEST_ASSERT_EQUAL_STRING("", out[0].host);            // 只有一台：界面不变
    for (int i = 0; i < 4; ++i) feed(t, kHostBFrames[i], kHostBFrameLens[i], 2, 1000);
    t.setName(t.slots[1], "公司");
    TEST_ASSERT_EQUAL_UINT8(2, t.mergeWork(1000, out));
    TEST_ASSERT_EQUAL_STRING("公司", out[0].host);
    TEST_ASSERT_EQUAL_STRING("Mac-1111", out[1].host);
    HostSlot& legacy = t.slots[0];
    legacy.host = hostKey(false, 0, 3);
    t.mergeWork(1000, out);
    TEST_ASSERT_EQUAL_STRING("旧主机", out[1].host);
}

void test_hosts_expire_after_grace_or_stale_snapshot() {
    static HostTable t;
    t = HostTable{};
    for (int i = 0; i < 4; ++i) feed(t, kHostAFrames[i], kHostAFrameLens[i], 1, 1000);
    for (int i = 0; i < 4; ++i) feed(t, kHostBFrames[i], kHostBFrameLens[i], 2, 1000);
    t.disconnected(1, 2000);
    t.expire(11000);
    TEST_ASSERT_TRUE(t.slots[0].used);                   // 宽限期内保留，快速重连可接上
    HostSlot& again = t.slotFor(0x11111111, 7, 11500);   // 同一主机换了连接句柄
    TEST_ASSERT_TRUE(&again == &t.slots[0]);
    TEST_ASSERT_EQUAL_UINT8(1, again.count);
    t.disconnected(7, 12000);
    t.expire(22001);
    TEST_ASSERT_FALSE(t.slots[0].used);
    TEST_ASSERT_TRUE(t.slots[1].used);
    t.expire(1000 + kHostStaleMs + 1);                   // 在线但不再推快照
    TEST_ASSERT_FALSE(t.slots[1].used);
}

void test_merge_caps_rows_and_drops_history_first() {
    static HostTable t;
    t = HostTable{};
    HostSlot& a = t.slotFor(1, 1, 0);
    HostSlot& b = t.slotFor(2, 2, 0);
    a.count = 6; b.count = 4;
    for (uint8_t i = 0; i < 6; ++i) { a.rows[i] = WorkSession{}; a.rows[i].key = 100 + i; a.rows[i].flags = i >= 3 ? 16 : 0; }
    for (uint8_t i = 0; i < 4; ++i) { b.rows[i] = WorkSession{}; b.rows[i].key = 200 + i; b.rows[i].state = 1; }
    static WorkSession out[kMaxWorkSessions];
    TEST_ASSERT_EQUAL_UINT8(8, t.mergeWork(0, out));
    const uint32_t expected[] = {200, 201, 202, 203, 100, 101, 102, 103};
    for (int i = 0; i < 8; ++i) TEST_ASSERT_EQUAL_UINT32(expected[i], out[i].key);
}

void test_agg_priority_and_pulse_waits_for_all_hosts() {
    static HostTable t;
    t = HostTable{};
    HostSlot& a = t.slotFor(1, 1, 0);
    HostSlot& b = t.slotFor(2, 2, 0);
    t.setState(a, 2, 0, "Bash", 1, 1);
    t.setState(b, 3, 1, "Edit", 2, 1);
    int8_t state; uint8_t kind, total, busy; char detail[16];
    t.mergeAgg(state, kind, detail, sizeof(detail), total, busy);
    TEST_ASSERT_EQUAL_INT8(3, state); TEST_ASSERT_EQUAL_UINT8(1, kind);
    TEST_ASSERT_EQUAL_STRING("Edit", detail);
    TEST_ASSERT_EQUAL_UINT8(3, total); TEST_ASSERT_EQUAL_UINT8(2, busy);
    TEST_ASSERT_TRUE(t.setState(b, 4, 0, "", 2, 0));
    TEST_ASSERT_FALSE(t.allIdle());                      // 另一台还在工作，不发完成脉冲
    t.setState(a, 0, 0, "", 1, 0);
    TEST_ASSERT_TRUE(t.allIdle());
    TEST_ASSERT_EQUAL_UINT32(0x80000005u, hostKey(false, 0, 5));
    TEST_ASSERT_EQUAL_UINT32(1, hostKey(true, 0x80000001u, 5));
    static HostTable empty;
    empty = HostTable{};
    empty.mergeAgg(state, kind, detail, sizeof(detail), total, busy);
    TEST_ASSERT_EQUAL_INT8(-1, state);
}

void test_source_quota_per_client_and_lowest_remaining() {
    SourceQuota q[kMaxSources];
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_OK, parseV7Tlv(kHostBQuota, sizeof(kHostBQuota), f));
    TEST_ASSERT_TRUE(f.has_client_id && f.has_host_id);
    TEST_ASSERT_EQUAL_UINT8(2, f.client_id);
    TEST_ASSERT_EQUAL_UINT32(0x22222222, f.host_id);
    TEST_ASSERT_EQUAL(-1, displaySource(q));
    TEST_ASSERT_TRUE(applySourceQuota(q, 1, 0xA, 2, 40, 100, 10, 95).accepted);
    TEST_ASSERT_FALSE(applySourceQuota(q, 1, 0xB, 0, 0, 0, 20, 95).accepted);   // 他机空帧不覆盖
    TEST_ASSERT_EQUAL_UINT8(40, sourcePct(q[1]));
    TEST_ASSERT_TRUE(applySourceQuota(q, 1, 0xA, 0, 0, 0, 30, 95).accepted);    // 同机可声明未知
    TEST_ASSERT_EQUAL_UINT8(kPctUnknown, sourcePct(q[1]));
    TEST_ASSERT_EQUAL(1, displaySource(q));                                     // 都未知取最近
    applySourceQuota(q, 1, 0xA, 2, 40, 100, 40, 95);
    TEST_ASSERT_TRUE(applySourceQuota(q, 0, 0xB, 2, 96, 100, 50, 95).flash);
    TEST_ASSERT_FALSE(applySourceQuota(q, 0, 0xB, 2, 97, 100, 60, 95).flash);   // 只闪一次
    TEST_ASSERT_EQUAL(0, displaySource(q));
    TEST_ASSERT_FALSE(applySourceQuota(q, 7, 0xB, 2, 1, 100, 70, 95).accepted);
}

int main(int, char**) {
    UNITY_BEGIN();
    RUN_TEST(test_experience_requires_all_note_parts_and_roundtrips);
    RUN_TEST(test_navigation_holds_manual_and_auto_selection);
    RUN_TEST(test_direct_navigation_empty_removed_and_idle_result);
    RUN_TEST(test_attention_labels_separate_questions_approvals_and_errors);
    RUN_TEST(test_result_card_is_shown_once_and_waiting_has_priority);
    RUN_TEST(test_led_waiting_error_and_normal_states_are_distinct);
    RUN_TEST(test_parse_known_tags);
    RUN_TEST(test_unknown_tag_skipped);
    RUN_TEST(test_len_overflow_errors);
    RUN_TEST(test_fragment_rejected);
    RUN_TEST(test_parse_intervention_kind);
    RUN_TEST(test_parse_session_list);
    RUN_TEST(test_metrics_valid_and_legacy_default);
    RUN_TEST(test_work_frames_are_atomic_and_metadata_matches);
    RUN_TEST(test_work_rejects_truncated_fields_and_mixed_generation);
    RUN_TEST(test_gauge_means_remaining);
    RUN_TEST(test_work_v2_keeps_activity_and_pending_separate);
    RUN_TEST(test_work_v2_rejects_invalid_context);
    RUN_TEST(test_work_v3_identity_and_truncation);
    RUN_TEST(test_two_hosts_interleaved_frames_both_publish);
    RUN_TEST(test_host_name_parse_and_length_limit);
    RUN_TEST(test_host_label_only_when_two_hosts_have_rows);
    RUN_TEST(test_hosts_expire_after_grace_or_stale_snapshot);
    RUN_TEST(test_merge_caps_rows_and_drops_history_first);
    RUN_TEST(test_agg_priority_and_pulse_waits_for_all_hosts);
    RUN_TEST(test_source_quota_per_client_and_lowest_remaining);
    return UNITY_END();
}
