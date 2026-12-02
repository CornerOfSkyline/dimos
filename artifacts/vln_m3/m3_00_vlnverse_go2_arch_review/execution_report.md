# M3-00 execution report — VLNVerse × Isaac Sim 5.1 × Go2 architecture review

- **Task ID**: M3-00-VLNVERSE-GO2-ARCH-REVIEW-01 (Issue #13)
- **Branch**: `task/m3-00-vlnverse-go2-arch-review-01`
- **Base**: `main` @ `bf4d9fcc77a2317e881556b56a795a2ebacd4e7b`（local == origin 核实）
- **Implementation SHA**: `51c67b0875cebce80b74215d916a2e6f9a49c752`（REWORK-01 文档提交；前序评审绑定 head `f5dc3aa3bf4ab5b346a636e5212b8cf97e7fa0b3`）
- **Head SHA (report convention)**: 同上；尾部证据/报告提交按 schema 豁免，最终 PR Head 推送后三方核读
- **Execution Status**: REVIEW_READY
- **Merge Authorization**: NOT AUTHORIZED

## Deliverable

`docs/engineering/M3_VLNVERSE_GO2_ARCHITECTURE_REVIEW.md` — 单一入口文档，包含 Issue 要求的 1–8 项交付物：

| Deliverable | Section |
|---|---|
| 1. 架构评审文档 | 全文 |
| 2. 架构图（VLNVerse / Isaac+Lab+Go2 / Dimos-VLN / 未来真机；RLinf 仅外部 provenance） | §2 mermaid flowchart |
| 3. 兼容性矩阵 | §10 |
| 4. 组件 reuse/port/reimplement 矩阵 | §3 |
| 5. Simulation-first 路线图与验收门 | §8（G0–G6） |
| 6. 版本化 adapter 契约 + 模型推理契约 | §6、§7（contract v0.1；POLICY_STOP/VERIFIED_SUCCESS 分离） |
| 7. License/data 治理矩阵 | §9 |
| 8. 显式未决问题与证据索引 | §11（Q1–Q8）、§12 |

## REWORK-01 (review-driven corrections)

Reviewed head: `f5dc3aa3bf4ab5b346a636e5212b8cf97e7fa0b3` (PR #14, first review).
Bounded documentation-only rework per the review text; the architecture
document was edited surgically (no rewrite).

| Item | Required | Status | Where |
|---|---|---|---|
| R1 | Correct the Go2 controller status; distinguish historical PPO lineage / qualified S1 controller / external mature controller | DONE | review doc §1 item 5, §4 row, §4.1 identities table; evidence `controller_qualification_evidence.md` |
| R2 | Record controller artifact provisioning (artifact SHA256, checkpoint SHA256, manifest path, local provisioning, runtime hash verification; do not commit the binary) | DONE | review doc §4.1 provisioning table; evidence file; local stale-artifact check recorded |
| R3 | Update the M3 roadmap — remove the kinematic/flash default; preferred path Dimos-VLN → Isaac Go2 Connection → Go2VelocityPolicyBridge → Isaac Lab Go2 Articulation → Isaac Sim Physics; controller simulation-qualified only; vln_benchmark read-only | DONE | review doc §1 item 5, §4.1 integration path, §8 dependency paragraph |
| R4 | Rename the licensing subset wording | DONE | review doc §9: "Proposed minimum smoke-test subset, pending rights-holder approval" |
| R5 | Correct execution-report authorization claims — only where an approval record exists; preserve the Issue body backup | DONE | `operator_approvals.md` (verbatim approval records for the label triage and body normalization); `issue_13_original_body.md` preserved |
| R6 | Scope compliance | DONE | this rework commit touches only `docs/engineering/M3_VLNVERSE_GO2_ARCHITECTURE_REVIEW.md`; evidence commit touches only this task directory |

Controller facts as corrected (sources: P1-04B record @ `49289bc…`; manifest @
main `ef5b5db`): S1 CONTROL `go2.velocity_policy` v0.1 — PASS, all six
frozen A–F criteria, zero falls, zero realized ground-violation probes,
envelope ±0.5 m/s / ±0.5 rad/s, `simulation_validated`,
`physical_robot_validated: false`. P1-04C production-bridge integration and
autonomous navigation remain unfinished and are not claimed. `vln_benchmark`
was not modified.


## Method (evidence base)

上游源码按 commit 固定后以 GitHub archive tarball 拉取（无 git clone、无 LFS、无数据集），离线审读：

| Source | Pinned |
|---|---|
| `sihaoevery/vlnverse_emr` | `d444c0412ac50583b0162f690edc0ce1b2aa8639`（2026-07-08） |
| `InternRobotics/InternUtopia` | tag `v2.2.1` = `b0a9520c586317c2743023c153cbf7c4f04f4732` |
| `william13077/IAmGoodNavigator` | `d87cfc18f5b6ab08c3e85f91aecd5529eb27c335` |
| 论文 | arXiv 2512.19021（摘要） |
| 既有 Go2-in-Isaac 基线 | 本地 `vln_benchmark` @ `49289bc5849228c55f6dab591a570dfcdc228d97`（只读） |
| 环境 | conda `vln_isaac51`：Python 3.11.16 / isaacsim 5.1.0.0 / isaaclab 2.3.2 / torch 2.7.0+cu128（只读 pip show） |

## Key findings (short form; full evidence in the review doc)

1. VLNVerse 的可复用价值在数据/格式层（kujiale USD 场景、episode schema、NE/OSR/SPL/nDTW 指标、success 3.0 m、离散动作 0–3、0.25 m/15°）；运行时是 InternUtopia + Isaac Sim 4.5 + H1，**不可直接用于 Go2/5.1**。
2. 评测代码 H1 硬编码（`vln_pe_evaluator.py:34-39` 的 `'h1'` 动作键；`eval.py:5,26` 直连 `H1RobotCfg`；扩展里只有 `h1.py` 一个机器人）。InternUtopia 有 Aliengo 四足先例但**无 Go2**（pinned tree 中 0 处 go2 引用）。
3. InternUtopia 版本分支仅 4.2/4.5（`runner.py:490-501`），4.x/5.x 命名空间混用（`omni.isaac.*` 与 `isaacsim.*` 同时出现）。**不移植**；如需参考复现，用隔离的 Isaac Sim 4.5 环境。
4. **推荐**：在既有 Isaac Sim 5.1 / Isaac Lab 2.3.2（vln_benchmark，ADR-007 已验证）上原生构建 Go2 仿真 adapter，复用 VLNVerse 场景/任务/数据/指标格式。
5. 关键路径风险是 **Go2 速度控制**：P1-03 IN PROGRESS — PARTIAL/BLOCKED（10 轮训练无合格策略）；闭环 VLN 继承该依赖，过渡运动模式（kinematic/flash 或受限速度接口）必须显式标注、绝不冒充已验证行走。
6. 模型为外部产物（RLinf 仅 provenance）；推理契约 v0.1；POLICY_STOP ≠ VERIFIED_SUCCESS（PR #12 记录中的实证）。

## Tests / document checks (real executions, local)

| Check | Command | Exit | Result |
|---|---|---|---|
| Docs-only scope | `git diff --name-only bf4d9fc..167f586` | 0 | PASS — 唯一文件为 `docs/engineering/M3_VLNVERSE_GO2_ARCHITECTURE_REVIEW.md` |
| Deliverable sections | `grep -cE '^## (1\. …|12\. Evidence index)' <doc>` | 0 | PASS — 12/12 sections |
| Upstream pins re-verified | `gh api repos/sihaoevery/vlnverse_emr/commits/d444c04...`；`gh api repos/InternRobotics/InternUtopia/git/ref/tags/v2.2.1` | 0 | PASS — 返回与固定 SHA 一致 |
| Report schema validation | `python3 scripts/collaboration/validate_report.py artifacts/vln_m3/m3_00_vlnverse_go2_arch_review/execution_report.json` | 0 | PASS |
| Rework docs-only scope | `git diff --name-only f5dc3aa..51c67b0` | 0 | PASS — 唯一文件为评审文档 |
| Rework deliverable sections | `grep -cE '^## (1\. …|12\. Evidence index)' <doc>` | 0 | PASS — 12/12 sections（含 §4.1） |

## Scope and safety compliance

- 无运行时/环境/配置修改：diff 仅一个 docs 文件 + 本任务证据目录；未安装/升级任何包；未启动 Isaac/仿真器；未连接或探测真实机器人；未下载任何数据集（上游代码 tarball 仅用于审读，不含资产）。
- PR #11 / PR #12 未修改；未合并任何 PR；V2 未启用。
- 数据集下载被许可矩阵阻断：Q2 未解决前不下载；最小合法子集提案见文档 §9，等待单独批准。

## Known issues / notes

1. **Issue #13 正文规范化（操作员授权）**：原为自由 markdown（`##` 标题），`start_task.py` 只接受 Issue-Form 的 `### <label>` 格式。经用户授权做了机械规范化（标题层级；`Corrected project objective and scope`→`Task goals`；`Acceptance criteria`→`Acceptance conditions`；按 Issue 自身 Repository baseline 原文补充 `Base branch`/`Base commit SHA (full)` 字段）。**原文保留在 `issue_13_original_body.md`**，GitHub 编辑历史可回滚。
2. **标签（操作员分诊）**：Issue #13 由 `status:proposed` 改为 `status:ready`（用户明确授权后执行的代分诊）。
3. 上游可复现性缺陷：VLNVerse README 不锁 `internutopia` 版本；本评审按 PyPI 最新发布（2.2.1）固定，作者确认需求记为 Q1。
4. HF `Eyz/VLNVerse*` 数据集卡片无 license 元数据；按受限处理（Q2）。
5. 网络：本机 GitHub 抖动，`start_task.py` 的 `git ls-remote` 90 s 超时需重试（重试后成功）。
6. **REWORK-01 补记 — 源项目文档不一致**：`vln_benchmark` main `ef5b5db` 的 `PROJECT_STATUS.md` 仍保留过时的 "Current blocker" 段（声称 manifest `not_validated`），与同提交的 manifest（`simulation_validated`）及 P1-04B 记录矛盾；以 manifest + P1-04B 记录为准，已在评审文档 §4.1 记录（vln_benchmark 本任务只读，未修改）。
7. **REWORK-01 补记 — 本地产装状态**：本机 `artifacts/controllers/go2_velocity/v0_1/policy/policy.pt` 为过时的 Run-15 产物（sha256 `eff2d30c…a5412`），且合格 checkpoint 目录 `train/20261011_213856/` 不存在；部署前必须从 P1-04B 证据库重新产装并经 bridge 哈希校验。
