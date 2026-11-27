# VLN-M2-02 执行反馈与有界恢复架构（architecture.md）

分支 `task/vln-m2-02-feedback-recovery`（基于 M2-01 `561e6d2`）。前置架构见
`../m2_01/current_architecture.md`（三层定位、V0/V1 双路径、适配器语义）——本文件只描述 M2-02 的增量。

## 1. 反馈链全景（M2-02 后）

```
┌──────────── 大脑：DimOS Agent / cockpit ─────────────┐
│   get_vln_task_status(run_id) ──→ JSON snapshot      │
│        …state/turn/stage/termination_reason…          │
│        + last_feedback（M2-02 新增，只读，咨询性）      │
│   tool_update 流（M1-01B 遥测通道，不进 LLM 队列）      │
└──────────────┬───────────────────────────────────────┘
               │ 只读查询（无能力、无运动）
┌──────────────▼─── VLN 技能（active_vln / stream_vln）─┐
│  _run 循环（不变）→ 每动作 _run_action/_execute         │
│    (supervised) → VlnExecutionAdapter.execute(req)    │
│         ├ ① 取消检查 → ② 安全预检（真实 costmap）       │
│         ├ ③ _pd_drive（V0 同路 + outcome）             │
│         └ ④ 量测（初始朝向投影）→ VlnActionResult       │
│              │ 含 run_id/turn_id/action_index         │
│              ▼                                        │
│    RecoverySupervisor.observe(result, end_pose)       │
│         → Disposition（CONTINUE/REOBSERVE/            │
│           HALT_AND_REPORT/CANCELLED）——仅建议          │
│    HALT → handle.finish(FAILED, EXECUTION_ERROR,      │
│             原因) —— 经现有 runtime，无新状态机        │
│    其余 → 现有行为（下一轮重观察 / 正常继续）            │
└──────────────┬───────────────────────────────────────┘
               │ tele_cmd_vel（唯一运动通道，不变）
┌──────────────▼─── 小脑运动层（M2-01，未动）────────────┐
│ MovementManager → cmd_vel → GO2Connection → MuJoCo   │
└───────────────────────────────────────────────────────┘
```

## 2. 组件与职责边界

| 组件 | 职责 | 明确不做的 |
|---|---|---|
| `VlnExecutionAdapter`（M2-01 扩展） | 预检（含 UNVERIFIABLE 三态）、执行、初始朝向系量测、结果身份 | 不重试、不决策恢复、不动 CAP_MOVEMENT |
| `VlnExecutionFeedback`（新） | 12 字段的 JSON-able 投影：run_id, skill_name, turn_id, action_index, execution_status, safety_status, progress_delta_m, position_error_m, heading_error_deg, blocked_streak, recommended_disposition, timestamp | 纯数据；不是事件、不是命令 |
| `VlnTaskRuntime.set_feedback`（新方法） | 把 feedback 写进 run 快照的 `last_feedback` 槽（锁内、咨询性、绝不参与状态机） | 不改 state/stage/termination；迟到结果只作事后证据 |
| `RecoverySupervisor`（新） | 折叠每个动作结果进预算（连续受阻/安全拒绝/无进展轮次/时间），给出 Disposition 与 halt_reason | 不启动 MCP 工具、不发速度、不授予 CAP_MOVEMENT、不重规划、不破坏序列协议 |
| run loop（`_run`，最小增量） | HALT 时经现有 runtime 终止（FAILED/EXECUTION_ERROR/原因）；每动作后发布反馈 | 不新增事件总线；失败≠任务失败的分界不变（动作失败→重观察，HALT→任务终止） |

## 3. 授权边界（结构保证，非约定）

- **零新运动通道**：两技能 `Out` 端口仍只有 `tele_cmd_vel`（`test_no_new_motion_topics_or_authorization_paths`
  以 AST 扫描 + 注解断言固化）；
- **RecoverySupervisor 源码级隔离**：其源码 AST（docstring 清空后）不含 tele_cmd_vel/publish/mcp/CAP_MOVEMENT/
  requests/call_tool/start_tool/RpcCall 任一 token —— 它在类型系统上就摸不到运动面；
- **HALT 的落地路径**：`handle.finish(FAILED, EXECUTION_ERROR, reason)` —— 与 odom 丢失、策略崩溃同一条
  现有出口；无新状态、无新终止原因枚举；
- **M1 授权栈零改动**：产物回合门控、武装账本、停止抢占、取消 epoch、能力仲裁全部未触碰
  （回归 §七 12 项全绿佐证）；
- **恢复只在原始授权内**：R2 的"重观察"就是策略自己的下一轮（原有循环行为）；监督器从不启动新技能、
  从不续授 CAP_MOVEMENT、从不在 CANCELLED 后允许任何再武装（R6：dispose 立即返回，run 循环同帧退出）。

## 4. V0/V1/V2 三配置

| | V0 | V1 | V2 |
|---|---|---|---|
| execution_mode | legacy | supervised | supervised |
| recovery_enabled | — | False | True |
| 路径 | `_pd_drive` 直驱 | 适配器（预检+结构化结果+反馈桥） | V1 + RecoverySupervisor |
| 失败行为 | 动作 bool→下一轮重观察 | 同 V0 + 反馈可见 | 连续失败按预算 HALT（有界终止） |
| 配置默认 | **默认即 V0（零行为变化）** | 显式 opt-in | 显式 opt-in |

## 5. 与既有子系统的关系

- **VlnTaskRuntime（M1）**：唯一事实源。feedback 是快照上的只读旁路槽；状态机、停止抢占、取消语义不变。
- **M1-01B 消息分类**：tool_update 反馈行是 TOOL_PROGRESS 遥测（cockpit 可见、绝不进 LLM 队列）；
  无任何路径把 tool_result 伪装成 USER_COMMAND。
- **StreamVLN 序列协议**：流技能的 HALT 丢弃**整批剩余动作**（批内序列不拆），服务器帧节奏不动 ——
  与"每轮一个批次、整批全执行"的既有协议一致。
- **M1-02A Episode 记录器**：独立旁路（默认关），不受本轮影响；反馈 JSON 与其 steps.jsonl 可按
  run_id 对齐（未来工作，本轮不做）。
