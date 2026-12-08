# Roadmap: Autonomous AI Data Analyst

Status legend: **Implemented** = code exists. **Tested** = automated tests pass and
the behaviour was verified. **Pending** = not started.
Nothing is marked Tested unless it was actually run.

## Inherited infrastructure (from tag `v0.7-dev-assistant`)

| Component | Status |
|---|---|
| Config, secrets, LLM provider switch (Gemini / Claude / Ollama) | Tested |
| SQLite layer with repository pattern | Tested |
| LangGraph state, routing, bounded retries, fail-safe node wrapper, execution log | Tested |
| Structured LLM output with validation and bounded retry | Tested |
| Safe path and file handling | Tested |
| Docker sandbox: no network, read-only, resource limits, bounded output, nonce result channel | Tested |
| Approval record in the database | Implemented |

## Data Analyst phases

| Phase | Deliverable | Status |
|---|---|---|
| A1 | Safe dataset upload and deterministic profiling | Tested (259 tests passing, real container verified) |
| A2 | Analysis sandbox (A2.0 cleanup, A2.1 approved code execution) | Tested (193 tests passing, real containers verified) |
| A3 | Result ledger and provenance (every number traceable to executed code) | Pending |
| A4 | Planner and dynamic analysis loop (plan, act, inspect, re-plan, with budgets) | Pending |
| A5 | Data Quality agent | Pending |
| A6 | Validation agent (independent recomputation, numbers-in-ledger check) | Pending |
| A7 | Visualization agent | Pending |
| A8 | Insight and Report agent grounded in the ledger | Pending |
| A9 | FastAPI, Streamlit UI, interactive approvals | Pending |
| A10 | Evaluation suite with planted-truth datasets, README, diagrams, interview notes | Pending |

## Housekeeping

- Software-development-specific code was removed from this branch (agents, schemas, pytest
  sandbox, dev workflow graph). It remains available in tag `v0.7-dev-assistant` and on `main`.
- Temporarily lost with it: the container isolation tests (network, read-only filesystem,
  non-root, timeout, memory). They will be re-created against the analysis sandbox in A2.1.
- Old dev-oriented database tables remain until A3 redesigns persistence.
  
## Known issues and history

- Tag `v0.7-dev-assistant` was re-created on commit `8bb9219` after a clean-checkout check
  found a test that depended on a local `.env`. Verified afterwards: 164 passed, 0 skipped
  in a clean checkout with Docker running.
- Tests are hermetic: every test runs with fixed settings and an in-memory database,
  regardless of the developer's `.env`.