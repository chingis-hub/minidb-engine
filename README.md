# Minidb engine

A file-based relational DBMS built from scratch in Python. Data is stored in binary heap files using a slotted-page format — no SQLite, no external dependencies.

## Features

- Typed columns: `INT`, `FLOAT`, `TEXT`
- Binary storage: 4 096-byte slotted pages with a compact tuple encoding
- In-place updates for fixed-width columns and shrinking TEXT values; tombstone + re-insert otherwise
- SQL-like REPL with quoted string literals (`'Alice Smith'`)
- Supported statements: `CREATE TABLE`, `INSERT INTO`, `SELECT`, `UPDATE`, `DELETE FROM`, `DROP TABLE`

## Project layout

```
main.py           — interactive REPL
db/
  page.py         — SlottedPage, PageFile, encode_tuple / decode_tuple
  storage.py      — table operations (create, insert, select, update, delete, drop)
  parser.py       — SQL-like query string parser
  executor.py     — dispatch layer between parser and storage
data/
  catalog.json    — table schemas (created on first use)
  <table>.db      — binary heap file per table (created on first use)
tests/
  test_page.py    — 77 tests: encoding, slotted page, PageFile
  test_parser.py  — 49 tests: all statement types, quoted strings, errors
  test_storage.py — 65 tests: typed CRUD, multi-page, in-place updates, DROP
```

## Quick start

```bash
python main.py
```

```
FileDB — type SQL commands, or 'exit' to quit.

> CREATE TABLE users (id INT, name TEXT, score FLOAT)
Table 'users' created with columns: id INT, name TEXT, score FLOAT.

> INSERT INTO users VALUES (1, 'Alice Smith', 9.5)
Row inserted into 'users': 1, Alice Smith, 9.5.

> INSERT INTO users VALUES (2, 'Bob', 7.0)
Row inserted into 'users': 2, Bob, 7.0.

> SELECT * FROM users
id  name         score
--  -----------  -----
1   Alice Smith  9.5
2   Bob          7.0

> SELECT * FROM users WHERE name = 'Alice Smith'
id  name         score
--  -----------  -----
1   Alice Smith  9.5

> UPDATE users SET score = 10.0 WHERE id = 1
1 row(s) updated.

> DELETE FROM users WHERE id = 2
1 row(s) deleted.

> DROP TABLE users
Table 'users' dropped.

> exit
Bye.
```

## Running tests

```bash
python -m pytest tests/ -v
```

191 tests, no external dependencies beyond `pytest`.

## On-disk format

### Catalog

`data/catalog.json` holds table schemas only — no row data.

```json
{
  "tables": {
    "users": {
      "columns": [
        {"name": "id",    "type": "INT"},
        {"name": "name",  "type": "TEXT"},
        {"name": "score", "type": "FLOAT"}
      ]
    }
  }
}
```

### Heap file page layout

Each `.db` file is a sequence of 4 096-byte pages.

```
┌─────────────────────────────────────────┐  byte 0
│  Header (12 bytes)                      │
│  page_id(4) | num_slots(2) |            │
│  free_start(2) | free_end(2) | pad(2)   │
├─────────────────────────────────────────┤  byte 12
│  Slot 0: offset(2) | length(2)          │  slot directory grows →
│  Slot 1: offset(2) | length(2)          │
│  ...                                    │
├─────────────────────────────────────────┤  byte free_start
│              free space                 │
├─────────────────────────────────────────┤  byte free_end
│  Tuple N bytes                          │  tuples grow ←
│  Tuple 0 bytes                          │
└─────────────────────────────────────────┘  byte 4096
```

A slot with `length == 0` is a tombstone (logically deleted). Deleted space is not reclaimed — no compaction.

### Tuple encoding

```
[null_bitmap: ceil(n_cols/8) bytes]   (all-zero; no NULL support)
per column in declaration order:
  INT   → big-endian signed 32-bit   (4 bytes)
  FLOAT → big-endian IEEE 754 64-bit (8 bytes)
  TEXT  → big-endian uint16 length   (2 bytes) + UTF-8 bytes
```
