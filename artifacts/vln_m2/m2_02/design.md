# VLN-M2-02 设计（design.md）

分支 `task/vln-m2-02-feedback-recovery`。前置：`../m2_01/design.md`（V0/V1 双路径、安全预检语义、
受阻分类）。本文档覆盖 §四（反馈桥）与 §五（RecoverySupervisor）的设计决策与理由。

## 1. 反馈桥：为什么是"运行时槽 + 遥测行"，而不是事件总线

**要求**（§四）：反馈必须能关联 run/turn/action；动作失败≠任务失败；POLICY_STOP≠导航成功；
不得新增事件总线或状态机。

**设计**：
1. **数据结构** `VlnExecutionFeedback`（12 字段，见 interface_spec.md §3）——纯数据类，`as_dict()` JSON-able；
2. **写入路径** `_publish_execution_feedback(handle)`：
   - `runtime.set_feedback(run_id, dict)` —— 快照旁路槽（锁内写、只读读、绝不触碰状态机字段）；
   - `tool_update("active_vln", "action t{n}#{i} {status} (safety {..}, streak {..})")` —— 仅**非 COMPLETED**
     动作发遥测行（COMPLETED 的每动作行会把 cockpit 刷爆：实测一次 40 轮 run 有 100+ 动作）；
3. **读取路径**：大脑/cockpit 经 `get_vln_task_status`（已有 @skill，无能力消耗）看到 `last_feedback`；
4. **为什么不做总线**：M1-01B 已证明 agent 队列的时序陷阱（重复执行缺陷）；引入新事件流会重新打开
   消费顺序问题。快照槽是**单值、幂等、可丢弃**的 —— 读的是"最近状态"而非"事件序列"，无排序问题。

**语义分界（显式写进代码 docstring）**：
- `execution_status` 是**动作级**（COMPLETED/BLOCKED/TIMEOUT/CANCELLED/SAFETY_REJECTED/EXECUTION_ERROR），
  与任务级 state（COMPLETED=正常结束≠到达）同名不同义 —— feedback 里两者并排出现，字段名区分；
- `recommended_disposition` 是**建议**：run 循环只消费 HALT_AND_REPORT（终止）与 CANCELLED（标记）；
  CONTINUE/REOBSERVE 不改变任何现有行为 —— REOBSERVE 描述的正是"下一轮重观察"这一既有事实，不是新指令。

## 2. 量测语义（缺口 3 修复后的投影）

- 参考系 = **动作开始时**的机器人朝向 yaw0（请求语义所在的系）：
  - `progress_delta_m`（反馈里）= max(0, -position_error_m)：请求量与实达量之差取正 —— "还差多少没走完"；
  - `position_error_m` = 请求前向位移 - 实达前向位移（初始系投影），**带符号**；
  - `lateral_offset_m` = 初始系横向偏移；
  - `heading_error_deg` = 请求转向角 - 实达转向角（转向动作的误差）；`heading_drift_deg` = 前进动作引起的朝向漂移；
  - `goal_position_error_m` = 终点位姿到请求目标点的欧氏距离；
- 无 odom 的动作（CANCELLED before start / EXECUTION_ERROR no-odometry）所有量测 None —— 诚实空值，
  绝不填 0。

## 3. RecoverySupervisor：预算而非状态机

**要求**（§五 R1–R6）：单次受阻→重观察；连续受阻/无进展/轮次+时间预算→有界终止；安全拒绝预算；
NO_DATA/STALE 按配置策略；CANCELLED 立即终止恢复；不得关闭预检恢复；不得无限重试。

**设计**：`observe(result, end_pose) → Disposition` 纯函数式的预算折叠器：

```
observe(result):
  if result.cancelled or result.status == CANCELLED: return CANCELLED        # R6 最先
  if result.status == EXECUTION_ERROR:                 return HALT_AND_REPORT  # 硬件级错误不恢复
  if result.status == COMPLETED:
      blocked_streak = 0; progress = |end_pose - last_pose|
      if progress < min_progress_m: no_progress_turns += 1 else: no_progress_turns = 0
      last_pose = end_pose
      # 连续"完成但原地"（磨蹭转向/微步）也是无进展
  elif result.status == SAFETY_REJECTED: safety_streak += 1; return REOBSERVE
  elif result.status in (BLOCKED, TIMEOUT): blocked_streak += 1; return REOBSERVE
  # 预算检查（任一命中 → HALT_AND_REPORT + halt_reason() 指明哪个预算）：
  if blocked_streak >= blocked_budget:                    halt("…consecutive blocked…")
  if safety_streak >= safety_reject_budget:               halt("…safety rejections…")
  if no_progress_turns >= no_progress_turn_budget:        halt("…no-progress turns…")
  if now - run_start >= recovery_time_budget_s:           halt("…time budget…")
  return CONTINUE
```

关键决策与理由：
- **预算默认值**（3/3/5/0.05m/180s）：连续 3 次受阻 ≈ 策略三次换路都失败（45° 转向都试过了）；
  5 轮无进展覆盖"每轮都 COMPLETED 但 5cm 位移"的磨蹭模式；180s 对 40 轮预算的典型 run 是 ~4x 上限，
  只有真正卡死才命中。全部 per-skill 可配（`recovery_*` config 键）。
- **轮次预算不是唯一上限**（任务书明令）：时间预算独立存在；且 `max_turns`（M1）仍在最外层兜底 ——
  三层预算正交。
- **SAFETY_REJECTED 也是 REOBSERVE**：预检拒绝的动作，策略下一轮看到同样的图就会换路 —— 这正是
  "不关闭预检来恢复"的形式：预检拒绝不减少预算外的任何重试机会，但连续拒绝会终止。
- **NO_DATA/STALE 不进 supervisor**（R5）：适配器已按 `stale_policy` 处理（proceed_unverified 默认/
  refuse）；supervisor 看到的是正常 COMPLETED（feedback 记录 safety_status 原值）—— 数据策略单点负责，
  监督器不重复实现。
- **begin_run 显式重置**（run loop 在 run_id 变化时调用）：预算跨 run 泄漏的防护在 supervisor 层
  再加一道（适配器层已有 streak 重置）。
- **为什么不是状态机**：恢复的本质是"允许再试多少次"的资源计数，不是状态迁移。无状态折叠器
  无法表达"无限重试"以外的任何违规行为 —— 结构上排除 §五 禁止项。

## 4. run 循环的最小增量

改动点（active_vln `_run`；stream_vln `_execute` 对称）：
1. `enumerate(actions)` 注入 `action_index`，`turn_id=turn` 透传；
2. 动作失败后：`sup = self._recovery_supervisor()`（None 当未启用）→ 发布反馈 → HALT 则
   `handle.finish(FAILED, EXECUTION_ERROR, sup.halt_reason())` + return；否则原 `WAITING_OBSERVATION` + break；
3. 动作成功后：发布反馈（supervisor 非 None 时）；
4. `_execute_via_adapter` 内：构造 request（带身份）→ 执行 → `sup.observe()`（run_id 变化先 begin_run）→
   CANCELLED disposition 标记 result.cancelled。

无其他改动：对话构建、解析、coalesce、停止检查、预算耗尽路径逐字节不变。

## 5. stream_vln 对称性与共享

- 两个技能共用 `VlnExecutionAdapter`/`RecoverySupervisor`/`VlnExecutionFeedback`（策略无关）；
- stream 侧方法以**类属性绑定**共享 active_vln 的实现（`_execute_via_adapter: Any` 等三处），仅
  `_publish_execution_feedback_stream` 因 skill_name 不同而独立 —— 避免复制 100 行执行路径造成漂移；
- 授权边界结构测试同时覆盖两个类（Out 端口清单 == ["tele_cmd_vel"]）。

## 6. 测试策略（与 §七 的映射）

| 层 | 文件 | 关键测试 |
|---|---|---|
| 复现（RED→GREEN） | test_p1_feedback_gaps.py | 四缺口 10 例（基线 RED 存档） |
| 监督器单元 | test_recovery_supervisor.py | R1–R6 预算阶梯、per-run 重置、JSON-able |
| run 循环集成 | test_recovery_supervisor.py | 真实 _run + 真实 runtime：V2 HALT（FAILED/EXECUTION_ERROR/原因，adapter 调用次数 ≤ 预算）；V1 无监督器不提前终止 |
| 授权边界 | test_recovery_supervisor.py | AST 扫描 + Out 端口断言（§七.11） |
| 旧签名桥接 | test_vln_task/active_vln/stream_vln | 存量 fake 加 `**_ignored` 适配新 kwargs |
| 实机对照 | demo_v2_recovery_eval.py | §六 六场景 × V0/V1/V2（episodes.jsonl + summary.json） |
