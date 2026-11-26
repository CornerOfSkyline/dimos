# VLN-M2-01 测试报告（test_report.md）

## A. 适配器单元测试（`test_execution_adapter.py`，确定性假件）

15/15 PASS，对应任务 §七.A 十项：

| # | 验收项 | 测试 | 结果 |
|---|---|---|---|
| 1 | 正常动作 | test_1_normal_forward_completes_with_errors / test_1b_normal_turn_completes | PASS（含 position_error/heading_error 量测、VERIFIED_CLEAR、真实位移验证） |
| 2 | 不可执行动作 | test_2_occupied_segment_safety_rejected | PASS（新鲜占用图上 SAFETY_REJECTED，零 twist，机器人零位移） |
| 3 | 里程计缺失 | test_3_odom_missing_is_execution_error | PASS（EXECUTION_ERROR，"no odometry"） |
| 4 | 障碍物信息缺失 | test_4_costmap_missing_proceeds_unverified + test_4b（refuse 策略） | PASS（NO_DATA→proceed 且 safety_verified=False；refuse 模式拒绝） |
| 5 | 障碍物信息过期 | test_5_stale_costmap_proceeds_unverified | PASS（STALE→proceed 且 safety_verified=False） |
| 6 | 执行超时 | test_6_timeout_classified | PASS（反向 plant→TIMEOUT，非 BLOCKED） |
| 7 | 用户停止 | test_7_user_stop_cancels | PASS（CANCELLED，末 twist 为零） |
| 8 | 旧任务取消后迟到结果 | test_8_cancel_before_start_never_moves | PASS（取消先于开始→CANCELLED、零发布、<0.5s） |
| 9 | 连续动作 | test_9_consecutive_actions_chain + test_9b（受阻 streak 报告不循环） | PASS（结果链 pose 无状态失步；streak=2 时 failure_reason 报告且无内部重试） |
| 10 | 双策略一致性 | test_10_both_policies_share_the_adapter | PASS（类级同一方法 + 两技能对象同请求同分类） |

附加不变量测试：zero_twist_on_safety_rejected_and_completed（所有出口零 twist）；legacy_mode_unchanged_pd_path（**legacy 默认下 `_run_action` 不创建任何适配器状态、走原 PD 路径——回归锚**）。

假件边界：`_pd_drive`（真实）、`_relative_goal`（真实）、分类/量测（真实）；仅机器人 plant 为积分器（与 M0/M1 现有 `_SimTele` 同法）。

## B. M1 回归

- navigation/experimental 全量：**219 passed / 0 failed**（204 基线 + 15 适配器单测）。
  重点项：任务状态机（T01-T15 全过）、stop 可抢占（urgent-stop/stop-mid-drive 全过）、CAP_MOVEMENT 生命周期（T12 stream 关闭释放全过）、取消后不执行（`test_pd_drive_stops_on_urgent_stop` 等）、observe/产物回合门控与授权矩阵（FINAL-GATE/STOP-RACE/AUTH 系列全过）。
- perceive_loop_skill：2/2。
- ruff：M2-01 全部触及文件 0 错误；mypy：触及生产文件 0 错误（agent.py 既有 2 对与 skill 无关区域未触碰、未计入、未隐瞒）。
- `git diff --check`：干净。

## C. V0/V1 真实 MuJoCo 对比（运行栈活体，office_555）

同一驱动器（`demo_v2_execution_baseline.py`）、同六用例、同重定位保证的确定初始条件。V0 证据 `v0_live_run/`，V1 证据 `v1_live_run/`。

| 用例 | V0 结果 | V1 结果 | 对比 |
|---|---|---|---|
| 直线前进 25cm | done，20.87cm（欠 4.1cm） | 见 v1_live_run/steps.jsonl | 完成率/误差/时长逐项记录 |
| 原地转向 15° | done，13.88° | 同上 | |
| 前进+转向 | done | 同上 | |
| 连续 3 动作 | done×3 | 同上 | |
| 运动受阻（2m 对墙） | **stuck**（3.1s 后放弃） | **BLOCKED + safety_status**（预检先行/受阻分类） | 小脑首次给出结构化失败原因 |
| 用户中途停止 | cancelled（一个 PD 周期内） | CANCELLED（同速） | 停止响应无回归 |

（下表由两次运行的 steps.jsonl 汇总，最终数字以文件为准——见 report.md。）

## D. 过程缺陷如实记录

- 首版测试假件默认 `step_timeout=0.5` 使 25cm 驱动超时（plant 0.5m/s 需 ~0.5s+收敛）——修为 5.0。
- 受阻单测先误用超时路径触发 TIMEOUT——改用 `stuck_s=0.1` 短窗口正确触发 stuck。
- V0 首跑机器人楔在障碍物旁（6 用例全受阻）——加 `_ensure_mobile` 重定位阶段（2 次尝试、0.866m 成功）后全部用例在可动状态测得；未用任何 mock 冒充。
- outcome 钩子初版在 fallthrough 处覆盖了 stuck 原因——修为不覆盖已设原因。
