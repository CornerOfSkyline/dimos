# VLN-M2-03-MERGE 合并报告（m2_03_merge_report.md）

仓库 `CornerOfSkyline/dimos`。授权依据：最终合并执行指令（M2-03+GATE+GATE-RC 作为一个
实验性功能块 `--no-ff` 合并至 main）。本轮执行合并、P0 定向审核、合并后回归、推送与
远端核对；未修改 M0/M1/M2 授权与运动控制逻辑；未启动真实 Go2；未进入 M2-04。

## 1. 合并前 SHA（三方核对，全部通过）

| 项 | 预期 | 实测（fetch == ls-remote == GitHub API） |
|---|---|---|
| 远端 main | `4864aeb913aaac36ba52e19deaee70a3d4ad65c0` | 三方一致 ✓ |
| 源分支 `task/vln-m2-03-gate-rc` | `12928836509ae70203bc34028addcd97426685db` | 三方一致 ✓ |
| merge-base(main, source) | = main HEAD | `4864aeb…` ✓ |
| 提交链 | 完整 | main..source 5 提交：`a7662fc`（M2-03）→ `76630d1`（GATE）→ `cdf92fa`（GATE 报告）→ `6e388e6`（GATE-RC）→ `1292883`（RC 报告）✓ |
| 用户未跟踪 `dimos_repo_git_backup/` | 保留 | 全程未触碰 ✓ |

## 2. P0 第 6 项：两项定向审核（发现真实风险 → 修复 → 复核通过）

**结论：两项都存在真实执行风险。按指令停止合并，先修复（RED 复现存档
`m2_03_merge_audit/p0_audit_red.log`：6 failed），修复后 9/9 绿（`p0_audit_green.log`），
才执行合并。** 修复以 `86603b1` 提交在源分支上（合并在其之上——风险不进 main）。

**审核 1——已结束子任务经 select() 重新触发运动：风险属实。**
原实现：已 settle 的子任务调 `select()` 返回 `last_skill`（一个**运动技能名**，形态上与
新鲜路由不可区分）。触发面：mission 处于 waiting_user（子任务 FAILED）时大脑侧轮询
`select()` 会拿到 "move_to"+"already settled"——调用方可把它当作可执行的新路由。
且该路径**零测试覆盖**（风险存活至今的原因）。修复：已 settle（含 BLOCKED——重路由是
失败策略 `next_action` 的决定权，不是 `select()` 的）一律返回 `("", "<state> settled —
no route")`——永不返回技能名。4 项 RED→GREEN 锁定。

**审核 2——同步 bind_call 结果跨调用/跨重试复用：风险属实。**
原实现：`bound_call=True` 永久有效——同一 call 结果可喂两次（吞两次尝试），且重试
rebind 后**旧尝试的 call 结果仍可裁决新尝试**（跨重试复用）。修复：call 绑定**一次性**
（首个过身份的结果即花掉；重复喂入拒绝 "already spent"）+ call 结果携带
`call_finished_at`（早于绑定时刻→"stale…cross-retry reuse refused"）。2 项 RED→GREEN +
2 项护栏锁定。

## 3. 合并执行与提交

- **合并提交 SHA：`c0a556a8d31bd31770e363b23c1a5e47c089de03`**
  （`merge(vln): M2-03 experimental mission planning and skill routing (GATE + GATE-RC)`）
- 方式：`--no-ff`（独立 M2-03 合并节点）；未 squash/cherry-pick/改写历史/force；
- **合并的全部 6 个提交**（含审核修复）：

| # | SHA | 内容 |
|---|---|---|
| 1 | `a7662fc` | feat(vln): M2-03 — mission planning + skill routing |
| 2 | `76630d1` | fix(vln): M2-03-GATE — 裁决权威/校验/终态/证据重标 |
| 3 | `cdf92fa` | docs(vln): GATE 报告 SHA 回填 |
| 4 | `6e388e6` | fix(vln): M2-03-GATE-RC — grounding 路由/身份校验/证据修正 |
| 5 | `1292883` | docs(vln): GATE-RC 报告 SHA 回填 |
| 6 | `86603b1` | fix(vln): M2-03-MERGE P0 audits — 两项定向审核修复 |

- 范围：45 文件，+6726/−0。全部为新增（纯库/测试/驱动器/文档/审计证据）——
  **M0/M1/M2 既有源码零改动**（diff 无任何修改行；授权与运动控制逻辑未触碰）。

## 4. 合并后完整回归（全部在合并后的 main 上）

| 套件 | 结果 |
|---|---|
| 全量 pytest（navigation/experimental + perceive_loop） | **376 passed / 0 failed / 3 deselected**（预期基线 367 + P0 审计 9） |
| M2-03 专项（planner/gate/validation/rc/merge-audits 五文件） | **108 passed** |
| M1 授权、停止、生命周期专项（auth_closure/gate ×2 + vln_task + 双 VLN skill） | **121 passed** |
| M2 反馈、监督、恢复专项（p1_gaps/recovery/adapter/gate×2） | **62 passed** |
| legacy 默认行为 | 回归锚通过（`legacy_mode_unchanged_pd_path` 等，含于全量） |
| ruff（navigation/experimental 全目录） | All checks passed |
| mypy（5 个生产文件） | 0 errors |
| `git diff --check` | clean |

LCM 环境性失败继续单列（`dimos/core/` 传输套件，本电池范围外，沙箱无 UDP 多播——
历轮口径）；3 deselected 是仓库 pytest marker 排除（self_hosted 等）非失败。
**无新增回归——推送放行。**

## 5. M1 授权及停止行为零回归证据

- M1 专项 121 项全绿：产物回合运动拒绝、武装账本（FINAL-GATE 语义）、停止抢占、
  STOP-RACE epoch、CAP_MOVEMENT 生命周期（T12）、取消后不执行、agent_send 拒绝、
  任务状态机 T01–T15——全量含于 376/0；
- 本轮合并**零行修改** M1/M2 既有源码（`git show c0a556a --stat`：45 文件全为新增）；
- `mission_planner.py` 的纯库姿态有 AST 结构测试锁定（无 mcp/requests/tele_cmd_vel/
  publish/CAP_MOVEMENT/RpcCall/call_tool）——它结构上不可能授予或发起运动；
- **不允许通过合并隐式启用跨工具回合的自主运动**：未引入任何 Agent 生产路径改动；
  任务级授权扩展（authorization_review.md §四）保持**仅设计**，未实现、未启用。

## 6. L1 真实调用证据及其限制（如实）

- **六次真实 move_to 经公开合法 MCP 路径被调用并真实执行**（服务端能力仲裁全程经过：
  每次调用 acquire/释放；栈日志三件套齐全）；最好证据 101.3s 执行、修正口径净位移
  **23.60m**（口径：调用瞬间帧元数据位姿 → 服务器报告终点）；
- **限制 1——六次调用零次到达**（1 次 timeout + 5 次 cancelled-or-failed，无一次
  "Accepting as arrived"）：**真实 move_to 已调用 ≠ 成功到达**，导航到达未经验证；
- **限制 2——Agent 侧授权门控不在该证据路径上**：六次调用证明的是 MCP 服务端能力
  仲裁层；Agent 侧门控（产物回合拒绝等）的零回归由 M1 专项单测证明；
- **限制 3——语义确认未验证**：vllm 上服务的 ActiveVLN 策略不是 VQA 模型，对确认
  问题回动作序列——语义目标确认列为未解决（应改用 cockpit 通用 LLM，未做）。

## 7. 仍未解决的问题（如实带入 main）

1. **导航到达**：六次 L1 调用零到达；死角处境（planner 找到路径、local planner 被
   障碍检测停住、stuck 循环）是环境事实；到达正样本待后续场景；
2. **语义目标确认**：模型错配（导航策略≠VQA），未解决；正确工具是 cockpit 通用 LLM；
3. **任务级授权**：仅设计（白名单+三预算+M1 停止语义复用），待显式批准——**合并未
   启用任何跨回合自主运动**；
4. **LLM 分解路径实机未跑**（单测覆盖；实机用确定性模板）；
5. A 级连续受阻 HALT、动态障碍等历轮遗留项不变。

## 8. 定位声明（明确）

- **M2-03 当前是 experimental 规划/选择纯库**（`mission_planner.py`：MissionPlanner /
  SkillSelector / SkillCapabilityTable + 108 项专项测试）——不是生产路径组件；
- **尚未形成 Agent 生产路径中的完整自主多技能闭环**：计划生成、技能选择、只读反馈
  裁决、经用户确认的分阶段执行；不存在（也不允许）TOOL_RESULT 轮自启下一运动；
- **不允许通过合并隐式启用跨工具回合的自主运动**——未实现、未启用、结构上被
  纯库姿态与 M1 门控双重排除；
- **六次真实 move_to 调用均未验证成功到达**（见 §6）；
- **不得宣称任务成功率已提升**——初始条件不等价、无对照数据支持任何成功率结论。

## 9. 推送与远端核对

- 推送：`git push origin main` → `4864aeb..c0a556a main -> main`（无 force；
  "Everything up-to-date" 未用作证据）；
- **三方完整 SHA 核对**：
  - 本地 HEAD：`c0a556a8d31bd31770e363b23c1a5e47c089de03`
  - GitHub API `git/ref/heads/main`：`c0a556a8d31bd31770e363b23c1a5e47c089de03`
  - `git ls-remote origin main`：`c0a556a8d31bd31770e363b23c1a5e47c089de03`
  - **三者逐字节一致 → MERGED**
- 本报告提交后的最终 SHA 于推送后再次三方核对（见完成报告）。

## 10. 最终状态

- 运行栈：保留（office_555 同一组进程，未重启）；
- 机器人：静止（合并后 odom 零漂移复测）；
- 工作区：干净（仅用户未跟踪 `dimos_repo_git_backup/`）；
- 不进入 M2-04。

**M2-03-MERGED。**
