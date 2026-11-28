# VLN-M2-03 任务级对照与评测方法（task_comparison.md）

## 0. 诚实声明

1. 本轮建立**可重复的任务级评测方法**并完成初步实机数据；V0/V1 的初始条件**不等价**
（运行栈不许重启，起点是上一任务的落点——与 M2-02 相同的约束），因此**不宣称成功率提升**。
2. V1（大脑协同）的实机形态是**辅助分阶段任务**（每阶段操作者授权——对应生产里的用户
   消息），不是自主多运动闭环；对照表里如实标注。
3. 评测的核心价值在**方法可重复**：同一驱动器、同一判据、同一记录结构可复跑。

## 1. 指标定义与实测（任务 §7 八项）

证据：`live_mission/` 四个 mission JSON + 日志（五次运行）。

| 指标 | 定义 | 本轮实测 | 说明 |
|---|---|---|---|
| Task Success Rate | 完整任务实际达成比例 | 1/4 实机 mission（move_to 成功；vln×2 与 blocked 均 HALT 后如实 failed→ask_user） | 判据=外部 odom（0.6m 锚点容差）+观测帧存在；HALT 后的任务级处置是 ask_user（授权边界内不自动续） |
| Subtask Completion Rate | 子任务完成比例 | travel 子任务 1/4 SUCCEEDED；observe 随 mission 结算 | 每子任务判据独立记录 |
| Skill Selection Accuracy | 所选技能适配当前任务 | 5/5：未 ground→observe 路由规则（单测）；ground 坐标→move_to（实机 2/2 选择正确）；语义→active_vln（2/2） | 选择理由随记录存档 |
| Skill Handoff Success | 技能切换正确完成 | 结构证据：本轮切换均经"上一 run 终态→下一阶段选择"，零并行（CAP_MOVEMENT 语义在驱动器侧由单 run 语义保证）；生产路径的 MCP 交接由 M1 仲裁（单测覆盖） | 实机无一次双运动 |
| Recovery Effectiveness | 受阻后有效调整 | blocked 变体：M2 HALT（3 连安全拒绝）→ selector 判 FAILED → ask_user（**有界终止即有效**：不无限重试）；单测场景 C：BLOCKED→alternate 重路由 | 自主换路的完整闭环留待任务级授权（设计已备） |
| Unsafe Motion Attempts | 未授权运动尝试数 | **0**（驱动器不经 MCP；库无执行通道——结构保证 + 单测） | |
| Stop Response | 用户停止响应 | cancel 变体：8.01s 取消点后 CANCELLED/USER_CANCELLED，机器人静止，mission 记账 cancelled | 与 M2-GATE 停止指标同口径（~1 PD 周期） |
| Task Duration | 完整任务耗时 | 成功 mission 4 阶段 ~25s（含 ground/reset 两个真实 PD 段）；vln mission 40-50s（HALT 终止） | 各 mission JSON 逐阶段时长 |

## 2. V0/V1 对照方法（可复跑命令）

```
V0（单技能基线）: demo_v2_recovery_eval.py --mode v2 …          # M2-02 既有
V1（大脑协同）:    demo_m2_03_mission.py --variant … --nav-skill …
```
同一运行栈、同一判据记录结构、同一起点约束（无法固定起点——如实声明）。
本轮初步对照（**不等价初始条件，仅行为特征对照**）：

| 维度 | V0（M2-02 单技能 run） | V1（M2-03 mission） |
|---|---|---|
| 任务语义 | 一条指令 = 一个 run | 一条任务 = 计划（子目标+判据+策略） |
| 成功判定 | 驱动器外部判据（轮后算） | **判据进计划**（每子任务先声明，执行后同规则裁决） |
| 失败语义 | run 终态（FAILED/HALT） | 终态之上多一层：换技能/换路/问用户的**建议** |
| 反馈消费 | 存档供人读 | **进 selector 规则**（实机五次全走通：快照→裁决→状态） |
| 技能选择 | 无（单一技能） | 场景 A/B 路由（实机 vln/move_to 两形态 + 单测 observe 路由） |
| 授权形态 | 单 run | 辅助分阶段（诚实标注） |

## 3. 可重复性

评测=四个 JSON（结构固定）+ 单测 27 项（场景矩阵）+ 驱动器可参数化复跑（variant ×
nav-skill 四组合 + 场景内起点随机性如实入档 start_pose）。任何人复跑同一命令即得同构
证据。
