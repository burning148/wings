# 领域文档（Domain Docs）

规范各工程 Skill 在探索代码库时如何读取和使用本仓库的领域文档。

## 探索代码前先阅读这些文档

- 仓库根目录的 **`GLOSSARY.md`**，或
- 若仓库根目录存在 **`GLOSSARY-MAP.md`**：它会指向各上下文对应的 `GLOSSARY.md`，请阅读与当前主题相关的文档。
- **`docs/adr/`**：阅读与即将修改区域相关的架构决策记录（ADR）。在多上下文仓库中，还应检查 `src/<context>/docs/adr/` 下的上下文级决策。

如果上述任一文件尚不存在，**静默继续即可**。不要提醒它们缺失，也不要建议预先创建。当具体术语或架构决策真正落地时，`/domain-modeling`（通过 `/grill-with-docs` 与 `/improve-codebase-architecture` 触发）会按需懒加载创建它们。

## 目录结构

单上下文仓库（本仓库采用的布局，适用于绝大多数项目）：

```
/
├── GLOSSARY.md
├── docs/adr/
│   ├── 0001-event-sourced-orders.md
│   └── 0002-postgres-for-write-model.md
└── src/
```

多上下文仓库（根目录存在 `GLOSSARY-MAP.md` 时）：

```
/
├── GLOSSARY-MAP.md
├── docs/adr/                          ← 系统级架构决策
└── src/
    ├── ordering/
    │   ├── GLOSSARY.md
    │   └── docs/adr/                  ← 上下文级架构决策
    └── billing/
        ├── GLOSSARY.md
        └── docs/adr/
```

## 遵循词汇表中的领域术语

当你的输出涉及领域概念（如 Issue 标题、重构提案、排障假设、测试用例命名）时，应严格使用 `GLOSSARY.md` 中定义的术语，不要漂移为词汇表明确避免的同义词。

如果需要的概念尚未出现在词汇表中，这通常是一个信号：要么你在引入项目并不使用的自造术语（需要重新斟酌），要么词汇表确实存在缺口（记录下来供 `/domain-modeling` 补充）。

## 显式标出 ADR 冲突

如果你的方案或输出与现有 ADR 相矛盾，请明确指出，不要悄无声息地覆盖：

> _与 ADR-0007（事件溯源订单模型）存在冲突，但值得重新讨论，因为……_
