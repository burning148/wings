# 问题追踪器：GitHub

本仓库的 Issue 与规格文档（Spec）均托管在 GitHub Issues 中，所有操作统一通过 `gh` CLI 执行。

## 操作约定

- **创建 Issue**：`gh issue create --title "..." --body "..."`。多行正文请使用 heredoc（或文件传参）。
- **查看 Issue**：`gh issue view <number> --json number,title,body,labels,comments`。
- **列出 Issue**：`gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'`，按需配合 `--label` 和 `--state` 过滤。
- **将 Issue 设为父 Issue 的子任务（Sub-issue）**：使用 `gh issue create --parent <parent> ...`，或在创建后执行 `gh issue edit <parent> --add-sub-issue <child>`（需要 `gh` 2.94+）。旧版 `gh` 可使用 `gh api --method POST repos/<owner>/<repo>/issues/<parent>/sub_issues -F sub_issue_id=<child-db-id>`（database id 获取方式见下方**阻塞关系**）。若未启用 sub-issues，请在子 Issue 正文顶部写上 `Part of #<parent>`。
- **阻塞关系（Blocking）**：使用 GitHub **原生 Issue 依赖关系（native issue dependencies）**，这是规范且在 UI 中可见的表示方式。通过 `gh issue create --blocked-by <n>,<n> ...` 或 `gh issue edit <child> --add-blocked-by <blocker>` 添加依赖（需要 `gh` 2.94+）。旧版 `gh` 可使用 `gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`，其中 `<blocker-db-id>` 为阻塞 Issue 的数字 **database id**（通过 `gh api repos/<owner>/<repo>/issues/<n> --jq .id` 获取，_不是_ `#number` 或 `node_id`）。若原生依赖不可用，则退回在子 Issue 正文顶部添加 `Blocked by: #<n>, #<n>`。当所有阻塞项均关闭时，该任务即解除阻塞。
- **统计未关闭的阻塞项**：`gh api repos/<owner>/<repo>/issues/<n> --jq .issue_dependencies_summary.blocked_by`（仅统计未关闭的阻塞项；为 0 表示可立即开始）。`gh issue view <n> --json blockedBy` 会包含已关闭的阻塞项，需配合过滤：`--jq '[.blockedBy.nodes[] | select(.state == "OPEN")] | length'`。
- **评论 Issue**：`gh issue comment <number> --body "..."`
- **添加 / 移除标签**：`gh issue edit <number> --add-label "..."` / `--remove-label "..."`
- **关闭 Issue**：先用 `gh issue comment <number> --body "..."` 发表关闭说明，再执行 `gh issue close <number>`（对已关闭的 Issue 执行 `gh issue close --comment` 会丢弃评论且仍返回退出码 0）。

在本地克隆目录中运行 `gh` 时，会自动从 `git remote -v` 推断目标仓库。

仅向用户自己的仓库提交 Issue，切勿提交到 `mattpocock/skills`（除非用户拥有该仓库）。在 Fork 仓库中，`gh` 可能默认指向上游父仓库，因此每次会话首次执行 `gh issue create` 前，应先运行 `gh repo view --json nameWithOwner` 检查目标仓库；若不是用户自己的仓库，须先向用户确认。

## 将 Pull Request 作为分诊入口

**将 PR 作为需求入口（PRs as a request surface）：否（no）。** _（如果本仓库将外部 PR 视为功能请求纳入分诊流程，请改为 `yes`；`/triage` 会读取此开关。）_

当设置为 `yes` 时，PR 与 Issue 使用相同的标签和状态流转，并改用对应的 `gh pr` 命令：

- **查看 PR**：先执行 `gh pr view <number>`，再执行 `gh pr view <number> --comments`（在非 TTY 环境下 `--comments` 仅输出评论而不含正文），以及 `gh pr diff <number>` 查看变更。
- **列出待分诊的外部 PR**：`gh api --paginate 'repos/{owner}/{repo}/pulls?state=open' --jq '.[] | select(.author_association | IN("OWNER","MEMBER","COLLABORATOR") | not) | {number, title, author: .user.login, author_association, labels: [.labels[].name]}'`。
- **评论 / 打标签 / 关闭**：使用 `gh pr comment`、`gh pr edit --add-label`/`--remove-label`、`gh pr close`。

GitHub 的 Issue 与 PR 共用同一套编号空间，因此单独的 `#42` 可能是其中任意一种：优先用 `gh pr view 42` 解析，失败再回退到 `gh issue view 42`。

## 当 Skill 要求“发布到问题追踪器（publish to the issue tracker）”时

创建一个 GitHub Issue。

## 当 Skill 要求“获取相关工单（fetch the relevant ticket）”时

按上方**查看 Issue** 的方式读取。

## Wayfinding 操作约定

供 `/wayfinder` 使用。**地图（map）** 是一个主 Issue，各探索/任务工单为其**子 Issue**。

- **地图（Map）**：带有 `wayfinder:map` 标签的单个 Issue，正文包含 Notes / Decisions-so-far / Fog。创建命令：`gh issue create --label wayfinder:map`。
- **子工单（Child ticket）**：作为 GitHub sub-issue 关联到地图 Issue（见上方**将 Issue 设为父 Issue 的子任务**）。若未启用 sub-issues，则将子工单加入地图正文的任务列表，并在子工单顶部写上 `Part of #<map>`。标签格式为 `wayfinder:<type>`（`research` / `prototype` / `grilling` / `task`）。认领后将工单指派给负责推进的开发者。
- **阻塞关系**：见上方操作约定中的**阻塞关系（Blocking）**。
- **前沿查询（Frontier query）**：列出地图下处于 open 状态的子工单（`gh issue list --state open`，限定在地图的 sub-issues 或任务列表内），过滤掉存在未关闭阻塞项（见**统计未关闭的阻塞项**或 `Blocked by` 行中的未关闭 Issue）以及已被指派的工单；按地图中的顺序取第一条。
- **认领（Claim）**：`gh issue edit <n> --add-assignee @me`，作为本次会话的第一次写操作。
- **完结（Resolve）**：先执行 `gh issue comment <n> --body "<answer>"`，再执行 `gh issue close <n>`，最后将上下文摘要（要点 + 链接）追加到地图 Issue 的 Decisions-so-far 部分。
