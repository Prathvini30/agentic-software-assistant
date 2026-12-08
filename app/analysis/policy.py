"""Single source of truth for what analysis code may do and how much output it may produce.

Standard library only. Imported by the host-side checker (app.analysis.safety) and, copied
into the sandbox image, by the in-container runner (child.py).
"""

ALLOWED_IMPORTS = frozenset(
    {
        "pandas", "numpy", "matplotlib",
        "math", "statistics", "datetime", "re", "collections", "itertools",
        "functools", "decimal", "fractions", "string", "textwrap", "calendar",
        "typing", "dataclasses",
    }
)

# Names the analysis code may not use at all (static check) or may not have (runtime).
BLOCKED_NAMES = frozenset(
    {
        "open", "eval", "exec", "compile", "__import__", "input", "breakpoint",
        "exit", "quit", "help", "getattr", "setattr", "delattr",
        "globals", "locals", "vars",
    }
)
BLOCKED_BUILTINS = (BLOCKED_NAMES - {"__import__"}) | {"copyright", "credits", "license"}

# Attribute names that read or write files, or run commands. Output may only leave through
# emit_value / emit_table / emit_chart.
BLOCKED_ATTRS = frozenset(
    {
        "read_csv", "read_excel", "read_json", "read_parquet", "read_pickle", "read_sql",
        "read_sql_query", "read_sql_table", "read_html", "read_xml", "read_feather",
        "read_hdf", "read_table", "read_fwf", "read_clipboard", "read_orc", "read_sas",
        "read_spss", "read_stata",
        "to_csv", "to_excel", "to_pickle", "to_parquet", "to_sql", "to_hdf", "to_feather",
        "to_clipboard", "to_orc", "to_stata", "to_xml", "to_html", "to_latex",
        "to_markdown", "to_json",
        "savefig", "save", "load", "loadtxt", "savetxt", "genfromtxt", "fromfile",
        "tofile", "memmap", "savez", "savez_compressed", "fromregex",
        "open", "popen", "system",
    }
)

# Output and size limits (enforced inside the container and again on the host).
MAX_CODE_CHARS = 20_000
MAX_VALUES = 200
MAX_TABLES = 20
MAX_CHARTS = 4
MAX_TABLE_ROWS = 50
MAX_TABLE_COLS = 20
MAX_STRING_CHARS = 1000
MAX_CHART_BYTES = 600_000
MAX_STREAM_CHARS = 20_000