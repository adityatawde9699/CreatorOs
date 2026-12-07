from collections.abc import Sequence


def _cell(value: str | None) -> str:
    return " ".join((value or "").split()).replace("|", "\\|")


def to_markdown(rows: Sequence[Sequence[str | None]]) -> str:
    """Render a table as GitHub-flavoured Markdown; the first row is the header."""
    kept = [row for row in rows if any((c or "").strip() for c in row)]
    if not kept:
        return ""
    width = max(len(r) for r in kept)
    cells = [[_cell(c) for c in row] + [""] * (width - len(row)) for row in kept]
    lines = ["| " + " | ".join(cells[0]) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(r) + " |" for r in cells[1:]]
    return "\n".join(lines)
