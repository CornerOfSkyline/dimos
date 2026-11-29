# VLN-M2-03 接口规范（interface_spec.md）

新模块 `dimos/navigation/experimental/mission_planner.py`（纯库：零端点、零线程、零 MCP、
零能力引用——授权姿态与 M2 RecoverySupervisor 同款）。其余接口零改动（M1/M2 文件 untouched，
git diff 可证）。

## 1. SkillSpec / SkillCapabilityTable

```python
@dataclass(frozen=True)
class SkillSpec:
    name: str
    takes: tuple[str, ...]            # 真实技能签名参数名（源码核对）
    returns: str
    motion: bool
    background: bool
    success_verifiable: bool          # 工具自身能否证明完成（move_to=True, VLN=False）
    reads_feedback: bool = False
    notes: str = ""

DEFAULT_SKILLS: dict[str, SkillSpec]  # 11 个已审计技能（active_vln/stream_vln/
                                      # navigate_with_text/move_to/observe/
                                      # look_out_for/tag_location/
                                      # get_vln_task_status/stop_*×3）

class SkillCapabilityTable:
    def __init__(self, specs: dict[str, SkillSpec] | None = None) -> None
    def get(self, name: str) -> SkillSpec | None
    def names(self) -> list[str]
    def motion_skills(self) -> list[str]
    def validate_call(self, name: str, args: dict[str, Any]) -> tuple[bool, str]
    # False + 原因：未知技能 / 参数不在真实签名内
```

## 2. Subtask / MissionPlan

```python
class SubtaskState(str, Enum):    # pending|running|succeeded|failed|blocked|
                                   # uncertain|cancelled|unresolved
class FailurePolicy(str, Enum):   # abort|retry_same|retry_alternate|ask_user

@dataclass
class Subtask:
    subtask_id: str
    goal: str                      # LLM/模板分解，原文保留（审计）
    candidates: list[str]          # 偏好序；表内校验
    args: dict[str, Any]           # 主候选参数；签名校验
    success_criterion: str         # 外部证据判据（必须）
    state: SubtaskState = PENDING
    failure_policy: FailurePolicy = ASK_USER
    attempts: int = 0
    last_skill: str | None
    last_reason: str | None
    evidence: list[str]            # 时间戳审计轨迹
    def record(self, line: str) -> None

@dataclass
class MissionPlan:
    mission_id: str                # uuid hex[:12]
    user_task: str
    goal: str
    success_conditions: list[str]
    subtasks: list[Subtask]
    time_budget_s: float           # 默认 600
    max_subtask_attempts: int      # 默认 2
    version: int = 1
    created_at: float
    plan_reason: str
    def as_dict(self) -> dict[str, Any]      # JSON-able
    def next_pending(self) -> Subtask | None
    def overall_state(self) -> str           # succeeded|succeeded_partial|
                                             # failed|cancelled|in_progress
```

## 3. MissionPlanner

```python
class MissionPlanner:
    def __init__(self, table=None,
                 llm_decompose: Callable[[str, list[str]], dict] | None = None,
                 time_budget_s=600.0, max_subtask_attempts=2) -> None
    def plan(self, user_task: str) -> MissionPlan
```

- `llm_decompose(user_task, skill_names) -> dict`（可选）：`{"goal", "subtasks": [{"goal",
  "candidates", "args", "success_criterion", "failure_policy"}], "success_conditions",
  "reason"}`。异常/None → 确定性模板（navigate-then-observe，travel 子任务 UNRESOLVED
  直到 ground）。
- 校验三规则：候选必须表内存在；参数必须在主候选真实签名内（否则 UNRESOLVED + args 清空）；
  不可自证的运动候选必须带 success_criterion（否则 UNRESOLVED）。
- **计划生成零副作用**（单测锁定）——与执行天然分离。

## 4. SkillSelector

```python
class SkillSelector:
    def __init__(self, table=None) -> None
    def select(self, subtask: Subtask, grounded: bool) -> tuple[str, str]
        # (skill, reason)；场景 A 未 ground → "observe"
    def adjudicate(self, subtask: Subtask, skill: str,
                   execution_result: dict[str, Any],
                   criterion_check: Callable[[dict[str, Any]], bool]
                   ) -> tuple[SubtaskState, str]
        # execution_result: get_vln_task_status 快照（或 move_to 类结果）；
        #   读取 state/termination_reason/last_feedback.execution_status/
        #   .recommended_disposition/.safety_status
        # CANCELLED > 一切；成功 = criterion_check（+不可自证工具还须 COMPLETED）；
        # BLOCKED/TIMEOUT→blocked；HALT→failed；SAFETY_REJECTED→blocked；
        # 其余无证据→uncertain
    def next_action(self, plan: MissionPlan, subtask: Subtask) -> tuple[str, str]
        # (skill|"ask_user"|"abort"|"continue", reason)——建议，非执行
```

## 5. 只读视图

```python
def mission_status(plan: MissionPlan) -> str   # 人读摘要（mission 技能返回形态）
```

## 6. 驱动器（实验目录，非产品路径）

```
demo_m2_03_mission.py --variant {normal|blocked|cancel} --nav-skill {vln|move_to} --out DIR
```
输出 `mission_<variant>_<skill>.json`：authorization_label（ASSISTED MULTI-STAGE）、
start_pose、target_anchor、final_plan.as_dict()、mission_state、stages[]（plan/ground/
reset/select/navigate（含 runtime_snapshot 全快照）/verify（判据+距离）/adjudicate
（state+next_action））、robot_at_rest。
