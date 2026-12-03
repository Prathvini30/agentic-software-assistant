"""Builds the LangGraph workflow.

    START -> analyze_requirements -> plan_project -> generate_code -> review_code
    review_code  --pass (first time)--> generate_tests -> run_tests
    review_code  --pass (after fix)---> run_tests
    review_code  --fail---------------> generate_code   (until the limit)
    run_tests    --pass---------------> report
    run_tests    --fail---------------> debug -> review_code   (until the limit)
    any step     --error--------------> report
    report -> END
"""
from langgraph.graph import END, START, StateGraph

from app.workflow.fake_agents import FAKE_NODES
from app.workflow.node_wrapper import instrument
from app.workflow.routing import (
    guard,
    route_after_review,
    route_after_testing,
)
from app.workflow.state import WorkflowState


def _targets(*names: str) -> dict[str, str]:
    return {name: name for name in names}


def build_graph(nodes: dict | None = None, session_factory=None):
    """Compile the workflow.

    nodes:           override any agent (e.g. swap a fake one for a real one).
    session_factory: if given, every agent run is logged to the database.
    """
    implementations = {**FAKE_NODES, **(nodes or {})}

    builder = StateGraph(WorkflowState)
    for name, fn in implementations.items():
        builder.add_node(name, instrument(name, fn, session_factory))

    builder.add_edge(START, "analyze_requirements")

    # Simple steps: continue, or jump to the report if an error happened.
    for source, target in [
        ("analyze_requirements", "plan_project"),
        ("plan_project", "generate_code"),
        ("generate_code", "review_code"),
        ("generate_tests", "run_tests"),
        ("debug", "review_code"),
    ]:
        builder.add_conditional_edges(source, guard(target), _targets(target, "report"))

    # Decision points.
    builder.add_conditional_edges(
        "review_code",
        route_after_review,
        _targets("generate_code", "generate_tests", "run_tests", "report"),
    )
    builder.add_conditional_edges(
        "run_tests",
        route_after_testing,
        _targets("debug", "report"),
    )

    builder.add_edge("report", END)
    return builder.compile()