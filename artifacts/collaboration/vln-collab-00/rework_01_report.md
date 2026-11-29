# VLN-COLLAB-00-REWORK-01 整改报告

- **Review source**: PR #1 comment 7254158938（ChatGPT 独立 Gate Review）
- **Reviewed Head SHA**: `283d7f8b1f267039811d1ff3543b558433ef99a8`
- **Verdict**: REWORK_REQUIRED → 本轮整改
- **整改后 Head SHA（implementation）**: `683cca84bc5c2db88b64a3bf4798f233fe545ee9`
- **CI**: https://github.com/CornerOfSkyline/dimos/actions/runs/46253814307 —
  `infra-check success`（真实 GitHub Actions 通过）

## 机制验证（/vln-revise 与解析——先于 R 项，真实 RED 证据保留）

| 步骤 | 结果 | 证据 |
|---|---|---|
| 初次 `revise_task.py --pr 1 --expect-head 283d7f8` | **RED：`gh --json headRefOid` 在 gh 2.4.0 不存在 → PR 通道不可读** | `review_parse_attempt1_red.log`（存档，提交于本仓库） |
| 修复后第二次 | **RED：verdict 解析为 BLOCKED（从英文散文里抓词，非 Verdict 行）** | `review_parse_attempt2_red.log`（存档，提交于本仓库） |
| 行锚定修复后 | GREEN：verdict=REWORK_REQUIRED、SHA 匹配、R1–R7 七条 must-fix + 3 suggestion 全量解析（无截断） | `review_parse_attempt3_green.log`（存档，提交于本仓库） |

## R1–R7 逐项整改证据

| 项 | 整改 | 测试/验证 |
|---|---|---|
| **R1** 离线确定性测试 + PyYAML + 真实 CI | 全部单测改为 mock gh/git（零网络依赖）；CI 显式装 PyYAML；trigger 扩 `.github/**`+`.claude/**` | `38 passed / 0 failed`（本地）+ **CI run 46253814307 success**（离线化后 CI 无需认证即绿） |
| **R2** 真实 Issue Form 解析 + 全字段 + 基线校验 + 祖先 resume | `parse_issue_form`（### 标题+换行值——旧单行正则全漏）；必填 Task ID/目标/验收/完整 40-hex SHA（短 SHA 拒绝）；非 ready 标签/关闭态拒绝；API 失败=FAIL 不静默降级；`--allow-no-issues` 真正生效；基线须本地+origin 双验证（ls-remote，陈旧基线 BLOCK）；resume 要求 base 可达 | `test_issue_form_headings_with_newlines`、`test_extract_full_sha_rejects_truncated`、`test_slugify` |
| **R3** 状态流转 + PR 关联 + 单标签 + 读回 + 重试安全 | 新 `transition.py`：old status:* 移除+read-back 验证（恰一标签）；拒绝设 accepted/merged（评审/用户专属）；status:review 前须有 OPEN PR；`link_pr` 标点容忍匹配+读回；幂等重试收敛；submit 集成联动 | `test_transition_single_status_label_and_readback`、`refuses_accepted_and_merged`、`idempotent`、`review_requires_open_pr`、`link_pr_appends_and_readbacks` |
| **R4** 单一可信评审 + PR reviews 通道 + 陈旧/缺失/冲突拒绝 + 生产解析器 | `parse_gate_review`（一个生产解析器，测试不再复制正则）；读 issue comments+PR reviews 双通道；可信=SHA 行+Verdict 行齐备；缺失 rc=2（旧为 0）；**冲突（多 SHA/多 verdict）BLOCK 不静默选择**；陈旧标记；网络失败 rc=1 非“空” | `test_production_parser_*` ×5（含散文 BLOCKED 回归、截断 SHA、非结构化拒绝） |
| **R5** 报告 schema + 已提交证据 + SHA/祖先 + cwd + PR base + fail-closed | submit_task：完整 40-hex + **base 是 HEAD 祖先**（merge-base 校验——旧 docstring 声称而未做）；`modified_files` 须在 HEAD 树中（ls-tree，证据必须已提交）；cwd 用 `rev-parse --show-toplevel` 验证；PR 更新时 base 从 PR 读取（不再硬编码 main，不匹配即 BLOCK）；PR 列表读失败=错误非空列表；merge_authorized=true 仍 BLOCK | `test_submit_isolated.py` 6 项 + `test_report_required_fields_vocabulary` |
| **R6** labels --repo/分页/幂等 + doctor/status 区分网络 vs 禁用 + 精确 dirty | labels：`--repo` 在**读**上也被尊重（旧读硬编码）；分页安全（--paginate 全集比对）；逐标签幂等创建（重跑收敛）；网络/认证/404 分类（ENV-FAIL 带因）；doctor：API 失败报 UNKNOWN（独立于禁用）；status：API 失败 rc=2 vs 禁用 rc=1，PR 读失败="READ FAILED"非 0；unmerged 从仓库对象派生（M1-02A 因真 ahead 出现，不因硬编码；不因未合并就标 accepted）；gitmeta：备份目录精确匹配（含子串路径不误排除）、remote URL 只留 scheme://host | `test_labels_targets_the_requested_repo`、`test_labels_env_fail_is_distinct_from_success`、`test_network_vs_auth_vs_notfound_classification`、`test_status_offline_distinguishes_disabled_from_failure`、`test_status_pr_read_failure_is_not_empty`、`test_status_unmerged_is_derived_not_hardcoded`、`test_snapshot_dirty_report_is_exact_not_substring` |
| **R7** 报告诚实 + 生产解析器测试 + 负路径 | 本报告逐项更新；负路径测试（未结构化评审/截断 SHA/冲突评审/非祖先基线/伪造合并声明）；38/38 离线绿 + CI 四步本地模拟过 + **真实 CI 绿**。**保留 NOT_RUN**：真实 Issue→PR→review→revision 活链路（需用户授权标签初始化+Smoke Issue——见下）；Windows 实测维持 NOT_RUN（按评审建议） | 38 tests + CI run + 本矩阵如实标注 |

## 过程缺陷（本轮发现并修复，如实记录）

评审读取机制本身两项真实缺陷（上表）；我方测试夹具三项（元组/列表参数比较、测试 body 缺字段、link 断言 regex 与附加文本不匹配）——全部 RED 发现后修复；status `--json` 后缺 return（人读分支重复执行）一并修复。

## 未执行项（如实，等待用户授权）

1. **远程标签初始化**（`labels.py --apply`，26 标签+里程碑，幂等）——**请求授权**；
2. **Smoke Issue 创建 + 活链路验证**（R7 的 live 部分）——**请求授权**；
3. Windows 实测——NOT_RUN（按评审建议保留）。

## 约束遵守

不 force-push（`283d7f8..683cca8` 正常推送）；不合并 main；不宣布 GATE_ACCEPTED（等待独立复审）；不修改 DimOS 运行功能（改动全部在 scripts/collaboration/ + workflow）；不处理 M1-02A。

## 提交与验证

- Implementation SHA：`683cca84bc5c2db88b64a3bf4798f233fe545ee9`
- 推送读回：`git ls-remote` == `683cca84bc5…`（字节一致）；PR #1 head 已更新并验证
- CI：run 46253814307（job 141317813377）`success`

---
*Correction (REWORK-02, R7.1): the evidence-path names above were fixed on
2026-11-29 — the archived logs are `review_parse_attempt1_red.log`,
`review_parse_attempt2_red.log`, `review_parse_attempt3_green.log` in this
directory. The final REWORK-01 head including the evidence commit was
`4b1c18fd54ca80bd3af9362ab9e9f988e70f208b` (this report's 提交与验证 section
records the implementation-head read-back `683cca8…` taken at that time).*
