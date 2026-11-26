# VLN-M1-02A 验收报告（report.md）

基线：main @ `6748b3113180c25a4f963e5a929f5a1bee0b9bc5`（本地=远端已核对）。
分支：`task/vln-m1-02a-episode-recording`。未改 VLN 推理/运动执行/任务生命周期行为；未操作真实 Go2；未停运行栈；未改训练代码；未合并 main；未进 M1-02B。

## 已实现的采集字段

- **元数据**：schema_version、episode_id、run_id（1:1，可经 get_vln_task_status 追溯）、policy_name、instruction、max_turns、robot_type（派生 go2）、config_hash（config 序列化 SHA-256）、created_at。
- **每轮**：turn_id、observation_timestamp、图像元信息（format/shape/frame_id/SHA-256，save 模式加 media 引用）、odom（frame_id + position_m + orientation_xyzw + sensor_ts）、inference_start/end、inference_latency_ms、model_raw_output（active_vln 答案原文 / stream_vln 服务器原始 action 数组）、parsed_actions（id/type/magnitude/unit/index，顺序保留）、batch_index（stream_vln）。
- **执行**：action 全量字段、target_pose（PD homing 目标）、odom_before/after、execution_start/end、execution_result（5 值枚举）、cancellation_flag。
- **终态**：final_state、termination_reason（7 值）、turns_executed、duration_s、error_message、ground_truth_available（恒 false）、success（恒 null）、metrics（执行结果计数）、events_count、incomplete。
- **机制**：增量 JSONL、原子 summary、fail-safe（磁盘坏自禁用不抛异常）、幂等 finalize、无 summary 即 INTERRUPTED 识别、媒体默认 none。

## 仍缺真实数据源的字段（显式 null，绝不伪造）

| 字段 | 原因 |
|---|---|
| environment_id | MuJoCo 栈未暴露场景 id |
| simulator | 需栈配置侧派生（mujoco/real），技能进程内不可见 |
| model_version | 端点/服务器无版本接口 |
| model_name（stream_vln） | 服务器响应只含 action 数组，不回模型名 |
| model_name（active_vln，config.model=None 时） | 端点列名未查询（可后续补：启动后 models.list 持久化） |
| success / SR / SPL | 栈内无目标真值（ground_truth_available 恒 false） |

## 已在测试链路验证

全部 §六 1-10 项（见 test_report.md）：两类策略正常完成/取消/推理异常/执行失败/预算耗尽；中断识别；重复终态；关闭零变化；读取校验（含故障注入与两媒体模式）。全量回归 217/0 + perceive 2/2 + ruff/mypy 触及文件 0 新增 + diff-check 干净。CLI 数据级回放：两份样例 consistency OK。

## 尚未经 MuJoCo 真实运行验证

- 图像元信息/SHA-256 与真实相机帧的对应（假件为合成 8×8 帧）。
- odom 真实坐标系语义（frame_id 实际取值，如 map/odom/world）。
- vllm/OpenAI 端点真实推理时延量级与模型列名行为。
- StreamVLN 服务器真实响应字段稳定性（当前只取 `action`，按官方 realworld server 形状）。
- 长时运行（数百轮）的文件体积与 append 性能（本轮未做压力测试）。

## 与 vln_benchmark Episode v0.2 的对接差距

v0.2 为生成侧基准规范（seed/资产版本/可行域/评估档案），本栈为运行侧记录；对接方式为身份注入而非兼容写。缺口：benchmark_version、task{task_id,task_version}、generation{seed,...}（生成侧专属，由其预生成注入）、robot 正式资产身份（其用 unitree_go2/go2_benchmark_asset v0.1，本栈无对应物）、instruction_id、scene{asset_refs,parameters}、constraints、evaluation{evaluator_version,metric_profile}。已兼容：start.pose（Pose3D 同构：position_m+orientation_xyzw+frame_id）、episode_id 概念、max_turns≈max_steps。schema_version 命名空间差异已记录（0.1 运行侧 vs 0.2 生成侧，对接时以转换器或双字段并存）。详细映射见 field_mapping.md。

## 交付物清单

- `dimos/dimos/navigation/experimental/episode_recorder.py`（recorder + reader + CLI）
- `dimos/dimos/navigation/experimental/test_episode_recorder.py`（13 测试）
- `dimos/dimos/navigation/experimental/active_vln/skill.py`、`stream_vln/skill.py`（接入，默认关闭 + 旧签名桥接）
- `artifacts/vln_m1/m1_02a/`：current_data_inventory.md、episode_schema_v0.1.json、field_mapping.md、design.md、test_report.md、report.md、sample_episodes/{active_vln_sample,stream_vln_sample}（小规模：events 6-8.9KB，manifest/summary <650B，无像素数据入库）
