# VLN-M2-02 测试报告（test_report.md）

分支 `task/vln-m2-02-feedback-recovery`。测试基线：先复现（RED 存档）→ 修复 → 全绿 → 回归 → 真实 MuJoCo 对照。

## A. 复现证据（修复前，§三 方法论）

`p1_reproduction_baseline.log`：M2-01 基线（`561e6d2`）上，`test_p1_feedback_gaps.py` 的 10 个断言正确行为的
测试**全部失败**——四个缺口（costmap 未接线、UNKNOWN 静默放行、终态朝向投影、无身份+streak 泄漏）
每个都有对应的 RED 输出。该文件在写任何修复代码之前存档。

## B. P1 缺口修复测试（`test_p1_feedback_gaps.py`，10/10 PASS）

| 缺口 | 测试 | 断言要点 |
|---|---|---|
| 1 接线 | test_p1a_skills_declare_the_costmap_in_port | 两技能 `__dict__`+`__annotations__` 均含 `global_costmap` In 端口 |
| 1 接线 | test_p1a2_real_skill_start_subscribes_the_cache | 真实 `_wire_costmap_cache` 路径：ReplaySubject 端口推送 grid → 缓存 `latest()` 可取（端口未接线时安全跳过） |
| 2 语义 | test_p1b_unknown_cells_are_not_verified_clear | 路径上的 UNKNOWN patch → UNVERIFIABLE（绝不 VERIFIED_CLEAR） |
| 2 语义 | test_p1b2_out_of_map_target_is_not_verified_clear | 2m 前进出 0.5m 图 → UNVERIFIABLE |
| 2 语义 | test_p1b3_unverifiable_follows_the_refuse_policy | UNVERIFIABLE 按 stale_policy：refuse→SAFETY_REJECTED / proceed→执行且 safety_verified=False |
| 2 语义 | test_p1b4_frame_mismatch_is_not_verified_clear | 图帧 ≠ odom 帧 → UNVERIFIABLE |
| 3 量测 | test_p1c_forward_projects_onto_initial_heading | (0,0,0°)→(0.25,0.25,90°)：forward=0.25（非 0）、lateral=0.25、drift=90° |
| 3 量测 | test_p1c2_goal_position_error_reported | 终点 (0.10,0)：goal_position_error=0.15 |
| 4 身份 | test_p1d_result_carries_correlation_identity | run-7/turn 3/index 2 全程透传 |
| 4 身份 | test_p1d2_streak_does_not_leak_across_runs | 同一缓存适配器：run A streak=2 后 run B 首结果无 streak 串味 |

假件边界：`_pd_drive` 以**模块级 monkeypatch** 换成 crafted-pose 驱动（量测语义需要精确终点位姿，
plant 模拟无必要）；`_relative_goal`、采样循环、分类全真实。

## C. P2/P3 监督器与集成测试（`test_recovery_supervisor.py`，15/15 PASS）

| 规则 | 测试 | 结果 |
|---|---|---|
| R1 完成→继续 | test_r1_completed_continues | PASS |
| R2 单次受阻→重观察 | test_r2_single_blocked_reobserves | PASS（streak=1） |
| R3 连续受阻预算 | test_r3_consecutive_blocked_halts_with_reason | PASS（3 次连续→HALT，reason 含 "3 consecutive blocked"） |
| R3 无进展轮次预算 | test_r3b_no_progress_turns_halt | PASS（COMPLETED 但原地 4 轮→HALT "no-progress"；turn 1 只登记不计数） |
| R3 时间预算 | test_r3c_time_budget_halts | PASS（0s 预算→首个观察即 HALT） |
| R4 安全拒绝预算 | test_r4_safety_rejections_halt_with_budget | PASS（2 次→HALT "safety rejections"） |
| R5 数据策略单点 | test_r5_sensor_failure_follows_policy_not_supervisor | PASS（NO_DATA+COMPLETED→CONTINUE；策略在适配器内） |
| R6 取消即止 | test_r6_cancelled_ends_recovery_immediately | PASS（CANCELLED 最先判定） |
| EXECUTION_ERROR | test_execution_error_halts | PASS（硬件级错误不恢复，直接上抛） |
| 跨 run 重置 | test_budgets_reset_per_run | PASS（begin_run 清零） |
| 反馈 JSON | test_feedback_projection_is_jsonable | PASS（12 字段 json.dumps 通过） |
| **V2 run 循环集成** | test_v2_loop_halts_on_blocked_budget | PASS（**真实 `_run`+真实 VlnTaskRuntime+恒 BLOCKED 假适配器**：终态 FAILED/EXECUTION_ERROR、reason 含 "consecutive"、适配器调用 ≤ 预算 2、last_feedback=BLOCKED/HALT_AND_REPORT） |
| V1 不提前终止 | test_v1_supervised_without_recovery_never_halts_early | PASS（无监督器对象；turn budget 正常终止 COMPLETED） |
| 流技能对称 | test_stream_vln_shares_the_supervisor_and_feedback | PASS（同一方法绑定；skill_name="stream_vln"） |
| **授权边界** | test_no_new_motion_topics_or_authorization_paths | PASS（RecoverySupervisor AST 无任何运动/MCP token；两技能 Out 端口 == ["tele_cmd_vel"]） |

测试内 `_v2_skill` 假件边界（关键纪律）：`_chat`/`_client` **必须** fake（真实 `_chat` 会打到机器的
vllm :8003 端点——本批测试开发中发现并纠正过一次：41 轮真推理被误触发后改为确定性应答）；
odom 用真实 PoseStamped 构造；Image 用真实 `Image(np.zeros((4,4,3)), BGR)`。

## D. 回归（§七 12 项）

见 G 节完整数字。重点锚：
- legacy 零变化（V0 默认路径回归锚）：`legacy_mode_unchanged_pd_path`（M2-01）依旧通过；
- M1 授权栈全绿：FINAL-GATE/STOP-RACE/AUTH 系列、T01–T15 任务状态机、urgent-stop 可抢占、
  CAP_MOVEMENT 生命周期全过；
- 存量 fake 桥接：`test_vln_task.py`/`test_active_vln.py`/`test_stream_vln.py` 的旧签名 fake 补
  `**_ignored`（M2-02 的 turn_id/action_index kwargs 不破坏既有测试）。

## E. 已知环境性失败（单列，不算回归）

LCM 相关 6 项（`test_lcm_*`）：沙箱无 UDP 多播环境，基线即失败（M1/M2-01 各轮均已单列）。
本轮未触碰 LCM 代码路径。

## F. 真实 MuJoCo V0/V1/V2 六场景对照

数据文件：`v0_live_run/`、`v1_live_run/`、`v2_live_run/`（episodes.jsonl + summary.json）。
执行器 `demo_v2_recovery_eval.py`：真实 `ActiveVlnSkill._run` 全轮循环 × 真实 vllm :8003 推理 ×
真实 odom/camera/costmap 流 × 真实 tele_cmd_vel 广播；三模式仅 config 不同（legacy / supervised /
supervised+recovery）。外部判据通过数 **V0 6/6、V1 5/6、V2 5/6**（未过项的逐条原因与
HALT 未触发的诚实边界见 performance_comparison.md §1/§3）。

**首轮 V1/V2 作废与重跑**（过程缺陷如实登记）：首轮 V1/V2 的 safety_status 全程 NO_DATA——
驱动器绕过模块生命周期（`__new__` 实例、未调 start()），适配器的 costmap 缓存无人喂数据。
修复：costmap 订阅回调同时喂 `skill._adapter_costmap().on_grid(grid)`（生命周期内
`_wire_costmap_cache` 的等价物）。重跑后全程 VERIFIED_CLEAR。作废数据保留于
`v1_live_run_nocache_firstpass/`、`v2_live_run_nocache_firstpass/`。V0 无适配器不受影响。

可复现命令：

```
.venv/bin/python dimos/navigation/experimental/demo_v2_recovery_eval.py --mode v0 --out artifacts/vln_m2/m2_02/v0_live_run --max-turns 40
.venv/bin/python dimos/navigation/experimental/demo_v2_recovery_eval.py --mode v1 --out artifacts/vln_m2/m2_02/v1_live_run --max-turns 40
.venv/bin/python dimos/navigation/experimental/demo_v2_recovery_eval.py --mode v2 --out artifacts/vln_m2/m2_02/v2_live_run --max-turns 40
```

## G. 完整回归数字（本分支工作树，P4 完成后复跑）

- `pytest dimos/navigation/experimental/ dimos/perception/experimental/test_perceive_loop_skill.py`：
  **246 passed / 0 failed / 3 deselected**（LCM 环境性失败单列于 E）；
- M2-02 相关三份测试（P1 缺口 10 + 监督器/集成 15 + 适配器 M2-01 延续 15）：**40 passed**；
- ruff（navigation/experimental 全目录，含评测驱动器）：**All checks passed**；
- mypy（四个触及生产文件）：**0 errors**。

## H. 过程缺陷如实记录

- 首版 P1-B 栅格 patch 坐标算错（rows/cols 与采样路径不交）——测试 bug，改为覆盖采样带的正确区间；
- `test_v2_loop_halts_on_blocked_budget` 初版漏 fake `_chat`，触发了 41 轮真实推理（打到活栈 vllm）——
  立即纠正为确定性应答，并将"单测绝不打真端点"写进测试 docstring；
- `RecoverySupervisor.last_disposition` 初版无公开槽（`_publish_execution_feedback` 读不到）——补公开属性；
- 评测驱动器初版在 `with` 里同时开四个 transport 且背靠背订阅——zenoh peer 会话的 expr_id 映射丢失
  （首订阅静默失联，日志有 "Received Data for unknown expr_id"）；改为**先构造全部、再错峰逐个订阅**，
  每个订阅等到首帧再进行下一个（规避方法与原因写进驱动器 docstring）；
- user_stop 场景首跑用 --max-turns 4：turn 预算在 10s 取消前耗尽，CANCELLED 语义没被测到（终态
  TURN_BUDGET_EXHAUSTED 而非 USER_CANCELLED）——这是场景参数错误不是产品缺陷；正式运行改用 40 轮预算；
- **首轮 V1/V2 实测全部 NO_DATA（F 节详述）**：驱动器遗漏生命周期外的缓存喂数——发现于读数阶段
  （V1 结果 safety_status 全 NO_DATA 起疑），修复驱动器并完整重跑两轮；作废数据保留。
