"""Wraps every node with two protections:

1. FAIL SAFELY: if an agent raises an exception, the workflow does not crash.
   The error is stored in the state and routing jumps to the report.
2. EXECUTION LOG: if a session factory is given, each run is saved to the
   agent_runs table (start, end, status, output, error).
"""
import json
import logging

from app.database import repository as repo
from app.database.db import session_scope
from app.database.models import AgentRun

logger = logging.getLogger(__name__)


def _jsonable(data: dict) -> dict:
    return json.loads(json.dumps(data, default=str))


def instrument(name: str, fn, session_factory=None):
    def wrapper(state: dict) -> dict:
        run_id = None
        if session_factory is not None:
            with session_scope(session_factory) as session:
                run = repo.start_agent_run(
                    session,
                    state["project_id"],
                    name,
                    input_data={"state_keys": sorted(state.keys())},
                    attempt_no=state.get("fix_attempts", 0),
                )
                run_id = run.id

        error = None
        try:
            update = fn(state) or {}
        except Exception as exc:  # noqa: BLE001 - we want to catch everything here
            logger.exception("Agent %s failed", name)
            error = str(exc)
            update = {
                "error": f"{name}: {exc}",
                "log": [f"[{name}] FAILED: {exc}"],
            }

        if session_factory is not None:
            with session_scope(session_factory) as session:
                run = session.get(AgentRun, run_id)
                repo.finish_agent_run(
                    session,
                    run,
                    output_data=None if error else _jsonable(update),
                    error=error,
                )
        return update

    wrapper.__name__ = f"instrumented_{name}"
    return wrapper