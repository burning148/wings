## Agent skills

### 问题追踪器（Issue tracker）

本仓库的 Issue 与规格文档（Spec）通过 `gh` CLI 托管在 `burning148/wings` 的 GitHub Issues 中。详见 `docs/agents/issue-tracker.md`。

### 分诊标签（Triage labels）

使用 5 个默认标准分诊标签（`needs-triage`、`needs-info`、`ready-for-agent`、`ready-for-human`、`wontfix`）。详见 `docs/agents/triage-labels.md`。

### 领域文档（Domain docs）

采用单上下文（single-context）布局（仓库根目录 `GLOSSARY.md` 与 `docs/adr/`）。详见 `docs/agents/domain.md`。

## 代码规范

### 中文注释

所有代码注释（行内注释、块注释及 Python Docstring）统一使用简体中文撰写：

- 领域概念优先采用 `GLOSSARY.md` 中的规范中文术语，可按需保留代码标识符、专有名词与 API/类型名（如 `WorkThread`、`ApprovalRequest`、`SSE`、`HITL`、`ADR-0009`）。
- 工具指令注释保持原样（如 `# noqa`、`# type: ignore`、`# pyright: ignore`、`// eslint-disable`、`/// <reference>`）。
- 调整 Pydantic Schema 或 FastAPI 路由的 Docstring 后，同步运行 `backend/scripts/export_openapi.py` 与前端 `npm run api:generate` 保持 OpenAPI 契约零漂移。
