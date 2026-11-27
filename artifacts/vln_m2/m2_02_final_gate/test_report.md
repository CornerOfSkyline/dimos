# VLN-M2-02-GATE 测试报告（test_report.md）

分支 `task/vln-m2-02-final-gate`。测试基线：先复现（RED 存档）→ 修复 → 全绿 → 全量回归 →
实机 HALT 专项 → 停止指标。运行栈全程未重启（office_555 同一组进程）。

## A. P1 复现与修复（`test_gate_progress_semantics.py`，12/12 PASS）

复现证据：`p1_p2_reproduction_red.log`（修复前 7 项 P1 失败：3 项值错 + 2 项字段缺 + 转后前进腿 +
goal_distance_delta）。

| 用例 | 请求 → 实际 | 修复前 | 修复后（断言） |
|---|---|---|---|
| 欠额完成 | 0.25m → 0.22m | **0.0**（RED） | 0.22 |
| 欠额+横向 | 0.25m → (0.22, 0.05) | **0.0**（RED） | 0.22；lateral 0.05；goal_delta +0.192 |
| 过冲 | 0.25m → 0.30m | **0.05**（RED） | 0.30 |
| 不动 | 0.25m → 0 | 0.0（巧合正确，边界用例） | 0.0 |
| 纯横向 | 0.25m → (0, 0.25) | 0.0（巧合正确） | 0.0；lateral 0.25；goal_delta −0.104 |
| 后退 | 0.25m → −0.20 | 0.0（巧合正确） | 0.0（floor）；forward_progress −0.20（带符号） |
| 纯转向 15/45/90° | 各带 0 位移 | 0.0（巧合正确） | 0.0；heading_error 0 |
| 转向后漂 −0.03 | L45 | 0.0（巧合正确） | 0.0（floor） |
| 转后前进腿 | [L90, F25] | **0.0**（RED） | 前进腿 0.25（各自初始系） |
| goal_distance_delta | 0.25m → 0.18 | **字段不存在**（RED） | +0.18（goal_error 0.07） |

测试链路真实度：真实 `_run_action` → `_execute_via_adapter`（真实适配器+真实采样）→
`_publish_execution_feedback` → 真实 runtime 快照；仅驱动边为 crafted 终点位姿（模块级
`_pd_drive` monkeypatch 直搬**真实技能实例**的 `_latest_odom`——初版假件搬错了对象、适配器量到
全零，从 RED 输出发现并修正，如实记录）。

## B. P2 复现与修复（`test_gate_no_progress.py`，10/10 PASS）

复现证据：同 RED 日志（3 项误 HALT：连续有效转向×7 在第 6 轮 HALT；15° 步长预算 1 第 2 轮 HALT；
缓慢净蠕行第 5 轮 HALT）。

| 门任务区分项 | 测试 | 结果 |
|---|---|---|
| 1 有效平移（含缓慢净蠕行 0.04m/轮） | test_slow_net_creep_is_progress | PASS（锚点累计登记） |
| 2 有效原地转向（15° 步长亦然） | test_consecutive_effective_turns_do_not_halt / test_single_15deg_turn_steps_are_progress | PASS（棘轮登记） |
| 3 同向重复无实效 | test_same_direction_no_motion_still_halts | PASS（预算内有界 HALT） |
| 4 反复左右转向净位姿不变 | test_turn_oscillation_halts_bounded / test_oscillation_with_drift_ratchet_not_defeated | PASS（净回零 → 棘轮不前 → 有界；+3°/对慢棘轮攻击防住） |
| 5 受阻后尝试其他方向 | test_blocked_then_turn_elsewhere_recovers / test_turn_then_forward_route_never_halts | PASS（转向登记进展 + blocked streak 清零） |
| 6 执行成功但任务目标未缩短 | test_motion_progress_never_claims_task_progress | PASS（运动≠任务——无目标坐标，文档+测试双锁） |
| per-run 重置（新状态：锚点/棘轮） | test_motion_state_resets_per_run | PASS |

保真回归：既有 15 项监督器测试全绿（R1–R6 原义、预算、重置、run 循环集成、授权边界 AST 结构
测试）；`test_r3b_no_progress_turns_halt` 的 halt 措辞断言随新文案更新（"no effective motion"——
语义不变，字符串断言，已注明）。

## C. P3 实机 HALT 专项（真实 MuJoCo / 真实 PD / 真实 odom / 真实 runtime）

证据目录 `halt_check/`（五次尝试全量保留，含被覆盖后从控制台日志抢救的 JSON——文件名冲突
如实记录）。**分级标注严格执行（B/C 不冒充 A）**：

| 尝试 | 配置 | 结果 | 级别 |
|---|---|---|---|
| attempt1_B_75cm_default | 默认（stuck_s=3.0） | t2 一次**真实 BLOCKED**（预检 VERIFIED_CLEAR+真实 stuck），随后活图学到墙 → SAFETY_REJECTED×3 → HALT（安全预算） | B |
| attempt2_B_25cm_default | 默认 | wedged 位每向即拒 → SAFETY_REJECTED×3 → HALT（安全预算） | B |
| **attempt3_B_consecutive_blocked** | `costmap_max_age_s=0.1`（预检如实 STALE，默认 proceed_unverified 放行）+ `stuck_s=1.0` + blocked_budget=2 | **BLOCKED×2（真实 PD 推墙、真实 odom 零位移、真实 stuck 判定，safety 如实 STALE）→ HALT（受阻预算）**：FAILED/EXECUTION_ERROR，"2 consecutive blocked/timed-out actions (limit 2)"，2 轮 5.0s，结束静止 | **B（目标路径）** |
| attemptA_real_model_wedged | 真实模型，默认配置 | 真实模型逐字答案：连续转向避开——wedged 角落连转向都被预检拒 → SAFETY_REJECTED×3 → HALT（安全预算） | A（有界终止经安全预算；**非**连续 BLOCKED） |
| attemptA2_real_model_freed | 真实模型（先真实 PD 倒车 1.2m 脱困） | 模型绕行（turn 1-2 转向离开），12 轮预算正常耗尽 COMPLETED，无 HALT | A（如实负结果：模型看到障碍绕行——其设计行为；**连续 BLOCKED 的 A 路径无法由真实模型触发**） |

结论（如实）：**连续 BLOCKED→HALT 的实机验证由 B 级完成**（真实运动控制+真实里程计反馈+
真实监督器+真实 runtime；受控动作序列与配置 override 全量记录于 JSON `config_overrides`，
预检未被关闭——每动作如实报 STALE 并显式 proceed_unverified）。A 级无法触发连续 BLOCKED
（模型避开障碍是其设计行为）；A 级的有界终止（安全预算路径）在 wedged 尝试中达成一次。
单元测试（C 级，恒 BLOCKED 假适配器）在 `test_recovery_supervisor.py` 既有覆盖。

## D. P4 停止指标（`stop_metrics/`，v0/v2 双路径，真实停止链路）

| 指标 | V0 (legacy) | V2 (supervised+recovery) |
|---|---|---|
| 运动停止延迟（t_zero − t_stop） | **0.0101s** | **0.0126s** |
| 任务返回延迟（t_thread_end − t_stop） | 0.0133s | 0.0167s |
| 末条非零指令 → 零指令间隙 | 0.0101s | 0.0126s |
| 停止后非零指令数 | 0 | 0 |
| 零指令后非零指令数（不得再武装） | 0 | 0 |
| 终态 | CANCELLED / USER_CANCELLED | CANCELLED / USER_CANCELLED |
| 结束后 odom 静止 | 是 | 是 |

两路径均在一个 PD 周期内（50Hz=20ms）停住；监督路径无停止回归；停止后零再武装。

## E. 全量回归（修复后）

- `pytest dimos/navigation/experimental/ dimos/perception/experimental/test_perceive_loop_skill.py`：
  **268 passed / 0 failed / 3 deselected**（M2-02 基线 246 + GATE 新增 22）；
- M2-02+GATE 专项五文件（gate×2 + p1 + recovery + adapter）：**62 passed**；
- ruff（navigation/experimental 全目录，含两个新驱动器）：**All checks passed**；
- mypy（四个生产文件）：**0 errors**；
- LCM 环境性失败 6 项：沙箱无 UDP 多播，基线即失败，单列不算回归（历轮口径一致）。

## F. 门任务 §五 十项回归核对

| # | 项 | 证据 |
|---|---|---|
| 1 | ActiveVLN 正常运行 | 268/0 全量（含 active_vln 全套）；P3 A 级两次真实模型 12 轮 run |
| 2 | StreamVLN 正常运行 | 268/0（stream 全套：对称 HALT 路径、共享监督器、授权边界） |
| 3 | legacy 默认不变 | `legacy_mode_unchanged_pd_path` 回归锚 + V0 停止指标与 M0/M1 实测一致 |
| 4 | 反馈身份 run/turn/action | test_p1d + gate 全链（快照 last_feedback 携带 run/turn/index） |
| 5 | 合理原地转向不误 HALT | gate P2 两项（45°×7、15°×3）+ 混合路线护栏 |
| 6 | 重复无效动作有界终止 | gate P2（同向无实效、振荡、慢棘轮）+ C 节 attempt3 实机 |
| 7 | 用户停止后不恢复运动 | D 节双路径（零指令后零非零）+ R6 单测 |
| 8 | M1 授权门控零回归 | FINAL-GATE/STOP-RACE/AUTH 系列、T01–T15、CAP_MOVEMENT 生命周期（268/0 内全绿） |
| 9 | costmap 安全状态正确 | P1-B 四态单测 + 实机（VERIFIED_CLEAR/STALE/REJECTED 全部真实出现过） |
| 10 | 无跨 run 监督器泄漏 | test_budgets_reset_per_run + test_motion_state_resets_per_run（新状态） |

## G. 过程缺陷如实记录

- P1 测试初版假件搬错对象（crafted 技能 vs 真实技能的 `_latest_odom`）——适配器量到全零；从 RED
  输出（纯转向用例 heading_error=15 而非 0）定位并修正，初版错误保留在 git 历史的测试演进中；
- 测试内 `goal_distance_delta_m` 两个期望值初算错（横向偏移使终点离动作目标**更远**）——修正断言
  后才跑 RED 存档；
- P3 驱动器输出文件名冲突：attempt2/3 与 A2 覆盖了前次 JSON——从控制台日志抢救恢复
  （`attempt1_B_75cm_default.json`、`attemptA_real_model_wedged.json`），后续运行已改名；
- P3 驱动器 `start_pose` 字段初版误记为结束后位姿——修正为真起点+补 `end_pose`（此前存档的字段
  含义以本报告为准）。
