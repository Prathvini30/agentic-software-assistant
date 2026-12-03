"""Deterministic safety and syntax checks on generated Python code.

These run BEFORE the LLM review. A "high" issue blocks the code from passing,
no matter what the LLM says.
"""
import ast

BANNED_MODULES = {
    "subprocess", "socket", "ctypes", "shutil", "multiprocessing", "urllib",
    "requests", "http", "ftplib", "smtplib", "telnetlib", "pickle", "marshal",
    "importlib", "webbrowser",
}
DANGEROUS_BUILTINS = {"eval", "exec", "compile", "__import__"}
DANGEROUS_OS_CALLS = {
    "system", "popen", "remove", "unlink", "rmdir", "removedirs", "rename",
    "replace", "kill", "fork", "putenv",
}
WRITE_MODE_CHARS = set("wax+")


def _issue(severity: str, file: str, description: str, suggestion: str) -> dict:
    return {
        "severity": severity,
        "file": file,
        "description": description,
        "suggestion": suggestion,
    }


def _open_mode(call: ast.Call) -> str | None:
    if len(call.args) >= 2 and isinstance(call.args[1], ast.Constant):
        value = call.args[1].value
        return value if isinstance(value, str) else None
    for keyword in call.keywords:
        if keyword.arg == "mode" and isinstance(keyword.value, ast.Constant):
            value = keyword.value.value
            return value if isinstance(value, str) else None
    return None


def check_source(path: str, source: str) -> list[dict]:
    try:
        tree = ast.parse(source, filename=path)
    except (SyntaxError, ValueError) as exc:
        line = getattr(exc, "lineno", None)
        where = f" on line {line}" if line else ""
        message = getattr(exc, "msg", str(exc))
        return [
            _issue("high", path, f"Syntax error{where}: {message}", "Fix the syntax error.")
        ]

    issues: list[dict] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in BANNED_MODULES:
                    issues.append(
                        _issue(
                            "high", path, f"Import of '{top}' is not allowed",
                            "Use only safe standard-library modules; no network, shell or process access.",
                        )
                    )
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            if node.level == 0 and top in BANNED_MODULES:
                issues.append(
                    _issue(
                        "high", path, f"Import from '{top}' is not allowed",
                        "Use only safe standard-library modules; no network, shell or process access.",
                    )
                )
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                if func.id in DANGEROUS_BUILTINS:
                    issues.append(
                        _issue(
                            "high", path, f"Call to '{func.id}()' is unsafe",
                            "Remove dynamic code execution.",
                        )
                    )
                elif func.id == "open":
                    mode = _open_mode(node)
                    if mode and WRITE_MODE_CHARS & set(mode):
                        issues.append(
                            _issue(
                                "medium", path, "Code writes to a file",
                                "Avoid file writes unless the requirement needs them.",
                            )
                        )
            elif isinstance(func, ast.Attribute):
                owner = func.value
                if isinstance(owner, ast.Name) and owner.id == "os":
                    if func.attr in DANGEROUS_OS_CALLS or func.attr.startswith(("exec", "spawn")):
                        issues.append(
                            _issue(
                                "high", path, f"Call to 'os.{func.attr}()' is unsafe",
                                "Do not run commands or modify the filesystem.",
                            )
                        )
                if func.attr in {"write_text", "write_bytes"}:
                    issues.append(
                        _issue(
                            "medium", path, "Code writes to a file",
                            "Avoid file writes unless the requirement needs them.",
                        )
                    )
    return issues


def check_files(files: dict[str, str]) -> list[dict]:
    issues: list[dict] = []
    for path in sorted(files):
        issues.extend(check_source(path, files[path]))
    return issues


def format_issue(issue: dict) -> str:
    return (
        f"[{issue['severity']}] {issue['file']}: {issue['description']}. "
        f"Suggestion: {issue['suggestion']}"
    )