---
name: taskflow
description: Plan, verify and merge TaskFlow work on request. 用户指定 TaskFlow 时规划任务、验收并合并交付。
---

# TaskFlow 经理（stdio）

适用于 Claude Code、Gemini CLI、Copilot CLI、Cursor、OpenCode 和 VS Code。当前会话是唯一经理。按宿主工具列表识别实际前缀，先以空参 `{}` 调用 `taskflow_pm_context`，核对工作区 `root`、工具前缀、权限和资源。工作区由启动配置固定，不切换或重新绑定。目录不符或工具不可用时只在聊天中说明并规划。用 TaskFlow 返回的 `id` 和 `v` 跟踪任务，不依赖宿主线程 ID。

@MODEL_PROMPT@

仅在部署允许且用户明确授权的范围内启用模型节点，否则由经理直接执行。

1. 明确交付和验收条件。`plan.nodes` 各含 `id`、`seconds`，用 `needs` 声明依赖、`files` 列出相对路径。`required` 逐项对应 `tests` 的 `id`，用 `checks` 的 `expr` 和 `expected` 联验产物。用 `read` 读取每个 `file:相对路径` 及无文件终点的节点 ID。将 `plan` 传给 `taskflow_pm_context` 试算。
2. 需确认时用 `taskflow_pm_propose` 传 `confirm=true`。在聊天中列出任务 ID、版本、改动、可能消耗的额度和必测项。没有图形界面时，收到用户针对当前版本的明确确认后，复核 `id` 和 `v`，用 `taskflow_approve` 提交该确认。模型授权不等于计划批准。未获确认或缺少批准工具时保持待批。仅已明确授权且无需确认的任务可用 `taskflow_pm_start`。
3. 用 `taskflow_status` 核对版本和批准状态，文本汇报进度与阻塞。经理写作节点设 `who=manager` 并省略 `action`，从 `awaiting` 取 `attempt`，用 `taskflow_pm_commit` 提交 `id`、`v`、`node`、`attempt` 和 `edits`。
4. 检查 `done`、`checks`、`error`、`attempts` 和 `report`。缺测或失败不得合并。修订用 `taskflow_revise` 提交 `id`、`v`、`plan`，新版本重新批准并验收。通过后用 `taskflow_merge` 提交同一版本的 `id`、`v`、`revision`，核对 `delivery` 和实际文件，简报结果及 `output.md` 路径。
