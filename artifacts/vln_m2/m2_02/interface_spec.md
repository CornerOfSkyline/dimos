# VLN-M2-02 接口规范（interface_spec.md）

分支 `task/vln-m2-02-feedback-recovery`。所有新增接口的实际签名、字段与语义；既有接口未列即未变。

## 1. 配置（ActiveVlnConfig / StreamVlnConfig 增量）

```python
# M2-02 反馈与恢复（仅 execution_mode="supervised" 时生效）
recovery_enabled: bool = False                # V2 开关；默认 False（V1/V0 行为）
recovery_blocked_budget: int = 3              # 连续 BLOCKED/TIMEOUT 预算
recovery_safety_reject_budget: int = 3        # 连续 SAFETY_REJECTED 预算
recovery_no_progress_turn_budget: int = 5     # 连续无进展轮次预算
recovery_min_progress_m: float = 0.05         # 每轮最小有效位移（m）
recovery_time_budget_s: float = 180.0         # 恢复总时间预算（s）
```

M2-01 已有：`execution_mode: str = "legacy"`、`costmap_max_age_s=3.0`、`stale_policy="proceed_unverified"`、
`safety_margin_m=0.15`、`blocked_streak_limit=3`。全部默认值 = 不开启任何新行为。

## 2. vln_execution_adapter.py 新增/变更

### 2.1 SafetyStatus（枚举，新增一值）
```python
class SafetyStatus(str, Enum):
    NO_DATA = "NO_DATA"              # 无订阅数据
    STALE = "STALE"                  # 内容年龄 > costmap_max_age_s
    UNVERIFIABLE = "UNVERIFIABLE"    # M2-02：UNKNOWN 栅格 / 出图 / 帧不匹配
    VERIFIED_CLEAR = "VERIFIED_CLEAR"  # 仅新鲜+同帧+采样全 FREE
    REJECTED = "REJECTED"            # 采样命中 ≥50 占用格
```
UNVERIFIABLE 的路由与 NO_DATA/STALE 相同：`stale_policy=refuse` → SAFETY_REJECTED；
`proceed_unverified`（默认）→ 执行但 `safety_verified=False`（绝不宣称验证通过）。

### 2.2 VlnActionResult（字段增量）
```python
# 身份（M2-02）
run_id: str | None
turn_id: int | None
action_id: int | None
action_index: int | None
# 量测（初始朝向系投影，M2-02）
lateral_offset_m: float | None      # 初始系横向偏移（带符号）
heading_error_deg: float | None     # 转向动作：请求 vs 实达转角差
heading_drift_deg: float | None     # 前进动作引起的朝向漂移
goal_position_error_m: float | None # 终点到请求目标点欧氏距离
# 既有：status, commanded_action, executed_action, start_pose, target_pose, end_pose,
#       duration_s, blocked, cancelled, safety_status, safety_verified, failure_reason,
#       position_error_m（语义修正为初始系前向误差，带符号）
```

### 2.3 VlnExecutionFeedback（新数据类）
```python
@dataclass
class VlnExecutionFeedback:
    run_id: str
    skill_name: str            # "active_vln" | "stream_vln"
    turn_id: int | None
    action_index: int | None
    execution_status: str      # ExecutionStatus 名（动作级）
    safety_status: str         # SafetyStatus 名
    progress_delta_m: float | None   # max(0, -position_error_m)：还差多少没完成
    position_error_m: float | None   # 初始系前向误差（带符号）
    heading_error_deg: float | None
    blocked_streak: int              # supervisor 的连续受阻计数
    recommended_disposition: str     # Disposition 名（建议，非命令）
    timestamp: str             # ISO-8601 UTC
    def as_dict(self) -> dict[str, Any]: ...   # JSON-able
```

### 2.4 Disposition（新枚举）
```python
class Disposition(str, Enum):
    CONTINUE = "CONTINUE"                # 正常继续
    REOBSERVE = "REOBSERVE"              # 单次失败 → 策略下一轮重观察（既有行为的事实描述）
    HALT_AND_REPORT = "HALT_AND_REPORT"  # 预算耗尽 → 任务级有界终止
    CANCELLED = "CANCELLED"              # 用户取消 → 恢复立即结束（R6）
```

### 2.5 RecoveryConfig / RecoverySupervisor（新）
```python
@dataclass
class RecoveryConfig:
    blocked_budget: int = 3
    safety_reject_budget: int = 3
    no_progress_turn_budget: int = 5
    min_progress_m: float = 0.05
    recovery_time_budget_s: float = 180.0

class RecoverySupervisor:
    last_disposition: Disposition        # 公开：observe 后可读
    def begin_run(self, start_pose: dict | None) -> None: ...   # 重置全部预算
    def blocked_streak(self) -> int: ...
    def observe(self, result: VlnActionResult, end_pose: dict | None) -> Disposition: ...
    def halt_reason(self) -> str: ...    # 哪个预算命中（halt 后有意义）
```
约束（结构测试固化）：不引用任何运动/MCP/能力面；纯输入→建议输出。

## 3. vln_task.py 增量

```python
class TaskSnapshot:
    last_feedback: dict[str, Any] | None = None   # 只读旁路槽；as_dict() 含 "last_feedback"
class VlnTaskRuntime:
    def set_feedback(self, run_id: str, feedback: dict[str, Any]) -> None: ...
```
`get_vln_task_status` JSON 新增 `"last_feedback"` 键（无 run 时为 null）。状态机、终止原因、
停止抢占、取消语义零改动。

## 4. 技能侧增量（两技能对称）

```python
# 端口（autoconnect 按 (name,type) 接 CostMapper）
global_costmap: In[OccupancyGrid]

# start() 内（新私有方法，transport None 时安全跳过）
def _wire_costmap_cache(self) -> None: ...

# 每动作执行入口（签名增量；legacy 路径不含新参）
def _run_action(self, action_id, magnitude, handle=None, *,
                turn_id=None, action_index=None) -> bool
def _execute_via_adapter(self, handle, action_id, magnitude, cancel, *,
                         turn_id=None, action_index=None) -> bool

# 反馈桥（skill_name 区分两技能）
def _publish_execution_feedback(self, handle) -> None

# 监督器工厂（recovery_enabled=False 时恒 None）
def _recovery_supervisor(self) -> RecoverySupervisor | None
```

run 循环行为增量（仅 supervised+recovery）：HALT → `handle.finish(FAILED, EXECUTION_ERROR, reason)`；
每动作后反馈发布。其余路径逐字节不变。

## 5. 评测驱动器（demo_v2_recovery_eval.py，实验目录）

```
--mode {v0,v1,v2} --out DIR [--scenarios 1,2,3,4,5,6] [--max-turns N]
```
产出 `episodes.jsonl`（每场景一条：start/end pose、位移、时长、轮数、终态、终止原因、
last_execution_result、last_feedback、tool_updates 追踪、external_success 判据与结果）与
`summary.json`。成功判定为**外部 odom 证据**（驱动器自己的判据），非模型自述。
