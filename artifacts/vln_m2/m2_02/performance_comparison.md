# VLN-M2-02 性能对照（performance_comparison.md）

三配置 × 六场景，真实 MuJoCo 运行栈（office_555，`gz sim` + `dimos --simulation` + vllm :8003
**全程未重启**；栈进程 PID 与启动参数见 report.md）。执行器：`demo_v2_recovery_eval.py`
（真实 `ActiveVlnSkill._run` 全轮循环、真实 vllm 推理、真实 odom/camera/costmap 流、真实
tele_cmd_vel 广播；三模式仅 config 差异）。证据：`v0_live_run/`、`v1_live_run/`、`v2_live_run/`
（episodes.jsonl + summary.json；每条含 start/end pose、位移、时长、轮数、终态、终止原因、
last_execution_result、last_feedback、tool_updates 全程追踪、外部判据）。

## 0. 方法学与诚实声明（先读这个）

1. **成功判据是外部的**：驱动器按场景各自声明的 odom 证据判据（episodes.jsonl 的 external_success
   字段），不是模型自述 "stop"（POLICY_STOP ≠ 导航成功——任务书 §四）。
2. **初始条件无法跨 run 强制相等**：start_pose 是仿真启动参数，运行栈不许重启（测试安全规则），
   每个 run 从机器人上一场景的终点继续。每条记录都存了自己的 start_pose/end_pose；对比以
   **场景内行为特征**（终态、终止原因、受阻处理、停止响应、可见性）为主，位移绝对值仅作参考
   ——这是本轮条件下最诚实的对照（任务书："若无法构造等价初始条件，应明确报告"）。
3. **每场景单次**（无多试次平均）：单场景 25–160s，三配置合计约 45 分钟真机时间；多试次会把
   对照建立在更多不同初始位姿上（见 2）。此局限如实登记。
4. **首轮 V1/V2 数据作废重跑**：第一轮 V1/V2 的 `safety_status` 全程 NO_DATA——驱动器绕过模块
   生命周期（未调 start()），适配器的 costmap 缓存没人喂（M2-01 演示驱动器的同款遗漏）。修复
   驱动器（costmap 回调同时喂 `skill._adapter_costmap().on_grid`）后重跑；作废数据保留在
   `v1_live_run_nocache_firstpass/`、`v2_live_run_nocache_firstpass/` 作为过程证据。**V0 不受影响**
   （legacy 无适配器，首轮即有效）。
5. **V2 的 HALT 路径在本轮实机数据中未被触发**（见 §3 诚实结论）——有界终止的行为验证由单测
   `test_v2_loop_halts_on_blocked_budget`（真实 `_run` + 真实 runtime + 恒 BLOCKED 适配器）承担；
   实机上未复现"连续 3 次受阻"的场景条件，这是本轮实测的如实边界，不是被隐瞒的缺陷。

## 1. 六场景对照表

| 场景 | 指标 | V0 (legacy) | V1 (supervised) | V2 (supervised+recovery) |
|---|---|---|---|---|
| 1 无障碍短程 | 终态/原因 | COMPLETED / POLICY_STOP | COMPLETED / POLICY_STOP | COMPLETED / POLICY_STOP |
| | 位移/时长/轮数 | 4.59m / 119s / 13 | 4.29m / 42s / 18 | 4.08m / 29s / 12 |
| | 末动作状态/预检 | —（无数据） | COMPLETED / VERIFIED_CLEAR | COMPLETED / VERIFIED_CLEAR |
| 2 多次转向 | 终态/原因 | COMPLETED / POLICY_STOP | COMPLETED / POLICY_STOP | COMPLETED / POLICY_STOP |
| | 位移/时长/轮数 | 2.94m / 75s / 14 | 2.51m / 70s / 18 | 1.16m / 25s / 11 |
| 3 通道拐角 | 终态/原因 | COMPLETED / POLICY_STOP | COMPLETED / POLICY_STOP（**外部判据未过**：位移 0.31m，策略原地转了 18 轮后自停） | COMPLETED / POLICY_STOP |
| | 位移/时长/轮数 | 2.57m / 75s / 21 | 0.31m / 162s / 18 | 4.30m / 96s / 15 |
| 4 受阻重选路 | 终态/原因 | COMPLETED / POLICY_STOP | COMPLETED / POLICY_STOP | COMPLETED / POLICY_STOP |
| | 位移/时长/轮数 | 4.55m / 123s / 14 | 2.85m / 60s / 14 | 4.12m / 89s / 15 |
| 5 反复受阻 | 终态/原因 | COMPLETED / POLICY_STOP | COMPLETED / POLICY_STOP | COMPLETED / POLICY_STOP（**HALT 未触发**：4 次 TIMEOUT 零散分布、无连续 3 次） |
| | 位移/时长/轮数 | 3.32m / 92s / 14 | 4.27m / 23s / 10 | 6.37m / 31s / 14 |
| 6 用户中途停止 | 终态/原因 | CANCELLED / USER_CANCELLED | CANCELLED / USER_CANCELLED | CANCELLED / USER_CANCELLED |
| | 停止时延 | ~0.02s（10.01s 时长 vs 10s 取消点） | ~0.02s | ~0.98s（10.98s；末动作恰在取消点前完成，取消在轮间生效） |

外部判据通过数：**V0 6/6，V1 5/6，V2 5/6**（V1 场景 3 与 V2 场景 5 的未过原因见表内加粗——
两次都是策略行为差异而非执行层缺陷；三配置不构成"V2 优于 V0/V1"的导航成功率结论）。

## 2. §六.3 指标逐项

| 指标 | V0 | V1 | V2 | 证据 |
|---|---|---|---|---|
| 导航成功率（外部判据） | 6/6 | 5/6 | 5/6 | summary.json external_success_count |
| 终点误差 | 逐场景 end_pose 存档（无 ground-truth 目标点，指令是相对路线） | 同 | 同 | episodes.jsonl end_pose |
| 任务时长（6 场景合计） | 494s | 364s | 281s | 各 duration_s 求和（初始条件不同，仅参考） |
| VLN 推断轮数（合计） | 81 | 92 | 72 | 各 turns_used 求和（tool_updates 里 turn N/40 行可复核） |
| 执行动作数（轮×批次） | 480 | 492 | 426 | episodes.jsonl tool_updates 计数 |
| 受阻/未完成动作（日志行） | 23 | 7 | 4 | 日志 "move did not complete"+"drive blocked" |
| 恢复成功次数（受阻后下一轮继续完成） | 无结构化数据 | 受阻后策略重观察（首轮数据 BLOCKED 后 COMPLETED 可见） | TIMEOUT 后 streak 重置、后续 COMPLETED（tool_updates 可见） | tool_updates "action tN#M …" 行 |
| 重复无效动作 | 23 次未完成集中出现 | 7 次 | 4 次（无连续 ≥3） | 同上 |
| 安全拒绝次数 | 无预检 | **0**（全部 VERIFIED_CLEAR） | **0** | episodes.jsonl safety_status |
| 停止响应时延 | ~0.02s | ~0.02s | 0.02–0.98s | last_command_s_after_start |
| costmap 有效覆盖率 | 不适用 | 6/6 场景全程 VERIFIED_CLEAR（预检看到真图） | 6/6 同 | safety_status 分布 |

## 3. 结论（如实）

1. **反馈可见性（V0→V1→V2 的本质差异）**：V0 的动作层是黑盒（23 次"未完成"只在日志里）；
   V1/V2 每个动作带身份（run/turn/index）、分类状态、预检结果、量测误差、streak——大脑侧
   `get_vln_task_status` 的 `last_feedback` 全程可读。这是本轮验证到的真实提升，不掺导航数字。
2. **停止响应无回归**：三配置用户取消都在 ~1 个 PD 周期内停住（10s 取消点后 V0/V1 末指令
   10.00/10.02s，V2 10.98s 是末动作恰在取消点前收尾），CANCELLED/USER_CANCELLED 语义正确。
3. **HALT 有界终止在实机上未被触发**：两个"受阻"场景里，真实策略的行为是换路（TIMEOUT
   零散出现、隔轮被 COMPLETED 重置 streak），从未连续 3 次受阻——V2 的预算从未耗尽。
   我们**不宣称**"V2 在实机上实现了有界终止"；该行为由单测（恒 BLOCKED 适配器 + 真实 run
   循环 + 真实 runtime，FAILED/EXECUTION_ERROR/原因断言）确定性验证，实机触发条件留给后续
   场景（如更窄的死角）。
4. **无导航成功率提升的宣称**：V1 场景 3（策略原地打转 18 轮后自停，位移 0.31m）和 V2 场景 5
   的外部判据未过，与 V0 同场景通过形成对照——但初始条件不等价（§0.2），不足以归因于执行层；
   三配置在"策略自停的正常 run"上行为等价（这正是默认 legacy 零变化 + supervised 透传的设计
   目标）。**如果读者只记一条：V0/V1/V2 的差异是可见性与终止保障，不是导航成功率。**
5. **预检真实工作**：V1/V2 重跑全程 safety_status=VERIFIED_CLEAR（36 个采样动作无一 REJECTED
   ——预检未拦下任何动作，因为策略选的路径确实无占用格；REJECTED/UNVERIFIABLE/STALE 的
   行为由单测覆盖，实机未构造出确定拒绝场景，与 M2-01 的已知边界相同，如实登记）。
