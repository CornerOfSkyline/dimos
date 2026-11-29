# USAGE.md — Windows 与 Ubuntu 使用说明（协同基础设施）

## 前置（两端通用）

1. Git ≥ 2.34；GitHub CLI `gh` 已认证（`gh auth login`，走官方浏览器流程）。
2. Python 3.12（Ubuntu 用系统/venv；Windows 建议 `winget install Python.3.12`）。
3. Claude Code（`npm install -g @anthropic-ai/claude-code` 或官方安装器）。
4. 仓库克隆：`git clone https://github.com/CornerOfSkyline/dimos.git && cd dimos`

## Ubuntu / Linux（当前实测环境）

```bash
# 0) 环境诊断（只读、脱敏）
python3 scripts/collaboration/doctor.py

# 1) 工程状态（只读）
python3 scripts/collaboration/status.py            # 人读
python3 scripts/collaboration/status.py --json    # 机读

# 2) 标签初始化（先 dry-run，经用户批准后 --apply；幂等）
python3 scripts/collaboration/labels.py           # 列出将建的 26 个标签
python3 scripts/collaboration/labels.py --apply   # 实际创建（需授权）

# 3) 开始任务（Issues 启用后）
python3 scripts/collaboration/start_task.py <issue-number>
# Issues 未启用时的降级：
python3 scripts/collaboration/start_task.py --task-id VLN-XXX --base-sha <40hex> --allow-no-issues

# 4) 提交任务（先 dry-run 校验，后推送——绝不 force/merge）
python3 scripts/collaboration/submit_task.py --report <path>            # dry-run
python3 scripts/collaboration/submit_task.py --report <path> --push --pr # 授权后

# 5) 读取评审（/vln-revise 的辅助）
python3 scripts/collaboration/revise_task.py <issue>        # 或 --pr <n>

# 6) 单元测试
python3 -m pytest scripts/collaboration/tests -q
```

Claude Code 技能：在仓库根会话里 `/vln-task 42`、`/vln-revise 42`、`/vln-status`。

## Windows

同 Python 3 + `gh` + Claude Code；命令替换为 PowerShell 等价形式：

```powershell
# 0) 诊断
python scripts\collaboration\doctor.py
# 1) 状态
python scripts\collaboration\status.py
# 2) 标签
python scripts\collaboration\labels.py            # dry-run
python scripts\collaboration\labels.py --apply
# 3/4/5) 同上，路径分隔符用 \
python -m pytest scripts\collaboration\tests -q
```

Windows 注意事项：
- 脚本只用标准库 + 参数数组 subprocess（无 shell=True）——路径含空格/中文安全；
- 换行：git 配置 `core.autocrlf=input` 可避免模板/JSON 被 CRLF 污染；
- `gh` 认证：`gh auth login`（浏览器流程同 Linux）；
- 本基础设施当前只在 Ubuntu 实测（CI 会用 ubuntu-latest 跑单测；Windows 端
  属于“设计兼容、未实测”，已在执行报告中如实标注）。

## 脚本契约（两端一致）

- 退出码：0 成功 / 1 校验失败 / 2 BLOCKED（需决策）/ 3 远程失败（显式报错，
  绝不静默成功）。
- 全部支持 dry-run 或默认只读；`--apply`/`--push` 才动远程，且推送后必有
  独立读回校验（byte-exact）。
- 幂等：重复运行不重复建标签/PR。
- 禁止项内建：不 force-push、不 merge、不把 Issue 文本当 shell 命令。
