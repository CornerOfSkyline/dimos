# VLN-COLLAB-00 执行报告（execution_report.md）

> 本文件只陈述**当前已真实验证的唯一状态**。历史各轮结果统一列在文末
> "历史记录"节，不再与当前状态混排。

## 当前状态（REWORK-03 完成后，2026-11-29）

| 项 | 值 |
|---|---|
| Task | VLN-COLLAB-00（含 REWORK-01/02/03 整改链） |
| PR | https://github.com/CornerOfSkyline/dimos/pull/1（OPEN，未合并） |
| Base | `main @ 4f1487930afbd286f60dbda4396cd8606df2be08` |
| implementation_sha | `2fd08cb7df03e28ce70179288553d9dd7988d61c`（REVIEW-04 真实代码/测试/配置提交） |
| head_sha | 同上（报告所描述的实现提交；最终报告提交按收窄豁免叠加） |
| 最终 PR Head | 推送后三方验证（ls-remote == API == PR head），见完成回复——不预填 |
| 本地测试 | `pytest scripts/collaboration/tests -q` → **112 passed / 0 failed**（离线确定性，传输边界 mock） |
| CI（本轮） | 推送后真实运行，run id 与结果见完成回复（不预填、不宣称） |
| Execution Status | **REVIEW_READY** |
| Merge Authorization | **NOT AUTHORIZED** |

### REWORK-03 五项整改（评审 7256050140）

| 项 | 状态 | 要点 |
|---|---|---|
| R4-1 通道 fail-closed (P0) | PASS | 权威通道集显式定义（issue 会话/PR 会话/PR review 提交）；**任一必需通道失败 → 整体 BLOCKED rc=2**，真实错误保留并分类（network/auth/not-found/payload）；空数据与"有记录但无可信评审"分开报告；行内代码评论**永不**作为 Gate Review |
| R3 多状态标签 (P1) | PASS | 多 status 标签 → 拒绝自动收敛（人工处理）；仅唯一状态 == 目标才幂等；review→running 无法借清理标签达成（断言零变更） |
| R5 SHA 语义+CI (P0) | PASS | 三个 SHA 必须解析为真实 Git 对象；base≤impl≤head 祖先验证；**implementation_sha 不能是纯报告提交**（diff 必须含非证据路径）；豁免收窄到 `artifacts/collaboration/vln-collab-00/`（或报告文件本身）；artifacts 字段强制非空且全部在树中；报告文件本身必须已提交；CI 以真实 PR head 校验 |
| R2 无标签 Issue (P1) | PASS | 必须显式 `status:ready`；空标签/多状态标签 BLOCKED；labels payload 畸形 → FAIL（不再误判为禁用或放行） |
| R4 评审身份 (P1) | PASS | 显式 reviewer allow-list（`--trusted-reviewer`，可重复/逗号分隔）；**未配置 → BLOCKED**；关联身份不再单独构成信任；行内评论不能冒充 Gate Review |

### 本轮证据（全部提交于本目录）

- `rework03_red.log` — 修复前 21 项真实失败（缺陷签名：部分通道 fail-open、关联即信任、多标签收敛、无标签放行、报告提交冒充 implementation、docs/ 豁免、缺 artifacts）
- `rework03_unit_tests_green.log` — 全量 **101 passed / 0 failed**
- `rework03_live_no_allowlist.log` — 真实 PR 读取，无 allow-list → **BLOCKED rc=2**（配置消息）
- `rework03_live_six_findings.log` — 显式 allow-list → 选中最新评审（3af1baa）、**六条 findings 全提取**、HEAD 匹配、rc=0；
  其中 allow-list 值 `CornerOfSkyline` 为 GitHub API 观测到的评审作者，**待用户确认**后方可用于生产 Gate

### 未完成（如实）

- live Issue→PR→review→revision 生命周期、远程标签初始化、Smoke Issue：**未授权，未执行**（NOT_RUN）
- Windows 实测：NOT_RUN（部署目标为 Ubuntu）
- reviewer allow-list 账号：需用户确认（未确认前生产 Gate 保持 BLOCKED 设计）

### REVIEW-04 revision（评审 7256771830，bound to `0856f38`）

| 项 | 状态 | 要点 |
|---|---|---|
| R4 畸形记录 (P0) | PASS | 任一畸形/非法记录行 → 整个通道 payload 失败（拒绝部分成功）；有效+畸形同通道 → rc=2 |
| R4 独立评审身份 (P0) | **强制生效 / 生产身份 BLOCKED** | allow-list 仅来自操作者设置的 `VLN_TRUSTED_REVIEWERS`（CLI 参数被拒绝）；可信评审者必须与 PR 作者**不同**——当前唯一已知身份即 PR 作者，故 Gate 正确 BLOCKED，等待用户配置独立评审账号 |
| R5 空/不可检 diff (P0/P1) | PASS | validator 检查 diff 返回码：git 失败 → fail-closed 拒绝；空提交 → 拒绝 |
| P1 Skill | PASS | /vln-revise 记录受保护配置与独立性要求，无硬编码账号 |
| 解析器 | PASS | `Reviewed PR Head SHA:` 真实格式可解析、四条 findings 全提取（该评审此前完全未被识别） |

证据：`rework04_red.log`（修复前 10 项真实失败）、
`rework04_unit_tests_green.log`（112 passed）、
`rework04_live_no_allowlist.log`、`rework04_live_author_identity_blocked.log`、
`rework04_live_parse_new_review.log`。

**用户需确认的事项**：配置一个与 PR 作者不同的独立评审账号（`VLN_TRUSTED_REVIEWERS`），
在此之前生产 Gate 保持 BLOCKED（设计如此）。

---

## 历史记录（明确标记为历史，不是当前状态）

| 轮次 | 当时结果 | 证据位置 |
|---|---|---|
| 初版 COLLAB-00 | 15 项测试（当时环境） | git 历史 `4b1c18f` 之前 |
| REWORK-01 | 38 项通过；评审 7254158938 | git 历史 `683cca8`/`4b1c18f`；`review_parse_attempt*.log` |
| REWORK-02 | 72 项通过（最终 CI 日志）；run 46262663488 / job 141345609656 success；评审 7255006293 / 7256050140 | git 历史 `3af1baa`；`rework02_*.log`；`rework_02_report.md`（文末有 71→72 更正注记） |
| REWORK-01 CI | run 46253814307 (683cca8) success；run 46255349192 (4b1c18f) success | GitHub Actions |

历史结果仅供追溯；当前状态以上方"当前状态"节与 `execution_report.json` 为准。
