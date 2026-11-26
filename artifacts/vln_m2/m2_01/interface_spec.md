# VLN-M2-01 执行适配器接口规范（interface_spec.md）

实现文件：`dimos/dimos/navigation/experimental/vln_execution_adapter.py`
接入：`active_vln/skill.py`、`stream_vln/skill.py`（配置开关，默认 legacy）

## 1. 配置（两技能同构，`execution_mode` 组）

| 键 | 类型/默认 | 说明 |
|---|---|---|
| `execution_mode` | `Literal["legacy","supervised"] = "legacy"` | legacy=V0 现行路径（默认）；supervised=适配器路径 |
| `costmap_max_age_s` | `float = 3.0` | costmap 视为新鲜的最大内容年龄（实测周期 2.5s + 管道 0.5s） |
| `stale_policy` | `Literal["proceed_unverified","refuse"] = "proceed_unverified"` | 数据缺失/过期时的保守策略；默认执行但结果标注无安全验证 |
| `safety_margin_m` | `float = 0.15` | 线段采样膨胀半径（叠加机器人半径贡献由占用 cell 判定） |
| `blocked_streak_limit` | `int = 3` | 连续 BLOCKED/TIMEOUT 动作数达到即返回失败结果给循环（仍由策略重决策；不隐藏重试） |

## 2. 输入（VlnActionRequest）

| 字段 | 类型 | 说明 |
|---|---|---|
| `run_id` | `str` | M1 任务 run（追溯） |
| `turn_id` | `int` | 策略轮次（1 起） |
| `action_id` | `int` | VLN-CE id（0 stop,1 fwd,2 left,3 right） |
| `action_index` | `int` | 批内序（顺序保留） |
| `action_magnitude` | `float` | 前进 cm；转向 deg |
| `action_unit` | `Literal["cm","deg","none"]` | 单位 |
| `skill` | `Module`（duck-typed） | 提供 `_latest_odom`、`tele_cmd_vel`、`config`、`_pd_drive` 同面（复用现有 `_pd_drive`，同 M0/M1 基面） |
| `cancel` | `threading.Event | None` | 该 run 的取消事件（handle.cancel） |

current_pose/target_pose 由适配器从 `skill._latest_odom` 现算（`_relative_goal`），不信任调用方副本。障碍/costmap 信息经适配器的 CostmapCache（订阅栈内 `global_costmap`，latest + 到达墙钟）。

## 3. 输出（VlnActionResult）

| 字段 | 类型 | 说明 |
|---|---|---|
| `status` | `ExecutionStatus` | 见 §4 |
| `commanded_action` | `dict` | 请求（id/type/magnitude/unit） |
| `executed_action` | `dict \| None` | 实际驱动量（SAFETY_REJECTED 时 None；否则同 commanded，位移语义在 result 里） |
| `start_pose` / `end_pose` | `dict \| None` | odom 前后 {x,y,z,yaw_deg}（缺 odom 为 None） |
| `target_pose` | `dict \| None` | `_relative_goal` 目标 |
| `position_error_m` | `float \| None` | 请求前进 − 实际前进投影（前进动作） |
| `heading_error_deg` | `float \| None` | 请求转角 − 实际转角（转向动作；前进动作记录航向漂移） |
| `duration_s` | `float` | 执行耗时（拒绝时≈0） |
| `blocked` | `bool` | status ∈ {BLOCKED} |
| `safety_status` | `SafetyStatus` | `NO_DATA / STALE / VERIFIED_CLEAR / REJECTED` |
| `safety_verified` | `bool` | 仅 VERIFIED_CLEAR/REJECTED 为 True——**对外的"避障保障"唯一口径** |
| `failure_reason` | `str \| None` | 人读原因（含 outcome 原始词） |
| `cancelled` | `bool` | 取消触发 |

## 4. 动作级状态（ExecutionStatus，区别于 M1 任务级）

`COMPLETED | BLOCKED | TIMEOUT | CANCELLED | SAFETY_REJECTED | EXECUTION_ERROR`
映射到循环 bool：仅 `COMPLETED → True`；其余 → False（循环 break→下一轮观察，语义与 V0 完全一致）。

## 5. 函数契约

```python
class VlnExecutionAdapter:
    def __init__(self, costmap: CostmapCache, *, config) -> None: ...
    def execute(self, req: VlnActionRequest) -> VlnActionResult: ...
class CostmapCache:
    def on_grid(self, grid: OccupancyGrid) -> None: ...     # 订阅回调（记录 grid + 到达墙钟）
    def latest(self, now: float) -> tuple[OccupancyGrid, float, float] | None: ...
        # (grid, content_age_s, arrival_age_s)
```
`_pd_drive(skill, target, *, turn_only=False, cancel=None, outcome: dict|None=None)`——`outcome` 新增可选参（默认 None 零行为变化），内层在 return/break 点记录 `done|stuck|timeout|odom_lost|cancelled`。

## 6. 不变量（测试断言）

1. `execution_mode="legacy"` 时技能路径与 main 逐行为一致（不构造适配器）。
2. 适配器不发布任何新运动 topic；只在技能已持有的 `tele_cmd_vel` 上发布。
3. `SAFETY_REJECTED`/`STALE+refuse` 不产生非零 twist。
4. 任何 status 下出口必发零 twist（_pd_drive 保证）。
5. `safety_verified=False` 的动作不得被记录/报告为"已避障"。
6. handle.cancel 触发后 ≤1 个 PD 周期内停（现有）；迟到结果 `cancelled=True`。
7. 动作级状态不写入 M1 `VlnTaskRuntime`（互不污染；runtime 语义保持任务级）。
