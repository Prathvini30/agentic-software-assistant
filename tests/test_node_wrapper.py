from datetime import datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.database import repository as repo
from app.database.db import init_db, make_engine, session_scope
from app.database.models import AgentRun, AgentStatus
from app.workflow.node_wrapper import instrument


@pytest.fixture
def factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def _project_id(factory):
    with session_scope(factory) as session:
        return repo.create_project(session, "Demo", "python", "Analyse sales").id


def test_success_is_logged(factory):
    pid = _project_id(factory)
    node = instrument("analyst", lambda state: {"value": 1, "log": ["done"]}, factory)
    assert node({"project_id": pid}) == {"value": 1, "log": ["done"]}
    with factory() as session:
        run = session.scalars(select(AgentRun)).one()
        assert (run.agent_name, run.status) == ("analyst", AgentStatus.SUCCESS)
        assert run.output_json == {"value": 1, "log": ["done"]}
        assert run.error is None and run.ended_at is not None


def test_exception_becomes_error_state_and_failed_run(factory):
    pid = _project_id(factory)

    def boom(state):
        raise RuntimeError("boom")

    update = instrument("analyst", boom, factory)({"project_id": pid})
    assert update["error"] == "analyst: boom"
    assert "FAILED" in update["log"][0]
    with factory() as session:
        run = session.scalars(select(AgentRun)).one()
        assert run.status == AgentStatus.FAILED
        assert run.error == "boom" and run.output_json is None


def test_non_json_values_are_stored_as_text(factory):
    pid = _project_id(factory)
    node = instrument("analyst", lambda state: {"when": datetime(2024, 1, 1)}, factory)
    node({"project_id": pid})
    with factory() as session:
        run = session.scalars(select(AgentRun)).one()
        assert run.output_json["when"].startswith("2024-01-01")


def test_works_without_a_database():
    assert instrument("x", lambda state: {"a": 1})({"project_id": 1}) == {"a": 1}


def test_none_result_becomes_empty_update():
    assert instrument("x", lambda state: None)({"project_id": 1}) == {}