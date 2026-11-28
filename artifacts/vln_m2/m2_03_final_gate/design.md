# VLN-M2-03-GATE 设计（design.md）

分支 `task/vln-m2-03-final-gate`（基线 M2-03 `a7662fc`）。本轮零 M1/M2 文件修改——
全部改动在 `mission_planner.py`（纯库）、其测试、评测驱动器与文档。

## 1. 裁决的证据层级（P1 修复后的授权顺序）

```
adjudicate(subtask, skill, snapshot, criterion_check):
  1. 身份      snapshot_is_current?        否→UNCERTAIN（"no evidence: …"）
              （CANCELLED 豁免：用户停止全局权威，任何 run 的取消都成立）
  2. CANCELLED                             →CANCELLED（判据无关）
  3. RUNNING/STOPPING                      →RUNNING（不提前成功）
  4. 终态失败证据（权威高于判据）：
       state==FAILED:
         disposition==HALT_AND_REPORT      →FAILED（"recovery budget"）
         action BLOCKED/TIMEOUT            →BLOCKED（policy 可换路）
         action SAFETY_REJECTED            →BLOCKED
         其他（裸 FAILED）                  →FAILED
       （无 state==FAILED 但 HALT）          →FAILED
       ★ criterion 同时为 True：判 FAILED/BLOCKED 不变，evidence 写入
         CONFLICT 行（"criterion satisfied but the run ended FAILED …"）
  5. 成功 = 健全终态 AND 判据：
       settled = COMPLETED 且 reason != TURN_BUDGET_EXHAUSTED
                 且（可自证工具 或 reason != POLICY_STOP）
       criterion_ok AND settled            →SUCCEEDED
  6. 无证据结局（POLICY_STOP/预算耗尽…）    →UNCERTAIN
```

设计要点：**为什么终态权威高于判据**——判据度量的是“位姿事实”（机器人现在在哪），
终态度量的是“这次运行有没有把机器人带到那里”。一次 cancelled/failed 的导航，机器人
可能恰好停在容差内（取消=原地停止）；把它判成功等于把“撞大运的失败”洗成完成。
冲突行让这种情形**可审计**而不是被静默仲裁。

## 2. Mission 终态语义（P3）

```
RUNNING 存在                       → in_progress
全 SUCCEEDED                        → succeeded
SUCCEEDED+CANCELLED                 → succeeded_partial（用户停了，前面的成果保留）
CANCELLED+其他非 RUNNING            → cancelled（停止即终局，剩余 PENDING 不算进行中）
FAILED/UNRESOLVED + abort policy    → failed（任务终结为失败）
FAILED/UNCERTAIN/BLOCKED + ask_user → waiting_user（机器人静止等人——不是进行中）
纯 PENDING（无失败/挂起）            → in_progress（尚未开始）
BLOCKED/UNCERTAIN 挂起              → waiting_user
```

与 VlnTaskRuntime 的命名空间**结构性分离**（单测锁定）：run 的 RUNNING 是“轮子里在转”，
mission 的 waiting_user 是“机器人站着，等人说话”。mission 状态永不写回 run 状态
（只读聚合）。

## 3. 反馈身份绑定（P3）

`Subtask.bind_run(run_id, at)`：大脑在启动 run 时绑定；`snapshot_is_current` 三查
（run_id 存在/匹配/finished_at ≥ 尝试起点）；adjudicate 入口执行；rebind 自动作废旧
绑定（STOP-RACE 的任务层等价物）。**缺身份的快照不是证据**——UNCERTAIN + 原因入档。
取消豁免的理由：M1 停止语义是全局的（epoch bump 跨 run 生效），任务层对齐。

## 4. 参数校验四层（P2）

SkillSpec 增 `required/types/ranges`；`validate_call`：名字 → 必填 → 原始类型
（bool 先于 int 判定；float 必须有限——NaN/inf 是路由错误不是合法坐标）→ 范围
（x/y ±100m、degrees ±360°）。候选各自校验（每个候选按**它自己的**签名验证参数）。
计划级：`_valid_budget`（非法预算回落默认，不抛异常）、`_proposal_is_wellformed`
（畸形提案降级模板）。纯库不变（AST 结构测试：无 mcp/requests/tele_cmd_vel/publish/
CAP_MOVEMENT/RpcCall/call_tool）。

## 5. 实验证据分级（P4）

**五级证据口径**（evidence_review.md 详表）：
- L1 真实 DimOS Skill 经公开合法 MCP 路径（用户指令→JSON-RPC→CAP_MOVEMENT→A*→运动）
- L2 驱动器的 move_to **analogue**（PD 直驱，非 A*）——M2-03 原实验，本轮**降级重标**
- L3 真实 VLN `_run` 循环（外部驱动器直连 topic）
- L4 真实 planner/selector 逻辑 + crafted 数据（单测）
- L5 假件（恒 BLOCKED 适配器等）

M2-03 原报告的“move_to 变体”是 **L2**（驱动器明说“the A* planner is not driver-side”
——但 task_comparison 未分级）。本轮补做 **L1**（六次真实 MCP move_to 调用，含一次
5.7m 真实位移）并把全部 L2 记录重标。技能选择实验补 **policy 模式**（候选双列、
selector 独裁、记录不含 launch-arg 断言）；observe 阶段拆分“取帧成功/语义确认成功”
（`--confirm-goal` 才跑真实 LLM 判断；否则如实记“未运行确认”）。
