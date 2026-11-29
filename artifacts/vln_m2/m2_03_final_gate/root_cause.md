# VLN-M2-03-GATE 根因分析（root_cause.md）

分支 `task/vln-m2-03-final-gate`（自 M2-03 `a7662fc`）。方法论：先复现（RED 存档
`p1_p3_reproduction_red.log`：修复前 10 failed / 10 passed）→ 修复 → 全绿。

## 缺口 1：adjudicate 的判据翻转（P1 的核心缺陷）

**复现**（`test_gate_mission_correctness.py`）：
- **FAILED + criterion=True → SUCCEEDED（RED）**：`success_verifiable` 工具的分支
  `verified = criterion_check(...)` 在终态检查**之前**执行——一次“取消或失败”的运行只要位姿
  恰好落在容差内就被判成功。实机已出现过这个形状（M2-03 blocked 变体：锚点=墙前 0.008m，
  判据过而 run 已 HALT——当时靠 HALT 分支的顺序侥幸没翻转，但 FAILED 无 HALT 的路径会翻）。
- **HALT + criterion=True → SUCCEEDED（RED）**：同根因。
- **冲突无记录（RED）**：判据说成功、执行说失败时，evidence 轨迹只写“success criterion
  verified”——冲突本身消失了。

**根因**：原实现的授权顺序是“判据先行、终态垫后”。M2-03 设计里场景 D 的规则
（“COMPLETED 不是成功”）只对**不可自证**工具生效，对可自证工具（move_to）直接放行
criterion——而 criterion 检查的是**位姿事实**，不看**运行终态**：一次被取消/失败/中途停止的
导航，机器人可能恰好停在容差内（取消即原地停止的语义下尤其常见）。

**修复**：裁决顺序重排为**证据层级**——(1) 身份（快照属于本次尝试吗）；(2) CANCELLED
优先一切；(3) RUNNING/STOPPING 不提前；(4) **终态失败证据（FAILED/HALT）权威高于判据**
（判据过也判 FAILED/BLOCKED，并写入 CONFLICT 行）；(5) 成功需要**两者同时**（健全终态
+ 判据通过）。POLICY_STOP/TURN_BUDGET 永不单独构成成功（不可自证工具下终态
POLICY_STOP→UNCERTAIN）。

## 缺口 2：mission 终态缺失 waiting_user（P3）

**复现**：FAILED+ask_user 的 mission 显示 `in_progress`（RED）——机器人静止等人，状态却
说“进行中”；CANCELLED+剩余 PENDING 也显示 in_progress（RED）。

**根因**：`overall_state` 的聚合规则是“没有 FAILED 才不是 failed、没有 PENDING 才不是
cancelled”——完全没考虑“停止但需要人”的中间态；且 PENDING 与 FAILED 并存时两个规则
互相让位落到 in_progress。

**修复**：状态机重写（含 **waiting_user**）：RUNNING 存在→in_progress；CANCELLED→
succeeded_partial/cancelled（无在跑即终）；FAILED/UNRESOLVED→按 policy 分裂
（abort→failed；ask_user→**waiting_user**）；纯 PENDING→in_progress；
BLOCKED/UNCERTAIN 挂起→waiting_user。命名空间与 VlnTaskRuntime 严格分离
（waiting_user ≠ RUNNING；测试锁定）。

## 缺口 3：反馈无身份绑定（P3）

**复现**：快照无 run_id/跨 run/过期时裁决照常进行（RED：`bind_run` 不存在）。

**根因**：adjudicate 收到的 dict 从不被问“这是哪次运行的快照”。M2 的 run_id 一直都在
快照里，但没人核对——跨 run 污染（上一 run 的迟到成功快照 adjudicate 新尝试）在
STOP-RACE（M1）与 streak 泄漏（M2-02）两轮都出过同型问题，任务层第三次重演。

**修复**：`Subtask.bind_run(run_id, at)` + `snapshot_is_current()`（身份三查：有 run_id、
匹配绑定、finished_at 不早于尝试起点）；adjudicate 入口先查（CANCELLED 豁免——用户停止
全局权威）；新尝试 rebind 使旧 run 的迟到快照自动失效。缺身份的快照→UNCERTAIN（不作
成功证据），原因入档。

## 缺口 4：参数校验只查名字（P2）

**复现**（`test_gate_validation.py` 全绿前的形态——部分在 M2-03 单测里已有名字检查，
但缺/类型/范围/必填全无）：`move_to` 无 x/y 通过（RED）；x="1.0"（字符串）通过；
x=NaN 通过；`look_out_for` 传字符串列表通过。

**根因**：`validate_call` 只比对参数名集合。LLM 提案的值域从未被验证——一个 NaN 坐标
会一路走到 MCP 才炸（或者更糟：被某层静默吞掉）。

**修复**：SkillSpec 增加 `required/types/ranges` 元数据（11 技能全部标注，move_to 的
x/y/degrees 带范围）；validate_call 四层（名字→必填→原始类型（bool 先于 int、数值必须
有限）→范围）。非法 LLM 预算（`_valid_budget`：有限+范围内，否则回落默认）与畸形提案
（`_proposal_is_wellformed`：非 dict/非 list/元素非 dict → 安全降级模板，零异常）同批修复。

## 附带发现（P4，记录非缺陷）

- **真实 move_to 的 CLI 30s 超时是假失败**：`dimos mcp call move_to` 的 HTTP read
  timeout=30s，而 move_to 阻塞至 100s+——CLI 返回 ReadTimeout 但技能在服务端继续跑完
  （栈日志 13:16:52 “MCP tool done” + 机器人移了 5.7m）。curl 直连同路径无此问题。
- **机器人 wedged 死角时 A* 栈的真实行为**：global planner 找到路径（“Found path 1.1x
  width”），local planner 因“Obstacle detected ahead”不发出运动，8s 后 stuck 判定→重规划→
  取消循环——move_to 返回“cancelled or failed”。这是该处境的诚实结果（证据入档）。
- **语义确认的模型错配**：vllm :8003 跑的是 ActiveVLN 导航策略（动作空间），拿它做
  VQA 式 YES/NO 判断得到动作序列输出——确认如实记 `false`（未确认）。通用判断应走
  cockpit 的 ollama qwen（本轮如实记录“确认未成立”，未换模型重跑——不掩盖）。
