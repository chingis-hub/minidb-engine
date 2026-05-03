"""
executor.py — Command execution layer.

Receives a parsed command dict (from parser.py) and calls the appropriate
storage functions. Returns a string for write operations and a list of row
dicts for SELECT.

No SQL parsing and no direct file I/O happen here.
"""

from . import storage


class ExecutionError(Exception):
    """Raised when a command cannot be executed (e.g. unknown type, storage error)."""


def execute(command: dict) -> str | list[dict]:
    """Dispatch a parsed command dict to the correct handler.

    Args:
        command: Dict produced by parser.parse(), must contain a "type" key.

    Returns:
        SELECT → list of row dicts.
        All others → human-readable status string.

    Raises:
        ExecutionError: If the command type is unsupported or storage raises.
    """
    query_type = command.get("type", "").upper()

    if query_type == "CREATE":
        return _execute_create(command)
    if query_type == "INSERT":
        return _execute_insert(command)
    if query_type == "SELECT":
        return _execute_select(command)
    if query_type == "UPDATE":
        return _execute_update(command)
    if query_type == "DELETE":
        return _execute_delete(command)
    if query_type == "DROP":
        return _execute_drop(command)

    raise ExecutionError(f"Unsupported command type: {query_type!r}")


def _execute_create(command: dict) -> str:
    """Handle CREATE TABLE — delegates to storage.create_table().

    Args:
        command: {"type": "CREATE", "table": str,
                  "columns": [{"name": str, "type": str}, ...]}

    Returns:
        "Table '<name>' created with columns: col1 TYPE1, col2 TYPE2, ..."

    Raises:
        ExecutionError: If the table already exists or a type is invalid.
    """
    table = command["table"]
    columns = command["columns"]

    try:
        storage.create_table(table, columns)
    except ValueError as e:
        raise ExecutionError(str(e)) from e

    col_desc = ", ".join(f"{c['name']} {c['type']}" for c in columns)
    return f"Table '{table}' created with columns: {col_desc}."


def _execute_insert(command: dict) -> str:
    """Handle INSERT INTO — delegates to storage.insert_row().

    Args:
        command: {"type": "INSERT", "table": str, "values": [str, ...]}

    Returns:
        "Row inserted into '<name>': val1, val2, ..."

    Raises:
        ExecutionError: If the table does not exist or value count mismatches.
    """
    table = command["table"]
    values = command["values"]

    try:
        storage.insert_row(table, values)
    except ValueError as e:
        raise ExecutionError(str(e)) from e

    return f"Row inserted into '{table}': {', '.join(values)}."


def _execute_select(command: dict) -> list[dict]:
    """Handle SELECT — delegates to storage.select_rows().

    Args:
        command: {"type": "SELECT", "table": str,
                  "column": str | None, "where": dict | None}

    Returns:
        List of matching row dicts (may be empty).

    Raises:
        ExecutionError: If the table or a referenced column does not exist.
    """
    try:
        return storage.select_rows(
            table_name=command["table"],
            column=command["column"],
            where=command["where"],
        )
    except ValueError as e:
        raise ExecutionError(str(e)) from e


def _execute_update(command: dict) -> str:
    """Handle UPDATE — delegates to storage.update_rows().

    Args:
        command: {"type": "UPDATE", "table": str,
                  "set": {"column": str, "value": str},
                  "where": {"column": str, "value": str}}

    Returns:
        "<n> row(s) updated."
    """
    try:
        count = storage.update_rows(
            table_name=command["table"],
            set_=command["set"],
            where=command["where"],
        )
    except ValueError as e:
        raise ExecutionError(str(e)) from e

    return f"{count} row(s) updated."


def _execute_delete(command: dict) -> str:
    """Handle DELETE — delegates to storage.delete_rows().

    Args:
        command: {"type": "DELETE", "table": str,
                  "where": {"column": str, "value": str}}

    Returns:
        "<n> row(s) deleted."
    """
    try:
        count = storage.delete_rows(
            table_name=command["table"],
            where=command["where"],
        )
    except ValueError as e:
        raise ExecutionError(str(e)) from e

    return f"{count} row(s) deleted."


def _execute_drop(command: dict) -> str:
    """Handle DROP TABLE — delegates to storage.drop_table().

    Args:
        command: {"type": "DROP", "table": str}

    Returns:
        "Table '<name>' dropped."

    Raises:
        ExecutionError: If the table does not exist.
    """
    table = command["table"]
    try:
        storage.drop_table(table)
    except ValueError as e:
        raise ExecutionError(str(e)) from e
    return f"Table '{table}' dropped."
