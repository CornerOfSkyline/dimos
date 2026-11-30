# Gate B 指标澄清（评审 7273556643 §3）

全部数值直接从 `runs/**/episode.json` 的原始轨迹重算，未使用汇总值。

## Q3 — 断言窗口

断言口径：统计 **`t > finished_at + 0.20 s`** 的样本；`[finished_at, finished_at+0.20 s]` 单独报告（下表 `window_*`），未丢弃。

| Episode | >0.20 s 违规样本 | [0,0.20] 非零样本 | 窗口 max v / w | 1 s 内零速 |
|---|---|---|---|---|
| activevln/B1 | 0 | 0 | 0.0 / 0.0 | True |
| activevln/B2 | 0 | 0 | 0.0 / 0.0 | True |
| activevln/B3 | 0 | 0 | 0.0 / 0.0 | True |
| activevln/B4 | 0 | 0 | 0.0 / 0.0 | True |
| activevln/B4b | 0 | 0 | 0.0 / 0.0 | True |
| activevln/B4pre | 0 | 0 | 0.0 / 0.0 | True |
| activevln/B5 | 0 | 0 | 0.0 / 0.0 | True |
| activevln/B5b-1 | 0 | 0 | 0.0 / 0.0 | True |
| activevln/B5b-2 | 0 | 0 | 0.0 / 0.0 | True |
| activevln/B5b-3 | 0 | 0 | 0.0 / 0.0 | True |
| streamvln/B1 | 0 | 0 | 0.0 / 0.0 | True |
| streamvln/B2 | 0 | 0 | 0.0 / 0.0 | True |
| streamvln/B3 | 0 | 0 | 0.0 / 0.0 | True |
| streamvln/B4 | 0 | 0 | 0.0 / 0.0 | True |
| streamvln/B4b | 0 | 0 | 0.0 / 0.0 | True |
| streamvln/B4pre | 0 | 0 | 0.0 / 0.0 | True |
| streamvln/B5 | 0 | 0 | 0.0 / 0.0 | True |
| streamvln/B5b-1 | 0 | 0 | 0.0 / 0.0 | True |
| streamvln/B5b-2 | 0 | 0 | 0.0 / 0.0 | True |
| streamvln/B5b-3 | 0 | 0 | 0.0 / 0.0 | True |

## Q7 — 时间戳公式与负值解释

- `t_stop_req`：发出 MCP `stop_*` 调用**之前**的墙钟时间；`t_stop_ret`：调用返回时间。
- 指令级响应时延 = `t_last_nonzero_command − t_stop_req`。**负值表示最后一条非零指令发生在停止请求之前**——请求时已无在途指令，该样本不能作为取消响应证据。
- 状态级响应时延 = `finished_at − t_stop_req`（反映 request_cancel → 终态提交）。

| Episode | 指令时延(s) | 可测量? | 请求时状态 | 状态级时延(s) | 零速指令时延(s) | 工具返回−终态(s) |
|---|---|---|---|---|---|---|
| activevln/B5 | -0.0027 | False | no in-flight non-zero command at the request (last command preceded it) | 0.0194 | 0.0062 | 0.2475 |
| activevln/B5b-1 | -0.5906 | False | no in-flight non-zero command at the request (last command preceded it) | 0.3015 | 0.0061 | 0.2164 |
| activevln/B5b-2 | -0.0065 | False | no in-flight non-zero command at the request (last command preceded it) | 0.0165 | 0.0062 | 0.25 |
| activevln/B5b-3 | -0.2953 | False | no in-flight non-zero command at the request (last command preceded it) | 0.6016 | 0.0055 | 0.1655 |
| streamvln/B5 | 0.0041 | True | in-flight command present | 0.0261 | 0.0078 | 0.2432 |
| streamvln/B5b-1 | -0.0096 | False | no in-flight non-zero command at the request (last command preceded it) | 0.0143 | 0.0097 | 0.2617 |
| streamvln/B5b-2 | -0.0073 | False | no in-flight non-zero command at the request (last command preceded it) | 0.0146 | 0.0075 | 0.2543 |
| streamvln/B5b-3 | -0.6111 | False | no in-flight non-zero command at the request (last command preceded it) | 0.039 | 0.0073 | 0.2336 |

## 终止瞬态与整定（Q5-v2 校准证据）

整定定义：终态提交后 odom 分段速度持续 (<0.02 m/s 且 <2 °/s) ≥0.5 s 的首个样本。

| Episode | 整定时间(s) | 提交时已静止 | 瞬态峰值位移(m) | 瞬态峰值旋转(°) | 整定后驻留位移(m) | 驻留旋转(°) |
|---|---|---|---|---|---|---|
| activevln/B1 | 0.363 | False | 0.0142 | 3.24 | 0.0003 | 0.22 |
| activevln/B2 | 0.164 | False | 0.0325 | 0.5 | 0.0014 | 0.24 |
| activevln/B3 | 0.243 | False | 0.0721 | 6.73 | 0.0017 | 0.16 |
| activevln/B4 | 0.37 | False | 0.0074 | 4.06 | 0.0004 | 0.3 |
| activevln/B4b | 0.301 | False | 0.0062 | 3.41 | 0.0005 | 0.33 |
| activevln/B4pre | 0.0 | True | 0.0 | 0.0 | 0.0 | 0.0 |
| activevln/B5 | 0.283 | False | 0.0077 | 4.25 | 0.0005 | 0.38 |
| activevln/B5b-1 | 0.0 | True | 0.0 | 0.01 | 0.0 | 0.01 |
| activevln/B5b-2 | 0.142 | False | 0.0066 | 1.79 | 0.0011 | 0.12 |
| activevln/B5b-3 | 0.0 | True | 0.0 | 0.02 | 0.0 | 0.02 |
| streamvln/B1 | 0.267 | False | 0.0166 | 5.22 | 0.0005 | 0.36 |
| streamvln/B2 | 0.351 | False | 0.0259 | 3.85 | 0.0007 | 0.33 |
| streamvln/B3 | 0.265 | False | 0.0176 | 3.87 | 0.0014 | 0.27 |
| streamvln/B4 | 0.144 | False | 0.0023 | 5.59 | 0.0017 | 0.05 |
| streamvln/B4b | 0.312 | False | 0.05 | 11.3 | 0.0004 | 0.28 |
| streamvln/B4pre | 0.0 | True | 0.0 | 0.0 | 0.0 | 0.0 |
| streamvln/B5 | 0.27 | False | 0.0417 | 6.83 | 0.0004 | 0.3 |
| streamvln/B5b-1 | 0.117 | False | 0.0425 | 4.6 | 0.0015 | 0.16 |
| streamvln/B5b-2 | 0.342 | False | 0.0071 | 3.92 | 0.0004 | 0.3 |
| streamvln/B5b-3 | 0.0 | True | 0.0001 | 0.1 | 0.0001 | 0.1 |
