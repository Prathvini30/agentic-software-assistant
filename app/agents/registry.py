"""Which agents are real (LLM-powered) so far. The rest are still fake."""
from app.agents.orchestrator import plan_project
from app.agents.requirement_agent import analyze_requirements

REAL_NODES = {
    "analyze_requirements": analyze_requirements,
    "plan_project": plan_project,
}