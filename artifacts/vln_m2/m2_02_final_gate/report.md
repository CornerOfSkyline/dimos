# VLN-M2-02-GATE 验收报告（report.md）

分支 `task/vln-m2-02-final-gate`（自 M2-02 HEAD `a12b992` 切出；M2-01/M2-02 提交历史完整保留，
零覆盖；main 未动）。运行栈全程未重启（office_555 同一组进程：gz sim + dimos --simulation +
vllm :8003 + streamvln :5801 + MCP :9990）；未操作真实 Go2；未触碰 CAP_MOVEMENT 面（驱动器为
外部进程，走公开 topic）；未清理用户未跟踪文件；未合并 main；未进入 M2-03。

## 本轮四阶段结论

1. **进度反馈语义收口（P1）**：`progress_delta_m` 修正为**动作级位移进展**（本动作实达前向位移，
   初始朝向系投影，floor 至 0；纯转向为 0）。修复前它实际报告**过冲量**（欠额恒 0、过冲报过冲值）
   ——10 用例复现（3 值错 + 字段缺 + 边界），修复后 12/12。新增结果层字段
   `forward_progress_m`（带符号实达）与 `goal_distance_delta_m`（到**动作自身目标**的距离变化）；
   JSON 键 `progress_delta_m` 保留（向后兼容），值语义修正已记录于 docstring/interface。
   **命名纪律**：自由路线指令无任务目标坐标——没有任何字段以"任务进展"命名或可被如此解读。
2. **无进展判定修正（P2）**：监督器改为**平移锚点 + 净旋转棘轮**。修复前连续有效原地转向
   （45°×7 在第 6 轮、15° 步长在预算 1 第 2 轮）与缓慢净蠕行（0.04m/轮）均被误 HALT——
   RED 复现存档；修复后 10/10（含净回零振荡、慢棘轮攻击、受阻换向、混合路线、per-run 重置、
   运动≠任务边界）。R1–R6 原义、预算配置化（新增 `recovery_min_turn_progress_deg`，两技能
   对称第 6 个 recovery_* 键）、per-run 重置、停止最高优先级、授权边界全部保留。
3. **实机连续受阻 HALT（P3）**：**B 级达成**（attempt3：真实 PD 推墙、真实 odom 零位移、
   真实 stuck 判定 BLOCKED×2 → 真实监督器 → 真实 runtime 终止 FAILED/EXECUTION_ERROR
   "2 consecutive blocked/timed-out actions"；构造采用**既有显式数据策略**
   `costmap_max_age_s=0.1`+默认 `proceed_unverified`（预检每动作如实报 STALE，**未关闭**）+
   `stuck_s=1.0`，全部 override 记录于证据）。A 级（真实模型）无法触发连续 BLOCKD——模型
   看到障碍绕行（其设计行为，两次尝试答案逐字存档）；A 级有界终止经安全预算路径在 wedged
   尝试达成一次。**B/C 不冒充 A；五次尝试全量存档**。
4. **最终回归（P4）**：全量 **268 passed / 0 failed**（M2-02 基线 246 + GATE 22）；M2-02+GATE
   专项 62 passed；ruff/mypy 全净。停止指标（v0/v2 双路径，四时间点实测）：**运动停止延迟
   0.0101s/0.0126s，任务返回延迟 0.0133s/0.0167s**——均在一个 PD 周期（20ms）内，监督路径
   无停止回归；停止后零再武装（零指令后零非零指令），结束静止。

## 交付物

| 文件 | 内容 |
|---|---|
| `root_cause.md` | P1 值语义根因（公式算的是过冲量）+ P2 双向误判根因（位置-only/逐轮窗口）+ 地图学习现象记录 |
| `design.md` | 五层量测语义对照表、锚点+棘轮设计决策、P3 构造路径（既有显式数据策略）、四时间点口径 |
| `test_report.md` | A–G 全节：复现/修复对照表、五次 HALT 尝试分级表、停止指标表、十项回归核对、过程缺陷 |
| `report.md` | 本文（§九 Git SHA 于推送后回填并二次验证） |
| `p1_p2_reproduction_red.log` | 修复前 10 failed / 12 passed 原样输出 |
| `halt_check/` | 五次实机尝试全量（attempt1/2/3 B 级 + attemptA/A2 A 级，JSON+日志，含两次抢救恢复） |
| `stop_metrics/` | v0/v2 四时间点停止指标 JSON |
| `test_gate_progress_semantics.py` | P1 12 项（真实发布链路，仅驱动边 crafted） |
| `test_gate_no_progress.py` | P2 10 项（六区分 + 护栏 + 重置 + 边界） |
| `demo_gate_halt_check.py` / `demo_gate_stop_metrics.py` | P3/P4 实机驱动器（A/B 分级、配置 override 全记录） |
| `vln_execution_adapter.py` | `forward_progress_m`/`goal_distance_delta_m` 字段与量测；监督器锚点+棘轮判定 |
| `active_vln/skill.py`、`stream_vln/skill.py` | 发布器值修正（两技能对称）+ `recovery_min_turn_progress_deg` 配置 |
| `test_recovery_supervisor.py` | halt 措辞断言随新文案更新（语义不变，注明） |

运行与验证命令：
```
.venv/bin/python -m pytest dimos/navigation/experimental/ dimos/perception/experimental/test_perceive_loop_skill.py -q
.venv/bin/python dimos/navigation/experimental/demo_gate_halt_check.py --mode B --out <dir> --blocked-budget 2 --stuck-s 1.0 --costmap-max-age 0.1
.venv/bin/python dimos/navigation/experimental/demo_gate_stop_metrics.py --mode {v0|v2} --out <dir>
```

## Git（§六）

- 本地分支 `task/vln-m2-02-final-gate` HEAD：`13951f30e7fd7257faf77fcc503ab0430122b893`
  （基线 `a12b992` 之上 1 个提交，M2-01/M2-02 提交历史零覆盖）
- 推送：无 --force；main 未动（本地与远端均为 `6748b31`）
- 独立远端读取（双通道字节级）：GitHub API
  `git/ref/heads/task/vln-m2-02-final-gate` → `13951f30e7fd7257faf77fcc503ab0430122b893`；
  `git ls-remote origin` → `refs/heads/task/vln-m2-02-final-gate → 13951f30e7fd7257faf77fcc503ab0430122b893`
  （与本地 HEAD 逐字节一致）

## 合并建议（供审核，不自行执行）

M2-01（`624c924`）→ M2-02（`55f71e1`+`a12b992`）→ 本 GATE 作为**一个连续功能块**以 `--no-ff`
合并到 main 是合理的：三轮全部默认关闭（legacy 零行为变化有回归锚）、授权边界有结构级测试、
实机对照与停止指标完整、本轮收口了反馈语义与误判风险。等待明确指令。

本轮完成，停止等待审核。不合并 main，不进入 M2-03。
