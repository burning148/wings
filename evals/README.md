# Wings Layered Evaluation Suite

Structured per ADR-0006:
- L1: Deterministic contract & guardrail regression tests (zero LLM cost, PR hard gate).
- L2: Live dual-provider (Doubao Ark + Google Gemini) smoke & golden matrix with cross-family judge.
- L3: Scripted multi-turn follow-up replay.
- `datasets/regressions/`: Reviewed regression cases promoted from high-signal online failures.
