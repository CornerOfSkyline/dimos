# VLN-M2-MERGE 合并报告（m2_merge_report.md）

仓库 `CornerOfSkyline/dimos`。授权依据：阶段审核通过后的一次性合并指令（M2-01 + M2-02 + M2-02-GATE
作为一个完整功能块，`--no-ff` 合入 main）。本轮仅执行合并、回归、远端核对与报告；未进入 M2-03、
未修改任何功能代码、未操作真实 Go2。

## 一、合并前状态（只读核对，全部通过）

| 项 | 预期 | 实测 | 结果 |
|---|---|---|---|
| 远端 main（ls-remote + GitHub API + fetch 三方） | `6748b3113180c25a4f963e5a929f5a1bee0b9bc5` | 三方一致 `6748b31…` | ✓ |
| 远端源分支 `task/vln-m2-02-final-gate` | `6781c8d210a40738ee3694ab80c302bb20caae23` | 三方一致 `6781c8d…` | ✓ |
| merge-base(main, source) | = main HEAD | `6748b31…` | ✓ |
| main..source 提交数 | 6 | 6 | ✓ |
| 工作区 | 无未提交修改（用户未跟踪 `dimos_repo_git_backup/` 保留不动） | 仅该备份目录 | ✓ |

main..source 提交清单（6 个，M2-01/M2-02/GATE 完整保留）：

| # | SHA | 内容 |
|---|---|---|
| 1 | `624c924` | **feat(vln): M2-01** — 执行适配器（supervised，默认 legacy） |
| 2 | `561e6d2` | **chore(cert): relay 叶证书续签**（非 VLN 改动，单列见 §五） |
| 3 | `55f71e1` | **feat(vln): M2-02** — 反馈桥 + RecoverySupervisor（+全量证据） |
| 4 | `a12b992` | docs(vln): M2-02 报告 SHA 回填 |
| 5 | `13951f3` | **fix(vln): M2-02-GATE** — 进度语义 + 无进展判定修复（+全量证据） |
| 6 | `6781c8d` | docs(vln): GATE 报告 SHA 回填 |

## 二、合并执行

- 方式：`git merge --no-ff task/vln-m2-02-final-gate`（独立 M2 合并节点；未 squash、未 cherry-pick、
  未重写历史、未 --force）
- **合并提交 SHA：`f7043512e5a02b28c229bebb573288e16a774ae1`**
  （`merge(vln): integrate M2 execution supervision and bounded recovery`）
- 范围：63 文件，+7323/−44。M2-01 适配器、M2-02 反馈桥与监督器、GATE 两项修复、
  M0/M1 已归档证据零触碰（`artifacts/vln_m0/`、`artifacts/vln_m1/` 不在 diff 中——实测核对）。

## 三、合并后回归（全部在合并后的 main 上执行）

| 套件 | 结果 |
|---|---|
| navigation/experimental + perceive_loop_skill 全量 | **268 passed / 0 failed / 3 deselected** |
| M2 专项五文件（gate×2 + p1 + recovery + adapter） | **62 passed** |
| M1 授权与停止专项（auth_closure/auth_gate ×2 + vln_task + active_vln + stream_vln） | **121 passed** |
| legacy/默认锚（-k legacy/default） | 3 passed |
| ruff（navigation/experimental） | All checks passed |
| mypy（四个生产文件） | 0 errors |
| `git diff --check` | clean |

已知环境性失败（单列，不算回归）：LCM 多播类测试位于 `dimos/core/` 传输套件（本电池范围外），
沙箱无 UDP 多播环境，基线即失败——与 M1/M2 各轮口径一致，未触碰 LCM 代码路径。
（本电池中 3 个 deselected 是仓库 pytest 配置的 marker 排除（self_hosted 等），不是失败。）

重点确认（任务 §四）：
- legacy 默认零变化：`legacy_mode_unchanged_pd_path` 等回归锚通过；V0 停止指标与 M0/M1 实测一致；
- supervised/recovery 默认关闭：`execution_mode="legacy"`、`recovery_enabled=False` 为默认值（配置类直读核对）；
- M1 授权门控正常：121 项专项全绿（产物回合、武装账本、停止抢占、取消 epoch、CAP_MOVEMENT 生命周期）；
- 用户停止无回归：合并后专项全绿；GATE 停止指标（运动停止 0.0101–0.0126s / 任务返回 0.0133–0.0167s）已在证据中；
- 反馈只读获取：`get_vln_task_status` JSON（含 last_feedback）路径无能力消耗（测试覆盖）；
- 监督器不发起新运动工具：AST 结构测试（零运动/MCP token + Out 端口 == ["tele_cmd_vel"]）通过；
- 双技能兼容：active_vln + stream_vln 全套测试通过（共享适配器/监督器，反馈桥对称）。

## 四、推送与远端核对（三方一致）

- 推送：`git push origin main` → `6748b31..f704351  main -> main`（无 --force；"Everything up-to-date"
  未被用作证据——推送输出含实际前进步）；
- **三方完整 SHA 比较**：
  - 本地 HEAD：`f7043512e5a02b28c229bebb573288e16a774ae1`
  - `git ls-remote origin main`：`f7043512e5a02b28c229bebb573288e16a774ae1`
  - GitHub API `git/ref/heads/main`：`f7043512e5a02b28c229bebb573288e16a774ae1`
  - **三者逐字节一致 → MERGED**

## 五、非 VLN 文件改动说明（单列）

`561e6d2 chore(cert): reissue the 9-day relay leaf`——M2-01 开发窗口内的运维性提交（叶证书过期，
cockpit 启动脚本每次重签，盘上副本已过 notAfter 而 relay 进程仍在跑；同 CA、同 SAN、9 天有效期——
Chrome WebTransport pinning 的既有运维模式）。内容审查（实测）：
- **仅两个公开证书文件**：`certs/dimos-relay-fullchain.pem`、`certs/dimos-relay.pem`（26 行换 26 行）；
- **零私钥**：两文件 grep "PRIVATE KEY" 均为 0；`git ls-files` 全仓库 `*.key` 追踪数为 0
  （盘上 `certs/` 目录存在的 `.key` 文件从未入库）；
- `openssl x509` 核验：subject CN=dimos-relay，有效期 2026-11-26 → 2026-12-05。

除该证书提交外，63 文件 diff 全部为 VLN 功能/测试/证据内容。

## 六、已知技术债（随合并如实带入 main）

1. **A 级连续受阻 HALT 未实机触发**：真实模型遇障绕行（设计行为）；B 级（受控动作+真实物理）已验证
   连续 BLOCKED→HALT（`artifacts/vln_m2/m2_02_final_gate/halt_check/attempt3`）。更窄死角场景的
   A 级触发留待后续场景工作。
2. **反应式避障/动态障碍**：预检仍是静态 costmap 语义（M2-01 起记录的缺口，未动）。
3. **StreamVLN 的 V2 实机 episode**：实机对照全走 active_vln；stream 侧 V2 由单测覆盖（共享监督器+对称路径）。
4. **路径行进距离不可测**：反馈只有起/终点位姿，无轨迹记录——不虚构弧长（GATE design.md §1 记录）。
5. **LCM 环境性测试失败**：沙箱无 UDP 多播（历轮口径，隔离于 `dimos/core/`）。

## 七、提交分层（报告要求）

- **功能内容提交**（已在 main，经合并节点引入）：`624c924`（M2-01）、`55f71e1`（M2-02）、
  `13951f3`（GATE）+ 两份 SHA 回填 docs（`a12b992`、`6781c8d`）+ 证书运维 `561e6d2`；
- **合并提交**：`f7043512e5a02b28c229bebb573288e16a774ae1`（独立 M2 节点，--no-ff）；
- **最终合并报告提交**：本文件的提交（见下方回填，推送后二次核对）。

## 八、最终状态

- 最终 main SHA（合并后、报告提交前）：`f7043512e5a02b28c229bebb573288e16a774ae1`（三方验证一致）；
- 报告首次提交：`c0a0c6af84e5058e14369c79a29b99fcc8227443`（推送后三方复核一致：
  本地 == ls-remote == GitHub API）；
- 本行所在的 SHA 回填为其后的最终提交——**一个文件不能包含自己的提交 SHA**，该最终 main HEAD
  于推送后在完成报告中以三方独立核对给出（本地 HEAD == `git ls-remote` == GitHub API）；
- 工作区：干净（仅用户未跟踪 `dimos_repo_git_backup/`）；
- 运行栈：未停止（office_555 同一组进程）；
- 机器人：静止（合并后复测 odom 零漂移）。

**M2-MERGED**（三方 SHA 一致、回归全绿、证据归档）。
