# M1-02A 设计（design.md）

目标：在不改变现有 VLN 推理/运动执行/任务生命周期行为的前提下，为 active_vln 与 stream_vln 建立统一的 Episode 运行侧记录机制——可运行的最小数据闭环，不建数据平台。

## 组件

1. **Episode Schema v0.1**（`episode_schema_v0.1.json`）：四组数据——meta（episode 元数据）、events（增量事件：turn_observation/inference/action_parse/action_execution/state_transition/episode_end）、summary（原子终态）。类型/单位/坐标系显式（见 schema 注释与 field_mapping.md）；raw↔parsed↔executed 三层分离；StreamVLN 批次顺序经 action_index+batch_index 完整保留；缺失一律显式 null；COMPLETED ≠ 导航成功；无 GT 则 success=null，不伪造 SR/SPL；episode_id↔run_id 1:1 并写入 manifest。

2. **EpisodeRecorder**（`dimos/dimos/navigation/experimental/episode_recorder.py`，标准库 + numpy/PIL（图像元信息与可选媒体）：`episode_id/{manifest.json, events.jsonl, summary.json, media/}`）。
   - **增量**：每个事件即时追加 events.jsonl（JSONL，一行一事件，seq 严格递增）。
   - **全路径保留**：正常完成/用户取消/策略异常/执行失败全部 finalize（含 crash 兜底：技能 finally 中 finalize 幂等兜底）。
   - **写入异常绝不影响机器人**：recorder 全方法 fail-safe——任何 IO 错误置 `_broken`，此后全部调用为 no-op，绝不抛出到运行循环（测试 `test_recorder_broken_disk_never_touches_the_run` 证实）；运行循环照常驱动。
   - **原子终态**：summary.json 经 temp+`os.replace`（+fsync）原子写入。
   - **进程死亡可识别**：无 summary 的记录即中断 Episode；EpisodeReader 标记 INTERRUPTED（`episode_end` 无 summary 视为撕裂 finalize，判为 issue）。
   - **同一 run_id 唯一终态**：finalize 幂等（first-writer-wins）；二次 finalize 不覆盖（测试 8）。
   - **媒体可选**：`episode_media='none'`（默认）只记格式/尺寸/SHA-256；`'save'` 落 media/ 并以相对路径引用。不入 Git 大数据（样例仅小记录）。

3. **技能接入**（active_vln/stream_vln 的 `_run` 流程）：
   - 新配置：`record_episodes=False`（默认关）、`episodes_root`、`episode_media`。默认关 = 零行为差异（测试 9：零文件 + 运行照常）。
   - 采集点：Episode 创建（技能入口 `_make_recorder`）、每轮观察（帧元信息+odom）、推理（原始输出+latency）、动作解析（coalesce 前后）、动作执行（target_pose/odom 前后/结果/取消标志，在 `_run_action`/`_execute` 内实测点采集）、状态转换（镜像 runtime 调用点）、停止与取消（全部终态路径 finalize）、Episode 终结（episode_end 事件 + summary）。
   - 兼容桥：M0 期测试以实例级 `_post_frame`/三参 `_execute` 挂假件——新代码对旧签名桥接（`_post_frame` 保留为包装；`record=` 仅在 recorder 存在时传入），旧测试零改动通过。
   - **未改**：VLN 模型输入输出协议、PD 控制器、运动参数、任务状态机、MCP 工具名与对外行为、授权/停止/能力仲裁（本轮改动均为附加观测，且默认关闭）。

4. **回放与校验**：`EpisodeReader` + CLI `python -m dimos.navigation.experimental.episode_recorder <episode_dir>`——基本信息/决策轮次/动作顺序/终止原因/一致性检查（seq 单调、恰好一个 episode_end、summary↔episode_end↔manifest 一致、events_count 对账、turn 单调）。数据级回放：不驱动机器人、不重跑推理。

5. **样例 Episode**：`sample_episodes/active_vln_sample`、`stream_vln_sample`（确定性假件链路生成，CLI 回放一致性 OK）。

## 关键设计决策

- **记录器绝不反向影响运行**：唯一允许的错误处理是自禁用；没有重试、没有阻塞、没有异常上抛——磁盘坏了机器人照走。
- **raw 与 parsed 分离**：active_vln 记答案原文与解析后 (id, magnitude)；stream_vln 记服务器原始 action 数组与 coalesce 后执行表——策略原始输出可追溯。
- **失败即显式**：执行结果枚举 completed/blocked_or_timeout/not_started/refused_cancelled/skipped_stop；取消标志逐动作记录。
- **vln_benchmark 对接是字段映射而非兼容写**：本轮记录运行侧真相，v0.2 身份字段（task_id/seed/资产版本等）留待其生成侧注入（见 field_mapping.md 与 report.md 的差距清单）。
