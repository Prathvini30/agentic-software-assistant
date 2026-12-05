"""Which agents are real (LLM-powered or sandbox-backed) so far. The rest are still fake."""
from app.agents.code_generation_agent import generate_code
from app.agents.code_review_agent import review_code
from app.agents.orchestrator import plan_project
from app.agents.requirement_agent import analyze_requirements
from app.agents.test_generation_agent import generate_tests
from app.agents.testing_agent import run_tests

REAL_NODES = {
    "analyze_requirements": analyze_requirements,
    "plan_project": plan_project,
    "generate_code": generate_code,
    "review_code": review_code,
    "generate_tests": generate_tests,
    "run_tests": run_tests,
}