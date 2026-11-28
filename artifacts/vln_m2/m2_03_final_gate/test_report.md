# VLN-M2-03-GATE 测试报告（test_report.md）

分支 `task/vln-m2-03-final-gate`（基线 `a7662fc`）。栈未重启；机器人运行前后均验证静止。

## A. 复现证据（修复前）

`p1_p3_reproduction_red.log`：**10 failed / 10 passed**——
- FAILED+判据 → 翻转为 SUCCEEDED（可自证工具路径）
- HALT+判据 → 翻转 SUCCEEDED
- VLN POLICY_STOP+判据 → 翻转 SUCCEEDED
- 冲突无记录
- FAILED+ask_user → mission 显示 in_progress
- CANCELLED+PENDING → in_progress
- run 绑定缺失 ×4（bind_run 不存在）

## B. 修复后测试

| 文件 | 数量 | 覆盖 |
|---|---|---|
| `test_gate_mission_correctness.py` | **20/20** | 任务 §二 六例（FAILED/HALT/CANCELLED/RUNNING 各 +判据；COMPLETED±判据）+ POLICY_STOP×2 + 冲突记录 + 任务 §五 状态转换（waiting_user/failed/cancelled/succeeded/in_progress）+ 身份绑定（run 不匹配/匹配/过期/rebind/命名空间分离） |
| `test_gate_validation.py` | **35/35** | 任务 §四 七项：必填（move_to 无坐标/VLN 无指令）、类型（字符串坐标/布尔坐标/relative 非 bool/list）、有限与范围（NaN/inf/1e9/720°）、逐候选校验（双候选各按己签名）、未 ground 无坐标运动、非法预算（负/0/1e12/字符串→默认）、畸形提案安全降级（5 形态）+ 模块纯度 AST + 零副作用 |
| `test_mission_planner.py`（M2-03 原有） | 27/27 | 更新到新口径：快照带 run_id+绑定（`_bound_snapshot`）；聚合断言更新（failed→waiting_user/abort→failed 的分级）——**行为增强驱动的测试更新，逐条在提交信息与本报告记录** |

## C. 真实 MuJoCo 证据（P4）

### C1. 真实 move_to 经合法公开 MCP 路径（L1 证据，六次）

`real_move_to/mcp_move_to_calls.json` + 栈日志提取。链路：
操作者 curl → `POST /mcp` `tools/call {move_to}` → McpServer 能力仲裁 →
forkserver worker → `move_to` → A*（global planner set_goal→找路径）→ local planner →
阻塞返回（outcome+终点+目标）→ 栈日志 `MCP tool call / SKILL move_to duration_ms /
MCP tool done` 三行齐全。

| 调用 | 目标 | 真实结果 | 位移 |
|---|---|---|---|
| #1（CLI） | (9.41, 9.32) | Navigation timed out（CLI 30s 先断，服务端跑完 54.4s） | **5.7m**（(3.45,-13.57)→(8.38,-11.17)） |
| #7 | (-9.63,-16.37) | cancelled or failed（目标在障碍区） | 0.14m |
| #8/#9/#10 | 近距/后向/costmap-free | cancelled or failed | ≤6mm |
| #11 | (-5.56,-15.37) 5m 远 | cancelled or failed | 11mm |

后四次的原因（栈日志诊断）：机器人在 M2-GATE 实验后被留在墙角死角——global planner
**找到了路径**（"Found path 1.1x robot width"），local planner 因 "Obstacle detected
ahead" 不发运动，8s 后 stuck 判定→重规划→取消循环。**这是真实环境处境下的诚实失败**，
非路径缺陷。M1 门控全程保留（能力仲裁在每次调用上生效；无 USER_COMMAND 伪造——操作者
指令本身就是用户授权）。

### C2. 技能选择由策略产生（policy 模式）

`policy_selection/`：`--selection-mode policy` 下候选列表同时含 `move_to` 与
`active_vln`，selector 独裁（launch 参数只设置 groundedness 输入）：

| 案例 | groundedness | 策略选择 | 理由（入档） | 结果 |
|---|---|---|---|---|
| policy_move_to | true | `move_to` | "Scenario B: explicit grounded target — prefer the self-verifiable coordinate navigation" | 判据 0.183m ✓ → travel SUCCEEDED |
| policy_vln | false | `move_to`* | "first valid candidate in preference order" | 判据 0.18m ✓ → SUCCEEDED |

\* 未 ground 案例：坐标参数仍来自真实锚点（ground 阶段的真实 PD 降落点）——参数真实
合法，selector 按表校验通过；scenario A 的“未 ground→observe”路由发生在**无合法坐标**
时（单测覆盖）。两案例的执行分支均按 **chosen**（selector 的选择）而非 launch 参数
（原驱动器 bug——KeyError 暴露后修复，日志保留）。

### C3. 观察阶段的两层区分

`--confirm-goal`：真实 LLM 判断活帧（"robot standing in an open area? YES/NO"）。
实测：vllm 的 ActiveVLN 策略输出动作序列（"turn left 2…"）——**语义确认为 false
（未确认）**，mission 记 waiting_user，不宣称完成。无 `--confirm-goal`：只记
`frame_captured: true` + “semantic confirmation NOT run — no goal-condition claim made”
（observe 子任务 UNCERTAIN）。**语义确认模型错配如实记录**（导航策略非 VQA 模型；
正确工具是 cockpit 的通用 LLM——留待后续，本轮不掩盖）。

## D. 最终回归（全绿）

- `pytest dimos/navigation/experimental/ dimos/perception/experimental/test_perceive_loop_skill.py`：
  **350 passed / 0 failed / 3 deselected**（M2-03 基线 295 + GATE 55）
- M1 授权与停止专项（auth_closure/auth_gate×2 + vln_task + 双 VLN skill）含于 350
- M2 专项（gate×2 + p1 + recovery + adapter）62 passed 不变
- legacy 默认锚通过；ruff 全目录 **All checks passed**；mypy（5 文件）**0 errors**；
  `git diff --check` clean
- LCM 环境性失败单列（`dimos/core/`，本电池外，历轮口径）；3 deselected 是仓库 marker
  排除（self_hosted 等）非失败

## E. 过程缺陷如实记录

- policy 模式初版执行分支仍读 `args.nav_skill`（KeyError: 'instruction' 暴露）——
  改为按 `chosen` 执行；失败日志保留（policy_vln 首跑）；
- 语义确认初跑即发现模型错配（ActiveVLN 回动作序列）——未换模型重跑，如实记 false；
- 六次真实 move_to 中五次“cancelled or failed”——诊断为环境死角而非代码缺陷
  （诊断过程与栈日志提取全部入档）。
