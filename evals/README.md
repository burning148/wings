# Wings Layered Offline Evaluation Suite (ADR-0006)

Structured per ADR-0006 with physically isolated Eval fixtures (`evals/fixtures/`) disjoint from the Demo Sandbox seed:

- **L1 Deterministic Single-Turn (`datasets/deterministic/`)**: 19 zero-LLM-cost C-side `Ticket` & B-side `ComplianceReview` contract, guardrail, adversarial, and immutable re-review cases using `model_gateway` `FakeLLMProviderAdapter` against real PostgreSQL `wings_eval`.
- **L3 Scripted Multi-Turn Replay (`datasets/multiturn/`)**: 4 deterministic multi-turn `Ticket` progression scenarios (Turn 1 `Edit & Approve` rehydration + citation whitelist reuse + AG-UI SSE, pending-approval concurrent high-risk escalation, 4th-turn zero-token circuit breaker, cumulative ¥0.08 Ticket cost cap breaker).
- **Frozen-Tool-Snapshot Regressions (`datasets/regressions/`)**: JSONL regression cases exported from production high-signal failures and promoted via PR review, replayed deterministically in L1 against real PostgreSQL `ComplianceKnowledgeService` & `DeliveryAuditRepository`.
- **L2 Live Dual-Provider Matrix**: Reserved for Ticket #26 (Doubao Ark + Google Gemini smoke & golden datasets with cross-family LLM-as-a-Judge).

## Running the PR Hard Gate Locally

From `backend/` (with PostgreSQL `wings_eval` reachable):

```powershell
$env:WINGS_EVAL_DATABASE_URL="postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
uv run eval --suite deterministic --output-dir ../evals/reports/local
```

Every run writes `report.json` and `report.md` containing the mandatory 5-tuple version attribution `(git_sha, prompt_version, rule_set_version, model_provider, model_id)` and exits with non-zero status on any hard-gate failure.
