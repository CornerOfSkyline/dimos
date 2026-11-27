# VLN-M2-02 根因分析（root_cause.md）

分支 `task/vln-m2-02-feedback-recovery`（基线 = M2-01 HEAD `561e6d2`，即 main 的最新）。
方法论：**先复现、后设计、再修改**（§三）。每个缺口在改动前先以"断言正确行为"的测试复现（RED），证据存档于
`p1_reproduction_baseline.log`（M2-01 基线上 10 个测试全部失败），修复后同一批测试全绿（`test_p1_feedback_gaps.py` 10/10）。

四个缺口的根因都指向同一个 M2-01 设计事实：**适配器原型为"可插拔的纯库"而生，但技能侧从未真正接线**——
反馈链上每一环（数据源、语义、量测、身份）都在"假设有数据、假设可信"的前提下写成，而运行时这些假设不成立。

---

## 缺口 1：costmap 接线缺失（技能从未收到栈的地图）

**复现**（`test_p1a_skills_declare_the_costmap_in_port`，基线 RED）：
`ActiveVlnSkill.__dict__` 与 `__annotations__` 中均无 `global_costmap`；`StreamVlnSkill` 同。
`_adapter_costmap()` 里 `getattr(self, "global_costmap", None)` 恒为 `None` → `_wire_costmap_cache` 不存在 → 缓存永远空。

**根因链**：
1. M2-01 把 costmap 订阅留给了**演示驱动器**（`demo_v2_execution_baseline.py` 自行 `make_transport("global_costmap")`），
   技能本体从未声明 `In[OccupancyGrid]` 端口 —— 演示跑通 ≠ 产品接线；
2. DimOS 端口机制：`In[T]` 是类级描述符，模块未部署时 `__dict__` 值为 `None`，`getattr` 拿到 `None` 不报错 ——
   静默降级，没有任何一条日志提示"监督预检从未见过数据"；
3. 后果：所有真实技能实例的监督预检在 agentic 栈里**永远 NO_DATA**，`proceed_unverified` 让一切照跑 ——
   "安全预检"名存实亡，而 M2-01 报告已如实记录这一点（known gap），本轮补上。

**修复**：两技能声明 `global_costmap: In[OccupancyGrid]`（autoconnect 按 (name,type) 接 CostMapper）；
`start()` 调 `_wire_costmap_cache()`（transport None 时安全跳过——无 costmap 生产者的栈保持诚实 NO_DATA）。
`test_p1a2_real_skill_start_subscribes_the_cache` 用 ReplaySubject 端口驱动真实 wiring 路径，推送 grid 后缓存可 `latest()`。

## 缺口 2：UNKNOWN/出图/帧不匹配被静默判为可通过

**复现**（`test_p1b_*` 四例，基线 RED）：UNKNOWN(-1) 栅格patch盖住路径 → 仍 `VERIFIED_CLEAR`；
目标点出图 → `VERIFIED_CLEAR`；帧不匹配（`grid.frame_id != odom frame`）→ 从不检查 → `VERIFIED_CLEAR`。

**根因链**（`_safety_check` 的采样循环）：
```python
value = grid.cell_value(Vector3(x, y, 0.0))
if value >= _OCCUPIED_THRESHOLD:   # -1 不命中
    return SafetyStatus.REJECTED, ...
# 没有 else —— UNKNOWN 直接落入循环结束 → VERIFIED_CLEAR
```
1. 二值思维：只判"占用"，没有"不可知"第三态；而 CostValues 的契约里 `-1`（UNKNOWN）与出图的越界返回都是**不可知**，
   不是"空"；
2. 帧假设：预检默认 grid 与 odom 同帧（都是 "world"），但类型系统不强制、运行时不校验 —— 一个错帧的图在几何上
   可以任意偏移，用它"验证"机器人自己的路径是伪验证；
3. 危害方向：这是**安全语义的静默升级**（不可知→安全），正是任务书明令禁止的
   "不允许将未知区域或地图外位置标记为 VERIFIED_CLEAR"。

**修复**：
- UNKNOWN（含出图）→ `SafetyStatus.UNVERIFIABLE`；
- 帧不匹配 → `UNVERIFIABLE`（带双方 frame 名的原因串）；
- `UNVERIFIABLE` 与 NO_DATA/STALE 同走 `stale_policy`（`proceed_unverified` 默认 / `refuse` 严格），
  **永不**升级为 VERIFIED_CLEAR。`test_p1b3` 双策略各验证。

## 缺口 3：量测投影到"结束朝向"（前向进展被系统性低报/错报）

**复现**（`test_p1c_forward_projects_onto_initial_heading`，基线 RED）：
起点 (0,0,0°)，终点 (0.25,0.25,90°)，25cm 前进请求：M2-01 代码算出 forward≈0（把位移投影到了**结束**朝向
——车身已转 90°，世界系位移在其车身系里恰为纯侧向）；正确语义（初始朝向系）：forward=0.25、lateral=0.25。

**根因链**：
1. M2-01 的量测以"动作结束时的车身系"为参考 —— 但**请求的动作是相对起点发出的**（`_relative_goal(pose, fwd, deg)`
   基于动作开始时的 odom）；对同一物理位移，参考系选错会让 forward/lateral 完全互换；
2. 危害：上层（策略/大脑/恢复监督）拿到的"前向进展"在带转向的序列里是错的 —— 恢复判据（no-progress）
   将建立在错误数据上；
3. 同时缺 `lateral_offset_m` 与 `goal_position_error_m`（终点到请求目标的距离）——反馈只有"没到"没有"偏哪了"。

**修复**：投影固定到**初始朝向**（yaw0=起始 pose 朝向）：
`fwd = dx·cos(yaw0)+dy·sin(yaw0)`，`lateral = -dx·sin(yaw0)+dy·cos(yaw0)`；补 `lateral_offset_m`、
`goal_position_error_m`；`heading_error_deg`（请求转向量 vs 实达转角）与 `heading_drift_deg`（终态朝向漂移）
分列。`test_p1c`/`test_p1c2` 数值断言。

## 缺口 4：结果无身份、streak 跨 run 泄漏

**复现**（`test_p1d_*`，基线 RED）：`VlnActionResult` 不携带 `run_id/turn_id/action_id/action_index`
（全是 None）；同一缓存适配器上 run A 连续 2 次 BLOCKED 后，run B 的首个结果 failure_reason 里带着
"streak 2"。

**根因链**：
1. M2-01 的适配器是**每技能缓存**（`_vln_adapter` 一次构造长期复用），而 streak 计数是适配器**实例状态** ——
   两个 run 共用同一实例，计数天然跨 run；
2. 结果无身份 → 大脑侧（get_vln_task_status / 未来多任务调度）无法把反馈归属到具体轮次/动作，
   反馈链"最后一公里"断裂；
3. 违反任务书 §四："反馈必须能关联 run/turn/action"。

**修复**：
- `VlnActionRequest/Result` 携带 `run_id, turn_id, action_id, action_index`（run loop 的 `enumerate` 注入）；
- 适配器在 `execute` 入口检测 `_streak_run_id != req.run_id` → 清零 streak；
- `RecoverySupervisor` 同样以 `begin_run` 显式重置（双层防护，`test_budgets_reset_per_run` 与
  `test_p1d2_streak_does_not_leak_across_runs` 各测一层）。

---

## 复现证据清单

| 文件 | 内容 |
|---|---|
| `p1_reproduction_baseline.log` | M2-01 基线上 10 个 P1 测试全部失败的原样输出（修复前存档） |
| `test_p1_feedback_gaps.py` | 修复后 10/10 通过（断言的是"正确行为"，基线上即复现用例） |
| `test_recovery_supervisor.py` | P2/P3 的 15 个测试（监督预算阶梯、run 循环集成、授权边界结构测试） |
