# VLN-M2-02-GATEB-Q5-CAL-01 执行报告 — Q5-v2 校准与确认运行

- **Issue**：#8 — https://github.com/CornerOfSkyline/dimos/issues/8
- **Base branch**：`task/vln-m2-02-halt-loop-integration` @ `3a384bd89874111306bd8cdaa97aa1230d8729ca`（被测代码；本任务未修改）
- **Implementation SHA**：`a3c755af8d549525fc37d36e064a6a6481c59dee`（Q5-v2 冻结提交）
- **Branch**：`task/vln-m2-02-gateb-q5-cal-01`
- **Execution Status**：REVIEW_READY（等待独立复审；不宣布 Gate B PASS）

## 冻结先于确认运行

- Q5-v2 标准提交 `a3c755a` 时间 **2026-11-30T09:22:37Z**；首个确认栈启动 **09:23:22Z**（`runs/activevln/normal/stack/stack_meta.json`）。
- 阈值/窗口/公式在确认运行期间未修改（`q5_v2_criterion.json` 与 `docs/engineering/GATEB_Q5_V2_CRITERION.md` 一致）。

## 确认集

- 全新 episode：09:23–09:43 UTC，20 个（ActiveVLN 10 + StreamVLN 10）；不复用 08:27–08:52 的 20 个校准 episode。
- 12 个隔离 MuJoCo office_555 栈（6 profiles × 2 skills）；私有 zenoh 发现总线 `224.0.0.230:7446` + 私有命名空间 + MCP 9991–9996；既有 cockpit 栈未触碰。
- 策略服务 :8003 / :5801 只读复用；无真机；V2 默认配置未改。

## Q5-v2 逐 episode 结果

| Episode | 状态/原因 | C1a | C1b | S1(s) | P1(m/°) | E1(m/°) | Q5-v2 | 保留检查 |
|---|---|---|---|---|---|---|---|---|
| activevln/B1 | COMPLETED/TURN_BUDGET_EXHAUSTED | True | True | 0.327 | 0.0002/0.12 | 0.0022/2.81 | PASS | Q1=P Q2=P Q6=P |
| activevln/B2 | FAILED/EXECUTION_ERROR | True | True | 0.35 | 0.0005/0.13 | 0.0421/2.54 | PASS | Q1=P Q2=P |
| activevln/B3 | FAILED/EXECUTION_ERROR | True | True | 0.34 | 0.0003/0.15 | 0.0237/7.48 | PASS | Q1=P Q2=P B3-reobserve=P |
| activevln/B4 | FAILED/EXECUTION_ERROR | True | True | 0.107 | 0.0002/0.01 | 0.0051/3.67 | PASS | Q1=P Q2=P |
| activevln/B4b | FAILED/EXECUTION_ERROR | True | True | 0.21 | 0.0001/0.01 | 0.0208/6.98 | PASS | Q1=P Q2=P |
| activevln/B4pre | FAILED/EXECUTION_ERROR | True | True | 0.015 | 0.0/0.0 | 0.0/0.0 | PASS | Q1=P Q2=P Q2b=P |
| activevln/B5 | CANCELLED/USER_CANCELLED | True | True | 0.121 | 0.0001/0.03 | 0.0065/0.61 | PASS | Q1=P Q2=P Q7=P |
| activevln/B5b-1 | CANCELLED/USER_CANCELLED | True | True | 0.173 | 0.0002/0.05 | 0.013/2.06 | PASS | Q1=P Q2=P |
| activevln/B5b-2 | CANCELLED/USER_CANCELLED | True | True | 0.008 | 0.0/0.0 | 0.0/0.01 | PASS | Q1=P Q2=P |
| activevln/B5b-3 | CANCELLED/USER_CANCELLED | True | True | 0.372 | 0.0002/0.13 | 0.009/3.27 | PASS | Q1=P Q2=P |
| streamvln/B1 | COMPLETED/TURN_BUDGET_EXHAUSTED | True | True | 0.188 | 0.0/0.04 | 0.0344/1.72 | PASS | Q1=P Q2=P Q6=P |
| streamvln/B2 | FAILED/EXECUTION_ERROR | True | True | 0.27 | 0.0001/0.1 | 0.0147/1.71 | PASS | Q1=P Q2=P |
| streamvln/B3 | FAILED/EXECUTION_ERROR | True | True | 0.258 | 0.0001/0.11 | 0.0059/4.31 | PASS | Q1=P Q2=P B3-reobserve=P |
| streamvln/B4 | FAILED/EXECUTION_ERROR | True | True | 0.407 | 0.0006/0.2 | 0.0112/9.76 | PASS | Q1=P Q2=P |
| streamvln/B4b | FAILED/EXECUTION_ERROR | True | True | 0.274 | 0.0001/0.11 | 0.0062/4.33 | PASS | Q1=P Q2=P |
| streamvln/B4pre | FAILED/EXECUTION_ERROR | True | True | 0.023 | 0.0/0.0 | 0.0/0.0 | PASS | Q1=P Q2=P Q2b=P |
| streamvln/B5 | CANCELLED/USER_CANCELLED | True | True | 0.321 | 0.0001/0.12 | 0.0088/4.79 | PASS | Q1=P Q2=P Q7=P |
| streamvln/B5b-1 | CANCELLED/USER_CANCELLED | True | True | 0.296 | 0.0005/0.17 | 0.0302/3.55 | PASS | Q1=P Q2=P |
| streamvln/B5b-2 | CANCELLED/USER_CANCELLED | True | True | 0.066 | 0.0001/0.03 | 0.0057/0.59 | PASS | Q1=P Q2=P |
| streamvln/B5b-3 | CANCELLED/USER_CANCELLED | True | True | 0.431 | 0.0005/0.17 | 0.0282/5.03 | PASS | Q1=P Q2=P |

## 汇总

- **Q5-v2：20/20 PASS**（C1a 20/20；C1b 20/20；S1 0.008–0.431 s ≤ 0.50 s；P1 漂移 ≤0.0006 m / 0.2°；E1 峰值 ≤0.0421 m / 9.76°（包络 0.25 m / 34.4°））。
- **保留检查全过**：Q1 20/20；Q2 20/20；Q2b 2/2；Q6 2/2；Q7 2/2；B3 re-observe 2/2；B5b 6/6 CANCELLED/USER_CANCELLED。
- **隔离 12/12**：本栈 MCP 命中，参考栈 :9990 对同一 run_id 未命中。
- **回归**：`pytest dimos/navigation/experimental/` → 397 passed / 3 deselected（代码未变）。

## 缺陷清单

- **无代码缺陷**。
- 备注：最大整定时间 0.431 s，为冻结上界 0.50 s 的 86%（余量 0.069 s）；Q5-v2 仅适用于本仿真运行包络（max_v=0.5 m/s、max_w=1.2 rad/s）。

## 边界

- 旧冻结 Q5 下的 Gate B 结果保持 **FAIL（Q5 only，评审 7273556643）**；本任务未改判、未宣布 PASS。
- PR #7 未被修改/合并；`task/vln-m2-02-halt-loop-integration` 零新增提交；Gate C NOT_RUN；V2 默认 OFF；无真机。
- Gate B PASS 判定属于独立评审方。

## 证据

- `artifacts/vln_m2_02/gateb_q5_cal_01/`：`q5_v2_criterion.json`、`gateb_results.json`、`gateb_q5v2_analysis.json`、`gateb_q5v2_report.md`、`runs/**`（栈元数据、运行日志、episode 原始轨迹）、`tools/`、`gateb_q5cal_run.log`、`regression_full_experimental.log`、`MANIFEST.sha256`。
- 冻结标准：`docs/engineering/GATEB_Q5_V2_CRITERION.md`。
