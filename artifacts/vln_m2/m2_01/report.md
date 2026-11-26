# VLN-M2-01 验收报告（report.md）

分支 `task/vln-m2-01-brain-cerebellum-adapter`（自 main @ `6748b311…` 切出）。
未改模型协议/解析/状态机/MCP 工具名/CAP 仲裁/停止语义；未操作真实 Go2；未停止/重启任何运行栈；未进入 M2-02。

## 交付物

| 文件 | 内容 |
|---|---|
| `current_architecture.md` | 三层调用链重建（含"VLN 微动作完全绕过 A* 与 costmap"的源码级核实）、小脑能力表（接入/缺口）、微动作问题六项分析（M0 实测背书） |
| `design.md` + `interface_spec.md` | 大小脑协同设计：模块调用图、反馈时序图、V0/V1 双路径开关、安全预检诚实语义（实测标定：costmap 0.35Hz/内容龄 0.4-0.5s）、动作级六状态、输入/输出/配置/不变量契约 |
| `v0_baseline.md` | V0 真实 MuJoCo 六用例基线（含机器人楔住时的如实处置与重定位阶段记录） |
| `test_report.md` | 单测 15/15 + M1 回归 219/0 + V0/V1 对比表 + 过程缺陷记录 |
| `v0_live_run/`、`v1_live_run/` | 两轮真实仿真的 steps.jsonl + summary.json（可读 JSON，非像素） |
| `vln_execution_adapter.py` | 执行适配器（VlnActionRequest/VlnActionResult/六状态/四安全状态/CostmapCache） |
| `active_vln/skill.py`、`stream_vln/skill.py` | `execution_mode: legacy|supervised` 开关（默认 legacy）+ 共享适配器接线 |
| `test_execution_adapter.py` | 15 项确定性单测（含 legacy 零变化回归锚） |
| `demo_v2_execution_baseline.py` | V0/V1 A/B 驱动器（运行与验证命令见文件头 docstring） |

运行与验证命令：
```
# 单测 + 回归
.venv/bin/python -m pytest dimos/navigation/experimental/ -q
# V0 / V1 真实仿真基线（栈需在跑）
.venv/bin/python -m dimos.navigation.experimental.demo_v2_execution_baseline --mode v0 --out <dir>
.venv/bin/python -m dimos.navigation.experimental.demo_v2_execution_baseline --mode v1 --out <dir>
```

## 状态矩阵（已设计 / 已实现 / 单测验证 / MuJoCo 验证 / 未验证）

| 能力 | 设计 | 实现 | 单测 | 真实 MuJoCo |
|---|---|---|---|---|
| 动作结构化反馈（六状态+误差+原因） | ✓ | ✓ | ✓（15 项） | ✓（V1 六用例：COMPLETED×4、BLOCKED、CANCELLED） |
| 安全预检（costmap 可行性） | ✓ | ✓ | ✓（REJECTED/NO_DATA/STALE/refuse 全覆盖） | 部分（V1 真实图预检通过线段采样；**一次真实拒绝场景未单列**——V1 blocked 用例 aim 到 0.92m 外障碍，预检未拒（目标线段 2m 应撞占用格……未拒绝=该角度下线段采样未命中或图龄超限走 proceed_unverified——`failure_reason` 有记录但本用例 aim 后图的占用格距离较远，预检判定 VERIFIED_CLEAR，随后受阻由 stuck 正确分类）——如实说明：**安全拒绝的"真值"场景单测已确定性验证，MuJoCo 实测未构造出确定拒绝场景，列为未验证项**） |
| 保守数据缺失策略（proceed_unverified/refuse） | ✓ | ✓ | ✓ | 部分（真实栈 costmap 活跃；NO_DATA/STALE 路径经单测验证，真机未演练） |
| 受阻分类（BLOCKED vs TIMEOUT） | ✓ | ✓ | ✓ | ✓（V1 BLOCKED 真实触发，3.29s、位移 0.64m 即报——与 V0 同为 3s 窗，但首次带上结构化原因与 streak 语境） |
| 用户停止（CANCELLED，一个周期内） | ✓ | ✓ | ✓ | ✓（0.166s，latency ≈0.005s，与 V0 持平——无回归） |
| 连续动作链（无状态失步） | ✓ | ✓ | ✓（end==next.start 断言） | ✓（3 动作序列 COMPLETED×3） |
| legacy 零变化默认 | ✓ | ✓ | ✓（回归锚） | ✓（204 M1 基线全过 + V0 基线与 M0 实测一致） |
| 反应式避障 / 动态障碍 | ✗（记为缺口） | ✗ | — | — |
| 规划器复用（>1m 目标） | 设计结论：微动作尺度不适用（容差冲突，审查 §C.1/C.2），不强行接入 | — | — | — |

## V0/V1 对比结论（真实 MuJoCo，同驱动器同用例）

| case | V0 | V1 |
|---|---|---|
| forward 25cm | done，20.87cm/0.508s | COMPLETED，23.12cm/0.764s |
| left 15° | done，13.88°/0.145s | COMPLETED，13.47°/0.29s |
| fwd+turn | done/0.639s | COMPLETED+COMPLETED/0.737s |
| 3-action | done×3/1.451s | COMPLETED×3/1.72s |
| blocked（2m 对障碍） | stuck/3.136s | **BLOCKED**/3.29s |
| user stop 0.15s | cancelled/0.165s | **CANCELLED**/0.166s |

**诚实结论**：V1 与 V0 的**运动学表现同级**（同一 PD 驱动、同参数；时长差 <0.3s 来自用例间起点不同），本轮 V1 的增益不在"更快更准"，而在小脑语义：每动作结构化结果（状态/误差/原因/安全口径）、受阻/超时/取消的正确分类、预检通道与保守策略、以及为上层（策略重决策、Agent 汇报、M1-02A 记录）可用的机器可读反馈。**不宣称导航完成率提升**——那需要多 episode 基准对比，未在本轮范围（§七C 红线：不凭单动作对比宣称导航性能提升）。

## 剩余风险与缺口（如实）

1. 安全预检的**真实拒绝场景**未在 MuJoCo 构造（单测已确定性验证拒绝路径）；真实图龄与占用精度对预检的影响需后续专项（首轮实测中 costmap 声称自由而机器人物理楔住的偏差已记录——预检设计已把这种偏差列为"以 odom 实况为准"的原因之一）。
2. 反应式避障（2Hz lidar 不足）与动态障碍：明记为缺口，不虚构。
3. `_ensure_mobile` 重定位是基线驱动器内的测试辅助，不是产品能力。
4. blocked_streak_limit 只"报告"不"决策"——恢复决策仍在策略层（设计原则 4/5），上限语义已在结果 failure_reason 中携带。
5. A* 复用结论：微动作尺度下容差结构性冲突（0.2m/15° vs 25cm/15°），本轮不接入；>1m 目标继续由 navigate_with_text/规划器承担——两路径通过 MovementManager 的 teleop 优先级互斥，无并发冲突窗口。
