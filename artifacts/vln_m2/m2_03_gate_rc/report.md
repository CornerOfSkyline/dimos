# VLN-M2-03-GATE-RC 验收报告（report.md）

分支 `task/vln-m2-03-gate-rc`（自 `task/vln-m2-03-final-gate` HEAD `cdf92fa` 切出；
main 未动、未合并、不进入 M2-04）。本轮仅处理评审提出的三项问题；
M1/M2 原有源码零修改（改动仅在 `mission_planner.py` 纯库、其测试与文档）。

## P1：SkillSelector grounding 约束（RED 4 项 → GREEN）

**复现的缺陷**（`rc_reproduction_red.log`：13 RED）：
- **PENDING+grounded=False 仍路由坐标运动**（RED-实机级）：GATE 代码只对 UNRESOLVED
  设防——归档的 policy-mode 实机运行就在 grounded=False 上选了 move_to（缺陷在实机
  出现过，本轮测试把它钉死）；
- 空白指令（"   "）通过了类型校验（名字/类型对、内容为空）；
- 无可执行路由返回**空串**（调用方可能误读为"无意见"而非"不能走"）。

**修复后的路由规则**（`select` 重写）：
1. **grounded=False 永不路由坐标运动**——任何子任务状态，`success_verifiable` 的
   运动候选直接跳过（PENDING 与 UNRESOLVED 一视同仁）；
2. **语义 VLN 未 ground 时允许**——这正是它的设计用途——但必须有**合法指令**
   （非空白字符串，可解析为路线）；
3. **无可执行路由 → `observe`**（"no executable route … observe/await
   clarification"）——总是给出可执行的安全答案；
4. **双候选场景分叉测试**（`test_dual_candidate_grounding_divergence`）：同一个
   move_to+active_vln 双候选子任务，grounded=True 路由 move_to（Scenario B 理由），
   grounded=False 路由 observe——**选择由 grounding 事实驱动**。语义参数变体
   （VLN 指令）在未 ground 时正确路由 active_vln（6 项新测试锁定）。

## P2：反馈身份校验（RED 9 项 → GREEN）

**复现的缺陷**：
- RUNNING/STOPPING **豁免身份检查**（无关 run 的 interim 报告能把本子任务翻成 RUNNING）；
- **任意 run 的 CANCELLED 都被当成本任务取消**（无关 run 的取消快照可伪造终止）；
- **无绑定的快照照常裁决**；
- 终态 COMPLETED **无 finished_at 时间证据**也判成功；
- 身份被拒的观察**吞掉一次尝试预算**（attempts 在身份门前自增）；
- 同步工具（move_to）**无调用身份**——GATE 驱动器靠虚构 VLN run
  （"DRIVER_MOVE_TO_ANALOGUE"）挤过 run 门，说明库本身没有诚实的同步调用路径。

**修复后的身份语义**（`snapshot_is_current` 重写 + `bind_call`/`call_result_is_current` 新增）：
- **身份先行**（一切观察——interim/终态/取消——先过身份门）；被拒观察**不吃尝试**
  且不改子任务状态（`ignored: …`）；
- **CANCELLED 只从本尝试绑定的 run 生效**——无关 run 的取消不能伪造（绑定 run 的
  用户取消仍压倒一切判据）；
- RUNNING/STOPPING 同样查身份（无关 run 的 interim 不改状态）；
- **终态成功需时间证据**（finished_at 数值、不早于绑定时刻；缺失→UNCERTAIN
  "no time evidence"）；
- **双身份体系**：`bind_run`（VLN run 快照）与 `bind_call`（同步工具自己的返回）；
  call 结果绝不携带 VLN run_id（携带即"fabricated"拒收）；run 快照打到 call 绑定的
  尝试上是**身份伪装**（masquerade）拒收——GATE 驱动器当年的虚构手法从此结构上
  不可用。move_to 的成功判据 = 调用自身完成声明 + 外部判据（与 run 路径同款反翻转：
  调用未完成 + 判据过 → FAILED + CONFLICT 行）。

## P3：实验证据口径（复核文件 `l1_displacement_reverification.md`）

1. **Agent 侧授权门控 vs MCP 服务端能力仲裁——区分明确**：本轮 L1 证据
   （`mcp_move_to_calls.json` 六次）走的是 **MCP 服务端**（`POST /mcp` tools/call →
   `handle_request` → `CapabilityRegistry.acquire`（CAP_MOVEMENT 互斥）→ worker →
   `move_to`）。这证明的是**服务端能力仲裁**下真实技能可被合法调用。**Agent 侧
   授权门控**（`agent.py _mcp_tool_call` 的产物回合拒绝、武装账本、agent_send
   拒绝、epoch）在这些调用中**未经过**（调用者是我们，不是 LangGraph Agent）——
   原文"**M1 门控全程保留**"的表述把两层混为一谈，**修正为**："MCP 服务端能力
   仲裁全程经过（每次调用都有 acquire/释放）；Agent 侧门控不在本证据路径上
   （其零回归由 M1 专项单测证明，不由 L1 调用证明）"。
2. **L1 位移复核——原 5.7m 主张作废**：两端口径都有错——终点 (8.38,-11.17) 是
   调用后 ~9 分钟的 odom 读数（期间其他活动又移了机器人），不是 move_to 的终点；
   权威终点是服务器返回的 (3.45,-13.57)。修正口径（调用瞬间帧元数据位姿
   (8.152,9.557) → 服务器终点）：**净位移 23.60 m**。运动真实性反而更强
   （101.3s、15 次 path_following、16 次 initial_rotation 状态转移），但数字
   必须按正确口径报告。
3. **"已调用"≠"成功到达"明确分开**：六次 L1 调用**零次到达**（1 次 timeout +
   5 次 cancelled-or-failed，无一次 "Accepting as arrived"）。表述修正为
   "真实 move_to 经合法路径**已调用**且真实执行；**成功到达**未在 L1 证据中
   出现"——任何引用不得写成"实机验证了 move_to 导航成功"。无复杂新场景、
   无成功率宣称。

## 验证

- 新增 RED→GREEN 单测：`test_gate_rc.py` **17/17**（RED 复现存档
  `rc_reproduction_red.log`：13 failed / 4 passed）；
- 既有测试同步到新契约（原因逐条在提交信息记录）：`test_mission_planner.py`
  的 `_bound_snapshot` 补时间证据（终态快照默认带 finished_at）、两条 select
  断言更新到 observe 回退与新理由文案；`test_gate_mission_correctness.py` 的
  `_travel` 绑定 run + `_snapshot` 默认时间证据；`test_gate_validation.py` 一条
  空串断言更新为 observe 回退——**全部是行为增强驱动的口径更新，无放松**；
- **全量回归 367 passed / 0 failed / 3 deselected**（GATE 基线 350 + RC 17）；
- ruff（全目录）All checks passed；mypy（mission_planner.py）0 errors；
  `git diff --check` clean；
- M1/M2 原有源码零修改（改动 = mission_planner.py + 4 个测试文件 + 文档）；
  LCM 环境性失败单列（历轮口径）；未操作真实 Go2；栈未重启。

## Git

- 分支 `task/vln-m2-03-gate-rc`；**双通道字节级验证**：GitHub API
  `git/ref/heads/task/vln-m2-03-gate-rc` == `git ls-remote origin` == 本地 HEAD ==
  **`6e388e6c29059e5783c743aa003a76c133365ddd`**（内容提交）；
  main 未动（两端均 `4864aeb`）；无 --force。
- 停止等待最终合并审核。不合并 main。
