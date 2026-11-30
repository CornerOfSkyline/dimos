# Q5-v2 确认运行分析 — VLN-M2-02-GATEB-Q5-CAL-01

- **冻结标准**：Q5-v2（`q5_v2_criterion.json`，确认运行前提交）
- **被测代码**：`a3c755af8d549525fc37d36e064a6a6481c59dee`
- **Episodes**：20；冻结参数：T_settle_max=0.5 s，C1b 窗口=2.0 s，E1=0.25 m / 34.4°

| Episode | 状态/原因 | C1a | C1b | S1(s) | P1(m/°) | E1(m/°) | Q5-v2 | 保留检查 |
|---|---|---|---|---|---|---|---|---|
| activevln/B1 | COMPLETED/TURN_BUDGET_EXHAUSTED | True | True | 0.327 | 0.0002/0.12 | 0.0022/2.81 | PASS | Q1=True Q2=True Q6=True |
| activevln/B2 | FAILED/EXECUTION_ERROR | True | True | 0.35 | 0.0005/0.13 | 0.0421/2.54 | PASS | Q1=True Q2=True |
| activevln/B3 | FAILED/EXECUTION_ERROR | True | True | 0.34 | 0.0003/0.15 | 0.0237/7.48 | PASS | Q1=True Q2=True B3-reobserve=True |
| activevln/B4 | FAILED/EXECUTION_ERROR | True | True | 0.107 | 0.0002/0.01 | 0.0051/3.67 | PASS | Q1=True Q2=True |
| activevln/B4b | FAILED/EXECUTION_ERROR | True | True | 0.21 | 0.0001/0.01 | 0.0208/6.98 | PASS | Q1=True Q2=True |
| activevln/B4pre | FAILED/EXECUTION_ERROR | True | True | 0.015 | 0.0/0.0 | 0.0/0.0 | PASS | Q1=True Q2=True Q2b=True |
| activevln/B5 | CANCELLED/USER_CANCELLED | True | True | 0.121 | 0.0001/0.03 | 0.0065/0.61 | PASS | Q1=True Q2=True Q7=True |
| activevln/B5b-1 | CANCELLED/USER_CANCELLED | True | True | 0.173 | 0.0002/0.05 | 0.013/2.06 | PASS | Q1=True Q2=True |
| activevln/B5b-2 | CANCELLED/USER_CANCELLED | True | True | 0.008 | 0.0/0.0 | 0.0/0.01 | PASS | Q1=True Q2=True |
| activevln/B5b-3 | CANCELLED/USER_CANCELLED | True | True | 0.372 | 0.0002/0.13 | 0.009/3.27 | PASS | Q1=True Q2=True |
| streamvln/B1 | COMPLETED/TURN_BUDGET_EXHAUSTED | True | True | 0.188 | 0.0/0.04 | 0.0344/1.72 | PASS | Q1=True Q2=True Q6=True |
| streamvln/B2 | FAILED/EXECUTION_ERROR | True | True | 0.27 | 0.0001/0.1 | 0.0147/1.71 | PASS | Q1=True Q2=True |
| streamvln/B3 | FAILED/EXECUTION_ERROR | True | True | 0.258 | 0.0001/0.11 | 0.0059/4.31 | PASS | Q1=True Q2=True B3-reobserve=True |
| streamvln/B4 | FAILED/EXECUTION_ERROR | True | True | 0.407 | 0.0006/0.2 | 0.0112/9.76 | PASS | Q1=True Q2=True |
| streamvln/B4b | FAILED/EXECUTION_ERROR | True | True | 0.274 | 0.0001/0.11 | 0.0062/4.33 | PASS | Q1=True Q2=True |
| streamvln/B4pre | FAILED/EXECUTION_ERROR | True | True | 0.023 | 0.0/0.0 | 0.0/0.0 | PASS | Q1=True Q2=True Q2b=True |
| streamvln/B5 | CANCELLED/USER_CANCELLED | True | True | 0.321 | 0.0001/0.12 | 0.0088/4.79 | PASS | Q1=True Q2=True Q7=True |
| streamvln/B5b-1 | CANCELLED/USER_CANCELLED | True | True | 0.296 | 0.0005/0.17 | 0.0302/3.55 | PASS | Q1=True Q2=True |
| streamvln/B5b-2 | CANCELLED/USER_CANCELLED | True | True | 0.066 | 0.0001/0.03 | 0.0057/0.59 | PASS | Q1=True Q2=True |
| streamvln/B5b-3 | CANCELLED/USER_CANCELLED | True | True | 0.431 | 0.0005/0.17 | 0.0282/5.03 | PASS | Q1=True Q2=True |

## 判定

- **activevln**：Q5-v2 全过=True，保留检查全过=True，隔离=True → **确认运行 PASS**（失败：无）
- **streamvln**：Q5-v2 全过=True，保留检查全过=True，隔离=True → **确认运行 PASS**（失败：无）

> Gate B 最终 PASS 判定属于独立评审方；本报告只提供 Q5-v2 确认证据与建议。
