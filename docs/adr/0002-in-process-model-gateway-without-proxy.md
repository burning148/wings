---
status: accepted
---

# 应用内原生协议多模型库 + 极薄 ModelGateway 切缝（不引入独立代理网关）

面对 OpenAI、Anthropic Claude、Google Gemini、字节豆包（火山方舟 Ark）与 DeepSeek 五大目标提供商，一期不部署 LiteLLM Proxy / One-API / New-API 等独立代理网关，也不采用“纯 OpenAI-compatible 协议一刀切”，而是在应用进程内基于原生协议多模型集成库（Gemini 走原生 `langchain-google-genai`，豆包 Ark 走 `langchain-openai` 自定义端点）外包极薄的 `model_gateway` 深模块。业务代码禁止直指具体模型名，仅按 `fast` / `standard` / `reasoning` 三档能力路由调用；一期实际激活豆包 + Gemini 双厂商主备池，其余三家保留外置配置槽位。

## Considered Options

- **独立多模型代理网关（LiteLLM Proxy / One-API / New-API）**：额外引入代理服务及配套 Redis/PostgreSQL 运维与供应链安全维护面，且跨协议翻译易丢失 Claude Caching/Thinking 与 Gemini `thought_signature`；仅在未来多团队虚拟 Key 分账或分布式 TPM 限流时再考虑引入。
- **纯 OpenAI-compatible 统一接入五家**：Anthropic OpenAI 兼容层仅用于测试且忽略严格结构化输出与 Prompt Caching，Gemini OpenAI 兼容端点在多轮工具调用中易丢失加密 `thought_signature` 导致 `400` 拒单，生产不可用。
- **纯自研三套官方 SDK 封装**：需手写并长期维护流式工具拼装、思考块保真与 JSON Schema 规范化器，对单人项目属于非差异化样板负担。

## Consequences

- `model_gateway` 成为多模型容错与成本控制的唯一局部性（Locality）收口点：统一承载跨厂商自动 Fallback、切换前剥离源厂商加密思考签名（防止目标厂商 `400` 拒单）、豆包 `reasoning_content` 与 `stream_usage=True` 补齐、结构化输出三级降级、以及对齐单 `Ticket` ≤ ¥0.10 红线的步数与费用硬熔断。
- 一期可仅凭豆包与 Gemini 两家 API 完整跑通三档路由与跨厂商主备演练；后续补齐 OpenAI / Claude / DeepSeek API Key 时仅需调整配置，业务层零改动。

> **演进注记**：单轮/单 `Ticket` 细粒度费用硬熔断红线已由 [ADR-0017](./0017-rbac-data-scope-permission-system-provider-resilience-and-coarse-budget.md) 正式取消，改为「防死循环步数上限 + 可开关全局粗粒度日/月总预算安全阀 + 后台纯记账（含 `Embedding`）」；同时在 `ModelGateway` 补齐供应商健康熔断器（`Closed → Open → Half-Open`）。
