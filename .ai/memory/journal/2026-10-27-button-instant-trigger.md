# 按键即按即触发，拒绝不再静默（10-27）

- intent: 用户"按下按键2好像没有反应，没有自动记录姿态"。.49状态：轮次FAULT"操作者停止本轮采集"、start_pose=null、save=左手bit2。新代码已在.49上线（host_source=config）。
- root-cause: monitor对save/start按键要求按住满1秒（ButtonEdges minimum=1.）才触发，短按完全无效；触发被拒时`except ValueError:pass`静默吞掉，无语音无提示。语音文案"长按记录姿态键"也强化了长按预期但用户自然短按。
- change: minimum 1.→.15（防抖即可，长按仍有效）；拒绝时 self.error=`{name}键未生效：{原因}`（网页状态可见）+异步播报'failed'提示，轮次不中断。stop保持.06。
- tests: 新增test_button_short_press_triggers_and_rejection_is_audible（短按触发、未配对拒绝浮出错误+语音+状态不杀）；全量377通过。
- deploy: 本机已重启；.49需用户再跑一次rsync+`systemctl --user restart`（trainer-only模块，.20无需更新）。
- voice-note: 'adjusting'音频仍说"长按"，长按继续有效，行为为超集；离线无TTS未重录音频。
- pitfalls: ButtonEdges要求先见过一次松开才armed——上电时按住不放不触发是防误触基线，保留。
- followup: 同日用户改回：按键维持长按1秒（防摆臂误触），保留拒绝不静默；用edge-tts(zh-CN-XiaoxiaoNeural)重录adjusting/at_start.wav（22050Hz mono s16，文案明示"长按一秒"），PROMPTS同步；377测试通过，本机已部署。
- distilled: 2026-10-27
