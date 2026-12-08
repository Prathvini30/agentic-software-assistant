"""Host-side static check of analysis code. Defense in depth, NOT a security boundary:
the container is the boundary. This catches mistakes early and gives clear feedback."""
import ast

from app.analysis import policy

MAX_ISSUES = 20


def check_analysis_code(code: str) -> list[str]:
    """Return a list of problems (empty list = the code may run)."""
    if not isinstance(code, str) or not code.strip():
        return ["The analysis code is empty."]
    if len(code) > policy.MAX_CODE_CHARS:
        return [f"The analysis code is longer than {policy.MAX_CODE_CHARS} characters."]
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"line {exc.lineno}: syntax error: {exc.msg}"]
    except ValueError:
        return ["The code contains invalid characters."]

    allowed = ", ".join(sorted(policy.ALLOWED_IMPORTS))
    found: set[tuple[int, str]] = set()
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top not in policy.ALLOWED_IMPORTS:
                    found.add((line, f"import of '{top}' is not allowed (allowed: {allowed})"))
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            if node.level:
                found.add((line, "relative imports are not allowed"))
            elif top not in policy.ALLOWED_IMPORTS:
                found.add((line, f"import from '{top}' is not allowed (allowed: {allowed})"))
            if any(alias.name == "*" for alias in node.names):
                found.add((line, "star imports are not allowed"))
        elif isinstance(node, ast.Name):
            if node.id in policy.BLOCKED_NAMES:
                found.add((line, f"use of '{node.id}' is not allowed"))
            elif node.id.startswith("__") and node.id != "__name__":
                found.add((line, f"use of '{node.id}' is not allowed"))
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                found.add((line, f"access to '{node.attr}' is not allowed"))
            elif node.attr in policy.BLOCKED_ATTRS:
                found.add(
                    (line, f"'.{node.attr}' is not allowed: read data with load_dataset() and "
                           "report results with emit_value / emit_table / emit_chart")
                )
    return [f"line {line}: {text}" for line, text in sorted(found)][:MAX_ISSUES]