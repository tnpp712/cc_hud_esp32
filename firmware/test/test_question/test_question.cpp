// M0 硬件答题：题目 TLV 解析 + QuestionSlot 状态逻辑 + 答案上行帧。
#include <unity.h>
#include <cstdint>
#include <cstring>
#include "v7_tlv.h"
#include "question_state.h"

using namespace cc_hud;

// qid=0x01020304 seq=0 total=1 选项数=2 标签="A" 题干="Q?"
static const uint8_t kHeaderFrame[] = {0x0B,0,0,1, 0x48,12, 4,3,2,1, 0,1,2, 1,'A', 2,'Q','?'};
// qid=0x01020304 序号 i 标签="x" 描述=""
static void optionFrame(uint8_t idx, uint8_t* out) {
    const uint8_t f[] = {0x0B,0,0,1, 0x49,8, 4,3,2,1, idx, 1,'x', 0};
    memcpy(out, f, sizeof(f));
}

void setUp() {}
void tearDown() {}

void test_parse_question_header() {
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_OK, parseV7Tlv(kHeaderFrame, sizeof(kHeaderFrame), f));
    TEST_ASSERT_TRUE(f.has_question_header);
    TEST_ASSERT_EQUAL_HEX32(0x01020304, f.question.qid);
    TEST_ASSERT_EQUAL_UINT8(2, f.question.option_count);
    TEST_ASSERT_EQUAL_STRING("A", f.question.header);
    TEST_ASSERT_EQUAL_STRING("Q?", f.question.text);
}

void test_parse_question_header_rejects_bad_counts() {
    const uint8_t zero[]  = {0x0B,0,0,1, 0x48,9, 1,0,0,0, 0,1,0, 0, 0};
    const uint8_t five[]  = {0x0B,0,0,1, 0x48,9, 1,0,0,0, 0,1,5, 0, 0};
    const uint8_t seq[]   = {0x0B,0,0,1, 0x48,9, 1,0,0,0, 1,1,2, 0, 0};
    const uint8_t trail[] = {0x0B,0,0,1, 0x48,10, 1,0,0,0, 0,1,2, 0, 0, 9};
    const uint8_t ok[]    = {0x0B,0,0,1, 0x48,9, 1,0,0,0, 0,1,2, 0, 0};
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_ERR_LEN, parseV7Tlv(zero, sizeof(zero), f));
    TEST_ASSERT_EQUAL(V7_ERR_LEN, parseV7Tlv(five, sizeof(five), f));
    TEST_ASSERT_EQUAL(V7_ERR_LEN, parseV7Tlv(seq, sizeof(seq), f));
    TEST_ASSERT_EQUAL(V7_ERR_LEN, parseV7Tlv(trail, sizeof(trail), f));
    V7Fields g{};
    TEST_ASSERT_EQUAL(V7_OK, parseV7Tlv(ok, sizeof(ok), g));
}

void test_parse_question_option_and_limits() {
    uint8_t buf[14];
    optionFrame(3, buf);
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_OK, parseV7Tlv(buf, sizeof(buf), f));
    TEST_ASSERT_TRUE(f.has_question_option);
    TEST_ASSERT_EQUAL_UINT8(3, f.option.index);
    TEST_ASSERT_EQUAL_STRING("x", f.option.label);

    optionFrame(4, buf);
    V7Fields g{};
    TEST_ASSERT_EQUAL(V7_ERR_LEN, parseV7Tlv(buf, sizeof(buf), g));

    const uint8_t empty_label[] = {0x0B,0,0,1, 0x49,7, 1,0,0,0, 0, 0, 0};
    V7Fields h{};
    TEST_ASSERT_EQUAL(V7_ERR_LEN, parseV7Tlv(empty_label, sizeof(empty_label), h));
}

void test_parse_clear_and_press() {
    const uint8_t clear[] = {0x0B,0,0,1, 0x4A,4, 4,3,2,1};
    V7Fields f{};
    TEST_ASSERT_EQUAL(V7_OK, parseV7Tlv(clear, sizeof(clear), f));
    TEST_ASSERT_TRUE(f.has_question_clear);
    TEST_ASSERT_EQUAL_HEX32(0x01020304, f.clear_qid);

    const uint8_t press[] = {0x0B,0,0,1, 0x88,1, 2};
    V7Fields g{};
    TEST_ASSERT_EQUAL(V7_OK, parseV7Tlv(press, sizeof(press), g));
    TEST_ASSERT_EQUAL_UINT8(2, g.button_press);

    const uint8_t bad[] = {0x0B,0,0,1, 0x88,1, 3};
    V7Fields h{};
    TEST_ASSERT_EQUAL(V7_ERR_LEN, parseV7Tlv(bad, sizeof(bad), h));
}

static QuestionSlot makeSlot(uint8_t count) {
    QuestionSlot s;
    QuestionHeader h; h.qid = 7; h.option_count = count;
    s.acceptHeader(0xAA, 1, h);
    return s;
}

static void addOption(QuestionSlot& s, uint8_t idx, uint32_t host = 0xAA, uint32_t qid = 7) {
    QuestionOption o; o.qid = qid; o.index = idx; o.label[0] = 'a';
    s.acceptOption(host, o);
}

void test_slot_ready_only_when_all_options_arrive() {
    QuestionSlot s = makeSlot(3);
    addOption(s, 0); addOption(s, 2);
    TEST_ASSERT_FALSE(s.ready());
    addOption(s, 1, 0xBB);          // 别的主机：忽略
    addOption(s, 1, 0xAA, 8);       // 别的题：忽略
    TEST_ASSERT_FALSE(s.ready());
    addOption(s, 1);
    TEST_ASSERT_TRUE(s.ready());
}

void test_slot_press_swallowed_until_ready() {
    QuestionSlot s = makeSlot(2);
    QuestionAnswer a;
    TEST_ASSERT_TRUE(s.press(kQuestionPressLong, 0, a));
    TEST_ASSERT_FALSE(a.ready);
    QuestionSlot idle;
    TEST_ASSERT_FALSE(idle.press(kQuestionPressShort, 0, a));
}

void test_slot_short_wraps_long_confirms_once() {
    QuestionSlot s = makeSlot(2);
    addOption(s, 0); addOption(s, 1);
    QuestionAnswer a;
    s.press(kQuestionPressShort, 0, a); TEST_ASSERT_EQUAL_UINT8(1, s.highlight);
    s.press(kQuestionPressShort, 0, a); TEST_ASSERT_EQUAL_UINT8(0, s.highlight);
    s.press(kQuestionPressShort, 0, a);
    TEST_ASSERT_TRUE(s.press(kQuestionPressLong, 100, a));
    TEST_ASSERT_TRUE(a.ready);
    TEST_ASSERT_EQUAL_HEX32(0xAA, a.host);
    TEST_ASSERT_EQUAL_UINT32(7, a.qid);
    TEST_ASSERT_EQUAL_UINT8(1, a.index);
    TEST_ASSERT_TRUE(s.press(kQuestionPressLong, 200, a));   // 已发送：吞掉，不重复发
    TEST_ASSERT_FALSE(a.ready);
    TEST_ASSERT_EQUAL_UINT8(1, s.highlight);
}

void test_slot_clear_rules() {
    QuestionSlot s = makeSlot(2);
    s.clear(0xBB, 7);  TEST_ASSERT_TRUE(s.active);   // 别的主机不能撤
    s.clear(0xAA, 9);  TEST_ASSERT_TRUE(s.active);   // qid 不符
    s.clear(0xAA, 7);  TEST_ASSERT_FALSE(s.active);
    QuestionSlot t = makeSlot(2);
    t.clear(0xAA, 0);  TEST_ASSERT_FALSE(t.active);  // 0 = 撤任何题
}

void test_slot_drop_conn_and_replace() {
    QuestionSlot s = makeSlot(2);
    s.dropConn(2); TEST_ASSERT_TRUE(s.active);
    s.dropConn(1); TEST_ASSERT_FALSE(s.active);

    QuestionSlot r = makeSlot(2);
    addOption(r, 0); addOption(r, 1);
    QuestionHeader h; h.qid = 8; h.option_count = 1;
    r.acceptHeader(0xBB, 3, h);                      // 新题整体替换
    TEST_ASSERT_EQUAL_HEX32(0xBB, r.host);
    TEST_ASSERT_FALSE(r.ready());
}

void test_slot_expire_after_sent() {
    QuestionSlot s = makeSlot(1);
    addOption(s, 0);
    QuestionAnswer a;
    s.expire(1000000); TEST_ASSERT_TRUE(s.active);   // 未发送不过期
    s.press(kQuestionPressLong, 1000, a);
    s.expire(1000 + kQuestionSentHoldMs); TEST_ASSERT_TRUE(s.active);
    s.expire(1001 + kQuestionSentHoldMs); TEST_ASSERT_FALSE(s.active);
}

void test_encode_answer_layout() {
    QuestionAnswer a; a.ready = true; a.host = 0x11223344; a.qid = 0x0A0B0C0D; a.index = 2;
    uint8_t out[kAnswerFrameLen];
    encodeAnswer(a, out);
    const uint8_t want[] = {0x01, 0x44,0x33,0x22,0x11, 0x0D,0x0C,0x0B,0x0A, 2};
    TEST_ASSERT_EQUAL_HEX8_ARRAY(want, out, sizeof(want));
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_parse_question_header);
    RUN_TEST(test_parse_question_header_rejects_bad_counts);
    RUN_TEST(test_parse_question_option_and_limits);
    RUN_TEST(test_parse_clear_and_press);
    RUN_TEST(test_slot_ready_only_when_all_options_arrive);
    RUN_TEST(test_slot_press_swallowed_until_ready);
    RUN_TEST(test_slot_short_wraps_long_confirms_once);
    RUN_TEST(test_slot_clear_rules);
    RUN_TEST(test_slot_drop_conn_and_replace);
    RUN_TEST(test_slot_expire_after_sent);
    RUN_TEST(test_encode_answer_layout);
    return UNITY_END();
}
