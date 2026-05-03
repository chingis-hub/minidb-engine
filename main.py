"""
main.py — Entry point and REPL loop.

Wires together db.parser and db.executor, then runs an interactive loop
that accepts SQL-like commands from stdin.

Usage:
    python main.py

Exit with 'exit', 'quit', or Ctrl-C / Ctrl-D (EOF).
"""

from db import parser, executor
from db.parser import ParseError
from db.executor import ExecutionError


def _format_table(rows: list[dict]) -> str:
    """Render a list of row dicts as a plain-text table with column headers.

    Returns "(no results)" when the list is empty.
    """
    if not rows:
        return "(no results)"

    headers = list(rows[0].keys())
    col_widths = {h: len(h) for h in headers}
    for row in rows:
        for h in headers:
            col_widths[h] = max(col_widths[h], len(str(row.get(h, ""))))

    def fmt_row(values: list[str]) -> str:
        return "  ".join(v.ljust(col_widths[h]) for h, v in zip(headers, values))

    separator = "  ".join("-" * col_widths[h] for h in headers)
    lines = [fmt_row(headers), separator]
    for row in rows:
        lines.append(fmt_row([str(row.get(h, "")) for h in headers]))

    return "\n".join(lines)


def repl() -> None:
    """Run the read-eval-print loop until the user quits or sends EOF."""
    print("FileDB — type SQL commands, or 'exit' to quit.")
    print()

    while True:
        try:
            query = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye.")
            break

        if not query:
            continue

        if query.lower() in ("exit", "quit"):
            print("Bye.")
            break

        try:
            command = parser.parse(query)
            result = executor.execute(command)
            if isinstance(result, list):
                print(_format_table(result))
            else:
                print(result)
        except (ParseError, ExecutionError) as e:
            print(f"Error: {e}")

        print()


if __name__ == "__main__":
    repl()
