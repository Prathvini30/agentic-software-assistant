"""Deterministic checks on generated pytest files (nothing is executed)."""
import ast
import sys

from app.tools.static_checks import check_files, format_issue

STDLIB = set(sys.stdlib_module_names)
ALLOWED_EXTRA = {"pytest"}


def module_name(path: str) -> str:
    """'pkg/util.py' -> 'pkg' (the top-level importable name)."""
    return path.split("/")[0].removesuffix(".py")


def defined_test_names(source: str) -> set[str]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set()
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    }


def _has_real_assertion(func: ast.AST) -> bool:
    for node in ast.walk(func):
        if isinstance(node, ast.Assert):
            test = node.test
            if isinstance(test, ast.Constant) and test.value:
                continue  # "assert True" proves nothing
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "raises" or node.func.attr.startswith("assert"):
                return True
    return False


def check_test_files(files: dict[str, str], source_paths: list[str]) -> list[str]:
    """Return a list of problems. An empty list means the files look acceptable."""
    allowed = STDLIB | ALLOWED_EXTRA | {module_name(p) for p in source_paths}
    problems: list[str] = []
    parsed_ok: dict[str, str] = {}

    for path in sorted(files):
        try:
            tree = ast.parse(files[path], filename=path)
        except (SyntaxError, ValueError) as exc:
            line = getattr(exc, "lineno", None)
            where = f" on line {line}" if line else ""
            problems.append(f"{path}: syntax error{where}: {getattr(exc, 'msg', exc)}")
            continue
        parsed_ok[path] = files[path]

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top not in allowed:
                        problems.append(
                            f"{path}: imports '{top}', which is not the standard "
                            "library, pytest or a project module"
                        )
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    problems.append(f"{path}: relative imports are not allowed")
                else:
                    top = (node.module or "").split(".")[0]
                    if top not in allowed:
                        problems.append(
                            f"{path}: imports from '{top}', which is not the standard "
                            "library, pytest or a project module"
                        )

        tests = [
            n
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name.startswith("test_")
        ]
        if not tests:
            problems.append(f"{path}: contains no test functions")
        for func in tests:
            if not _has_real_assertion(func):
                problems.append(f"{path}: {func.name} has no real assertion")

    for issue in check_files(parsed_ok):
        if issue["severity"] == "high":
            problems.append(format_issue(issue))
    return problems