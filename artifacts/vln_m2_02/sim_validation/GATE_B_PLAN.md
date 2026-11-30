# Gate B 测试方案（冻结）— VLN-M2-02-SIM-VALIDATION

- **任务**：VLN-M2-02-SIM-VALIDATION（Gate B）
- **被测代码**：`3a384bd89874111306bd8cdaa97aa1230d8729ca`（PR #7 最终 head，Gate A ACCEPTED 绑定 SHA）
- **测试日期**：2026-11-30（见 `gateb_results.json` 时间戳）
- **性质**：只读测试。不修改仓库、不向 `task/vln-m2-02-halt-loop-integration` 追加提交、不合并 PR、不启用 V2 全局默认配置、不连接真机。
- **冻结声明**：本文件在 B1–B7 执行前冻结；执行中的任何偏离必须在结果报告中逐条说明（不得事后放宽标准）。

## 1. 环境勘察结论（执行前）

| 项 | 结论 | 证据 |
|---|---|---|
| 仓库/代码 | 工作树 HEAD = `3a384bd`，tracked 文件干净 | `git rev-parse HEAD`、`git status --porcelain`（记录于每个 stack_meta） |
| 已有仿真栈 | 正在运行（2026-11-26 起）：`unitree-go2-agentic-activevln-cockpit` + MuJoCo office_555，MCP :9990，zenoh 默认总线（odom 静止于 pos≈(3.781, −2.898), yaw≈154.4°） | `ps`、`ss`、`dimos topic echo odom`（默认总线） |
| 隔离方式 | 新栈使用 **私有 zenoh 发现组** `224.0.0.230:7446`（GlobalConfig 明确其用于“同一机器并行会话隔离”）、私有 `--zenoh-domain gateb_<rand>`、独立 MCP 端口（9991–9995）；不执行 `dimos stop`，不触碰既有栈 | `gateb_lib.py`、`stack_meta.json` |
| 启动方式 | `dimos --simulation --zenoh-scout-addr … --zenoh-domain … run unitree-go2-agentic-vln --vln-policy <activevln|streamvln> --disable agent --disable web-input --disable speak-skill --disable rerun-bridge-module --disable rerun-web-socket-server --mcpserver.port <p> …` | `gateb_lib.py Stack.cmd()` |
| 控制接口 | MCP JSON-RPC（`McpAdapter`）：`active_vln`/`stream_vln`、`get_vln_task_status`、`stop_active_vln`/`stop_stream_vln`；观测：zenoh 流 `tele_cmd_vel`、`cmd_vel`、`odom` | 冒烟运行 `runs/smoke/activevln` |
| 策略服务 | ActiveVLN vllm :8003（GPU1）、StreamVLN 官方服务器 :5801（GPU0）**只读复用**；不启动新的模型服务（GPU 余量不足，且复用不影响仿真隔离） | `ss`、`nvidia-smi` |
| 仿真资产 | `~/.local/share/dimos/repo/data/{mujoco_sim,mujoco_office_555}`（既有栈同源）；子进程环境必须 **unset `VIRTUAL_ENV`**（否则 `get_data_dir` 选择空 venv 目录并尝试联网克隆） | 冒烟失败日志 + 修复后成功 |
| 真机 | 未连接，无任何真机接口调用 | — |

## 2. 测试矩阵（B1–B7，冻结）

配置变体只通过 CLI 覆盖注入每个测试栈；**代码默认值不变，V2 默认仍关闭**。

| ID | 场景 | Profile（栈级覆盖） | 指令 | 停止动作 | 每策略次数 |
|---|---|---|---|---|---|
| **B1** | 正常运动，不误终止 | NORMAL：`execution-mode=supervised`、`recovery-enabled=true`、预算默认（blocked 3 / safety 3 / no-progress 5 / min-progress 0.05 m / min-turn 15° / time 180 s）、`max-turns=4` | “walk forward” | 无 | 1 |
| **B2** | COMPLETED 但无进展 → HALT | NOPROG：`recovery-min-progress-m=10.0`、`recovery-no-progress-turn-budget=2`、`max-turns=5` | “walk forward” | 无 | 1 |
| **B3** | 连续受阻（真实 PD 步超时）→ REOBSERVE → HALT | BLOCKED：`step-timeout=0.4`、`recovery-blocked-budget=2`、`max-turns=5` | “walk forward” | 无 | 1 |
| **B4** | 时间预算（动作后检查点） | TIME：`recovery-time-budget-s=0.01`、`max-turns=2` | “walk forward” | 无 | 1 |
| **B4-pre** | 时间预算（派发前检查点） | TIMEPRE：`recovery-time-budget-s=0.0`、`max-turns=2` | “walk forward” | 无 | 1 |
| **B4b** | 时间预算（动作后/轮边界检查点） | RACE：`recovery-time-budget-s=4.0`、`max-turns=4` | “walk forward” | 无 | 1 |
| **B5** | 用户取消（运动进行中） | NORMAL（同 B1） | “walk forward” | 运行 ≥6 s 后 `stop_*` | 1 |
| **B5b** | 取消与截止时间并发竞争 | RACE：`recovery-time-budget-s=4.0`、`max-turns=4` | “walk forward” | 3.7 s 时 `stop_*` | 3 |
| **B6** | 双 Skill 一致性 | = B1/B2/B4/B5 的 StreamVLN 复跑 | 同上 | 同上 | 分析项 |
| **B7** | 终止后无迟到运动（汇总） | 所有已终止 episode | — | — | 分析项 |

> B3 的“受阻”由真实 PD 动作超时（`step_timeout=0.4 s < 动作收敛时间`）构造：动作确实执行、确实未在步预算内完成并返回 TIMEOUT（adapter 将其归入 blocked 分支），**不关闭 costmap 预检**。报告中如实标注该构造方式。

## 3. 量化验收标准（冻结）

每 episode 记录：状态时间线（CREATED→RUNNING→STOPPING→终态；含 stage/turn/disposition）、`tele_cmd_vel`/`cmd_vel`/`odom` 全量带时间戳轨迹、`get_vln_task_status` 最终快照（run_id、state、termination_reason、error_message、finished_at、last_feedback）、MCP 工具返回文本、停止请求/返回时间。

| 编号 | 标准 | 阈值/判定 |
|---|---|---|
| **Q1** | 终态与原因精确匹配 | B1: `COMPLETED`；B2/B3/B4/B4-pre/B4b: `FAILED` + `EXECUTION_ERROR` 且 `error_message` 分别含 “no effective motion” / “blocked” / “time budget”；B5/B5b(取消生效时): `CANCELLED` + `USER_CANCELLED` |
| **Q2** | HALT 反馈 | B2/B3/B4/B4-pre/B4b 最终 `last_feedback.recommended_disposition == "HALT_AND_REPORT"`；所有 episode `last_feedback.run_id` == 最终 run_id |
| **Q2b** | 派发前 HALT 无动作 | B4-pre：终态前无任何 `tele_cmd_vel` 非零样本，`last_feedback.execution_status == "NOT_RUN"`（不伪造动作结果） |
| **Q3** | 终止后无迟到非零指令 | `finished_at + 0.20 s` 之后不存在 `|v|>0.01 m/s` 或 `|w|>0.01 rad/s` 的 `tele_cmd_vel` 样本 |
| **Q4** | 零速释放 | `finished_at` 后 1.0 s 内存在 `(0,0)` 的 `tele_cmd_vel` 样本 |
| **Q5** | 终止后静止 | `finished_at` 后 settle=3 s 内 odom 位移 ≤ 0.05 m 且 `|Δyaw|` ≤ 5° |
| **Q6** | B1 正常运动 | 终态 COMPLETED；odom 位移 ≥ 0.10 m；至少 1 条 `execution_status=COMPLETED` 反馈；无 HALT 反馈 |
| **Q7** | 取消时延 | B5：`stop_*` 返回 → 最后一个非零 `tele_cmd_vel` ≤ 2.0 s |
| **Q8** | 并发竞争规则 | B5b：若 `stop_returned_at < finished_at` 则必须 `CANCELLED`；若 `FAILED`，则 `stop_returned_at ≥ finished_at − 0.10 s`（提交先于取消到达） |
| **Q9** | 跨栈隔离 | 以本栈 run_id 查询既有栈 MCP :9990 → 必须返回 “no … run”（不得命中）；查询本栈 MCP → 必须返回该快照 |
| **Q10** | 双 Skill 一致 | StreamVLN 在 B1/B2/B4/B5 的场景判定与 ActiveVLN 同构（Q1–Q7 全过） |

**Gate B 验收建议规则（预登记）**：B1–B5（含 B4-pre/B4b，双 Skill）+ B6 + B7 全部满足 Q1–Q10（含 Q2b） → 建议 Gate B PASS；任一 P0 项（Q1–Q5、Q8、Q9）失败 → 建议 Gate B FAIL 并形成独立缺陷修复任务（不修改被测分支）。

> **冻结前可行性核查（2026-11-30，非正式结果）**：B4 的 0.01 s 预算在真实栈上于**第一个动作执行后**触发 HALT（预算时钟在首个动作派发前的检查点起算，故 0.01 s 在派发时尚未耗尽）；因此正式矩阵新增 B4-pre（预算 0.0 s）专门覆盖**派发前检查点**，并把 B4 的标签修正为“动作后检查点”。该修正在正式 B1–B7 执行前完成并冻结；可行性运行日志保留于 `runs/activevln/time/`。

## 4. 执行与证据

- 驱动脚本：`tools/gateb_lib.py`（栈管理 + 轨迹记录 + 指标计算）、`tools/gateb_run.py`（矩阵执行）、`tools/gateb_smoke.py`（可行性冒烟）。
- 每个 profile 一个隔离栈、独立目录：`runs/<policy>/<profile>/`（`stack.log`、`stack_meta.json`、`stack_stop.json`、`ep_<id>/episode.json`）。
- 汇总：`gateb_results.json`、`gateb_report.md`；缺陷清单：`gateb_defects.md`（若有）。
- 不修改仓库 tracked 文件；所有脚本与日志位于本目录（untracked evidence）。