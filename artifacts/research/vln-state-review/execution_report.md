# VLN-STATE-REVIEW 执行报告（Issue #4）

- **Issue**：#4 — https://github.com/CornerOfSkyline/dimos/issues/4
- **PR**：#5 — https://github.com/CornerOfSkyline/dimos/pull/5
- **Base**：`main @ f662ece6c344fc91a9ca0ae1d65947180af07d15`（协作 V1.0）
- **Implementation SHA**：`a57be161d39d51a7a81870bb5f64fb6e07add30a`（R1 文档修订提交）
- **Branch**：`task/vln-state-review`
- **Execution Status**：REVIEW_READY（R1 修订完成，等待 ChatGPT 复审新 head；Scheme A 人工门禁）
- **Revision**：评审 7264538008（Reviewed SHA `1da6981`）→ R1 文档纠正（共享适配器/恢复、V0/V1/V2、Blueprint 选择、接口表、路径分离、次要盘点修正）

## 交付物

1. `docs/engineering/VLN_STATE_REVIEW.md`（新）：分支盘点（18 个远程任务分支；
   M1-02A 1 ahead/47 behind，merge-base `6748b31`，16 路径，recorder 不在 main）、
   运行时架构图与符号表（agent `_mcp_tool_call`/`CAP_MOVEMENT` → MCP →
   stream_vln/active_vln → `VlnTaskRuntime` → `RecoverySupervisor` →
   tele_cmd_vel/PD）、wired vs library 区分（MissionPlanner/SkillSelector 为
   IMPLEMENTED_NOT_WIRED）、里程碑能力矩阵（分类：VERIFIED_MERGED/
   IMPLEMENTED_NOT_WIRED/DESIGN_ONLY/VERIFIED_UNMERGED/UNVERIFIED/NOT_RUN）、
   已知问题核实、M1-02A 兼容风险、优先级缺口清单。
2. `docs/engineering/PROJECT_STATE.md`：将过时快照更正为 V1.0（基线 f662ece、
   Issues 已启用、CI 活跃、PR #1/#3 已合并、Issue #2 已关闭、人工门禁、
   M1-02A 47/1）。

## 测试（当前基线真实执行）

- 聚焦 VLN 单测：**109 passed**（`vln_unit_tests.log`，离线、无仿真/机器人）。
- 协作套件：**126 passed**（`offline_tests.log`）。
- Git 祖先/分支读回：PASS（`git_inventory*.log`）。
- **NOT_RUN**（如实）：agent 消息/授权测试全集、live 仿真、机器人运动、LCM 套件
  （沙盒无 UDP 多播）、Windows；未重启仿真栈、未触碰模型端点。

## 验收矩阵

A PASS ｜ B PASS ｜ C PASS ｜ D PASS（仅盘点，零改动）｜ E PASS ｜ F PASS ｜
G PASS（提交后读回与 CI 见 handoff）｜ H PASS（无合并、无伪造身份）。

## 约束遵守

仅改动两份文档与 `artifacts/research/vln-state-review/`；无 DimOS 运行时/
配置/模型/机器人/仿真修改；无历史证据改写；未处理 M1-02A 分支；无 upstream
同步；无 main 提交；无 force-push；无自动验收/合并。
