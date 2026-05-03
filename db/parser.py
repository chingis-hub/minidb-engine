"""
parser.py — SQL-like query string parser.

Converts raw query strings into structured command dicts that executor.py
can act on. No I/O or business logic lives here.

Supported statements:
    CREATE TABLE <name> (col1 TYPE1, col2 TYPE2, ...)
    INSERT INTO  <name> VALUES (val1, 'val two', ...)
    SELECT */col FROM <name> [WHERE col = value]
    UPDATE <name> SET col = value WHERE col2 = value2
    DELETE FROM <name> WHERE col = value
    DROP TABLE <name>

String values may be enclosed in single quotes to include spaces:
    WHERE name = 'Alice Smith'
    SET label = 'new label'
    VALUES (1, 'Alice Smith', 3.14)
"""

import re


class ParseError(Exception):
    """Raised when a query string cannot be parsed into a known statement."""


# Matches a quoted string OR a non-whitespace, non-comma token.
# Group 1 is the content of a quoted string; group 2 is an unquoted token.
_VALUE_TOKEN = re.compile(r"'([^']*)'|([^,\s]+)")

# Capturing pattern for a single value in WHERE / SET clauses:
# either a single-quoted string  '...'  or a run of non-whitespace chars.
_VAL = r"('(?:[^']*)'|\S+)"


def _split_values(text: str) -> list[str]:
    """Split a comma-separated VALUES list, honouring single-quoted strings.

    Quotes are stripped from quoted tokens; commas and whitespace outside
    quotes are treated as separators and skipped.

    >>> _split_values("1, 'Alice Smith', 3.14")
    ['1', 'Alice Smith', '3.14']
    >>> _split_values("hello, world")
    ['hello', 'world']
    """
    return [
        m.group(1) if m.group(1) is not None else m.group(2)
        for m in _VALUE_TOKEN.finditer(text)
    ]


def _unquote(val: str) -> str:
    """Strip enclosing single quotes from a captured value token.

    >>> _unquote("'Alice Smith'")
    'Alice Smith'
    >>> _unquote("42")
    '42'
    """
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1]
    return val


def parse(query: str) -> dict:
    """Parse a raw query string and return a structured command dict.

    Args:
        query: A SQL-like query string.

    Returns:
        For CREATE: {"type": "CREATE", "table": str,
                     "columns": [{"name": str, "type": str}, ...]}
        For INSERT: {"type": "INSERT", "table": str, "values": [str, ...]}
        For SELECT: {"type": "SELECT", "table": str,
                     "column": str | None, "where": dict | None}
        For UPDATE: {"type": "UPDATE", "table": str,
                     "set": dict, "where": dict}
        For DELETE: {"type": "DELETE", "table": str, "where": dict}
        For DROP:   {"type": "DROP",   "table": str}

    Raises:
        ParseError: If the query is empty or the leading keyword is unknown.
    """
    query = query.strip()
    if not query:
        raise ParseError("Empty query.")

    keyword = query.split()[0].upper()

    if keyword == "CREATE":
        return _parse_create(query)
    if keyword == "INSERT":
        return _parse_insert(query)
    if keyword == "SELECT":
        return _parse_select(query)
    if keyword == "UPDATE":
        return _parse_update(query)
    if keyword == "DELETE":
        return _parse_delete(query)
    if keyword == "DROP":
        return _parse_drop(query)

    raise ParseError(f"Unsupported statement: {keyword!r}")


def _parse_create(query: str) -> dict:
    """Parse: CREATE TABLE <name> (col1 TYPE1, col2 TYPE2, ...)

    Returns:
        {"type": "CREATE", "table": str,
         "columns": [{"name": str, "type": str}, ...]}
    """
    match = re.match(
        r"CREATE\s+TABLE\s+(\w+)\s*\(([^)]+)\)",
        query,
        re.IGNORECASE,
    )
    if not match:
        raise ParseError(f"Invalid CREATE TABLE syntax: {query!r}")

    table = match.group(1)
    col_defs = []
    for part in match.group(2).split(","):
        tokens = part.strip().split()
        if len(tokens) != 2:
            raise ParseError(
                f"Expected 'name TYPE' in column definition, got {part.strip()!r}. "
                f"Example: CREATE TABLE t (id INT, name TEXT)"
            )
        col_defs.append({"name": tokens[0], "type": tokens[1].upper()})
    return {"type": "CREATE", "table": table, "columns": col_defs}


def _parse_insert(query: str) -> dict:
    """Parse: INSERT INTO <name> VALUES (val1, 'val two', ...)

    String values may be enclosed in single quotes to include spaces.

    Returns:
        {"type": "INSERT", "table": str, "values": [str, ...]}
    """
    # The content pattern allows quoted strings ('...') or plain chars,
    # but never an unquoted ')' so the closing paren is unambiguous.
    match = re.match(
        r"INSERT\s+INTO\s+(\w+)\s+VALUES\s*\(((?:'[^']*'|[^)'])*)\)",
        query,
        re.IGNORECASE,
    )
    if not match:
        raise ParseError(f"Invalid INSERT INTO syntax: {query!r}")

    table = match.group(1)
    values = _split_values(match.group(2))
    return {"type": "INSERT", "table": table, "values": values}


def _parse_select(query: str) -> dict:
    """Parse: SELECT */col FROM <name> [WHERE col = value]

    The WHERE value may be a single-quoted string for values containing spaces.

    Returns:
        {"type": "SELECT", "table": str, "column": str | None, "where": dict | None}
    """
    pattern = re.compile(
        rf"SELECT\s+(\*|\w+)\s+FROM\s+(\w+)"
        rf"(?:\s+WHERE\s+(\w+)\s*=\s*{_VAL})?",
        re.IGNORECASE,
    )
    match = pattern.fullmatch(query.strip())
    if not match:
        raise ParseError(f"Invalid SELECT syntax: {query!r}")

    col_token, table, where_col, where_val = match.groups()

    column = None if col_token == "*" else col_token

    where = None
    if where_col is not None:
        where = {"column": where_col, "value": _unquote(where_val)}

    return {"type": "SELECT", "table": table, "column": column, "where": where}


def _parse_update(query: str) -> dict:
    """Parse: UPDATE <name> SET col = value WHERE col2 = value2

    Both the SET value and the WHERE value may be single-quoted strings.

    Returns:
        {"type": "UPDATE", "table": str,
         "set":   {"column": str, "value": str},
         "where": {"column": str, "value": str}}
    """
    match = re.fullmatch(
        rf"UPDATE\s+(\w+)\s+SET\s+(\w+)\s*=\s*{_VAL}\s+WHERE\s+(\w+)\s*=\s*{_VAL}",
        query.strip(),
        re.IGNORECASE,
    )
    if not match:
        raise ParseError(f"Invalid UPDATE syntax: {query!r}")

    table, set_col, set_val, where_col, where_val = match.groups()
    return {
        "type": "UPDATE",
        "table": table,
        "set":   {"column": set_col,   "value": _unquote(set_val)},
        "where": {"column": where_col, "value": _unquote(where_val)},
    }


def _parse_delete(query: str) -> dict:
    """Parse: DELETE FROM <name> WHERE col = value

    The WHERE value may be a single-quoted string.

    Returns:
        {"type": "DELETE", "table": str,
         "where": {"column": str, "value": str}}
    """
    match = re.fullmatch(
        rf"DELETE\s+FROM\s+(\w+)\s+WHERE\s+(\w+)\s*=\s*{_VAL}",
        query.strip(),
        re.IGNORECASE,
    )
    if not match:
        raise ParseError(f"Invalid DELETE syntax: {query!r}")

    table, where_col, where_val = match.groups()
    return {
        "type": "DELETE",
        "table": table,
        "where": {"column": where_col, "value": _unquote(where_val)},
    }


def _parse_drop(query: str) -> dict:
    """Parse: DROP TABLE <name>

    Returns:
        {"type": "DROP", "table": str}
    """
    match = re.match(r"DROP\s+TABLE\s+(\w+)\s*$", query, re.IGNORECASE)
    if not match:
        raise ParseError(f"Invalid DROP TABLE syntax: {query!r}")
    return {"type": "DROP", "table": match.group(1)}
