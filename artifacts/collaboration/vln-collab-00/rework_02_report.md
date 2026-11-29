# VLN-COLLAB-00-REWORK-02 整改报告

- **整改依据**：PR #1 comment 7255006293（ChatGPT 独立复审，Reviewed Head SHA
  `4b1c18fd54ca80bd3af9362ab9e9f988e70f208b`，Verdict REWORK_REQUIRED）
- **Implementation SHA（本轮最后代码提交）**：
  `0951c88bf809f6edfa8642aaf9a394beeb4660f6`（R3–R6 修复 + 传输层测试）
  + `7ff5ee3a907af3d8d5d3a13930c9b9a15b5acb71`（MUST-FIX 节格式提取）
- **测试**：`python3 -m pytest scripts/collaboration/tests -q` →
  **71 passed / 0 failed**（离线、确定性、传输层）
- **CI**：见 execution_report.json 与完成回复（推送后真实运行；本报告不预填）

## RED-first 证据（28 项真实失败，先于修复归档）

`rework02_red_detail.log`（提交于本仓库）逐项记录了缺陷签名：

- `mutating request executed 2 times`——**第一次变更调用不带 stdin 载荷**（线上
  即为一次畸形变更 + 一次真实变更）；
- 四处 `DID NOT RAISE`——非法状态转换（review→running）、无状态标签、
  verify_pr 无编号/错误编号/已关闭 PR/无关分支全放行；
- `1 == 2`——issue-comment 通道把**两条独立评论拼成一个 blob**（伪造分隔符
  `<<<>>>` 从不存在，冲突检测被绕过）；
- `missing remote base ref must BLOCK (currently proceeds)`——ls-remote 空引用
  fail-open；
- doctor 子串误隐藏 `docs/not_the_..._notes.md`。

另有一次**真实 PR 的 live RED**（`rework02_live_review_reader_red.log`）：
修复前的 revise_task 在真实仓库 HEAD=`4b1c18f` 时选中**旧的** 283d7f8 评审、
打印 `head_matches_review: false` 却**退出 0**——正是 R4.1。
修复后同命令（`rework02_live_review_reader_stale_blocked.log`）：正确选中
最新（4b1c18f）评审、提取全部六条 findings，并因当前 HEAD 已推进而
**陈旧硬阻断 rc=2**。

## P0 逐项

| 项 | 整改 | 验证 |
|---|---|---|
| 1. `_api` 重复调用 | 全部远程调用经 `gitmeta.gh(input=…)` **单次**执行（gitmeta.gh 增加 stdin 参数；移除 _api 中的第二路 subprocess.run） | `test_api_transport_executes_each_request_once`（计数==1）+ `test_api_transport_carries_stdin_payload`；`link_pr` 单 PATCH 断言 |
| 2. 状态机 | 文档化边表强制（ready→running；running→review/blocked；review→rework/blocked；rework→review/blocked；blocked→running）；无状态标签 BLOCK；ready 作者专属、accepted/merged 评审/用户专属一律拒绝；**幂等快速路径现在强制单状态标签**（目标已存在 + 重复标签 → 收敛去重 + 读回恰一） | `test_transition_illegal_edge_rejected`、`requires_a_status_label`、`refuses_setting_ready`、`fast_path_enforces_single_label`（收敛）、`pure_noop_when_single`、`ready_to_running_legal` |
| 3. 陈旧评审以当前 HEAD 为准 | `stale` 判定 = 评审 SHA ≠ **当前仓库 HEAD**（git rev-parse），rc=2 硬阻断（`--expect-head` 降为次级交叉校验并报告与实际 HEAD 的分歧） | `test_stale_review_blocks_against_current_head`（真实 tmp git 仓库 HEAD）+ live 证据两份 |
| 4. 独立记录读取/时间排序/身份校验 | 每条记录一行（`--jq '.[] \| {…} \| tojson'`，天然免疫多行正文）；四通道：issue comments、PR reviews、PR inline、**PR 会话 comments（issues/{pr}/comments——真实评审所在）**；按真实时间戳排序取最新；同时间戳冲突 BLOCK；身份=author_association ∈ {OWNER, COLLABORATOR, MEMBER}（可 `--trusted-reviewer` 钉死）；**单条记录内多条 Verdict/SHA 冲突 → 不可信**；解析器兼容 bold markdown（真实 REWORK-02 评审格式）且不误匹配 executor 措辞 | `test_channel_parses_each_record_separately`、`conflicting_verdicts/shas_inside_one_comment_are_rejected`、`markdown_bold_review_lines_parse`、`executor_comment_not_confused`、`untrusted_identity_review_rejected`、`latest_by_timestamp_not_channel_order` |
| 5. submit_task 校验 | `implementation_sha` 必填（全 40-hex + HEAD 祖先）；`head_sha` 全 40-hex 且与当前 HEAD 一致（== HEAD，或 == HEAD~1 且尾部提交仅报告/证据路径——文档化约定写入 REPORT_SCHEMA.md）；**报告文件自身**必须在 HEAD 树中（仓库外报告拒绝）；`artifacts[]` 逐项在树中、glob 展开必须命中 ≥1（不再跳过 `*`）；execution_status 枚举；transition 绑定确切 PR 号+分支 | `test_submit_requires_implementation_sha_field`、`head_sha_must_be_full_sha`、`head_sha_must_match_current_head`、`head_sha_report_commit_convention_ok`、`modified_files_glob_must_match_something`、`artifacts_must_be_committed`、`report_file_itself_must_be_committed` |
| 6. execution_report 更新 | 重写为当前真实状态（真实全 SHA、71 项测试、CI 真实结果、NOT_RUN 项如实、显式 supersede 声明；初版在 git 历史 4b1c18f 保留） | `execution_report.json`（本轮提交，validate_report.py 过检） |
| 7. CI 严格 schema+SHA 一致性 | 新 `validate_report.py`（生产函数，5 项单测）：必填键（含 implementation_sha）、SHA 格式、状态枚举、merge 守卫、artifacts 在树、**head_sha 与真实 PR head（`--pr-head` 取自 github.event.pull_request.head.sha）一致性**（含报告提交豁免的路径核对）——CI 的松散内联检查被替换 | `test_validator_*` 5 项 + CI 步骤（推送后运行） |

## P1 逐项

| 项 | 整改 | 验证 |
|---|---|---|
| 8. ls-remote 空结果 fail-open | 空引用 → BLOCKED（陈旧/伪造基线），与网络失败（FAIL）明确区分 | `test_start_task_empty_ls_remote_blocks`（RED：此前放行并报 origin=true） |
| 9. doctor/gitmeta 统一 | `gitmeta.is_user_backup` 精确谓词共享；doctor 不再隐藏子串路径；**真实脏文件现在 FAIL**（此前仅"status 命令跑通"即 OK） | `test_doctor_backup_match_is_exact_not_substring` + 谓词单测 |
| 10. 证据路径修正 | `rework_01_report.md` 三处日志名改为实际提交名（attempt1_red/attempt2_red/attempt3_green）+ 文末显式更正说明 | 文件内 Correction 注记 |

## 测试基建（评审 R3.5 要求）

新 `test_rework02.py` 的 mock **只打在 OS 进程边界**（subprocess.run 分发
gh/git；submit/revise 用真实 tmp git 仓库）——生产函数（`_api`、`_issue`、
`transition`、`parse_gate_review`、通道抓取、submit 校验）全部真实运行。
旧的内部打桩 transition 测试（mock `_add_label`/`_remove_label`——恰好测不到
重复调用缺陷的那种）已删除，由传输层套件取代；隔离仓库 fixture 同步到新
严格 schema（artifacts/ 路径约定）。

## 过程缺陷（如实记录）

修 RED 期间的夹具错误（模拟器路径解析、`api --paginate` 参数布局、`gh issue
view` labels 结构、提交夹具的脏树顺序）均已修正后才计入 RED/GREEN；其中
`test_channel_parses_each_record_separately` 最初写成了对 parse_gate_review
的直接调用（测不到抓取缺陷）——已重定向到生产抓取函数。

## 未执行项（等待另行授权/保持 NOT_RUN）

1. 远程标签初始化、Smoke Issue 创建——**未执行**（本轮任务明令禁止，未获授权）；
2. live Issue→PR→review→revision 全链路——NOT_RUN（传输层等价已单测）；
3. Windows 实测——NOT_RUN（按复审建议）。

## 约束遵守

原分支续开发（无 force-push）；未合并 main；未改 DimOS 运行功能（全部改动在
scripts/collaboration/ + workflow + docs + artifacts）；未处理 M1-02A；
未宣布 GATE_ACCEPTED（等待独立复审）。

---
**REWORK-03 更正注记（2026-11-29）**：本报告中 "71 passed" 系当时本地日志
（写于最后一个测试加入之前）；REWORK-02 最终真实 CI 结果为 **72 passed**
（run 46262663488 / job 141345609656，success）。`execution_report.json/md`
已在 REWORK-03 中重写为唯一当前状态；历史结果以本注记与 GitHub Actions 为准。
