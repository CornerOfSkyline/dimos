# VLN-M2-01 大小脑协同设计（design.md）

分支 `task/vln-m2-01-brain-cerebellum-adapter`（main @ `6748b31…`）。
审查依据：`current_architecture.md`（全部行号已核对）。

## 1. 三层定位与协同链

```
┌─────────────── 大脑：DimOS Agent（LLM） ───────────────┐
│ 自然语言理解/任务分解/技能选择/进度监督/失败恢复/用户交互      │
│ （M1 授权门控在 Agent→MCP 边界：产物回合运动拒绝、停止抢占…）│
└──────────────┬─────────────────────────────────────────┘
               │ MCP tools/call（不变）
┌──────────────▼─── VLN：ActiveVLN / StreamVLN ────────────┐
│ 视觉+语言→短程动作序列（25/50/75cm 前进、15/30/45° 转向、  │
│ stop）。策略协议、解析、coalesce、任务状态机全不动。         │
└──────────────┬───────────────────────────────────────────┘
               │ VlnActionRequest（本设计新增的语义边界）
┌──────────────▼─── 小脑：Execution Adapter → 运动层 ──────┐
│ 可行性判断（fresh costmap 时）→ PD 执行（tele_cmd_vel，    │
│ 经 MovementManager）→ 结构化结果反馈（误差/受阻/取消/拒绝）│
│ A* 规划器/costmap 作为被复用的感知-规划基础设施            │
└──────────────────────────────────────────────────────────┘
```

**核心立场（对应协同原则）**：VLN 只提出语义动作、不判定安全性；小脑（适配器）可拒绝；拒绝/受阻如实上抛由大脑（策略→Agent）决策；用户停止最高优先级（现有 M1 机制原样保留）；CAP_MOVEMENT 仲裁不变（适配器运行在技能已持有的能力内、发布在同一 tele_cmd_vel 上——**不新增任何运动指令通道，结构上不可能与旧控制器并发冲突**）。

## 2. V0/V1 双路径与开关

```
技能._run_action/_execute(action, magnitude, handle)
   ├── execution_mode == "legacy"（默认）──→ _pd_drive(...)            ← V0，与 main 逐字节同路
   └── execution_mode == "supervised" ──→ VlnExecutionAdapter.execute(VlnActionRequest)
                                            ├── ① 取消检查（handle.cancel）
                                            ├── ② 安全预检（latest global_costmap）
                                            ├── ③ PD 执行（同一 _pd_drive + outcome 记录）
                                            └── ④ 量测与分类 → VlnActionResult → bool 语义不变
```
- 配置：`ActiveVlnConfig/StreamVlnConfig` 增 `execution_mode: Literal["legacy","supervised"] = "legacy"`（+ 安全参数组）。**默认 legacy = V0 行为零变化。**
- 两技能共用同一适配器类（策略无关）。

## 3. 安全预检语义（诚实边界，实测标定）

实测（本轮，运行栈）：`global_costmap` 更新 **0.35 Hz**（2.51s 周期），内容年龄约 **0.42-0.46s**；栅格 341×365、0.2m 分辨率（topic 实测）。

| 数据状态 | 判定 | 行为 |
|---|---|---|
| 无订阅数据 | `NO_DATA` | 按保守策略 `PROCEED_UNVERIFIED`（默认）执行，**结果标注无安全验证，绝不宣称避障**；可配 `refuse` 严格模式 |
| 年龄 > `costmap_max_age_s`（默认 3.0s，= 实测周期 2.5s + 管道 0.5s 余量） | `STALE` | 同上 |
| 新鲜 | `VERIFIED_CLEAR`/`REJECTED` | 前进：沿起→终点线段（含 `safety_margin_m` 半径膨胀）采样 cell，`≥50`（规划器 gradient 同阈值）即 `REJECTED`（SAFETY_REJECTED，不执行）；原地转：检查旋转圆盘 |

边界声明：静态仿真场景下 3s 旧图可用（障碍不动）；**动态障碍物不在本轮能力内**（反应式避障=审查报告方案4，记为缺口）。预检失败的动作 `SAFETY_REJECTED`，由策略下一轮看图重决策——小脑不替大脑改目标。

## 4. 受阻/超时/取消分类（动作级，区别于 M1 任务级状态机）

`_pd_drive` 增加 `outcome: dict | None` 可选参数（默认 None，向后兼容），内部记录 break 原因：
`done | stuck | timeout | odom_lost | cancelled`。适配器分类：

| _pd_drive outcome | VlnExecutionStatus |
|---|---|
| done | COMPLETED（含 done 阈内残差） |
| stuck | BLOCKED（3s 无进展启发，同 V0） |
| timeout | TIMEOUT |
| odom_lost | EXECUTION_ERROR |
| cancelled / handle.cancel | CANCELLED |
| 预检拒绝 | SAFETY_REJECTED |

**恢复上限**：适配器**不做任何内部重试**（"无法完成的动作不允许无限重复"）；恢复=策略下一轮重新观察，次数受 `max_turns` 全局预算约束；连续受阻不设额外隐藏循环。结果里的 `position_error/heading_error`（odom 前后差 vs 请求量）让上层第一次拥有量化依据。

## 5. 模块调用图（V1 路径）

```
[LLM] --MCP--> McpServer --skill RPC--> active_vln/stream_vln(_run)
   每动作: _run_action/_execute
     (supervised) → VlnExecutionAdapter.execute(req)
        ├─ CostmapCache.latest() ← subscribe(global_costmap)（技能 start 时订阅，In[OccupancyGrid] 由 autoconnect 命名匹配自动接线）
        ├─ _relative_goal(odom) → target_pose
        └─ _pd_drive(skill, target, cancel=handle.cancel, outcome=…)
             └─ tele_cmd_vel → MovementManager → cmd_vel → GO2Connection → MujocoConnection(shm) → [MuJoCo]
      ← VlnActionResult(status/误差/原因)
   循环语义不变: ok=COMPLETED 才继续下一动作; blocked→break→下一轮观察; stop→CANCELLED
```

## 6. 状态反馈时序（单动作，V1）

```
策略动作i ─→ Adapter: {run_id,turn_id,idx,type,mag,unit}
  Adapter → costmap: age? 线段采样? ──REJECTED──→ {SAFETY_REJECTED, commanded≠executed(0), reason}
  Adapter → odom: 起点位姿 P0 ─→ _pd_drive(50Hz, cancel每周期检查)
      [取消到达] → 零twist → {CANCELLED, P0,P1, errors, duration}
      [受阻 3s] → 零twist → {BLOCKED, …}
      [到位] → 零twist → {COMPLETED, position_error, heading_error, duration}
技能循环 ← bool(状态) + (结果供日志/证据)
```

## 7. 明确不做 / 缺口

- 不改：模型协议、解析/coalesce、M1 状态机与授权、MCP 工具名、CAP 仲裁、停止语义、`_pd_drive` 控制律。
- 复用 A* 的结论（审查 §C.1/C.2）：微动作尺度（≤75cm/45°）下规划器容差结构性不可用——**不把 25cm 动作交给 A\***；适配器用同一 PD 执行、以预检+反馈补齐"小脑"语义；>1m 目标仍属 navigate_with_text/规划器职责。
- 反应式避障（2Hz lidar 太慢）、动态障碍、路径级轨迹跟踪——记为缺口，不虚构。

## 8. 验证策略

- 单元：适配器 10 项（正常/预检拒绝/无odom/无图/图过期/超时/用户停/迟到结果/连续动作/双策略一致）——确定性假件。
- M1 回归：navigation/experimental 全量（legacy 默认下技能行为零变化）。
- 真实 MuJoCo A/B：同一驱动器、同 6 用例、同运行栈（不重启用户栈；经 topic 层驱动，M0 basic_actions 同法）：V0=`_pd_drive` 直驱；V1=适配器。对比完成率/误差/时长/受阻识别/安全拒绝/停止响应。
