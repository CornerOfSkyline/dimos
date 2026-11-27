# VLN-M2-02-GATE 设计（design.md）

分支 `task/vln-m2-02-final-gate`（基线 = M2-02 HEAD `a12b992`）。本轮**不重新设计架构、不扩展恢复
机制**——只做最终验收所必需的两个语义修正与实测收口。前置设计见 `../m2_02/{architecture,design,
interface_spec}.md`。

## 1. P1：`progress_delta_m` 语义收口（动作级位移进展）

### 量测语义的五个层次（本轮明确区分，各自有字段、绝不互借名义）

| 层次 | 字段 | 语义 |
|---|---|---|
| 真实前向位移 | `forward_progress_m`（结果，新）/ `progress_delta_m`（反馈，值修正） | 本动作实达前向位移，初始朝向系投影，带符号；反馈值 floor 至 0 |
| 横向位移 | `lateral_offset_m` | 初始系横向偏移（带符号） |
| 路径行进距离 | —（**诚实缺失**） | 只有起/终点位姿，无轨迹记录——不虚构弧长；如需路径长度须先有轨迹记录（未来工作） |
| 到目标距离的变化 | `goal_distance_delta_m`（结果，新） | 起点→**动作自身目标**的距离 − 终点→该目标的距离（正=更近）；**动作级**，绝非任务级 |
| 动作执行误差 | `position_error_m`（请求−实达，带符号）/ `heading_error_deg`（转向：请求−实达转角） | 请求语义的误差 |

**命名纪律（任务书要求）**：自由路线指令**没有任务目标坐标**，因此不存在"任务目标进展"这一可测量。
所有字段名与 docstring 均为动作级（`forward_progress`、`goal_distance_delta` 指向**动作自身目标**）；
`progress_delta_m` 的 JSON 键保留（向后兼容——既有读方不受影响），值的语义修正为
`max(0, forward_progress_m)` 并在 docstring/interface 记录语义调整。

### 发布器修正（两技能对称）

```
progress_delta_m = max(0, forward_progress_m)        # 动作级位移进展（floor）
  - 纯转向动作 → 0.0（旋转是运动进展，不是位移进展；heading_error_deg 携带）
  - 后退/负向漂移 → 0.0（floor；forward_progress_m 保留带符号原值于结果层）
  - 无 odom（end_pose None）→ None（诚实空值）
```

## 2. P2：监督器无进展判定（运动进展 = 净平移 OR 净旋转）

### 结构：一个锚点 + 一个棘轮（替换旧"逐轮位置窗口"）

```
COMPLETED 观测（有 end_pose）:
  moved  = |pos − anchor.pos|                    # 自锚点的净平移
  rot   += wrap(yaw − last_yaw)                  # 自锚点的带符号累计旋转

  if moved ≥ min_progress_m:                     # 平移进展
      anchor ← 当前位姿; rot棘轮清零; no_progress ← 0
  elif |rot| ≥ 棘轮水位 + min_turn_progress_deg: # 净旋转进展（锚点不动！）
      棘轮水位 ← |rot|;          no_progress ← 0
  else:                                          # 无有效运动（磨蹭或净回零振荡）
      no_progress += 1                           # 预算可配（默认 5）
```

### 关键决策与理由

- **锚点只在平移进展时移动**——旋转登记进展但不动锚点。若旋转也移锚点，L45/R45 振荡每半程都
  "从新锚点转了 45°"→ 每半程登记 → 永不有界。锚点不动，振荡净回零后 |rot| 回落，棘轮要求
  **再净转 15°** 才再登记——振荡永远给不出。
- **棘轮水位按 `min_turn_progress_deg`（默认 15°=最小转向步长）步进**——防慢棘轮攻击：每对
  L48/R45 净漂 +3° 的振荡，要 15°/次才能登记，永远登记不上（测试锁定）。
- **带符号累计而非净角差**——同向持续旋转（如 L45×6=270°）逐次登记为运动进展（受 turn budget
  外层约束）；若用净角差，>180° 的旋转会因角度回绕被误判。
- **缓慢净蠕行**（每轮 0.04m < 阈值但累计真实前进）由锚点累计正确登记——旧逐轮窗口的误杀消除。
- **BLOCKED/SAFETY_REJECTED 不进无进展计数**（各自预算：连续受阻/连续拒绝）；COMPLETED 才判
  运动进展。受阻后换向（有效转向）→ 登记进展 + blocked streak 在 COMPLETED 清零（R2 原义）。
- **语义边界**：以上全部是**运动**进展。任务进展不可测（无目标坐标）——文档与测试双锁定
  （`test_motion_progress_never_claims_task_progress`）。

### 保真清单（任务书"必须保留"项，逐条测试锁定）

R1–R6 原义（15 项既有监督器测试全绿）；预算配置化（`min_turn_progress_deg` 新增为第 6 个
`recovery_*` 配置键，两技能对称）；per-run 重置（`begin_run` 清锚点/棘轮——新状态也重置，
`test_motion_state_resets_per_run`）；停止最高优先级（R6 最先判定，未动）；原始用户授权边界
（监督器仍纯输入→建议，AST 结构测试未动仍绿）。

## 3. P3：实机连续受阻 HALT 的构造路径（如实分层）

office_555 的活体 costmap 在首次接触阻挡物后（≈2.5s 刷新）会把它标为占用——此后同方向动作被
预检 REJECTED（SAFETY_REJECTED），不再产生 BLOCKED。因此默认配置下"连续 BLOCKED"与地图刷新
赛跑（首个 BLOCKED 可得——首触窗口 VERIFIED_CLEAR+真实 stuck——第二个通常已被预检拦截）。

确定性构造采用**既有显式数据策略**（不关闭预检——任务书红线）：

- `costmap_max_age_s=0.1`（适配器既有配置）：内容龄 ~0.4-0.5s 的活图**如实判 STALE**；
- `stale_policy=proceed_unverified`（**默认值**，M2-01 起的既有语义）：STALE 时显式放行、结果
  标注 `safety_verified=False`，绝不宣称验证通过；
- `stuck_s=1.0`（PD 既有配置，默认 3.0）：真实无位移 1s 即判 stuck——缩短的是判定窗口，
  **不是物理**：无位移的证据仍是真实 odom。

效果：每次前进都被真实物理阻挡、真实 stuck 检测判 BLOCKED ×2 → 监督器经真实 runtime 终止任务
（FAILED/EXECUTION_ERROR + "2 consecutive blocked/timed-out actions"）。全部配置 override 在
证据 JSON 的 `config_overrides` 里逐项记录——**B 级证据**（受控动作序列 + 真实物理执行），
绝不冒充 A 级。

## 4. P4：停止指标的四时间点口径

```
t_stop          用户停止信号发出（handle.cancel.set()——stop_active_vln 同一事件）
t_last_nonzero  停止前最后一条非零速度指令（tele_cmd_vel 广播时间戳）
t_zero          停止后第一条零速度指令（PD 出口零 twist）
t_thread_end    任务线程返回（_run 退出、状态已 settle）

运动停止延迟 = t_zero − t_stop        （机器人被指令静止）
任务返回延迟 = t_thread_end − t_stop  （任务线程结束）
```

同时断言：t_zero 之后**零**非零指令（R6"停止后不得恢复运动"的实机核对）与 odom 静止漂移。
v0/v2 双路径各测一次（监督路径与 legacy 路径的停止语义必须一致）。
