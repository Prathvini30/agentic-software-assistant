"""Small helpers for building prompts safely."""


def files_block(files: dict[str, str]) -> str:
    """Render files as tagged text. The closing tag is stripped from content."""
    chunks = []
    for path in sorted(files):
        body = files[path].replace("</file>", "")
        chunks.append(f'<file path="{path}">\n{body}\n</file>')
    return "\n".join(chunks)