# VLN-M2-03 测试报告（test_report.md）

分支 `task/vln-m2-03-mission-planning`（main `4864aeb` 之上，未动 main）。

## A. 单元测试（`test_mission_planner.py`，27/27 PASS）

| 组 | 用例数 | 覆盖 |
|---|---|---|
| P1 计划结构 | 2 | 模板计划字段/UNRESOLVED 目标；JSON-able |
| P1 LLM 路径 | 4 | LLM 失败回退（含原因入档）；未知技能剔除；伪参数拒绝（UNRESOLVED）；不可自证运动缺判据 UNRESOLVED |
| P1 分离性 | 1 | 计划生成零副作用（表不变、无状态） |
| P1 能力表 | 2 | 真实签名校验（通过/未知参数/未知技能）；默认表覆盖审计技能清单 |
| P2 场景 A | 2 | 未 ground→observe；未 ground 时运动候选被跳过 |
| P2 场景 B | 3 | ground→可自证坐标导航（理由记录）；VLN 缺 instruction 不路由；带 instruction 正常路由 |
| P2 场景 D | 4 | POLICY_STOP≠成功；TURN_BUDGET≠成功；判据过才算成功；CANCELLED 优先于一切（即使判据过） |
| P2 场景 C | 4 | BLOCKED→alternate 重路由；M2 HALT→FAILED（不再试）；SAFETY_REJECTED→blocked；RETRY_SAME 预算耗尽→ask_user |
| P2 预算/聚合 | 5 | UNCERTAIN 一次重试后 ask_user；mission 状态聚合；next_pending 顺序；人读摘要；选择理由+证据留痕 |
| 隔离 | 1 | 两 mission 零状态共享（M2 streak-leak 教训的任务级应用） |

## B. 真实 MuJoCo 复合任务（`live_mission/`，五次运行全记录）

栈未重启；每 mission 六阶段：plan→ground（真实 PD 打锚点/aim）→reset→select→navigate
（真实 VLN 或 move_to 模拟）→verify（真实 odom 判据）→adjudicate（真实快照入 selector）。

| 运行 | navigate 结果 | verify（外部判据） | adjudicate | mission |
|---|---|---|---|---|
| move_to 成功 | 真实 PD 至锚点 done | **0.188m ≤ 0.6m ✓** | SUCCEEDED→continue | **succeeded** |
| vln attempt1 | SAFETY_REJECTED×3 → M2 HALT | 1.627m ✗ | FAILED→ask_user | in_progress（如实：HALT 后需用户决定） |
| vln attempt2（换起点） | 同上（40.3s 后 HALT） | 1.794m ✗ | FAILED→ask_user | in_progress |
| blocked（aim 墙） | HALT（3.78s 有界） | 0.008m（锚点=墙前，判据过但 run 已 FAILED——selector 按反馈判 FAILED，**不因位姿巧合翻案**） | FAILED→ask_user | in_progress |
| cancel | 8.01s 取消 | —（判据不适用） | CANCELLED | in_progress（记账 cancelled） |

关键验证点（任务 §6 六项覆盖）：
1. **正常分解与执行** ✓（move_to 成功线：plan→ground→select→execute→verify→succeed 全链）；
2. **条件选技能** ✓（场景 B move_to vs 场景 A vln 两形态实机 + observe 路由单测）；
3. **真实反馈进决策** ✓（五次 navigate 的完整 runtime_snapshot（含 last_feedback）都是
   adjudicate 的直接输入——SAFETY_REJECTED/HALT/CANCELLED 三种反馈形态各自驱动了
   不同的裁决输出）；
4. **失败/受阻/不确定** ✓（HALT→FAILED、SAFETY→BLOCKED 语义、UNCERTAIN 单测）；
5. **用户取消** ✓（cancel 变体：CANCELLED/USER_CANCELLED、静止、任务记账终止）；
6. **完成后验证目标** ✓（verify 阶段：外部 odom 判据 + 观测帧证据）。

**诚实标注**：全部运行为 ASSISTED MULTI-STAGE（每阶段操作者授权；JSON 的
authorization_label 字段固化）——非自主闭环。机器人每次结束静止（drift 断言）。

## C. 回归（全绿）

- `pytest dimos/navigation/experimental/ dimos/perception/experimental/test_perceive_loop_skill.py`：
  **295 passed / 0 failed / 3 deselected**（M2 合并基线 268 + M2-03 新增 27）；
- M1 授权/停止专项（auth_closure/auth_gate ×2 + vln_task + 双 VLN skill）含于上述 295
  （与 M2-MERGE 同电池）；
- M2 专项五文件（gate×2 + p1 + recovery + adapter）：62 passed（不变）；
- legacy 默认锚：`legacy_mode_unchanged_pd_path` 等通过；
- ruff（navigation/experimental 全目录，含新模块/驱动器）：**All checks passed**；
- mypy（mission_planner.py + 四个 M2 生产文件）：**0 errors**；
- `git diff --check`：clean。

**授权边界零改动证明**：`git status` 显示本轮仅新增 3 个文件（mission_planner.py、
test_mission_planner.py、demo_m2_03_mission.py）+ artifacts——**M1/M2 既有文件零修改**
（diff 范围即证明）。

## D. 已知环境性失败（单列）

LCM 多播类（`dimos/core/` 套件，本电池范围外）：沙箱无 UDP 多播，基线即失败，历轮口径。
3 个 deselected 是仓库 pytest 配置的 marker 排除（self_hosted 等），非失败。

## E. 过程缺陷如实记录

- move_to 模拟初版目标构造错（只给 x 偏移、丢 y；且用 `_relative_goal` 语义错配世界目标）
  → 换直接世界系 PoseStamped 构造；初版 stuck 结果保留为 move_to_attempt1_stuck；
- move_to 模拟的 runtime handle 初版不 settle（快照停在 RUNNING）→ 显式 finish 后快照正确；
- cancel 变体初版 pre-handle 泄漏（begin 后未 mark_running/finish，撞单活 run 限制）→ 改为
  同一 handle 上挂取消线程；失败日志保留；
- 文件名与内容错位一次（成功 mission 存成了 _stuck 名）→ 重命名对齐，全部日志留存。
