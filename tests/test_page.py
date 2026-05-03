"""
test_page.py — pytest suite for db/page.py

Tests cover:
  - encode_tuple / decode_tuple round-trips for each type and mixed schemas
  - SlottedPage: insert, get, delete, free_space, iter_tuples
  - PageFile: append, read, write, page_count, directory creation
  - Error paths: PageFullError, IndexError, unknown type
"""

import os
import struct
import pytest
from db.page import (
    PAGE_SIZE, HEADER_SIZE, HEADER_FORMAT, SLOT_SIZE,
    PageFullError,
    encode_tuple, decode_tuple,
    SlottedPage,
    PageFile,
)


# ---------------------------------------------------------------------------
# encode_tuple / decode_tuple
# ---------------------------------------------------------------------------

class TestEncodeDecode:
    def _roundtrip(self, values, col_types):
        data = encode_tuple(values, col_types)
        return decode_tuple(data, col_types)

    def test_single_int(self):
        assert self._roundtrip([42], ["INT"]) == [42]

    def test_single_int_type(self):
        result = self._roundtrip([7], ["INT"])
        assert isinstance(result[0], int)

    def test_negative_int(self):
        assert self._roundtrip([-1], ["INT"]) == [-1]

    def test_int_boundary_values(self):
        assert self._roundtrip([2**31 - 1], ["INT"]) == [2**31 - 1]
        assert self._roundtrip([-(2**31)], ["INT"]) == [-(2**31)]

    def test_single_float(self):
        result = self._roundtrip([3.14], ["FLOAT"])
        assert result[0] == pytest.approx(3.14)

    def test_single_float_type(self):
        result = self._roundtrip([1.0], ["FLOAT"])
        assert isinstance(result[0], float)

    def test_float_negative(self):
        result = self._roundtrip([-0.5], ["FLOAT"])
        assert result[0] == pytest.approx(-0.5)

    def test_single_text(self):
        assert self._roundtrip(["hello"], ["TEXT"]) == ["hello"]

    def test_text_empty_string(self):
        assert self._roundtrip([""], ["TEXT"]) == [""]

    def test_text_with_spaces(self):
        assert self._roundtrip(["hello world"], ["TEXT"]) == ["hello world"]

    def test_text_unicode(self):
        assert self._roundtrip(["привет"], ["TEXT"]) == ["привет"]

    def test_mixed_types(self):
        values = [1, "Alice", 9.5]
        col_types = ["INT", "TEXT", "FLOAT"]
        result = self._roundtrip(values, col_types)
        assert result[0] == 1
        assert result[1] == "Alice"
        assert result[2] == pytest.approx(9.5)

    def test_multiple_ints(self):
        assert self._roundtrip([1, 2, 3], ["INT", "INT", "INT"]) == [1, 2, 3]

    def test_null_bitmap_size_single_column(self):
        # 1 column → 1 bitmap byte
        data = encode_tuple([0], ["INT"])
        assert data[0] == 0  # bitmap byte is zero

    def test_null_bitmap_size_nine_columns(self):
        # 9 columns → 2 bitmap bytes
        vals = [0] * 9
        types = ["INT"] * 9
        data = encode_tuple(vals, types)
        assert data[0] == 0
        assert data[1] == 0

    def test_unknown_type_encode_raises(self):
        with pytest.raises(ValueError, match="Unknown column type"):
            encode_tuple(["x"], ["BOOL"])

    def test_unknown_type_decode_raises(self):
        data = encode_tuple([1], ["INT"])
        with pytest.raises(ValueError, match="Unknown column type"):
            decode_tuple(data, ["BOOL"])

    def test_encode_produces_bytes(self):
        assert isinstance(encode_tuple([1], ["INT"]), bytes)

    def test_int_size_in_encoded_bytes(self):
        # 1-column INT: 1 bitmap byte + 4 INT bytes = 5 bytes
        data = encode_tuple([0], ["INT"])
        assert len(data) == 5

    def test_float_size_in_encoded_bytes(self):
        # 1-column FLOAT: 1 bitmap byte + 8 FLOAT bytes = 9 bytes
        data = encode_tuple([0.0], ["FLOAT"])
        assert len(data) == 9

    def test_text_size_in_encoded_bytes(self):
        # 1-column TEXT "hi": 1 bitmap byte + 2 length bytes + 2 data bytes = 5 bytes
        data = encode_tuple(["hi"], ["TEXT"])
        assert len(data) == 5

    def test_text_empty_size_in_encoded_bytes(self):
        # empty TEXT: 1 bitmap byte + 2 length bytes = 3 bytes
        data = encode_tuple([""], ["TEXT"])
        assert len(data) == 3


# ---------------------------------------------------------------------------
# SlottedPage — initialisation
# ---------------------------------------------------------------------------

class TestSlottedPageInit:
    def test_fresh_page_size(self):
        page = SlottedPage(page_id=0)
        assert len(page.get_data()) == PAGE_SIZE

    def test_fresh_page_id(self):
        page = SlottedPage(page_id=7)
        assert page.page_id == 7

    def test_fresh_page_no_slots(self):
        page = SlottedPage()
        assert page.num_slots == 0

    def test_fresh_page_free_space(self):
        page = SlottedPage()
        assert page.free_space() == PAGE_SIZE - HEADER_SIZE

    def test_restore_from_data(self):
        original = SlottedPage(page_id=3)
        restored = SlottedPage(data=original.get_data())
        assert restored.page_id == 3
        assert restored.num_slots == 0

    def test_wrong_data_size_raises(self):
        with pytest.raises(ValueError, match="exactly"):
            SlottedPage(data=b"\x00" * 100)


# ---------------------------------------------------------------------------
# SlottedPage — insert_tuple
# ---------------------------------------------------------------------------

class TestInsertTuple:
    def test_first_insert_returns_slot_zero(self):
        page = SlottedPage()
        slot = page.insert_tuple(b"hello")
        assert slot == 0

    def test_second_insert_returns_slot_one(self):
        page = SlottedPage()
        page.insert_tuple(b"first")
        slot = page.insert_tuple(b"second")
        assert slot == 1

    def test_num_slots_increments(self):
        page = SlottedPage()
        page.insert_tuple(b"a")
        page.insert_tuple(b"b")
        assert page.num_slots == 2

    def test_free_space_decreases_by_tuple_plus_slot(self):
        page = SlottedPage()
        before = page.free_space()
        data = b"x" * 10
        page.insert_tuple(data)
        assert page.free_space() == before - len(data) - SLOT_SIZE

    def test_page_full_raises(self):
        page = SlottedPage()
        # Fill the page with one giant tuple
        big = b"x" * (page.free_space() - SLOT_SIZE)
        page.insert_tuple(big)
        with pytest.raises(PageFullError):
            page.insert_tuple(b"one more byte")

    def test_exactly_fills_page(self):
        page = SlottedPage()
        available = page.free_space() - SLOT_SIZE
        page.insert_tuple(b"x" * available)
        assert page.free_space() == 0


# ---------------------------------------------------------------------------
# SlottedPage — get_tuple
# ---------------------------------------------------------------------------

class TestGetTuple:
    def test_get_returns_inserted_bytes(self):
        page = SlottedPage()
        page.insert_tuple(b"hello world")
        assert page.get_tuple(0) == b"hello world"

    def test_get_multiple_tuples_independently(self):
        page = SlottedPage()
        page.insert_tuple(b"first")
        page.insert_tuple(b"second")
        assert page.get_tuple(0) == b"first"
        assert page.get_tuple(1) == b"second"

    def test_get_out_of_range_raises(self):
        page = SlottedPage()
        with pytest.raises(IndexError):
            page.get_tuple(0)

    def test_get_returns_bytes_type(self):
        page = SlottedPage()
        page.insert_tuple(b"data")
        assert isinstance(page.get_tuple(0), bytes)


# ---------------------------------------------------------------------------
# SlottedPage — delete_tuple
# ---------------------------------------------------------------------------

class TestDeleteTuple:
    def test_delete_makes_get_return_none(self):
        page = SlottedPage()
        page.insert_tuple(b"to delete")
        page.delete_tuple(0)
        assert page.get_tuple(0) is None

    def test_delete_does_not_affect_other_slots(self):
        page = SlottedPage()
        page.insert_tuple(b"keep me")
        page.insert_tuple(b"delete me")
        page.delete_tuple(1)
        assert page.get_tuple(0) == b"keep me"
        assert page.get_tuple(1) is None

    def test_delete_out_of_range_raises(self):
        page = SlottedPage()
        with pytest.raises(IndexError):
            page.delete_tuple(0)

    def test_num_slots_unchanged_after_delete(self):
        page = SlottedPage()
        page.insert_tuple(b"x")
        page.delete_tuple(0)
        assert page.num_slots == 1  # slot still exists, just tombstoned


# ---------------------------------------------------------------------------
# SlottedPage — update_tuple
# ---------------------------------------------------------------------------

class TestUpdateTuple:
    def test_same_size_returns_true(self):
        page = SlottedPage()
        page.insert_tuple(b"hello")
        assert page.update_tuple(0, b"world") is True

    def test_smaller_returns_true(self):
        page = SlottedPage()
        page.insert_tuple(b"hello world")
        assert page.update_tuple(0, b"hi") is True

    def test_larger_returns_false(self):
        page = SlottedPage()
        page.insert_tuple(b"hi")
        assert page.update_tuple(0, b"hello world") is False

    def test_same_size_updates_content(self):
        page = SlottedPage()
        page.insert_tuple(b"hello")
        page.update_tuple(0, b"world")
        assert page.get_tuple(0) == b"world"

    def test_smaller_updates_content(self):
        page = SlottedPage()
        page.insert_tuple(b"hello world")
        page.update_tuple(0, b"hi")
        assert page.get_tuple(0) == b"hi"

    def test_larger_leaves_content_unchanged(self):
        page = SlottedPage()
        page.insert_tuple(b"hi")
        page.update_tuple(0, b"hello world")
        assert page.get_tuple(0) == b"hi"

    def test_update_does_not_change_num_slots(self):
        page = SlottedPage()
        page.insert_tuple(b"data")
        page.update_tuple(0, b"new!")
        assert page.num_slots == 1

    def test_in_place_update_does_not_consume_free_space(self):
        page = SlottedPage()
        page.insert_tuple(b"original")
        free_before = page.free_space()
        page.update_tuple(0, b"updated!")   # same length
        assert page.free_space() == free_before

    def test_smaller_update_does_not_consume_free_space(self):
        page = SlottedPage()
        page.insert_tuple(b"hello world")
        free_before = page.free_space()
        page.update_tuple(0, b"hi")
        assert page.free_space() == free_before

    def test_smaller_update_shrinks_slot_length(self):
        page = SlottedPage()
        page.insert_tuple(b"hello world")   # 11 bytes
        page.update_tuple(0, b"hi")         # 2 bytes
        # Reading back must give exactly the new content, not the old bytes.
        assert page.get_tuple(0) == b"hi"
        assert len(page.get_tuple(0)) == 2

    def test_update_tombstoned_slot_raises(self):
        page = SlottedPage()
        page.insert_tuple(b"data")
        page.delete_tuple(0)
        with pytest.raises(ValueError, match="tombstoned"):
            page.update_tuple(0, b"new")

    def test_update_out_of_range_raises(self):
        page = SlottedPage()
        with pytest.raises(IndexError):
            page.update_tuple(0, b"data")

    def test_update_does_not_disturb_adjacent_slot(self):
        page = SlottedPage()
        page.insert_tuple(b"first tuple")
        page.insert_tuple(b"second tuple")
        page.update_tuple(0, b"changed!!!!!")
        assert page.get_tuple(1) == b"second tuple"

    def test_roundtrip_with_encode_decode(self):
        col_types = ["INT", "TEXT"]
        page = SlottedPage()
        page.insert_tuple(encode_tuple([1, "Alice"], col_types))
        new_encoded = encode_tuple([1, "Bob"], col_types)
        assert page.update_tuple(0, new_encoded) is True
        assert decode_tuple(page.get_tuple(0), col_types) == [1, "Bob"]


# ---------------------------------------------------------------------------
# SlottedPage — iter_tuples
# ---------------------------------------------------------------------------

class TestIterTuples:
    def test_empty_page_yields_nothing(self):
        page = SlottedPage()
        assert list(page.iter_tuples()) == []

    def test_yields_all_live_tuples(self):
        page = SlottedPage()
        page.insert_tuple(b"a")
        page.insert_tuple(b"b")
        page.insert_tuple(b"c")
        results = list(page.iter_tuples())
        assert len(results) == 3

    def test_yields_correct_slot_ids(self):
        page = SlottedPage()
        page.insert_tuple(b"a")
        page.insert_tuple(b"b")
        slot_ids = [sid for sid, _ in page.iter_tuples()]
        assert slot_ids == [0, 1]

    def test_skips_tombstoned_slots(self):
        page = SlottedPage()
        page.insert_tuple(b"keep")
        page.insert_tuple(b"delete")
        page.insert_tuple(b"keep too")
        page.delete_tuple(1)
        results = list(page.iter_tuples())
        assert len(results) == 2
        slot_ids = [sid for sid, _ in results]
        assert slot_ids == [0, 2]


# ---------------------------------------------------------------------------
# SlottedPage — round-trip with encode/decode
# ---------------------------------------------------------------------------

class TestSlottedPageRoundtrip:
    def test_int_roundtrip(self):
        col_types = ["INT"]
        page = SlottedPage()
        page.insert_tuple(encode_tuple([99], col_types))
        assert decode_tuple(page.get_tuple(0), col_types) == [99]

    def test_mixed_roundtrip(self):
        col_types = ["INT", "TEXT", "FLOAT"]
        row = [1, "Alice", 9.75]
        page = SlottedPage()
        page.insert_tuple(encode_tuple(row, col_types))
        result = decode_tuple(page.get_tuple(0), col_types)
        assert result[0] == 1
        assert result[1] == "Alice"
        assert result[2] == pytest.approx(9.75)

    def test_multiple_rows_roundtrip(self):
        col_types = ["INT", "TEXT"]
        rows = [[1, "Alice"], [2, "Bob"], [3, "Carol"]]
        page = SlottedPage()
        for row in rows:
            page.insert_tuple(encode_tuple(row, col_types))
        for slot_id, (expected_id, expected_name) in enumerate(rows):
            result = decode_tuple(page.get_tuple(slot_id), col_types)
            assert result == [expected_id, expected_name]

    def test_delete_and_reinsert_roundtrip(self):
        col_types = ["TEXT"]
        page = SlottedPage()
        page.insert_tuple(encode_tuple(["original"], col_types))
        page.delete_tuple(0)
        page.insert_tuple(encode_tuple(["new"], col_types))
        assert page.get_tuple(0) is None  # tombstone
        assert decode_tuple(page.get_tuple(1), col_types) == ["new"]

    def test_get_data_restores_page(self):
        col_types = ["INT", "TEXT"]
        page = SlottedPage(page_id=5)
        page.insert_tuple(encode_tuple([42, "hello"], col_types))
        restored = SlottedPage(data=page.get_data())
        assert restored.page_id == 5
        assert restored.num_slots == 1
        assert decode_tuple(restored.get_tuple(0), col_types) == [42, "hello"]


# ---------------------------------------------------------------------------
# PageFile
# ---------------------------------------------------------------------------

class TestPageFile:
    def test_fresh_file_has_zero_pages(self, tmp_path):
        pf = PageFile(str(tmp_path / "t.db"))
        assert pf.page_count() == 0

    def test_append_page_returns_zero_first(self, tmp_path):
        pf = PageFile(str(tmp_path / "t.db"))
        assert pf.append_page() == 0

    def test_append_page_returns_incrementing_ids(self, tmp_path):
        pf = PageFile(str(tmp_path / "t.db"))
        assert pf.append_page() == 0
        assert pf.append_page() == 1
        assert pf.append_page() == 2

    def test_page_count_reflects_appends(self, tmp_path):
        pf = PageFile(str(tmp_path / "t.db"))
        pf.append_page()
        pf.append_page()
        assert pf.page_count() == 2

    def test_file_size_is_pages_times_page_size(self, tmp_path):
        path = str(tmp_path / "t.db")
        pf = PageFile(path)
        pf.append_page()
        pf.append_page()
        assert os.path.getsize(path) == 2 * PAGE_SIZE

    def test_write_and_read_page(self, tmp_path):
        pf = PageFile(str(tmp_path / "t.db"))
        page = SlottedPage(page_id=0)
        page.insert_tuple(b"hello page")
        pf.append_page()
        pf.write_page(0, page.get_data())
        restored = SlottedPage(data=pf.read_page(0))
        assert restored.get_tuple(0) == b"hello page"

    def test_multiple_pages_are_independent(self, tmp_path):
        pf = PageFile(str(tmp_path / "t.db"))
        p0 = SlottedPage(page_id=0)
        p0.insert_tuple(b"page zero data")
        p1 = SlottedPage(page_id=1)
        p1.insert_tuple(b"page one data")
        pf.append_page()
        pf.append_page()
        pf.write_page(0, p0.get_data())
        pf.write_page(1, p1.get_data())
        assert SlottedPage(data=pf.read_page(0)).get_tuple(0) == b"page zero data"
        assert SlottedPage(data=pf.read_page(1)).get_tuple(0) == b"page one data"

    def test_read_out_of_range_raises(self, tmp_path):
        pf = PageFile(str(tmp_path / "t.db"))
        with pytest.raises(IndexError):
            pf.read_page(0)

    def test_write_out_of_range_raises(self, tmp_path):
        pf = PageFile(str(tmp_path / "t.db"))
        with pytest.raises(IndexError):
            pf.write_page(0, bytes(PAGE_SIZE))

    def test_write_wrong_size_raises(self, tmp_path):
        pf = PageFile(str(tmp_path / "t.db"))
        pf.append_page()
        with pytest.raises(ValueError, match="exactly"):
            pf.write_page(0, b"too short")

    def test_creates_directory_if_missing(self, tmp_path):
        nested = str(tmp_path / "sub" / "dir" / "t.db")
        pf = PageFile(nested)
        assert pf.page_count() == 0

    def test_page_file_survives_reopen(self, tmp_path):
        path = str(tmp_path / "t.db")
        pf1 = PageFile(path)
        pf1.append_page()
        page = SlottedPage(page_id=0)
        page.insert_tuple(b"persistent")
        pf1.write_page(0, page.get_data())

        pf2 = PageFile(path)
        assert pf2.page_count() == 1
        assert SlottedPage(data=pf2.read_page(0)).get_tuple(0) == b"persistent"
