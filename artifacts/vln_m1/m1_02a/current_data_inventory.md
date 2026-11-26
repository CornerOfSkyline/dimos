# M1-02A 现状数据盘点（current_data_inventory.md）

基线：`main @ 6748b3113180c25a4f963e5a929f5a1bee0b9bc5`（本地 = 远端已核对）
分支：`task/vln-m1-02a-episode-recording`

阅读对象：`dimos/navigation/experimental/vln_task.py`（331 行）、`active_vln/skill.py`（697 行）、`stream_vln/skill.py`（413 行）、M0 episode 运行记录（`artifacts/vln_m0/{activevln_runs,streamvln_runs}`）、vln_benchmark Episode Spec v0.2（本机存在：`/home/zjf/workspace/vln_benchmark_ws/vln_benchmark/docs/specs/episode_spec.md`，已完整阅读，见第五节）。

## 一、VlnTaskRuntime 已保存的数据（内存态，进程内可查）

| 字段 | 来源 | 保存于 TaskSnapshot |
|---|---|---|
| run_id | `VlnTaskRuntime.begin()`（uuid4.hex） | ✓ |
| policy_name | runtime 构造（"active_vln"/"stream_vln"） | ✓ |
| instruction | 技能入参 | ✓ |
| state | 状态机（CREATED/RUNNING/STOPPING/COMPLETED/FAILED/CANCELLED） | ✓ |
| current_turn / max_turns | run 循环经 `set_stage(..., turn)` | ✓ |
| current_stage | INFERENCE/ACTION_EXECUTION/WAITING_OBSERVATION/STOPPING | ✓ |
| started_at / updated_at / finished_at | 状态转换时戳 | ✓ |
| termination_reason | POLICY_STOP/TURN_BUDGET_EXHAUSTED/USER_CANCELLED/POLICY_ERROR/SENSOR_UNAVAILABLE/EXECUTION_ERROR | ✓ |
| error_message | FAILED 时 | ✓ |
| stale_s | 查询时派生（>30s 未刷新） | ✓（派生） |

**边界**：以上全部**仅存在于内存**（历史环形 8 条，`get_vln_task_status` 可查）；进程退出即失。没有任何落盘。

## 二、仅存在于日志的数据（无结构化保存）

- 每轮模型的**原始文本输出**（`logger.info("ActiveVLN turn %d: %s")` / `stream_vln turn: server actions %s`）。
- 每个动作执行的成败（`_run_action`/`_execute` 返回 bool 仅进循环分支；"did not complete" 只有 logger.info）。
- PD homing 的实际轨迹细节（blocked/stuck 放弃、超时）。
- StreamVLN 服务器**原始动作 id 序列**（`raw`）——解析与 coalesce 前的数据，仅 logger.info。
- M0 的 episode.json/steps.jsonl 正是从这些日志**事后提取**的（`artifacts/vln_m0/*/ep*`，含 `skill_completion_line` 等日志行回放），非运行时结构化记录。

## 三、推理/执行过程中可直接获取的数据（当前未采集，可低成本采集）

- **观察**：`self._latest_image`（ndarray BGR/RGB、format、frame_id、ts）与 `self._latest_odom`（position xyz、orientation 四元数、ts）——每轮取用前均已在手。
- **推理时延**：`_chat()`/`_post_frame()` 前后 `time.monotonic()` 差，可精确到毫秒。
- **原始模型输出**：`answer` 文本（active_vln）／服务器 JSON 的 `action` 字段（stream_vln）——调用点变量。
- **解析动作**：`_parse_actions(answer)`/`_parse_server_actions(raw)` 输出的 (action_id, magnitude) 列表（解析后、coalesce 前）；coalesce 后的执行列表（当前代码里两者先后可分别取得）。
- **执行时延与结果**：`_run_action`/`_execute` 前后时间戳 + 返回 bool。
- **odom_before/odom_after**：动作前后 `self._latest_odom`（执行点可取）。
- **target_pose**：`_relative_goal(pose, ...)` 计算出的目标（执行点局部变量）。
- **状态转换**：runtime 的 set_stage/finish 全部可在技能侧同步上报（同一调用点）。

## 四、当前无法获取 / 需环境侧供给的数据

| 数据 | 现状 | 说明 |
|---|---|---|
| environment_id / 场景标识 | 无法获取 | MuJoCo sim 蓝图没有对外暴露场景 id；蓝图配置字符串可作为**部分替代**（config hash 路径，需上游字段） |
| robot_type | 部分可获取 | 蓝图名/适配器注册表（`sim_mujoco_g1` 等）可从 stack 配置侧取得；技能进程自身只知道自己是 Go2 部署形态，未携带正式 robot id |
| simulator 标识 | 同上 | 从栈配置派生（mujoco/sim/real），技能内无该信息 |
| model_name / model_version | 部分可获取 | active_vln：config.model（None 时为 endpoint 首个模型，启动后可查）；stream_vln：服务器侧模型名**未随响应返回**（仅动作 id），需后续请求或服务器补暴露——记为缺口 |
| config_hash | 可派生 | 技能 config 为 pydantic BaseConfig，可对序列化 dict 做稳定哈希（本轮实现） |
| ground_truth / 导航成功 | 无法获取 | 栈内无目标真值；success 必须为 null（§二 要求 6） |
| SR/SPL 等指标 | 无法获取 | 同上，不存在即不伪造 |

## 五、vln_benchmark Episode v0.2 字段映射（本机仓库已读，非猜测）

vln_benchmark 的 Episode v0.2 是**生成侧基准单元规范**（seed/asset/生成器版本/可行域门/评估器档案），与本轮**运行侧记录规范**目的不同；对齐方向为"运行记录可携带 v0.2 身份以供后续对集"。

| v0.2 必填组 | 本轮 v0.1 运行侧对应 | 对接状态 |
|---|---|---|
| schema_version "0.2" | schema_version "0.1"（运行记录，不同语义） | 不同名空间，记为对接差距 |
| episode_id（逻辑数据集 id，非指纹内容） | episode_id（本记录 id，= run_id 的可追溯映射，见 field_mapping） | 概念兼容 |
| benchmark_version | 无来源 | **待对接**（vln_benchmark 侧版本号需其仓库注入） |
| task{task_id,task_version} | 无来源（instruction 文本有，task id 无） | **待对接** |
| generation{seed, 两个 generator 版本} | 无来源（运行记录不做程序化生成） | 不适用（生成侧专属）；对接时由 vln_benchmark 预生成注入 |
| robot{robot_id,asset_id,asset_version,3×profile_version} | 仅 robot_type（派生，非正式 id） | **部分待对接**（正式 Go2 资产身份 v0.2 用 unitree_go2/go2_benchmark_asset v0.1，本栈无对应物） |
| instruction{instruction_id,text} | instruction 文本；id 无 | **部分待对接** |
| scene{asset_refs,parameters} | environment_id 缺失 | **待对接** |
| start.pose（Pose3D：frame_id + position_m + orientation_xyzw，四元数范数 1e-6 校验，禁欧拉/度/厘米） | odom 首值可映射（xyz + 四元数，xyzw 顺序需对齐；frame_id 有） | **可映射**（字段级兼容） |
| goal{type,target_semantic_id,parameters} | 无来源（无 GT） | 不适用（本轮 success=null 原则一致） |
| constraints{hard,soft} | 无来源 | **待对接** |
| ground_truth{semantic_entities,valid/forbidden/support regions,stage_graph} | 无来源 | 不适用（一致：无 GT 不伪造） |
| termination{timeout_s,max_steps,fatal_events} | max_turns（=max_steps 语义）；timeout_s 无单一对应（step_timeout 是单动作级） | **部分可映射** |
| evaluation{evaluator_version,metric_profile} | 无来源（不伪造 SR/SPL） | **待对接**（后续基准评估轮） |

对接差距汇总见 report.md；本轮不实现 v0.2 兼容写（记为 M1-02B+ 对接项）。
