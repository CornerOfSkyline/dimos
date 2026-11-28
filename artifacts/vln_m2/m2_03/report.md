# VLN-M2-03 验收报告（report.md）

分支 `task/vln-m2-03-mission-planning`（自 main `4864aeb` 切出；main 未动、未合并、
未进 M2-04）。运行栈全程未重启（office_555 同组进程）；未操作真实 Go2；未清理用户
未跟踪文件。

## 状态矩阵（任务 §9 要求的六档区分）

| 能力 | 设计 | 实现 | 单测 | MuJoCo 验证 | 备注 |
|---|---|---|---|---|---|
| 技能能力矩阵（源码级） | ✓ | ✓ | — | — | current_architecture.md §B（11 技能） |
| MissionPlanner（结构化计划） | ✓ | ✓ | ✓（27 项之 9） | ✓（五次 mission 的 plan 阶段） | LLM 路径单测覆盖；实机用确定性模板（离线诚实默认） |
| 计划校验三规则 | ✓ | ✓ | ✓（4 项） | —（实机计划全部合法输入） | 未知技能/伪参数/缺判据 |
| 计划/执行分离 | ✓ | ✓ | ✓（零副作用） | ✓（驱动器阶段表显式分离） | |
| SkillSelector 场景 A/B | ✓ | ✓ | ✓（5 项） | ✓（两形态实机路由 + 理由存档） | |
| SkillSelector 场景 C（受阻） | ✓ | ✓ | ✓（4 项） | ✓（HALT/SAFETY 实机快照驱动裁决） | |
| SkillSelector 场景 D（不确定） | ✓ | ✓ | ✓（4 项） | ✓（vln 两例 POLICY/HALT≠成功，如实 FAILED） | |
| 反馈审计读取路径 | ✓ | ✓（零新增通道） | — | ✓（快照全程入档） | get_vln_task_status 既有路径 |
| 任务级授权扩展 | ✓（设计） | ✗（按任务书保守分支） | — | — | authorization_review.md §四；**需用户批准才实现** |
| 辅助分阶段实机任务 | ✓ | ✓ | — | ✓（五次：成功/受阻×2/取消/换路） | ASSISTED 标注 |
| 任务级八项指标 | ✓ | ✓（记录结构） | — | ✓（初值实测） | task_comparison.md |
| 自主多运动闭环 | ✗（超出授权边界） | ✗ | — | — | 不宣称、未尝试 |

## 交付物

| 文件 | 内容 |
|---|---|
| `current_architecture.md` | Agent/MCP 调用链重建、11 技能能力矩阵（源码实测）、七问逐答 |
| `design.md` | 纯库+建议形态的取舍、MissionPlan/Selector 设计、审计路径、授权形态 |
| `interface_spec.md` | 全部新接口签名与字段 |
| `authorization_review.md` | M1 边界精确表述、逐问回答、**任务级授权扩展设计（未实现）** |
| `test_report.md` | 单测 27/27、实机五次、回归 295/0、授权零改动证明、过程缺陷 |
| `task_comparison.md` | 八项指标实测、V0/V1 对照方法（不宣称提升——条件不等价） |
| `mission_planner.py` | 纯库（SkillCapabilityTable/MissionPlanner/MissionSelector） |
| `test_mission_planner.py` | 27 项单测 |
| `demo_m2_03_mission.py` | 实机 mission 驱动器（ASSISTED 标注固化） |
| `live_mission/` | 五次运行 JSON+日志（含两次如实失败与两次驱动器修正过程） |

## 最终验收重点的自答（任务 §9）

**大脑是否真正开始根据任务目标和执行反馈选择、协调不同技能，而不是给 VLN 加一层
调用包装？**——**是，且证据在三个只有"真协同"才会出现的现象里**：
1. **选择随证据分叉**：同一个 travel 子任务，ground 坐标时选 move_to（可自证路径），
   语义时选 active_vln，未 ground 时拒绝路由并建议 observe——选择依据是**目标形态**
   而非"有什么调什么"（实机两形态 + 单测三场景）；
2. **反馈改变裁决**：五次实机 navigate 的 M2 快照（SAFETY_REJECTED/HALT/CANCELLED 三种
   形态）各自驱动了不同的子任务状态与后续建议（FAILED→ask_user / CANCELLED→终止），
   blocked 变体里位姿偶然达标但 run 已 HALT——selector **按反馈判 FAILED 不翻案**
   （判据与反馈冲突时如实报冲突而不是圆成功）；
3. **VLN 只是候选之一**：能力表里 active_vln 与 move_to/navigate_with_text/observe 平权，
   计划的候选序由判据可证性决定（move_to 优先正因为其成功可自证）——VLN 退回"无标签
   语义路线"的本位，不再是万能入口。
包装层做不到这三点：包装不会因为"目标是坐标"而换工具，也不会因为"反馈说 HALT"而改判。

## 局限与下一步（如实）

1. **任务级授权未实现**（按任务书保守分支）：多阶段自主执行需用户批准
   authorization_review.md §四的设计（白名单+次数/时间/目标三预算+M1 停止语义复用）；
2. LLM 分解路径单测覆盖、实机未跑（模板已满足本轮验证需求；LLM 分解的实机质量
   留待下一轮）；
3. V0/V1 成功率对照未做宣称（初始条件不等价）；方法可复跑已建立；
4. office_555 的 vln 两次均在到达前遇安全拒绝 HALT（策略选路与预检的交互——如实记录，
   非本轮缺陷；blocked 场景本身就是为验证受阻路径设计的）。

## Git（§9）

- 分支 `task/vln-m2-03-mission-planning`；本轮提交后独立双通道（ls-remote + GitHub API）
  验证远端 == 本地（SHA 推送后回填于下）；main 未动（`4864aeb`）。
- 工作区：仅用户未跟踪 `dimos_repo_git_backup/`；机器人静止（mission 末 drift 断言 + 复测）。

本轮完成，停止等待审核。不合并 main，不进入 M2-04。
