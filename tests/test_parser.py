"""
test_parser.py — pytest suite for db/parser.py

Covers all six statement types, quoted string literals in VALUES / WHERE / SET,
DROP TABLE, and error paths.
"""

import pytest
from db.parser import parse, ParseError


# ---------------------------------------------------------------------------
# CREATE TABLE
# ---------------------------------------------------------------------------

class TestParseCreate:
    def test_single_column(self):
        cmd = parse("CREATE TABLE t (id INT)")
        assert cmd == {"type": "CREATE", "table": "t",
                       "columns": [{"name": "id", "type": "INT"}]}

    def test_multiple_columns(self):
        cmd = parse("CREATE TABLE users (id INT, name TEXT, score FLOAT)")
        assert cmd["columns"] == [
            {"name": "id",    "type": "INT"},
            {"name": "name",  "type": "TEXT"},
            {"name": "score", "type": "FLOAT"},
        ]

    def test_column_type_uppercased(self):
        cmd = parse("CREATE TABLE t (x int)")
        assert cmd["columns"][0]["type"] == "INT"

    def test_case_insensitive_keyword(self):
        cmd = parse("create table t (id INT)")
        assert cmd["type"] == "CREATE"

    def test_table_name_preserved(self):
        cmd = parse("CREATE TABLE MyTable (id INT)")
        assert cmd["table"] == "MyTable"

    def test_invalid_missing_parens_raises(self):
        with pytest.raises(ParseError):
            parse("CREATE TABLE t id INT")

    def test_bad_column_def_raises(self):
        with pytest.raises(ParseError):
            parse("CREATE TABLE t (id)")


# ---------------------------------------------------------------------------
# INSERT INTO
# ---------------------------------------------------------------------------

class TestParseInsert:
    def test_simple_values(self):
        cmd = parse("INSERT INTO t VALUES (1, 2, 3)")
        assert cmd == {"type": "INSERT", "table": "t", "values": ["1", "2", "3"]}

    def test_quoted_string_value(self):
        cmd = parse("INSERT INTO t VALUES (1, 'Alice Smith', 3.14)")
        assert cmd["values"] == ["1", "Alice Smith", "3.14"]

    def test_quoted_string_with_comma(self):
        cmd = parse("INSERT INTO t VALUES ('hello, world', 2)")
        assert cmd["values"] == ["hello, world", "2"]

    def test_single_value(self):
        cmd = parse("INSERT INTO t VALUES (42)")
        assert cmd["values"] == ["42"]

    def test_all_quoted(self):
        cmd = parse("INSERT INTO t VALUES ('a', 'b', 'c')")
        assert cmd["values"] == ["a", "b", "c"]

    def test_table_name(self):
        cmd = parse("INSERT INTO items VALUES (1, 'x')")
        assert cmd["table"] == "items"

    def test_case_insensitive_keyword(self):
        cmd = parse("insert into t values (1)")
        assert cmd["type"] == "INSERT"

    def test_invalid_syntax_raises(self):
        with pytest.raises(ParseError):
            parse("INSERT t VALUES (1)")


# ---------------------------------------------------------------------------
# SELECT
# ---------------------------------------------------------------------------

class TestParseSelect:
    def test_select_star(self):
        cmd = parse("SELECT * FROM t")
        assert cmd == {"type": "SELECT", "table": "t", "column": None, "where": None}

    def test_select_column(self):
        cmd = parse("SELECT name FROM users")
        assert cmd["column"] == "name"
        assert cmd["where"] is None

    def test_select_star_with_where(self):
        cmd = parse("SELECT * FROM t WHERE id = 1")
        assert cmd["where"] == {"column": "id", "value": "1"}

    def test_select_column_with_where(self):
        cmd = parse("SELECT age FROM users WHERE name = Alice")
        assert cmd["column"] == "age"
        assert cmd["where"] == {"column": "name", "value": "Alice"}

    def test_where_quoted_value(self):
        cmd = parse("SELECT * FROM users WHERE name = 'Alice Smith'")
        assert cmd["where"] == {"column": "name", "value": "Alice Smith"}

    def test_case_insensitive_keyword(self):
        cmd = parse("select * from t")
        assert cmd["type"] == "SELECT"

    def test_invalid_missing_from_raises(self):
        with pytest.raises(ParseError):
            parse("SELECT * t")

    def test_invalid_syntax_raises(self):
        with pytest.raises(ParseError):
            parse("SELECT FROM t")


# ---------------------------------------------------------------------------
# UPDATE
# ---------------------------------------------------------------------------

class TestParseUpdate:
    def test_basic_update(self):
        cmd = parse("UPDATE t SET age = 30 WHERE id = 1")
        assert cmd == {
            "type": "UPDATE",
            "table": "t",
            "set":   {"column": "age",  "value": "30"},
            "where": {"column": "id",   "value": "1"},
        }

    def test_quoted_set_value(self):
        cmd = parse("UPDATE users SET name = 'Alice Smith' WHERE id = 1")
        assert cmd["set"] == {"column": "name", "value": "Alice Smith"}

    def test_quoted_where_value(self):
        cmd = parse("UPDATE users SET age = 30 WHERE name = 'Alice Smith'")
        assert cmd["where"] == {"column": "name", "value": "Alice Smith"}

    def test_both_quoted(self):
        cmd = parse("UPDATE t SET label = 'new label' WHERE tag = 'old tag'")
        assert cmd["set"]["value"] == "new label"
        assert cmd["where"]["value"] == "old tag"

    def test_case_insensitive_keyword(self):
        cmd = parse("update t set x = 1 where y = 2")
        assert cmd["type"] == "UPDATE"

    def test_missing_where_raises(self):
        with pytest.raises(ParseError):
            parse("UPDATE t SET age = 30")

    def test_missing_set_raises(self):
        with pytest.raises(ParseError):
            parse("UPDATE t WHERE id = 1")


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------

class TestParseDelete:
    def test_basic_delete(self):
        cmd = parse("DELETE FROM t WHERE id = 1")
        assert cmd == {
            "type": "DELETE",
            "table": "t",
            "where": {"column": "id", "value": "1"},
        }

    def test_quoted_where_value(self):
        cmd = parse("DELETE FROM users WHERE name = 'Alice Smith'")
        assert cmd["where"] == {"column": "name", "value": "Alice Smith"}

    def test_case_insensitive_keyword(self):
        cmd = parse("delete from t where id = 1")
        assert cmd["type"] == "DELETE"

    def test_missing_where_raises(self):
        with pytest.raises(ParseError):
            parse("DELETE FROM t")

    def test_invalid_syntax_raises(self):
        with pytest.raises(ParseError):
            parse("DELETE t WHERE id = 1")


# ---------------------------------------------------------------------------
# DROP TABLE
# ---------------------------------------------------------------------------

class TestParseDrop:
    def test_basic_drop(self):
        cmd = parse("DROP TABLE t")
        assert cmd == {"type": "DROP", "table": "t"}

    def test_table_name_preserved(self):
        cmd = parse("DROP TABLE MyTable")
        assert cmd["table"] == "MyTable"

    def test_case_insensitive_keyword(self):
        cmd = parse("drop table t")
        assert cmd["type"] == "DROP"

    def test_invalid_missing_table_name_raises(self):
        with pytest.raises(ParseError):
            parse("DROP TABLE")

    def test_extra_tokens_raise(self):
        with pytest.raises(ParseError):
            parse("DROP TABLE t extra")


# ---------------------------------------------------------------------------
# General parse() dispatch
# ---------------------------------------------------------------------------

class TestParseDispatch:
    def test_empty_query_raises(self):
        with pytest.raises(ParseError, match="Empty"):
            parse("")

    def test_whitespace_only_raises(self):
        with pytest.raises(ParseError, match="Empty"):
            parse("   ")

    def test_unknown_keyword_raises(self):
        with pytest.raises(ParseError, match="Unsupported"):
            parse("TRUNCATE TABLE t")
