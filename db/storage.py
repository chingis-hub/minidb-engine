"""
storage.py — Storage engine for the file-based DBMS.

Layout on disk:
    data/catalog.json         — table schemas (column names + types)
    data/<table_name>.db      — binary heap file (slotted pages) per table

The public API (create_table, insert_row, select_rows, update_rows,
delete_rows) is unchanged from Step 1 so executor.py requires no edits.
"""

import json
import os

from .page import PageFile, SlottedPage, PageFullError, encode_tuple, decode_tuple

CATALOG_PATH = "data/catalog.json"
TABLE_DIR = "data"

VALID_TYPES = frozenset(("INT", "FLOAT", "TEXT"))


# ---------------------------------------------------------------------------
# Type handling
# ---------------------------------------------------------------------------

def validate_and_cast(value, col_type: str) -> int | float | str:
    """Cast value to the Python type matching col_type.

    Args:
        value:    Input value (typically a str from the parser, but accepts
                  already-typed values too).
        col_type: One of "INT", "FLOAT", "TEXT" (case-sensitive).

    Returns:
        int for INT, float for FLOAT, str for TEXT.

    Raises:
        ValueError: If the value cannot be cast or col_type is unknown.
    """
    if col_type == "INT":
        try:
            return int(value)
        except (ValueError, TypeError):
            raise ValueError(f"Cannot cast {value!r} to INT.")
    if col_type == "FLOAT":
        try:
            return float(value)
        except (ValueError, TypeError):
            raise ValueError(f"Cannot cast {value!r} to FLOAT.")
    if col_type == "TEXT":
        return str(value)
    raise ValueError(
        f"Unknown column type: {col_type!r}. "
        f"Valid types: {', '.join(sorted(VALID_TYPES))}."
    )


def _col_type_map(columns: list[dict]) -> dict[str, str]:
    return {col["name"]: col["type"] for col in columns}


# ---------------------------------------------------------------------------
# Catalog I/O
# ---------------------------------------------------------------------------

def _load_catalog() -> dict:
    if not os.path.exists(CATALOG_PATH):
        return {"tables": {}}
    with open(CATALOG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_catalog(catalog: dict) -> None:
    dirpath = os.path.dirname(CATALOG_PATH)
    if dirpath:
        os.makedirs(dirpath, exist_ok=True)
    with open(CATALOG_PATH, "w", encoding="utf-8") as f:
        json.dump(catalog, f, indent=2)


def load_catalog() -> dict:
    """Return the full catalog dict (table schemas, no row data)."""
    return _load_catalog()


def _table_path(table_name: str) -> str:
    return os.path.join(TABLE_DIR, f"{table_name}.db")


# ---------------------------------------------------------------------------
# Heap-file helpers
# ---------------------------------------------------------------------------

def _append_to_heap(pf: PageFile, encoded: bytes) -> None:
    """Insert encoded tuple bytes into the heap, allocating a new page if needed."""
    if pf.page_count() > 0:
        page_id = pf.page_count() - 1
        page = SlottedPage(data=pf.read_page(page_id))
        try:
            page.insert_tuple(encoded)
            pf.write_page(page_id, page.get_data())
            return
        except PageFullError:
            pass
    # Last page full or file empty — allocate a fresh page.
    page_id = pf.append_page()
    page = SlottedPage(page_id=page_id)
    page.insert_tuple(encoded)
    pf.write_page(page_id, page.get_data())


# ---------------------------------------------------------------------------
# Table operations
# ---------------------------------------------------------------------------

def create_table(name: str, columns: list[dict]) -> None:
    """Create a new empty table with the given typed column definitions.

    Args:
        name:    Table name. Must be unique — raises ValueError if it already exists.
        columns: Ordered list of {"name": str, "type": str} dicts. Must not be empty.
                 Each type must be one of INT, FLOAT, TEXT.

    Raises:
        ValueError: If the table already exists, columns list is empty, or any
                    column type is unknown.
    """
    if not columns:
        raise ValueError("Cannot create a table with no columns.")

    for col in columns:
        if col["type"] not in VALID_TYPES:
            raise ValueError(
                f"Unknown column type {col['type']!r}. "
                f"Valid types: {', '.join(sorted(VALID_TYPES))}."
            )

    catalog = _load_catalog()

    if name in catalog["tables"]:
        raise ValueError(f"Table '{name}' already exists.")

    catalog["tables"][name] = {"columns": columns}
    _save_catalog(catalog)

    # Create the empty heap file.
    PageFile(_table_path(name))


def insert_row(table_name: str, row: list) -> None:
    """Append a row to an existing table.

    Values are matched to columns by position and cast to the declared column type.

    Args:
        table_name: Target table name.
        row:        Ordered list of values, one per column.

    Raises:
        ValueError: If the table does not exist, the number of values does not
                    match the number of columns, or a value cannot be cast to its
                    column type.
    """
    catalog = _load_catalog()

    if table_name not in catalog["tables"]:
        raise ValueError(f"Table '{table_name}' does not exist.")

    columns = catalog["tables"][table_name]["columns"]

    if len(row) != len(columns):
        raise ValueError(
            f"Expected {len(columns)} value(s) for columns "
            f"{[c['name'] for c in columns]}, got {len(row)}."
        )

    typed_values = []
    for col, val in zip(columns, row):
        try:
            typed_values.append(validate_and_cast(val, col["type"]))
        except ValueError as e:
            raise ValueError(f"Column '{col['name']}': {e}") from e

    col_types = [c["type"] for c in columns]
    encoded = encode_tuple(typed_values, col_types)
    _append_to_heap(PageFile(_table_path(table_name)), encoded)


def select_rows(
    table_name: str,
    column: str | None = None,
    where: dict | None = None,
) -> list[dict]:
    """Return rows from a table, with optional column projection and filtering.

    Args:
        table_name: Target table name.
        column:     Column name to return, or None to return all columns.
        where:      {"column": str, "value": str} for exact-match filtering,
                    or None to return all rows. The value is cast to the column's
                    declared type before comparison.

    Returns:
        List of row dicts with native-typed values (int, float, or str).

    Raises:
        ValueError: If the table or a referenced column does not exist.
    """
    catalog = _load_catalog()

    if table_name not in catalog["tables"]:
        raise ValueError(f"Table '{table_name}' does not exist.")

    columns = catalog["tables"][table_name]["columns"]
    col_names = [c["name"] for c in columns]
    col_types = [c["type"] for c in columns]

    if column is not None and column not in col_names:
        raise ValueError(f"Column '{column}' does not exist in '{table_name}'.")

    where_val = None
    if where is not None:
        if where["column"] not in col_names:
            raise ValueError(
                f"Column '{where['column']}' does not exist in '{table_name}'."
            )
        type_map = _col_type_map(columns)
        where_val = validate_and_cast(where["value"], type_map[where["column"]])

    result = []
    pf = PageFile(_table_path(table_name))
    for pid in range(pf.page_count()):
        page = SlottedPage(data=pf.read_page(pid))
        for _, raw in page.iter_tuples():
            row = dict(zip(col_names, decode_tuple(raw, col_types)))
            if where is not None and row[where["column"]] != where_val:
                continue
            result.append({column: row[column]} if column is not None else row)

    return result


def update_rows(table_name: str, set_: dict, where: dict) -> int:
    """Update matching rows in a table, setting one column to a new value.

    Each matching tuple is re-encoded with the new value and written back
    in place when the new encoding fits within the original slot allocation
    (always true for INT/FLOAT columns; true for TEXT when the new string is
    no longer than the old one).  When the new encoding is larger the slot is
    tombstoned and the updated tuple is appended after the scan completes,
    preventing the scan from visiting newly inserted rows.

    Args:
        table_name: Target table name.
        set_:       {"column": str, "value": str} — the column to change.
        where:      {"column": str, "value": str} — exact-match filter.

    Returns:
        Number of rows updated.

    Raises:
        ValueError: If the table or any referenced column does not exist, or a
                    value cannot be cast to its column type.
    """
    catalog = _load_catalog()

    if table_name not in catalog["tables"]:
        raise ValueError(f"Table '{table_name}' does not exist.")

    columns = catalog["tables"][table_name]["columns"]
    col_names = [c["name"] for c in columns]
    col_types = [c["type"] for c in columns]
    type_map = _col_type_map(columns)

    for col in (set_["column"], where["column"]):
        if col not in col_names:
            raise ValueError(f"Column '{col}' does not exist in '{table_name}'.")

    set_val = validate_and_cast(set_["value"], type_map[set_["column"]])
    where_val = validate_and_cast(where["value"], type_map[where["column"]])

    pf = PageFile(_table_path(table_name))
    reinsert_queue: list[list] = []
    count = 0

    # Scan all pages that existed at the start of the call.
    # Re-inserts are deferred until after the scan to avoid visiting
    # newly appended rows.
    for pid in range(pf.page_count()):
        page = SlottedPage(data=pf.read_page(pid))
        dirty = False
        for slot_id, raw in list(page.iter_tuples()):
            row = dict(zip(col_names, decode_tuple(raw, col_types)))
            if row[where["column"]] != where_val:
                continue
            row[set_["column"]] = set_val
            new_encoded = encode_tuple([row[n] for n in col_names], col_types)
            if page.update_tuple(slot_id, new_encoded):
                # Fits in the existing allocation — written in place.
                dirty = True
            else:
                # New encoding is larger; tombstone and re-insert later.
                page.delete_tuple(slot_id)
                dirty = True
                reinsert_queue.append([row[n] for n in col_names])
            count += 1
        if dirty:
            pf.write_page(pid, page.get_data())

    for typed_values in reinsert_queue:
        _append_to_heap(pf, encode_tuple(typed_values, col_types))

    return count


def drop_table(name: str) -> None:
    """Remove a table's catalog entry and its heap file.

    Args:
        name: Table name to drop.

    Raises:
        ValueError: If the table does not exist.
    """
    catalog = _load_catalog()
    if name not in catalog["tables"]:
        raise ValueError(f"Table '{name}' does not exist.")
    del catalog["tables"][name]
    _save_catalog(catalog)
    path = _table_path(name)
    if os.path.exists(path):
        os.remove(path)


def delete_rows(table_name: str, where: dict) -> int:
    """Delete all rows from a table that match an exact-match condition.

    Args:
        table_name: Target table name.
        where:      {"column": str, "value": str} — exact-match filter.

    Returns:
        Number of rows deleted.

    Raises:
        ValueError: If the table or the WHERE column does not exist.
    """
    catalog = _load_catalog()

    if table_name not in catalog["tables"]:
        raise ValueError(f"Table '{table_name}' does not exist.")

    columns = catalog["tables"][table_name]["columns"]
    col_names = [c["name"] for c in columns]
    col_types = [c["type"] for c in columns]

    if where["column"] not in col_names:
        raise ValueError(
            f"Column '{where['column']}' does not exist in '{table_name}'."
        )

    type_map = _col_type_map(columns)
    where_val = validate_and_cast(where["value"], type_map[where["column"]])

    pf = PageFile(_table_path(table_name))
    count = 0

    for pid in range(pf.page_count()):
        page = SlottedPage(data=pf.read_page(pid))
        dirty = False
        for slot_id, raw in list(page.iter_tuples()):
            row = dict(zip(col_names, decode_tuple(raw, col_types)))
            if row[where["column"]] == where_val:
                page.delete_tuple(slot_id)
                dirty = True
                count += 1
        if dirty:
            pf.write_page(pid, page.get_data())

    return count
