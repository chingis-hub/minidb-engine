"""
test_storage.py — pytest suite for db/storage.py

Each test gets its own isolated data directory via the `db` fixture, which
redirects CATALOG_PATH and TABLE_DIR so real files are never touched.

Column definitions use typed dicts: {"name": str, "type": "INT"|"FLOAT"|"TEXT"}.
Stored row values are native Python types (int, float, str).
"""

import pytest
from db import storage


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    """Redirect catalog and heap files into a fresh temp directory per test."""
    monkeypatch.setattr(storage, "CATALOG_PATH", str(tmp_path / "catalog.json"))
    monkeypatch.setattr(storage, "TABLE_DIR", str(tmp_path))


# Shorthand helpers for column definitions
def _int(name):   return {"name": name, "type": "INT"}
def _float(name): return {"name": name, "type": "FLOAT"}
def _text(name):  return {"name": name, "type": "TEXT"}


# ---------------------------------------------------------------------------
# validate_and_cast
# ---------------------------------------------------------------------------

class TestValidateAndCast:
    def test_int_from_string(self):
        assert storage.validate_and_cast("42", "INT") == 42
        assert isinstance(storage.validate_and_cast("42", "INT"), int)

    def test_int_from_int(self):
        assert storage.validate_and_cast(7, "INT") == 7

    def test_float_from_string(self):
        assert storage.validate_and_cast("3.14", "FLOAT") == pytest.approx(3.14)
        assert isinstance(storage.validate_and_cast("3.14", "FLOAT"), float)

    def test_float_from_int_string(self):
        assert storage.validate_and_cast("1", "FLOAT") == 1.0

    def test_text_returns_string(self):
        assert storage.validate_and_cast("hello", "TEXT") == "hello"
        assert storage.validate_and_cast(99, "TEXT") == "99"

    def test_int_rejects_float_string(self):
        with pytest.raises(ValueError, match="Cannot cast"):
            storage.validate_and_cast("1.5", "INT")

    def test_int_rejects_non_numeric(self):
        with pytest.raises(ValueError, match="Cannot cast"):
            storage.validate_and_cast("abc", "INT")

    def test_float_rejects_non_numeric(self):
        with pytest.raises(ValueError, match="Cannot cast"):
            storage.validate_and_cast("abc", "FLOAT")

    def test_unknown_type_raises(self):
        with pytest.raises(ValueError, match="Unknown column type"):
            storage.validate_and_cast("x", "BOOL")


# ---------------------------------------------------------------------------
# CREATE TABLE
# ---------------------------------------------------------------------------

class TestCreateTable:
    def test_creates_table(self):
        storage.create_table("users", [_int("id"), _text("name")])
        catalog = storage.load_catalog()
        assert "users" in catalog["tables"]
        assert catalog["tables"]["users"]["columns"] == [
            {"name": "id", "type": "INT"},
            {"name": "name", "type": "TEXT"},
        ]

    def test_creates_heap_file(self, tmp_path):
        storage.create_table("users", [_int("id")])
        assert (tmp_path / "users.db").exists()

    def test_fails_if_table_already_exists(self):
        storage.create_table("users", [_int("id")])
        with pytest.raises(ValueError, match="already exists"):
            storage.create_table("users", [_int("id")])

    def test_fails_with_no_columns(self):
        with pytest.raises(ValueError, match="no columns"):
            storage.create_table("empty", [])

    def test_fails_with_invalid_type(self):
        with pytest.raises(ValueError, match="Unknown column type"):
            storage.create_table("t", [{"name": "x", "type": "BOOL"}])


# ---------------------------------------------------------------------------
# INSERT
# ---------------------------------------------------------------------------

class TestInsertRow:
    def setup_method(self):
        storage.create_table("users", [_int("id"), _text("name"), _int("age")])

    def test_inserts_valid_row(self):
        storage.insert_row("users", ["1", "Alice", "30"])
        rows = storage.select_rows("users")
        assert rows == [{"id": 1, "name": "Alice", "age": 30}]

    def test_inserts_multiple_rows(self):
        storage.insert_row("users", ["1", "Alice", "30"])
        storage.insert_row("users", ["2", "Bob", "25"])
        assert len(storage.select_rows("users")) == 2

    def test_casts_string_inputs_to_column_types(self):
        storage.insert_row("users", ["1", "Alice", "30"])
        rows = storage.select_rows("users")
        assert rows[0] == {"id": 1, "name": "Alice", "age": 30}
        assert isinstance(rows[0]["id"], int)
        assert isinstance(rows[0]["age"], int)
        assert isinstance(rows[0]["name"], str)

    def test_fails_if_too_few_values(self):
        with pytest.raises(ValueError, match="Expected 3"):
            storage.insert_row("users", ["1", "Alice"])

    def test_fails_if_too_many_values(self):
        with pytest.raises(ValueError, match="Expected 3"):
            storage.insert_row("users", ["1", "Alice", "30", "extra"])

    def test_fails_for_nonexistent_table(self):
        with pytest.raises(ValueError, match="does not exist"):
            storage.insert_row("ghost", ["1", "Alice", "30"])

    def test_fails_for_wrong_type(self):
        with pytest.raises(ValueError, match="Cannot cast"):
            storage.insert_row("users", ["not_an_int", "Alice", "30"])

    def test_stores_float_column(self):
        storage.create_table("scores", [_text("name"), _float("score")])
        storage.insert_row("scores", ["Alice", "9.5"])
        rows = storage.select_rows("scores")
        assert rows[0]["score"] == pytest.approx(9.5)
        assert isinstance(rows[0]["score"], float)


# ---------------------------------------------------------------------------
# SELECT
# ---------------------------------------------------------------------------

class TestSelectRows:
    def setup_method(self):
        storage.create_table("users", [_int("id"), _text("name"), _int("age")])
        storage.insert_row("users", ["1", "Alice", "30"])
        storage.insert_row("users", ["2", "Bob", "25"])
        storage.insert_row("users", ["3", "Alice", "22"])

    def test_select_all_rows(self):
        rows = storage.select_rows("users")
        assert len(rows) == 3

    def test_select_all_returns_typed_values(self):
        rows = storage.select_rows("users")
        assert rows[0] == {"id": 1, "name": "Alice", "age": 30}

    def test_select_single_column(self):
        rows = storage.select_rows("users", column="name")
        assert rows == [{"name": "Alice"}, {"name": "Bob"}, {"name": "Alice"}]

    def test_select_with_where(self):
        rows = storage.select_rows("users", where={"column": "name", "value": "Alice"})
        assert len(rows) == 2
        assert all(r["name"] == "Alice" for r in rows)

    def test_select_where_casts_value(self):
        rows = storage.select_rows("users", where={"column": "age", "value": "25"})
        assert len(rows) == 1
        assert rows[0]["name"] == "Bob"

    def test_select_with_where_no_matches(self):
        rows = storage.select_rows("users", where={"column": "name", "value": "Ghost"})
        assert rows == []

    def test_select_column_and_where(self):
        rows = storage.select_rows(
            "users", column="age", where={"column": "name", "value": "Bob"}
        )
        assert rows == [{"age": 25}]

    def test_fails_for_nonexistent_table(self):
        with pytest.raises(ValueError, match="does not exist"):
            storage.select_rows("ghost")

    def test_fails_for_nonexistent_column(self):
        with pytest.raises(ValueError, match="does not exist"):
            storage.select_rows("users", column="salary")

    def test_fails_for_nonexistent_where_column(self):
        with pytest.raises(ValueError, match="does not exist"):
            storage.select_rows("users", where={"column": "salary", "value": "100"})


# ---------------------------------------------------------------------------
# UPDATE
# ---------------------------------------------------------------------------

class TestUpdateRows:
    def setup_method(self):
        storage.create_table("users", [_int("id"), _text("name"), _int("age")])
        storage.insert_row("users", ["1", "Alice", "30"])
        storage.insert_row("users", ["2", "Bob", "25"])
        storage.insert_row("users", ["3", "Alice", "22"])

    def test_updates_matching_rows(self):
        count = storage.update_rows(
            "users",
            set_={"column": "age", "value": "99"},
            where={"column": "name", "value": "Alice"},
        )
        assert count == 2
        rows = storage.select_rows("users", where={"column": "name", "value": "Alice"})
        assert all(r["age"] == 99 for r in rows)

    def test_does_not_affect_non_matching_rows(self):
        storage.update_rows(
            "users",
            set_={"column": "age", "value": "99"},
            where={"column": "name", "value": "Alice"},
        )
        bob = storage.select_rows("users", where={"column": "name", "value": "Bob"})
        assert bob[0]["age"] == 25

    def test_returns_zero_when_no_match(self):
        count = storage.update_rows(
            "users",
            set_={"column": "age", "value": "99"},
            where={"column": "name", "value": "Ghost"},
        )
        assert count == 0

    def test_set_value_is_cast_to_column_type(self):
        storage.update_rows(
            "users",
            set_={"column": "age", "value": "50"},
            where={"column": "id", "value": "1"},
        )
        rows = storage.select_rows("users", where={"column": "id", "value": "1"})
        assert isinstance(rows[0]["age"], int)
        assert rows[0]["age"] == 50

    def test_total_row_count_unchanged_after_update(self):
        storage.update_rows(
            "users",
            set_={"column": "age", "value": "99"},
            where={"column": "name", "value": "Alice"},
        )
        assert len(storage.select_rows("users")) == 3

    def test_fails_for_nonexistent_table(self):
        with pytest.raises(ValueError, match="does not exist"):
            storage.update_rows(
                "ghost",
                set_={"column": "age", "value": "1"},
                where={"column": "id", "value": "1"},
            )

    def test_fails_for_nonexistent_set_column(self):
        with pytest.raises(ValueError, match="does not exist"):
            storage.update_rows(
                "users",
                set_={"column": "salary", "value": "100"},
                where={"column": "id", "value": "1"},
            )

    def test_fails_for_wrong_set_type(self):
        with pytest.raises(ValueError, match="Cannot cast"):
            storage.update_rows(
                "users",
                set_={"column": "age", "value": "not_a_number"},
                where={"column": "name", "value": "Alice"},
            )


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------

class TestDeleteRows:
    def setup_method(self):
        storage.create_table("users", [_int("id"), _text("name"), _int("age")])
        storage.insert_row("users", ["1", "Alice", "30"])
        storage.insert_row("users", ["2", "Bob", "25"])
        storage.insert_row("users", ["3", "Alice", "22"])

    def test_deletes_matching_rows(self):
        count = storage.delete_rows("users", where={"column": "name", "value": "Alice"})
        assert count == 2
        rows = storage.select_rows("users")
        assert len(rows) == 1
        assert rows[0]["name"] == "Bob"

    def test_returns_zero_when_no_match(self):
        count = storage.delete_rows("users", where={"column": "name", "value": "Ghost"})
        assert count == 0
        assert len(storage.select_rows("users")) == 3

    def test_where_value_is_cast_before_match(self):
        count = storage.delete_rows("users", where={"column": "id", "value": "2"})
        assert count == 1
        rows = storage.select_rows("users")
        assert all(r["name"] != "Bob" for r in rows)

    def test_fails_for_nonexistent_table(self):
        with pytest.raises(ValueError, match="does not exist"):
            storage.delete_rows("ghost", where={"column": "id", "value": "1"})

    def test_fails_for_nonexistent_where_column(self):
        with pytest.raises(ValueError, match="does not exist"):
            storage.delete_rows("users", where={"column": "salary", "value": "100"})


# ---------------------------------------------------------------------------
# Multi-page behaviour
# ---------------------------------------------------------------------------

class TestMultiPage:
    """Verify that rows spanning multiple pages are handled correctly.

    Each row contains a TEXT value of 80 bytes.
    Tuple size ≈ 1 (bitmap) + 4 (INT) + 2 (TEXT length) + 80 (TEXT) = 87 bytes.
    With a 4-slot overhead each that is 87 + 4 = 91 bytes per row.
    Free space on a fresh page = 4096 - 12 = 4084 bytes → ~44 rows per page.
    Inserting 100 rows forces at least 3 pages.
    """

    _PAD = "x" * 80

    def setup_method(self):
        storage.create_table("items", [_int("id"), _text("value")])

    def test_all_rows_returned_across_pages(self):
        for i in range(100):
            storage.insert_row("items", [str(i), self._PAD])
        assert len(storage.select_rows("items")) == 100

    def test_insertion_order_preserved(self):
        for i in range(50):
            storage.insert_row("items", [str(i), self._PAD])
        ids = [r["id"] for r in storage.select_rows("items")]
        assert ids == list(range(50))

    def test_where_filter_works_across_pages(self):
        for i in range(100):
            storage.insert_row("items", [str(i), self._PAD])
        rows = storage.select_rows("items", where={"column": "id", "value": "55"})
        assert len(rows) == 1
        assert rows[0]["id"] == 55

    def test_delete_works_across_pages(self):
        for i in range(100):
            storage.insert_row("items", [str(i), self._PAD])
        deleted = storage.delete_rows("items", where={"column": "id", "value": "10"})
        assert deleted == 1
        assert len(storage.select_rows("items")) == 99

    def test_update_works_across_pages(self):
        for i in range(100):
            storage.insert_row("items", [str(i), self._PAD])
        updated = storage.update_rows(
            "items",
            set_={"column": "value", "value": "updated"},
            where={"column": "id", "value": "50"},
        )
        assert updated == 1
        rows = storage.select_rows("items", where={"column": "id", "value": "50"})
        assert rows[0]["value"] == "updated"
        assert len(storage.select_rows("items")) == 100


# ---------------------------------------------------------------------------
# In-place update vs tombstone+re-insert
# ---------------------------------------------------------------------------

class TestUpdateInPlace:
    """Verify the in-place vs. tombstone+re-insert branching in update_rows.

    We inspect observable side-effects rather than internal page state:
    - For INT/FLOAT columns the re-encoded size never changes → always in-place.
    - For TEXT, a shrinking update stays in-place; a growing update re-inserts.

    In both cases the row count and values must be correct afterwards.
    """

    def setup_method(self):
        storage.create_table(
            "t", [_int("id"), _text("label"), _float("score")]
        )
        storage.insert_row("t", ["1", "hello", "1.5"])
        storage.insert_row("t", ["2", "world", "2.5"])
        storage.insert_row("t", ["3", "hello", "3.5"])

    # -- INT / FLOAT columns (fixed-width: always in-place) ------------------

    def test_int_update_preserves_row_count(self):
        storage.update_rows("t",
            set_={"column": "id", "value": "99"},
            where={"column": "label", "value": "hello"})
        assert len(storage.select_rows("t")) == 3

    def test_int_update_value_is_correct(self):
        storage.update_rows("t",
            set_={"column": "id", "value": "99"},
            where={"column": "label", "value": "hello"})
        rows = storage.select_rows("t", where={"column": "label", "value": "hello"})
        assert all(r["id"] == 99 for r in rows)
        assert len(rows) == 2

    def test_float_update_preserves_row_count(self):
        storage.update_rows("t",
            set_={"column": "score", "value": "9.9"},
            where={"column": "id", "value": "1"})
        assert len(storage.select_rows("t")) == 3

    def test_float_update_value_is_correct(self):
        storage.update_rows("t",
            set_={"column": "score", "value": "9.9"},
            where={"column": "id", "value": "1"})
        rows = storage.select_rows("t", where={"column": "id", "value": "1"})
        assert rows[0]["score"] == pytest.approx(9.9)

    # -- TEXT column, same or shrinking (in-place) ---------------------------

    def test_text_same_length_preserves_row_count(self):
        storage.update_rows("t",
            set_={"column": "label", "value": "world"},   # same byte length as "hello"
            where={"column": "id", "value": "1"})
        assert len(storage.select_rows("t")) == 3

    def test_text_shorter_update_preserves_row_count(self):
        storage.update_rows("t",
            set_={"column": "label", "value": "hi"},      # shorter than "hello"
            where={"column": "id", "value": "1"})
        assert len(storage.select_rows("t")) == 3

    def test_text_shorter_update_value_is_correct(self):
        storage.update_rows("t",
            set_={"column": "label", "value": "hi"},
            where={"column": "id", "value": "1"})
        rows = storage.select_rows("t", where={"column": "id", "value": "1"})
        assert rows[0]["label"] == "hi"

    def test_text_shorter_update_others_unaffected(self):
        storage.update_rows("t",
            set_={"column": "label", "value": "hi"},
            where={"column": "id", "value": "1"})
        rows = storage.select_rows("t", where={"column": "id", "value": "2"})
        assert rows[0]["label"] == "world"

    # -- TEXT column, growing (tombstone + re-insert) -------------------------

    def test_text_growing_update_preserves_row_count(self):
        storage.update_rows("t",
            set_={"column": "label", "value": "a much longer label value"},
            where={"column": "id", "value": "1"})
        assert len(storage.select_rows("t")) == 3

    def test_text_growing_update_value_is_correct(self):
        new_label = "a much longer label value"
        storage.update_rows("t",
            set_={"column": "label", "value": new_label},
            where={"column": "id", "value": "1"})
        rows = storage.select_rows("t", where={"column": "id", "value": "1"})
        assert rows[0]["label"] == new_label

    def test_text_growing_update_old_value_gone(self):
        storage.update_rows("t",
            set_={"column": "label", "value": "a much longer label value"},
            where={"column": "id", "value": "1"})
        rows = storage.select_rows("t", where={"column": "id", "value": "1"})
        assert len(rows) == 1
        assert rows[0]["label"] != "hello"

    def test_text_growing_update_others_unaffected(self):
        storage.update_rows("t",
            set_={"column": "label", "value": "a much longer label value"},
            where={"column": "id", "value": "1"})
        rows = storage.select_rows("t", where={"column": "id", "value": "2"})
        assert rows[0]["label"] == "world"

    def test_update_then_select_by_new_value(self):
        storage.update_rows("t",
            set_={"column": "label", "value": "renamed"},
            where={"column": "id", "value": "2"})
        rows = storage.select_rows("t", where={"column": "label", "value": "renamed"})
        assert len(rows) == 1
        assert rows[0]["id"] == 2

    def test_multi_match_update_all_correct(self):
        count = storage.update_rows("t",
            set_={"column": "label", "value": "x"},
            where={"column": "label", "value": "hello"})
        assert count == 2
        rows = storage.select_rows("t", where={"column": "label", "value": "x"})
        assert len(rows) == 2

    def test_update_spanning_multiple_pages(self):
        storage.create_table("bulk", [_int("id"), _text("data")])
        pad = "x" * 80
        for i in range(100):
            storage.insert_row("bulk", [str(i), pad])
        # Update a row deep on page 2
        storage.update_rows("bulk",
            set_={"column": "data", "value": "changed"},
            where={"column": "id", "value": "80"})
        rows = storage.select_rows("bulk", where={"column": "id", "value": "80"})
        assert rows[0]["data"] == "changed"
        assert len(storage.select_rows("bulk")) == 100


# ---------------------------------------------------------------------------
# DROP TABLE
# ---------------------------------------------------------------------------

class TestDropTable:
    def test_removes_from_catalog(self):
        storage.create_table("t", [_int("id")])
        storage.drop_table("t")
        assert "t" not in storage.load_catalog()["tables"]

    def test_removes_heap_file(self, tmp_path):
        storage.create_table("t", [_int("id")])
        assert (tmp_path / "t.db").exists()
        storage.drop_table("t")
        assert not (tmp_path / "t.db").exists()

    def test_fails_for_nonexistent_table(self):
        with pytest.raises(ValueError, match="does not exist"):
            storage.drop_table("ghost")

    def test_insert_fails_after_drop(self):
        storage.create_table("t", [_int("id")])
        storage.drop_table("t")
        with pytest.raises(ValueError, match="does not exist"):
            storage.insert_row("t", ["1"])

    def test_recreate_with_different_schema(self):
        storage.create_table("t", [_int("id")])
        storage.drop_table("t")
        storage.create_table("t", [_text("name"), _float("score")])
        catalog = storage.load_catalog()
        assert catalog["tables"]["t"]["columns"] == [
            {"name": "name", "type": "TEXT"},
            {"name": "score", "type": "FLOAT"},
        ]

    def test_dropping_one_table_does_not_affect_others(self):
        storage.create_table("a", [_int("id")])
        storage.create_table("b", [_text("name")])
        storage.insert_row("a", ["42"])
        storage.drop_table("b")
        assert "b" not in storage.load_catalog()["tables"]
        rows = storage.select_rows("a")
        assert rows == [{"id": 42}]
