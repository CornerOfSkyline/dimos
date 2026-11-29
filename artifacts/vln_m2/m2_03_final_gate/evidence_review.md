# VLN-M2-03-GATE 证据口径复核（evidence_review.md）

任务 §五 要求：明确区分真实 move_to Skill / 驱动器直调 `_pd_drive` / 模拟的 move_to
analogue / 用户授权的多阶段任务 / 真正的 Agent MCP 调用。本文件对 M2-03 全部实验证据
逐条重标，并登记本轮新增的 L1 证据。

## 一、五级证据口径

| 级 | 定义 | 判据 |
|---|---|---|
| **L1** | 真实 DimOS Skill 经公开合法 MCP 路径 | 栈日志三件套（MCP tool call / SKILL duration / MCP tool done）+ 能力仲裁经过 + 真实运动或真实拒绝 |
| **L2** | 驱动器 move_to **analogue**（PD 直驱世界目标） | 驱动器内 `_pd_drive` 直调；A* 规划器不在驱动器侧 |
| **L3** | 真实 VLN `_run` 循环（驱动器直连 topic） | 真实 `_run`/真实 vllm/真实 odom；无 MCP 层 |
| **L4** | 真实 planner/selector 逻辑 + 构造数据 | 单测 |
| **L5** | 假件驱动（恒 BLOCKED 适配器等） | 单测的确定性注入 |

## 二、M2-03 原证据重标（task_comparison.md 的修正口径）

| M2-03 记录 | 原口径 | 重标 | 说明 |
|---|---|---|---|
| “move_to 变体：真实 PD 至锚点 done，0.188m ✓，mission succeeded” | 隐含“move_to 执行” | **L2（move_to analogue）+ L3 运动层** | 驱动器代码注释自己写明“the A* planner is not driver-side; the PD drive is the same motion layer move_to's goal feeds”——PD 直驱≠A* 导航 Skill 执行。判据（odom 0.6m 容差）真实，但**不得称为真实 move_to Skill 执行** |
| “vln 变体×2：真实 VLN navigate + M2 HALT” | 真实 VLN | **L3**（正确） | 真实 `_run`、真实快照、真实 HALT——口径本来就对 |
| “blocked/cancel 变体” | — | **L3**（正确） | 同上 |
| “observe_evidence: live camera frame captured” | 隐含“观察确认” | **帧获取，非语义确认** | M2-03 报告原文其实写了“goal-condition judgment **would** run on this frame”（将来时）——但 mission 状态里 observe 子任务在 travel 成功时被标 SUCCEEDED（以“帧存在”为据）——本轮已改为 UNCERTAIN（未跑确认不判成） |
| 授权形态 | ASSISTED 标注 | **保持**（正确） | 驱动器不经 MCP，每阶段操作者授权——形态如一 |

## 三、本轮新增证据

### L1：真实 move_to（六次，`real_move_to/`）

- 路径：操作者 curl `POST /mcp`（与 `dimos mcp call` 同一 JSON-RPC 公开端点）→
  能力仲裁 → worker → 真实 `move_to` → A* → 阻塞返回。**M1 门控全程保留**：每次
  调用都过 McpServer 的 CAP_MOVEMENT 仲裁；操作者指令即用户授权（无伪造）。
- 最好证据（#1）：54.4s 真实执行、机器人 **5.7m 真实位移**、栈日志三件套齐全。
  （CLI 30s ReadTimeout 是客户端假失败——服务端完成，位移真实。）
- 其余五次：cancelled or failed——诊断为死角处境（planner 找到路径、local planner
  被“Obstacle detected ahead”停住、stuck 循环）。**真实拒绝/真实失败也是 L1 证据**
  （链路真实性不因结果而异）。
- **诚实边界**：本轮 L1 未能记录一次“goal reached”正样本（死角处境所限）；
  到达路径的行为由 M0 历史证据与 #1 的 5.7m 位移侧面支撑。列“未验证：正样本到达”。

### 技能选择由策略产生（`policy_selection/`）

两案例（见 test_report §C2）：候选双列（move_to+active_vln）、selector 独裁、选择理由
入档、执行按 chosen——**选择确实由策略产生**，launch 参数只提供 groundedness 输入。
（补充诚实说明：两案例的坐标参数都来自真实锚点，所以策略都选了 move_to；scenario A
的“无合法坐标→observe”分叉由单测覆盖——实机分叉需要无坐标输入的 mission，本轮未
单列。）

### 语义确认的两层（C3）

`frame_captured`（取帧事实）与 `semantic_confirmed`（判断结论）分开记录；
未跑判断→UNCERTAIN + “no goal-condition claim made”；跑了但模型错配（ActiveVLN 答
动作序列）→ `false` + 原始判断文本入档。**未实际完成语义确认的情形从未被报告为完成。**

## 四、修正后的八问对应表（预填，报告.md 详答）

| 问 | 答案锚点 |
|---|---|
| 1 失败被成功判据覆盖？ | 修复后不能（RED→GREEN + 冲突记录） |
| 2 非法/不完整参数被接受？ | 不能（四层校验 + 预算回落 + 降级） |
| 3 取消/失败/等待状态正确？ | waiting_user/cancelled/failed 语义齐 |
| 4 M2 反馈 run 身份绑定？ | bind_run + 三查 + rebind 失效 |
| 5 实测调用了真实导航 Skill？ | **是（L1 六次）**——M2-03 原证据重标为 L2 |
| 6 技能选择由策略产生？ | policy 模式两案例 + 单测分叉 |
| 7 语义目标实际确认？ | 区分记录；实测确认未成立（模型错配如实） |
| 8 M1 授权/停止零回归？ | 350/0 + M1 专项全绿 |
