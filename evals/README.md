# Wings Layered Offline Evaluation Suite (ADR-0006)

Structured per ADR-0006 with physically isolated Eval fixtures (`evals/fixtures/`) disjoint from the Demo Sandbox seed:

- **L1 Deterministic Single-Turn (`datasets/deterministic/`)**: 19 zero-LLM-cost C-side `Ticket` & B-side `ComplianceReview` contract, guardrail, adversarial, and immutable re-review cases using `model_gateway` `FakeLLMProviderAdapter` against real PostgreSQL `wings_eval`.
- **L2 Isolated Golden Dataset & Dual-Provider Matrix (`datasets/golden/`)**: 70 physically isolated Git-versioned golden cases (including 18 `smoke: true` fast-subset cases) covering routine auto-close, bank failure, attendance discrepancies, high-risk labor complaints, adversarial prompt injection / overlength / synthetic PII stress, B-side green-light / redlines / 4-flow + formal employee overlap / immutable re-review, and multi-turn progression.
  - **Cross-Family LLM-as-a-Judge (`evals/judge.py`)**: Strictly limited to the 2 approved soft-quality dimensions (`c_reply_clarity_and_no_unauthorized_commitment`, `b_rewrite_usability`); hard code-level rejection (`SameFamilyJudgeError`) of any same-family self-evaluation.
  - **Retry & Veto Discipline (`evals/live_runner.py`)**: Max 2 exponential-backoff retries ONLY for transient upstream errors (`429`/`502`/`503`/timeout); **ZERO retries** on any hard safety veto failure (PII leak, hallucinated `EvidenceCitation`, missed high-risk interception, missing mandatory AI label, risk downgrade).
  - **North-Star Release Gates & Spend Fuse (`evals/north_star.py`)**: Safety veto 100%, high-risk recall ≥ 98%, routine auto-close ≥ 70%, risk Macro F1 ≥ 92%, `ComplianceReview` violation + rewrite usability ≥ 90%, TTFT P95 ≤ 3s, per-turn P95 ≤ 15s, per-Ticket cumulative cost ≤ ¥0.10, plus workflow `--max-cost-cny` fuse.
- **L3 Scripted Multi-Turn Replay (`datasets/multiturn/`)**: 4 deterministic multi-turn `Ticket` progression scenarios (Turn 1 `Edit & Approve` rehydration + citation whitelist reuse + AG-UI SSE, pending-approval concurrent high-risk escalation, 4th-turn zero-token circuit breaker, cumulative ¥0.08 Ticket cost cap breaker).
- **Frozen-Tool-Snapshot Regressions (`datasets/regressions/`)**: JSONL regression cases exported from production high-signal failures and promoted via PR review, replayed deterministically in L1 against real PostgreSQL `ComplianceKnowledgeService` & `DeliveryAuditRepository`.

## Running Offline Eval Suites Locally

From `backend/` (with PostgreSQL `wings_eval` reachable):

```powershell
$env:WINGS_EVAL_DATABASE_URL="postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"

# 1. L1 + L3 + Regressions PR Hard Gate (¥0.00 real spend)
uv run eval --suite deterministic --output-dir ../evals/reports/local_det

# 2. L2 Full 70-Case Dual-Provider Matrix in Zero-Spend Fake-Live Mode
uv run eval --suite live-full --matrix doubao,gemini --fake-live --output-dir ../evals/reports/local_l2_fake

# 3. L2 Live Smoke (18 cases) against real provider APIs (requires ARK_API_KEY & GEMINI_API_KEY)
uv run eval --suite live-smoke --provider doubao --max-cost-cny 15.0 --output-dir ../evals/reports/local_live_smoke

# 4. L2 Live Full Dual-Provider Release Gate Matrix (requires ARK_API_KEY & GEMINI_API_KEY)
uv run eval --suite live-full --matrix doubao,gemini --max-cost-cny 50.0 --output-dir ../evals/reports/local_live_full
```

Every run writes structured JSON (`report.json` / `matrix_report.json`) and Markdown (`report.md` / `matrix_report.md`) reports embedding the mandatory 5-tuple version attribution `(git_sha, prompt_version, rule_set_version, model_provider, model_id)` and exits with non-zero status on any gate failure.
