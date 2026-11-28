# VLN-M2-03-GATE 验收报告（report.md）

分支 `task/vln-m2-03-final-gate`（自 M2-03 `a7662fc`；main 未动、未合并、未进
M2-04）。运行栈未重启；机器人运行前后均静止；未操作真实 Go2。

## 修复总览（RED→GREEN，证据存档）

| 阶段 | 缺陷 | 修复 | 测试 |
|---|---|---|---|
| P1 裁决 | 判据翻转终态（FAILED/HALT+判据→SUCCEEDED；冲突无记录） | 证据层级重排（身份→CANCELLED→RUNNING→**终态失败权威**→双条件成功）；CONFLICT 行入档 | `test_gate_mission_correctness.py` 20/20 |
| P2 校验 | 只查参数名（必填/类型/范围/预算/畸形提案全缺） | SkillSpec 元数据 + validate_call 四层 + `_valid_budget` + `_proposal_is_wellformed` | `test_gate_validation.py` 35/35 |
| P3 终态/身份 | 无 waiting_user；取消不传播；快照无身份绑定 | overall_state 重写（六态）；bind_run/snapshot_is_current/rebind | 同 P1 文件 + 原有测试更新 |
| P4 证据 | move_to analogue 冒充风险；选择被 launch 参数预设；观察无语义区分 | L1 真实 MCP move_to 六次（含 5.7m 位移）+ L2 重标；policy 选择模式；取帧/确认分层 | 实机证据入档 |

## 八问逐答（任务 §五 终验）

**1. 失败结果能否被成功判据错误覆盖？**
**不能（已修复并有 RED 证据）。** 裁决顺序中终态失败证据（FAILED/HALT）权威高于位置
判据：判据通过时结果仍是 FAILED/BLOCKED，且 evidence 写入显式 CONFLICT 行
（“criterion satisfied but the run ended FAILED; the execution verdict stands”）。
RED 复现：修复前 FAILED+判据=True 与 HALT+判据=True 都翻成 SUCCEEDED。
实机对照：M2-03 blocked 变体（位姿 0.008m 达标但 run HALT）在修复后判 FAILED 不翻案。

**2. 是否仍存在非法或不完整参数被接受？**
**不能。** 四层校验：必填（move_to 无 x/y、VLN 无 instruction 拒绝）；类型（字符串
坐标、bool 当 float、非 list 的 look_out_for 拒绝）；有限与范围（NaN/inf/±1e9/720°
拒绝）；逐候选各按己签名。计划级：非法预算（负/0/1e12/字符串）回落默认；畸形 LLM
提案（5 种形态）安全降级到模板，零异常。35 项测试锁定。

**3. Mission 取消、失败和等待用户的状态是否正确？**
**正确。** waiting_user 语义新增：FAILED+ask_user → waiting_user（机器人静止等人，
不再显示 in_progress）；CANCELLED+剩余 PENDING → cancelled（停止即终局）；FAILED+abort
→ failed；纯 PENDING → in_progress；全 SUCCEEDED → succeeded。命名空间与
VlnTaskRuntime 结构性分离（waiting_user ≠ RUNNING；mission 状态只读聚合、永不写回）。

**4. M2 反馈是否具有可靠的 run 身份绑定？**
**是。** `bind_run(run_id, at)` + 三查（run_id 存在、匹配本次尝试绑定、finished_at 不
早于尝试起点）；缺身份/跨 run/过期快照一律 UNCERTAIN（“no evidence: …”），绝不作为
成功证据；新尝试 rebind 自动作废旧 run 的迟到快照（STOP-RACE 的任务层等价）。取消
豁免（用户停止全局权威）与 M1 语义对齐。四个身份单测锁定。

**5. 实测是否调用了真正的 DimOS 导航 Skill？**
**是（本轮新增 L1 证据：六次真实 move_to 经公开合法 MCP 路径）。** 链路完整：
操作者 JSON-RPC → McpServer CAP_MOVEMENT 仲裁 → worker → 真实 `move_to` → A*
（global planner 找路径）→ 阻塞返回 → 栈日志三件套（MCP tool call / SKILL
duration_ms / MCP tool done）。最好证据：54.4s 真实执行、**机器人 5.7m 真实位移**。
其余五次因机器人处于死角而“cancelled or failed”（planner 找到路径、local planner
被障碍检测停住、stuck 循环——栈日志诊断入档）。**M2-03 原实验的“move_to 变体”重标
为 L2（PD analogue，非 A* Skill 执行）**——原记录的判据真实但口径需升级，已在
evidence_review.md 重标。诚实边界：L1 正样本“goal reached”未获得（死角所限），列为
未验证。

**6. 实测技能选择是否由策略产生？**
**是（policy 模式两案例）。** 候选列表同时含 move_to+active_vln，selector 独裁
（launch 参数只提供 groundedness 输入），选择理由入档（“Scenario B: …prefer the
self-verifiable coordinate navigation”），执行按 **chosen** 而非 launch 参数（原驱动器
按参数执行的 bug 由 KeyError 暴露后修复，日志保留）。scenario A（无合法坐标→observe）
的分叉由单测覆盖；实机两案例坐标均来自真实锚点故都选 move_to——如实说明。

**7. 语义目标是否经过实际确认？**
**区分记录，实测确认未成立（如实）。** 取帧成功（frame_captured）与语义确认成功
（semantic_confirmed）分开：`--confirm-goal` 时对活帧跑真实 LLM 判断——实测 vllm 的
ActiveVLN 策略输出动作序列（非 YES/NO），确认记 **false**，mission 落 waiting_user，
原始判断文本入档；未跑判断时记“semantic confirmation NOT run — no goal-condition
claim made”（observe 子任务 UNCERTAIN）。**未完成确认的情形从未被报告为完成**；
模型错配（导航策略≠VQA 模型）如实登记，正确工具（cockpit 通用 LLM）留待后续。

**8. M1 授权和停止是否零回归？**
**是。** 全量 **350 passed / 0 failed**（M2-03 基线 295 + GATE 55）；M1 授权与停止
专项（auth_closure/auth_gate ×2、vln_task、双 VLN skill）全绿；legacy 默认锚通过；
本轮全部改动在纯库/测试/驱动器/文档——**M1/M2 既有文件零修改**（git status 即证）。
L1 调用全程走公开 MCP 端点与能力仲裁，无 USER_COMMAND 伪造、无 CAP_MOVEMENT 绕开。
ruff/mypy/diff-check 全净。LCM 环境性失败单列（历轮口径）。

## 交付物

| 文件 | 内容 |
|---|---|
| `root_cause.md` | 四缺陷根因（判据翻转/终态缺失/身份缺失/校验层缺）+ 三项附带发现 |
| `design.md` | 证据层级裁决顺序、六态聚合、身份绑定、四层校验、五级证据口径 |
| `test_report.md` | RED 存档、20+35 新测试、原有测试口径更新说明、L1/policy/语义三层实机证据、回归 350/0 |
| `evidence_review.md` | 五级口径、M2-03 原证据逐条重标（L2 承认）、L1 六次详情、八问锚点表 |
| `report.md` | 本文 |
| `p1_p3_reproduction_red.log` / `p2_reproduction.log` | 修复前 RED 输出 |
| `real_move_to/` | L1 证据：调用记录 JSON + 栈日志/规划器轨迹提取 |
| `policy_selection/` | policy 模式两案例（JSON+日志） |
| `mission_planner.py` | 全部修复（纯库，AST 纯度测试锁定） |
| `test_gate_mission_correctness.py` / `test_gate_validation.py` | 55 项新测试 |
| `demo_m2_03_mission.py` | policy 模式 + confirm-goal 语义层 + 按 chosen 执行 |

## 状态矩阵

| 能力 | 设计 | 实现 | 单测 | MuJoCo | 备注 |
|---|---|---|---|---|---|
| 裁决不被判据翻转 | ✓ | ✓ | ✓（六例+冲突） | ✓（blocked 变体口径复用） | RED→GREEN |
| 参数四层校验 | ✓ | ✓ | ✓（35 项） | —（纯库） | |
| 六态 mission 终态 | ✓ | ✓ | ✓ | ✓（policy 案例见 waiting_user） | |
| 反馈 run 身份绑定 | ✓ | ✓ | ✓（4 项） | ✓（快照带 run_id 入档） | |
| L1 真实 move_to | — | ✓（实验） | — | ✓（6 次，含 5.7m 位移；正样本到达未验证） | 新增 |
| 策略产生选择 | ✓ | ✓ | ✓（分叉） | ✓（2 案例） | |
| 语义确认分层 | ✓ | ✓ | — | ✓（实测未成立——如实） | 模型错配登记 |
| M1 零回归 | ✓ | ✓ | ✓（专项） | ✓ | 350/0 |

## Git

分支 `task/vln-m2-03-final-gate`；**双通道字节级验证**：GitHub API
`git/ref/heads/task/vln-m2-03-final-gate` == `git ls-remote origin` == 本地 HEAD ==
**`76630d1f7339db99def353c3f7a052547fd829bc`**（内容提交，含全部代码/测试/证据）；
main 未动（两端均 `4864aeb`）；无 --force；工作区干净（仅用户未跟踪备份）；机器人静止。
（推送过程遇网络超时多次，独立重试成功；"Everything up-to-date" 未用作证据。）

本轮完成，停止等待审核。不合并 main，不进入 M2-04。
