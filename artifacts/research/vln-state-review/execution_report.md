# VLN-STATE-REVIEW 执行报告（Issue #4）

- **Issue**：#4 — https://github.com/CornerOfSkyline/dimos/issues/4
- **PR**：#5 — https://github.com/CornerOfSkyline/dimos/pull/5（OPEN，未合并）
- **Base**：`main @ f662ece6c344fc91a9ca0ae1d65947180af07d15`（协作 V1.0）
- **Implementation SHA（本轮）**：`f9a320a145dd2ac5f6695451e03a8948f74c7522`（R3 文档提交）
- **Branch**：`task/vln-state-review`
- **当前 PR Head**：以最新 EXECUTION HANDOFF 评论为准（本报告所在的最后提交无法包含自身 SHA）
- **Execution Status**：REVIEW_READY（R3 修订完成，等待 ChatGPT 最终复审；Scheme A 人工门禁）

## 修订历史（三轮评审）

| 轮次 | 评审评论 | Reviewed SHA | 结果 |
|---|---|---|---|
| R1 | 7264538008 | `1da6981`（初次 handoff head） | 5 项纠正（共享适配器/恢复、V0/V1/V2、Blueprint 选择、接口表、路径分离）+ 次要盘点修正 |
| R2/R3 | 7266151753 | `c89b149` | 图/feedback V2-only/运行时缺口披露/行号与接口拆分/PR 描述更新 |
| R3 | 7267573012 | `d534807` | Mermaid 结果归属（移除 PD→RES）、缓存生命周期措辞、Markdown 报告同步 |

**最终再审 7268134296**（@`8226d4f`）：R3 三项实质通过，仅要求本报告/PR 元数据同步（本轮 round 4：标题与 CI 历史更正、PR 描述指向最新 handoff）。本轮仅修改报告/证据，implementation 不变。

## 架构要点（已更正）

- 两个策略（ActiveVLN / StreamVLN）共享**适配器与恢复实现**；对象按技能实例缓存、按 run 重置状态（`self._vln_adapter` / `self._recovery_sup`；`RecoverySupervisor.begin_run()` 重置 run 级计数器——不是每 run 新建实例）。
- 模式：V0 legacy（默认，直接 `_pd_drive`）；V1 supervised（适配器内部调用 `_pd_drive` 并**构造返回 `VlnActionResult`**；PD 本身不产生结果对象）；V2 = V1 + `recovery_enabled`，`RecoverySupervisor` 为**动作后建议**（`observe` 在结果返回后执行，驱动下一循环决策——无 supervisor→PD 运动边）；feedback 桥 **仅 V2** 发布到 `TaskSnapshot.last_feedback`。
- Blueprint 经 `global_config.vln_policy` 选**单一**策略（默认 ActiveVLN）。
- 已披露的运行时集成缺口（不在本任务修复）：COMPLETED 动作上的 `HALT_AND_REPORT` 未在成功分支检查（`vln_execution_adapter.py:560-640`；`active_vln/skill.py:600-638`；`stream_vln/skill.py:380-430`）→ 需单独授权的 M2-02 集成修复任务。

## 测试与 CI（真实执行）

- 聚焦 VLN 单测：**109 passed**（历史回读，运行时基线未变，不声称新测试）。
- 协作套件：**126 passed**（CI 实跑）。
- CI 历史：run 46323516146（head `1da6981`）、run 46324770264（head `c89b149`）、run 46343803176（head `d534807`）、**run 46345643505（head `8226d4f`，job 141607175969）** 均 SUCCESS；同步轮新 head 的 run 见最新 handoff（完整 SHA 以 handoff 为准）。
- **NOT_RUN**：agent 消息/授权测试全集、live 仿真、机器人、LCM（沙盒无多播）、Windows；未重启仿真栈。

## 验收矩阵

A PASS ｜ B PASS（R1–R3 更正后）｜ C PASS ｜ D PASS（仅盘点）｜ E PASS（咨询性）｜
F PASS ｜ G PASS（提交后读回与 CI 见 handoff）｜ H PASS（无合并、无伪造身份）。

## 约束遵守

仅文档/证据/PR 元数据修改；无运行时、仿真、机器人、M1-02A、协作基础设施变更；无历史证据改写；无 force-push；无自动验收/合并。
