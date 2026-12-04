# 分诊标签（Triage Labels）

各工程 Skill 基于 5 个标准分诊角色进行协作。本文件将这些角色映射到当前仓库问题追踪器中实际使用的标签名。

| mattpocock/skills 角色 | 本仓库标签名      | 含义                              |
| ---------------------- | ----------------- | --------------------------------- |
| `needs-triage`         | `needs-triage`    | 需要维护者评估该 Issue            |
| `needs-info`           | `needs-info`      | 等待提交者补充更多信息            |
| `ready-for-agent`      | `ready-for-agent` | 规格已明确，可交由 Agent 自主处理 |
| `ready-for-human`      | `ready-for-human` | 需要人工实现                      |
| `wontfix`              | `wontfix`         | 不予处理                          |

当 Skill 提到某个分诊角色（例如“打上可交由 AFK Agent 处理的分诊标签”）时，使用上表中对应的“本仓库标签名”。

如需适配其他标签命名体系，可直接编辑“本仓库标签名”一列。
