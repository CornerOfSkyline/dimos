# M1-02A 测试报告（test_report.md）

套件：`dimos/dimos/navigation/experimental/test_episode_recorder.py`（13 测试，全部确定性：假模型端点/假服务器/假传感器/假运动接口 `_Tele`；真实 `_run`/`_run_action`/`_execute`/`_pd_drive`/runtime/recorder 全链）。

| # | 验收项 | 测试 | 结果 |
|---|---|---|---|
| 1 | ActiveVLN 正常完成 | test_1_active_normal_completion_record | PASS |
| 2 | StreamVLN 正常完成 | test_2_stream_normal_completion_record | PASS |
| 3 | 用户取消 | test_3_active_user_cancel_mid_run + test_2b(cancel 段) | PASS |
| 4 | 推理异常 | test_4_active_inference_error | PASS |
| 5 | 运动执行失败 | test_5_active_execution_failure（冻结受困→blocked_or_timeout） | PASS |
| 6 | Turn budget 耗尽 | test_6_active_turn_budget_exhausted + test_2b(budget 段) | PASS |
| 7 | 进程中断识别 | test_7_interrupted_episode_identifiable（无 summary→INTERRUPTED） | PASS |
| 8 | 重复终态写入 | test_8_duplicate_finalize_first_wins（first-writer-wins） | PASS |
| 9 | 记录关闭零变化 | test_9_recording_off_writes_nothing（零文件+运行照常 COMPLETED） | PASS |
| 10 | 读取与校验 | test_10_reader_detects_inconsistencies（seq 断裂/events_count 失配检出） | PASS |
| + | 磁盘故障不影响运行 | test_recorder_broken_disk_never_touches_the_run（`_broken` no-op） | PASS |
| + | 媒体 none/save 两模式 | test_media_modes_none_vs_save | PASS |

关键断言明细：
- 正常链路：manifest↔summary↔episode_end 三方一致（episode_id/run_id/final_state/termination_reason），seq 单调，事件数对账；观察（图像元信息+odom）、推理（raw 原文 + latency_ms）、解析（parsed 顺序）、执行（target_pose/odom 前后/结果）逐类计数；`skipped_stop` 保留策略 stop 不执行的事实。
- StreamVLN 批次：`batch_index` 与 action_index 保留服务器应答顺序与 coalesce 后执行顺序；`model_raw_output` 逐字保留服务器原始 action 数组。
- 诚实性：`success=None` 且 `ground_truth_available=False` 常量断言；`environment_id/simulator/model_name(null 场景)` 显式 null 断言。
- 确定性同步：取消用 `on_publish` 回调在首个 twist 后设置 cancel Event（无 sleep）。

CLI 回放（数据级）：两份样例 `python -m dimos...episode_recorder <dir>` 输出基本信息/轮次/动作序/终因，consistency OK（rc=0），见 report.md 附样例回放节选。

回归：
- navigation/experimental 全量：**217 passed / 0 failed**（204 基线全保 + 13 新增；含 FINAL-GATE 10、STOP-RACE 2、生命周期/门控/observe/auth 全部矩阵；M0 期 instance-fake 桥接后零改动通过）。
- perceive_loop_skill：2/2。
- ruff：本轮触及文件全过（新增 5 项格式/导入自动修复后 0）；mypy：触及的生产文件 0 错误（main 既有对在 agent.py 未触碰区域，单独列出未隐瞒）。
- `git diff --check`：干净。

过程缺陷如实记录（均已修复并体现在最终测试）：初版 recorder 缺目录 mkdir（FileNotFoundError×4）；测试 fake post 未提供 data 形参（误判服务器不可达）；`record=(None,...)` 元组穿透 None 守卫（AttributeError——改为 None 时直传 None）；finalize 未落 episode_end 事件（reader 对账失败）；一次回归中误删 `reset=False`（StreamVLN 首帖 reset 位错——已恢复并重生成样例）；两处旧签名兼容（实例级 `_post_frame`、三参 `_execute`）补桥接。
