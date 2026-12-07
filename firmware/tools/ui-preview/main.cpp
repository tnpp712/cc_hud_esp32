// 使用实际 LVGL 界面代码离屏渲染，用于刷机前检查布局与字体。
#include <cstdio>
#include <cstring>
#include "Arduino.h"
#include "Adafruit_ST7789.h"
#include "lvgl_ui.h"
#include <lvgl.h>
uint32_t preview_ms=1000;
uint16_t preview_pixels[240*240]={};
namespace cc_hud {Adafruit_ST7789& displayGetTft(){static Adafruit_ST7789 t;return t;}}
void save(const char* name){
    FILE* f=fopen(name,"wb");fprintf(f,"P6\n240 240\n255\n");
    for(auto p:preview_pixels){unsigned char c[]={static_cast<unsigned char>((p>>11)*255/31),static_cast<unsigned char>(((p>>5)&63)*255/63),static_cast<unsigned char>((p&31)*255/31)};fwrite(c,1,3,f);}
    fclose(f);
}
void render(cc_hud::LvglUiModel& m){for(int i=0;i<30;++i){preview_ms+=20;m.now_ms=preview_ms;cc_hud::lvglUiApply(m);cc_hud::lvglUiTick();}}
int main(){
    using namespace cc_hud;lvglUiInit();LvglUiModel m;m.ble_connected=true;m.work_count=3;m.total_sessions=3;m.busy_sessions=2;m.app_state=kAppStateTool;m.work_capture_ms=1000;
    for(int i=0;i<3;++i){auto& s=m.work[i];s.key=i+1;s.state=i==2?0:2;s.phase=2;s.flags=7;s.ctx_pct=42;s.elapsed_s=754;s.plan_done=2;s.plan_total=4;std::strcpy(s.project,"福利数据看板");std::strcpy(s.session_title,i?"评估福利看板指标数据支持":"更新假期看板进展与待办");std::strcpy(s.short_id,i?"B8D3":"A7C2");std::strcpy(s.model,"gpt-6-astra");std::strcpy(s.effort,"high");std::strcpy(s.detail,"Bash");std::strcpy(s.step,"检查状态链路");}
    std::strcpy(m.work[0].progress,"正在检查假期统计口径，核对数据来源。");
    m.work[0].flags=5;
    render(m);save("work.ppm");
    for(uint32_t i=0;i<lv_obj_get_child_count(lv_screen_active());++i){auto* o=lv_obj_get_child(lv_screen_active(),i);if(lv_obj_check_type(o,&lv_label_class))std::printf("%d,%d %dx%d %s\n",lv_obj_get_x(o),lv_obj_get_y(o),lv_obj_get_width(o),lv_obj_get_height(o),lv_label_get_text(o));}
    lv_mem_monitor_t monitor;lv_mem_monitor(&monitor);std::printf("内存剩余 %u\n",unsigned(monitor.free_size));
    m.work[0].pending_questions=2;std::strcpy(m.work[0].attention,"请选择统计口径：按自然年还是按财年？");
    render(m);save("pending-question.ppm");
    m.work[0].pending_questions=0;m.work[0].attention[0]=0;render(m);save("question-cleared.ppm");
    m.work[0].state=3;m.work[0].kind=1;m.work[0].phase=8;
    std::strcpy(m.work[0].attention,"确认是否允许发布本次修改，请回到 Codex 审批。");
    render(m);save("approval.ppm");
    m.work[0].state=2;m.work[0].kind=0;m.work[0].phase=2;m.work[0].attention[0]=0;
    m.work[2].outcome=1;m.work[2].ended_at=1792716000;m.work[2].result_key=777;
    std::strcpy(m.work[2].result,"已整理口径差异，仍需业务验收。未执行生产更新。");
    render(m);save("result.ppm");
    lvglUiManualAdvance();render(m);save("clock.ppm");
    lvglUiManualAdvance();render(m);save("first-session.ppm");
    lvglUiManualAdvance();render(m);save("second-session.ppm");
    m.work[0].pending_questions=2;m.work[0].state=2;
    m.work[1].state=3;m.work[1].kind=3;std::strcpy(m.work[1].attention,"验收命令执行失败，请回到 Codex 查看错误。");
    m.work[2].state=3;m.work[2].kind=1;
    render(m);save("error-mixed.ppm");
    lvglUiManualAdvance();render(m);lvglUiManualAdvance();m.quota.unix_ts=1792716000;m.quota.utc_offset_min=480;std::strcpy(m.quota.idle_status,"杭州 晴 23°C");render(m);save("clock-pending.ppm");
    // 多工具：品牌 / 动画随会话来源切换，模型行按宽度压缩，7D 取该来源额度。
    struct Case{uint8_t client;const char* model;const char* effort;uint8_t pct;const char* file;};
    const Case cases[]={{0,"Opus 5.5","high",21,"brand-claude.ppm"},{1,"gpt-6-astra","medium",37,"brand-codex.ppm"},
                        {2,"Gemini 4 Neon (High)","high",10,"brand-antigravity.ppm"}};
    lvglUiManualAdvance();   // 从上一场景的手动时钟页返回会话，恢复自动选择
    for(const auto& c:cases){
        LvglUiModel b;b.ble_connected=true;b.work_count=1;b.total_sessions=1;b.busy_sessions=1;b.app_state=kAppStateThinking;b.work_capture_ms=preview_ms;
        for(auto& p:b.source_pct)p=255;b.source_pct[c.client]=c.pct;
        auto& s=b.work[0];s.key=100+c.client;s.client_id=c.client;s.state=1;s.phase=1;s.flags=5;s.ctx_pct=9;s.elapsed_s=42;
        std::strcpy(s.project,"cc_hud_esp32");std::strcpy(s.session_title,"multi-host-hud-support");std::strcpy(s.short_id,"8F8A");
        std::strcpy(s.model,c.model);std::strcpy(s.effort,c.effort);std::strcpy(s.progress,"正在核对两台主机的会话合并。");
        render(b);save(c.file);
        for(uint32_t i=0;i<lv_obj_get_child_count(lv_screen_active());++i){auto* o=lv_obj_get_child(lv_screen_active(),i);
            if(lv_obj_check_type(o,&lv_label_class)&&lv_obj_get_y(o)==94&&lv_obj_get_x(o)==12)std::printf("%s 模型行: %s\n",c.file,lv_label_get_text(o));}
    }
    // 多主机：项目行带主机短名；正文 3 行，底部时长与会话计数合并一行；有计划时正文 2 行。
    for(bool plan:{false,true}){
        LvglUiModel h;h.ble_connected=true;h.work_count=2;h.total_sessions=4;h.busy_sessions=2;h.app_state=kAppStateThinking;h.work_capture_ms=preview_ms;
        for(auto& p:h.source_pct)p=30;
        for(int i=0;i<2;++i){auto& s=h.work[i];s.key=200+i;s.client_id=0;s.state=1;s.phase=1;s.flags=plan?7:5;s.ctx_pct=12;s.elapsed_s=754;s.plan_done=2;s.plan_total=5;
            std::strcpy(s.host,i?"Mac-4814":"公司");std::strcpy(s.project,"cc_hud_esp32");std::strcpy(s.session_title,"多主机区分与底部合并");std::strcpy(s.short_id,"8F8A");
            std::strcpy(s.model,"Opus 5.5");std::strcpy(s.effort,"high");std::strcpy(s.step,"核对布局");
            std::strcpy(s.progress,"正在核对两台主机的会话合并，确认项目行前缀、底部合并行与正文三行展示都不会互相遮挡。");}
        render(h);save(plan?"hosts-plan.ppm":"hosts.ppm");
        for(uint32_t i=0;i<lv_obj_get_child_count(lv_screen_active());++i){auto* o=lv_obj_get_child(lv_screen_active(),i);
            if(lv_obj_check_type(o,&lv_label_class)&&!lv_obj_has_flag(o,LV_OBJ_FLAG_HIDDEN)&&lv_obj_get_y(o)>=27)
                std::printf("%s %d,%d %dx%d %s\n",plan?"[计划]":"[无计划]",lv_obj_get_x(o),lv_obj_get_y(o),lv_obj_get_width(o),lv_obj_get_height(o),lv_label_get_text(o));}
    }
    {   // M0 硬件答题覆盖层：接收中 / 高亮第二项 / 已发送 / 撤题
        LvglUiModel q;q.ble_connected=true;q.app_state=kAppStateWaiting;
        QuestionHeader h;h.qid=7;h.seq=0;h.total=2;h.option_count=3;
        std::strcpy(h.header,"缓存层");std::strcpy(h.text,"会话缓存放在哪里？要兼顾重启后恢复和多主机同时读写。");
        q.question.acceptHeader(1,0,h);
        const char* labels[]={"Redis","进程内存","SQLite 文件"};
        const char* descs[]={"独立服务，重启不丢，需要额外部署","最快，但重启即丢","单文件持久化，适合单机"};
        QuestionOption o;o.qid=7;o.index=0;std::strcpy(o.label,labels[0]);std::strcpy(o.desc,descs[0]);q.question.acceptOption(1,o);
        render(q);save("question-receiving.ppm");
        for(uint8_t i=1;i<3;++i){QuestionOption x;x.qid=7;x.index=i;std::strcpy(x.label,labels[i]);std::strcpy(x.desc,descs[i]);q.question.acceptOption(1,x);}
        QuestionAnswer a;q.question.press(kQuestionPressShort,0,a);
        render(q);save("question.ppm");
        q.question.press(kQuestionPressLong,0,a);render(q);save("question-sent.ppm");
        q.question.clear(1,7);render(q);save("question-cleared.ppm");
    }
}
