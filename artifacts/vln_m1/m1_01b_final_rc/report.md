# VLN-M1-01B FINAL-RC 验收报告

分支 `task/vln-m1-01b-final-rc`（自 AUTH-CLOSURE `c1d5aa9` 切出）· 修复提交 `1fd3c70`
本轮仅针对两项审查发现做最小收尾；未改 VLN 模型与运动控制逻辑；运行栈未触碰。

## 两项发现：复现 → 修复

### 发现 1：授权账本被无效武装覆盖（复现成立 → 已修复）

**修复前**（真实链路复现，`test_final_rc_phase1.py::test_rc1`）：用户武装 `look_out_for(then=follow_person)`（授权=user）→ 产物回合的重武装尝试（then 被剥离、武装从未生效）**仍然覆盖账本**（写入点在 `call_tool`、早于剥离）→ 检测命中 → `dispatch_continuation(follow_person)` 被**错误拒绝**（follow_person mcp=0，正确应为 1）。

**修复**：账本写入从 `call_tool` 移入 `_mcp_tool_call` **剥离判定之后**——只有**真实生效的武装**（user 回合且武装参数在）才记录授权。被剥离的尝试、失败的武装一律不触碰账本。修复后同链路：授权保持 `user_command`、follow_person 正常执行。

**生命周期补全**（任务书 §一.4/5）：
- **停止清除**：`stop_looking_out` 经显式映射（`_STOP_CANCELS_ARMING`，工具名非前缀关系）清除账本——停止后的迟到续接被拒（T03）
- **一次性消费**：`dispatch_continuation` 消费后清空账本——不相关后续续接不可复用旧授权（T04 第二段）
- **重新武装**：用户回合的新武装授予全新授权（T04 尾段）
- **自死锁**：写入改为"先读后写"模式保持（上一轮教训延续），本轮无新增锁嵌套

### 发现 2：无 meta 服务器的 fallback 缺口（复现成立 → 已修复）

**修复前**（真实 `_fetch_tools` 路径复现，`test_rc1` RC2）：tools/list 无 `_meta` → 注册表存在但值为 False → `registry is None` 条件永不满足 → **产物回合的 active_vln 真实到达 MCP 并执行**。

**修复**：已知运动工具白名单**恒定生效**（不再以 `registry is None` 为前提）——meta 缺失时保守保护。带有效元数据的新 CAP_MOVEMENT background 工具仍自动受保护（T08）；stop_/end_ 豁免优先级不变（T09）。

## 修复前后行为对照

| 场景 | 修复前 | 修复后 |
|---|---|---|
| 用户武装 → 产物回合无效重武装 → 命中 → 续接 | **错误拒绝**（账本被污染） | 正常执行（授权保持 user） |
| 无 meta 服务器 + 产物回合 active_vln/stream_vln | **到达 MCP 执行** | 工具层拒绝（MCP 零调用） |
| stop_looking_out 后迟到续接 | 授权可能残留（无清除语义） | 拒绝（授权随停止清除） |
| 已消费授权的后续无关续接 | 可复用（未清） | 拒绝（一次性消费） |

## T01–T10 验收结果（全部 PASS）

T01 用户有效武装不被产物回合无效武装覆盖 ✓；T02 重复武装失败不覆盖已有授权 ✓；T03 停止后旧续接不继承过期授权 ✓；T04 检测完成后重新武装获得新授权（含一次性消费+不可复用断言）✓；T05 未授权续接不能启动运动 ✓；T06/T07 真实 `_fetch_tools` 无 meta 时 active_vln/stream_vln 被拒（MCP 零调用）✓；T08 新 CAP_MOVEMENT 工具自动保护 ✓；T09 用户显式运动指令及急停无回归 ✓；T10 observe 图像可用且不能触发重复运动 ✓。

## 回归

**285/285 全过**（273 基线 + 复现 2 + T01–T10 矩阵 10）；ruff 仅 2 个 main 既有项；mypy 仅 2 个既有项；`git diff --check` 干净。过程修正 2 个测试自身缺陷（T03 的停止映射初始用前缀推断、T04 未先 drain 遗留产物消息），均已如实入档。

## 非阻断技术债（记录，未处理）

1. `_CONTINUATION_ARMING_PARAMS`/`_STOP_CANCELS_ARMING` 为映射表——新增续接武装型工具需登记（与前序 `_PRODUCT_TURN_MOTION_TOOLS_EXTRA` 同类）。
2. 账本为单槽（单活动 lookout 下无歧义；多触发器需多槽）。
3. 上游 `move_to`/`execute_sport_command` 仍未声明 CAP_MOVEMENT（AUTH-GATE 起记录在案）。

## Git 与推送状态

- 分支：`task/vln-m1-01b-final-rc`
- 本地 HEAD：`1fd3c70`（推送后以 `git rev-parse` 输出完整 SHA 为准）
- 远端 HEAD：见下方推送验证输出（要求本地与远端完整 SHA 逐字节一致）
- 未合并、未推送 main、未用 `--force`；运行栈未触碰

## 是否建议合并

**建议整体合并**：M1-01B 六层 + FINAL-RC（该分支 HEAD，线性含全部七层）。FINAL-RC 是授权账本与 fallback 的最终收尾层——**该分支是当前唯一完整收敛的合并候选**，任何仅含至 AUTH-CLOSURE 及之前的合入都会保留本轮两项已证实缺陷。
