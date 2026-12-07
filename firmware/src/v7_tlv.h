#pragma once
#include <cstdint>
#include <cstddef>
#include "work_snapshot.h"

namespace cc_hud {

// v7 tag 常量(对照路线图 7.4,本层用到的子集)
enum V7Tag : uint8_t {
    kV7TagFiveHUsedPct    = 0x01,
    kV7TagFiveHResetInS   = 0x02,
    kV7TagSevenDUsedPct   = 0x03,
    kV7TagSevenDResetInS  = 0x04,
    kV7TagContextUsedPct  = 0x05,
    kV7TagCostMicroUsd    = 0x06,
    kV7TagDurationS       = 0x07,
    kV7TagLinesAdded      = 0x08,
    kV7TagLinesRemoved    = 0x09,
    kV7TagPlanMode        = 0x0A,
    kV7TagTitle           = 0x0B,
    kV7TagMetricsValid    = 0x0C,  // 指标有效位：5H/7D/上下文/费用/时长/行数
    kV7TagAggState        = 0x20,
    kV7TagActiveToolName  = 0x21,
    kV7TagTotalSessions   = 0x22,
    kV7TagBusySessions    = 0x23,
    kV7TagInterventionKind = 0x40,   // 0=none 1=approval 2=question 3=error
    kV7TagInterventionTool = 0x41,
    kV7TagQuestionHeader   = 0x48,   // M0 硬件答题：题目头 qid|seq|total|选项数|标签|题干
    kV7TagQuestionOption   = 0x49,   // 选项：qid|序号|标签|描述
    kV7TagQuestionClear    = 0x4A,   // 撤题：qid(0 = 撤下任何题目)
    kV7TagButtonPress      = 0x88,   // 虚拟按键：1 短按 2 长按（无实体按键时调试用）
    kV7TagSessionListCount = 0x60,   // 第 4 层:会话列表
    kV7TagSessionEntry     = 0x61,
    kV7TagWorkEntry        = 0x62,
    kV7TagWorkGeneration   = 0x63,
    kV7TagWorkCount        = 0x64,
    kV7TagWorkEntryV2      = 0x65,
    kV7TagWorkEntryV3      = 0x66,
    kV7TagWorkNote         = 0x67,
    kV7TagClientId         = 0xA0,   // 额度帧来源工具:0=claude 1=codex 2=antigravity
    kV7TagHostId           = 0xA2,   // 主机 ID(u32),多主机共用设备时按主机合并
    kV7TagHostName         = 0xA3,   // 主机短名(UTF-8 ≤12 字节),显示在项目行前区分主机
};

// 会话列表单条(第 4 层)
constexpr int kMaxV7Sessions = 8;
struct V7Session {
    uint8_t idx        = 0;
    uint8_t client_id  = 0;          // 0=claude 1=codex 2=antigravity …
    uint8_t state      = 0;          // 同 AGG_STATE
    uint8_t kind       = 0;          // 同 INTERVENTION_KIND
    char    title[21]  = {0};
};

// 硬件答题（M0）：一道题的题目头与单个选项，字段上限与主机 codec 一致。
constexpr uint8_t kMaxQuestionOptions = 4;
struct QuestionHeader {
    uint32_t qid = 0;
    uint8_t  seq = 0, total = 1, option_count = 0;
    char     header[25] = {0};    // 短标签，如“缓存层”
    char     text[145]  = {0};    // 题干
};
struct QuestionOption {
    uint32_t qid = 0;
    uint8_t  index = 0;
    char     label[49] = {0};
    char     desc[121] = {0};
};

enum V7Result { V7_OK, V7_ERR_LEN, V7_ERR_FRAGMENT };

struct V7Fields {
    bool has_host_id = false; uint32_t host_id = 0;
    bool has_host_name = false; char host_name[13] = {0};
    bool has_client_id = false; uint8_t client_id = 1;   // 旧主机不带来源时视为 Codex
    bool has_work_generation = false, has_work_count = false, has_work_entry = false;
    uint32_t work_generation = 0;
    uint8_t work_count = 0;
    WorkSession work;
    bool has_work_note=false; WorkNote note;
    bool has_metrics_valid = false; uint8_t metrics_valid = 0x3F;
    bool     has_five_h_used    = false;  uint8_t  five_h_used     = 0;
    bool     has_five_h_reset   = false;  uint32_t five_h_reset_s  = 0;
    bool     has_seven_d_used   = false;  uint8_t  seven_d_used    = 0;
    bool     has_seven_d_reset  = false;  uint32_t seven_d_reset_s = 0;
    bool     has_ctx            = false;  uint8_t  ctx_pct         = 0;
    bool     has_cost           = false;  uint32_t cost_micro_usd  = 0;
    bool     has_duration       = false;  uint32_t duration_s      = 0;
    bool     has_lines_added    = false;  uint32_t lines_added     = 0;
    bool     has_lines_removed  = false;  uint32_t lines_removed   = 0;
    bool     has_mode           = false;  uint8_t  mode            = 0;
    bool     has_title          = false;  char     title[33]       = {0};
    bool     has_agg_state      = false;  uint8_t  agg_state       = 0;
    bool     has_tool           = false;  char     tool[16]        = {0};
    bool     has_total          = false;  uint8_t  total_sessions  = 0;
    bool     has_busy           = false;  uint8_t  busy_sessions   = 0;
    bool     has_intervention   = false;  uint8_t  intervention_kind = 0;
    bool has_question_header = false; QuestionHeader question;
    bool has_question_option = false; QuestionOption option;
    bool has_question_clear  = false; uint32_t clear_qid = 0;
    bool has_button_press    = false; uint8_t  button_press = 0;
    uint8_t   session_count     = 0;      // 解析到的会话列表条数(第 4 层)
    V7Session sessions[kMaxV7Sessions];
};

// 解析 v7 TLV 帧:校验帧头(buf[0]==0x0B, total==1),循环读 [tag][len][value]。
// 越界返回 V7_ERR_LEN,分片(total!=1)返回 V7_ERR_FRAGMENT,未知 tag 跳过。
V7Result parseV7Tlv(const uint8_t* buf, size_t len, V7Fields& out);

}  // namespace cc_hud
