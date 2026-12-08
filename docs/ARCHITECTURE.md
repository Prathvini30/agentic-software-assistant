# Architecture (target design)

## Principles

1. **Guardrailed autonomy.** The LLM chooses the next analytical action from a bounded
   set (profile, run code, inspect, chart, validate, finish). Code enforces step and
   call budgets, safety rules and termination.
2. **Numbers are computed, never generated.** Every figure comes from code executed in
   the sandbox and is stored in a result ledger with provenance. Reports may cite only
   ledger entries, and a deterministic check flags any number not found in the ledger.
3. **Untrusted by default.** Datasets and LLM-generated code run only inside the Docker
   sandbox: no network, read-only data, resource and time limits.
4. **Privacy.** The LLM sees schemas, statistics and small samples, not whole datasets.
   Free-tier LLM providers may use prompts to improve their products, so confidential
   data should not be used on free tiers.
5. **Evidence over eloquence.** Findings are validated (independent recomputation and
   sanity checks) before they appear in a report.

## Components (planned)

Upload and validation -> Profiling -> Planner -> Analysis loop (Analyst + Python/SQL
execution) -> Data Quality -> Validation -> Visualization -> Insight and Report.
All coordinated by a LangGraph workflow with shared state and persisted execution logs.

Detailed diagrams will be added as each phase is implemented and tested.

- CSV row widths are checked before pandas reads the file: a data row with more fields than the
  header is rejected (`ragged_rows`), because pandas would silently shift its columns. Rows with
  fewer fields are accepted and reported as a warning. Found by a test during A1 verification.

  
## Reusable infrastructure kept from the dev assistant

LLM provider switch, validated configuration, structured output with bounded retry
(`agents/base.py`), the SQLite layer, the fail-safe node wrapper with execution logging, and the
Docker sandbox primitives in `sandbox/common.py` (limits, bounded output capture, forced cleanup).


## Analysis sandbox (A2.1)

Analysis code runs only with explicit approval, after a static check (allowed imports; no
file, process or reflection access). It runs in the `agentic-analyst:1` container: dataset and code
mounted read-only, no network, read-only root, non-root, no capabilities, 512 MB, 1 CPU,
64 processes, time limit. `harness.py` (parent) reads a nonce from STDIN and runs `child.py` as a
separate process with restricted builtins and an import allowlist; results leave only through
`emit_value` / `emit_table` / `emit_chart`, and the host validates them with Pydantic.

Limits, stated honestly:
- The static check and restricted builtins are defense in depth, not a security boundary. The
  container is the boundary.
- The sandbox proves a number was emitted by executed code, not that it was computed from the data.
  The Validation Agent (A6) recomputes independently.
- Approval is a required flag for now; persisting approvals comes with A4.