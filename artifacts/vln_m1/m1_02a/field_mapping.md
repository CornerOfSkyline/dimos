# M1-02A 字段映射（field_mapping.md）

Schema v0.1 字段 ↔ 数据源 ↔ vln_benchmark Episode v0.2 对齐。

单位/坐标系约定：位置 **米（SI，frame_id 声明坐标系，通常 map/odom）**；朝向 **四元数 x-y-z-w（范数 1，按传感器原值记录）**；前向幅值 **厘米（cm，策略约定）**；转向幅值 **度（deg）**；时延 **毫秒**；时间戳 **ISO-8601 UTC**；内部单调钟 `t_monotonic_s` 仅用于差值，不作身份。

## A. Episode 元数据（manifest.json）

| 字段 | 类型 | 来源 | 说明 |
|---|---|---|---|
| schema_version | "0.1" | 常量 | |
| episode_id | str | `active_vln_<run_id hex>` / `stream_vln_<run_id hex>` | 与 run_id 1:1 |
| run_id | str | `VlnTaskRuntime.begin()` uuid4.hex | 可经 get_vln_task_status 追溯 |
| policy_name | enum | runtime 构造参数 | active_vln/stream_vln |
| instruction | str | 技能入参 | |
| environment_id | str\|null | **null**——栈未暴露场景 id | 显式缺失 |
| robot_type | str\|null | "go2"（部署形态常量） | 非 v0.2 正式资产 id |
| simulator | str\|null | **null**——需栈配置侧派生 | 显式缺失 |
| model_name | str\|null | active_vln: config.model（None 时端点未列名→null）；stream_vln: **null**（服务器不随响应返回模型名） | 已知缺口 |
| model_version | str\|null | **null**——端点/服务器无版本接口 | |
| config_hash | str\|null | 技能 config 序列化 dict 的 key 排序 SHA-256 | 实现于 recorder |
| created_at | ISO-8601 | recorder 创建时刻 | |
| max_turns | int | handle.max_turns | |

## B. 每轮决策（events: turn_observation / inference / action_parse）

| 字段 | 类型 | 来源 |
|---|---|---|
| turn_id | int | 循环变量（1 起） |
| observation_timestamp | str\|null | 传感器帧自带 ts→ISO；无则 null |
| image.ref | str\|null | save 模式下 `media/turn_XXXX_NNN.jpg` 相对路径；none 模式 null |
| image.format / shape / frame_id / sha256 | str/[int,int,int]/str/str | 帧属性 + 内容摘要（不入像素） |
| odom.{frame_id,position_m[3],orientation_xyzw[4],sensor_ts} | 见约定 | `self._latest_odom` |
| inference_start/end | ISO | 调用前后墙钟（bracket） |
| inference_latency_ms | number\|null | monotonic 差×1000 |
| model_raw_output | str（active_vln 答案原文）／list（stream_vln 服务器原始 action 数组）\|null | 解析前原值 |
| parsed_actions[].{action_index,action_id,action_type,action_magnitude,action_unit} | | coalesce 后执行表，顺序保留 |
| raw_actions | list\|null | active_vln=同 parsed（其"原始"即答案文本）；stream_vln=null（原始=服务器数组已记于 model_raw_output） |
| batch_index | int\|null | stream_vln：服务器应答批次（=turn）；active_vln null |

## C. 动作执行（events: action_execution）

| 字段 | 来源 |
|---|---|
| action_id/action_type/magnitude/unit/action_index/batch_index | 同上（执行的那一项） |
| target_pose | `_relative_goal` 计算的 PD homing 目标（frame/position_m/orientation_xyzw） |
| odom_before / odom_after | 执行前后 `self._latest_odom` |
| execution_start / execution_end | 执行前后 |
| execution_result | completed（到位）/ blocked_or_timeout（受阻或超时）/ not_started（无 odom）/ refused_cancelled（取消被拒）/ skipped_stop（策略 stop，未执行） |
| cancellation_flag | 执行中看到取消事件 |

## D. 终态（events: episode_end + summary.json）

| 字段 | 来源 |
|---|---|
| final_state | COMPLETED/FAILED/CANCELLED（INTERRUPTED 为 reader 对无 summary 记录的判定，不由技能写） |
| termination_reason | POLICY_STOP/TURN_BUDGET_EXHAUSTED/USER_CANCELLED/POLICY_ERROR/SENSOR_UNAVAILABLE/EXECUTION_ERROR/UNKNOWN |
| turns_executed | 有推理的轮数 |
| duration_s | recorder monotonic 差 |
| error_message | FAILED 时的错误串 |
| ground_truth_available | **false（常量）**——本栈无目标真值 |
| success | **null（常量）**——无 GT 不判成功，不伪造 SR/SPL |
| metrics | 仅诚实可算计数（执行结果分布） |
| events_count | 终态时事件数（reader 对账） |
| incomplete | false（正常 finalize）；中断由"无 summary"识别 |

## 与 vln_benchmark Episode v0.2 的映射（对齐方向：运行记录可携带 v0.2 身份）

| v0.2 | 本轮 v0.1 | 状态 |
|---|---|---|
| schema_version "0.2" | "0.1"（运行侧记录，不同名空间） | 差距（对接时双字段并存或转换器） |
| episode_id | episode_id（1:1 run_id） | 概念兼容 |
| benchmark_version | 无来源 | 待 vln_benchmark 注入 |
| task{task_id,task_version} | instruction 文本有、task id 无 | 待对接 |
| generation{seed,generator 版本} | 不适用（生成侧专属） | 对接时由其预生成注入 |
| robot{asset_id 等正式身份} | robot_type="go2" 派生值 | 部分（正式资产身份缺失） |
| instruction{instruction_id,text} | text 有、id 无 | 部分 |
| scene{asset_refs,parameters} | environment_id=null | 待对接 |
| start.pose（Pose3D） | odom 同构（position_m+orientation_xyzw+frame_id） | **字段级兼容** |
| goal/constraints/ground_truth | 无来源（无 GT） | 不适用（一致：不伪造） |
| termination{timeout_s,max_steps} | max_turns≈max_steps；timeout_s 无单一对应（step_timeout 为动作级） | 部分 |
| evaluation{evaluator,metric_profile} | 无来源 | 待后续基准评估轮 |
