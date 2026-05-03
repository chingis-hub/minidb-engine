"""
page.py — Binary page format, tuple encoding, and heap-file I/O for the DBMS.

In-memory layer: SlottedPage, encode_tuple, decode_tuple.
Disk layer: PageFile — a flat binary file of fixed-size PAGE_SIZE pages.

Page layout (PAGE_SIZE = 4096 bytes):

    ┌──────────────────────────────────────────┐  byte 0
    │  Header (HEADER_SIZE = 12 bytes)         │
    │  page_id(4) | num_slots(2) |             │
    │  free_start(2) | free_end(2) | pad(2)    │
    ├──────────────────────────────────────────┤  byte 12
    │  Slot 0: offset(2) | length(2)          │  slot dir grows →
    │  Slot 1: offset(2) | length(2)          │
    │  ...                                     │
    ├──────────────────────────────────────────┤  byte free_start
    │              free space                  │
    ├──────────────────────────────────────────┤  byte free_end
    │  ...                                     │  tuples grow ←
    │  Tuple 1 bytes                           │
    │  Tuple 0 bytes                           │
    └──────────────────────────────────────────┘  byte 4096

Slot length == 0 means the slot is tombstoned (logically deleted).

Tuple wire format:

    [null_bitmap: ceil(n_cols/8) bytes]   (all-zero; no NULL support yet)
    per column, in declaration order:
        INT   → big-endian signed 32-bit   (4 bytes)
        FLOAT → big-endian IEEE 754 64-bit (8 bytes)
        TEXT  → big-endian uint16 length   (2 bytes) + UTF-8 bytes
"""

import os
import struct

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

PAGE_SIZE = 4096

# page_id(I=4) | num_slots(H=2) | free_start(H=2) | free_end(H=2) | padding(xx=2)
HEADER_FORMAT = ">IHHHxx"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)   # 12

# tuple_offset(H=2) | tuple_length(H=2)
SLOT_FORMAT = ">HH"
SLOT_SIZE = struct.calcsize(SLOT_FORMAT)        # 4


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class PageFullError(Exception):
    """Raised when a SlottedPage cannot fit a new tuple."""


# ---------------------------------------------------------------------------
# Tuple encoding / decoding
# ---------------------------------------------------------------------------

def encode_tuple(values: list, col_types: list[str]) -> bytes:
    """Encode a row of native-typed values into the binary tuple format.

    Args:
        values:    One value per column, in column declaration order.
                   Types must already match col_types (INT→int, FLOAT→float,
                   TEXT→str), but loose inputs are coerced.
        col_types: Column type strings — "INT", "FLOAT", or "TEXT".

    Returns:
        Raw bytes: null_bitmap + encoded column values.

    Raises:
        ValueError: If a col_type is not recognised.
    """
    n = len(col_types)
    bitmap_size = (n + 7) // 8
    parts: list[bytes] = [bytes(bitmap_size)]   # all-zero null bitmap

    for val, col_type in zip(values, col_types):
        if col_type == "INT":
            parts.append(struct.pack(">i", int(val)))
        elif col_type == "FLOAT":
            parts.append(struct.pack(">d", float(val)))
        elif col_type == "TEXT":
            utf8 = str(val).encode("utf-8")
            parts.append(struct.pack(">H", len(utf8)))
            parts.append(utf8)
        else:
            raise ValueError(f"Unknown column type for encoding: {col_type!r}")

    return b"".join(parts)


def decode_tuple(data: bytes, col_types: list[str]) -> list:
    """Decode binary tuple bytes back into a list of native-typed values.

    Args:
        data:      Raw bytes produced by encode_tuple().
        col_types: Column type strings matching the original encoding.

    Returns:
        List of values with Python types int / float / str.

    Raises:
        ValueError: If a col_type is not recognised.
    """
    n = len(col_types)
    bitmap_size = (n + 7) // 8
    pos = bitmap_size   # skip null bitmap

    values: list = []
    for col_type in col_types:
        if col_type == "INT":
            (val,) = struct.unpack_from(">i", data, pos)
            pos += 4
        elif col_type == "FLOAT":
            (val,) = struct.unpack_from(">d", data, pos)
            pos += 8
        elif col_type == "TEXT":
            (length,) = struct.unpack_from(">H", data, pos)
            pos += 2
            val = data[pos : pos + length].decode("utf-8")
            pos += length
        else:
            raise ValueError(f"Unknown column type for decoding: {col_type!r}")
        values.append(val)

    return values


# ---------------------------------------------------------------------------
# Slotted page
# ---------------------------------------------------------------------------

class SlottedPage:
    """Fixed-size (PAGE_SIZE bytes) slotted page stored as a bytearray.

    The slot directory grows from the end of the header toward the middle;
    tuples pack from the end of the page toward the middle.  The gap between
    them is the free space.

    A slot with length == 0 is a tombstone: get_tuple() returns None for it
    and iter_tuples() skips it.  Space from deleted tuples is not reclaimed
    (no compaction in this step).
    """

    def __init__(self, page_id: int = 0, data: bytes | bytearray | None = None):
        """Create or restore a SlottedPage.

        Args:
            page_id: Logical page identifier; used only when creating a fresh page.
            data:    Existing raw bytes to restore a page from disk.
                     Must be exactly PAGE_SIZE bytes.  When None a blank page is
                     initialised with page_id and empty slot directory.
        """
        if data is not None:
            if len(data) != PAGE_SIZE:
                raise ValueError(
                    f"Page data must be exactly {PAGE_SIZE} bytes, got {len(data)}."
                )
            self._buf = bytearray(data)
        else:
            self._buf = bytearray(PAGE_SIZE)
            struct.pack_into(
                HEADER_FORMAT, self._buf, 0,
                page_id, 0, HEADER_SIZE, PAGE_SIZE,
            )

    # ------------------------------------------------------------------
    # Header helpers
    # ------------------------------------------------------------------

    def _read_header(self) -> tuple[int, int, int, int]:
        return struct.unpack_from(HEADER_FORMAT, self._buf, 0)

    def _write_header(
        self, page_id: int, num_slots: int, free_start: int, free_end: int
    ) -> None:
        struct.pack_into(HEADER_FORMAT, self._buf, 0,
                         page_id, num_slots, free_start, free_end)

    # ------------------------------------------------------------------
    # Slot helpers
    # ------------------------------------------------------------------

    def _slot_byte_offset(self, slot_id: int) -> int:
        return HEADER_SIZE + slot_id * SLOT_SIZE

    def _read_slot(self, slot_id: int) -> tuple[int, int]:
        return struct.unpack_from(SLOT_FORMAT, self._buf, self._slot_byte_offset(slot_id))

    def _write_slot(self, slot_id: int, offset: int, length: int) -> None:
        struct.pack_into(SLOT_FORMAT, self._buf, self._slot_byte_offset(slot_id),
                         offset, length)

    # ------------------------------------------------------------------
    # Public properties
    # ------------------------------------------------------------------

    @property
    def page_id(self) -> int:
        return self._read_header()[0]

    @property
    def num_slots(self) -> int:
        return self._read_header()[1]

    def free_space(self) -> int:
        """Bytes available for new tuples (including the slot entry overhead)."""
        _, _, free_start, free_end = self._read_header()
        return free_end - free_start

    # ------------------------------------------------------------------
    # Mutations
    # ------------------------------------------------------------------

    def insert_tuple(self, data: bytes) -> int:
        """Append a tuple and return its slot_id.

        Args:
            data: Raw tuple bytes from encode_tuple().

        Returns:
            Slot ID (0-based) assigned to this tuple.

        Raises:
            PageFullError: If the page cannot fit the tuple plus a new slot entry.
        """
        needed = len(data) + SLOT_SIZE
        if self.free_space() < needed:
            raise PageFullError(
                f"Page full: need {needed} bytes, {self.free_space()} available."
            )

        page_id, num_slots, free_start, free_end = self._read_header()

        tuple_offset = free_end - len(data)
        self._buf[tuple_offset:free_end] = data

        slot_id = num_slots
        self._write_slot(slot_id, tuple_offset, len(data))

        self._write_header(page_id, num_slots + 1, free_start + SLOT_SIZE, tuple_offset)

        return slot_id

    def get_tuple(self, slot_id: int) -> bytes | None:
        """Return raw tuple bytes, or None if the slot is tombstoned.

        Raises:
            IndexError: If slot_id >= num_slots.
        """
        if slot_id >= self.num_slots:
            raise IndexError(
                f"slot_id {slot_id} out of range (num_slots={self.num_slots})."
            )
        offset, length = self._read_slot(slot_id)
        if length == 0:
            return None
        return bytes(self._buf[offset : offset + length])

    def delete_tuple(self, slot_id: int) -> None:
        """Tombstone a slot.  Space is not reclaimed.

        Raises:
            IndexError: If slot_id >= num_slots.
        """
        if slot_id >= self.num_slots:
            raise IndexError(
                f"slot_id {slot_id} out of range (num_slots={self.num_slots})."
            )
        self._write_slot(slot_id, 0, 0)

    def update_tuple(self, slot_id: int, data: bytes) -> bool:
        """Overwrite a tuple in place when the new data fits the existing allocation.

        If ``len(data) <=`` original slot length the bytes are written directly
        into the page buffer at the same offset and the slot length is updated.
        No new slot entry is created and the free-space pointers do not change.

        If the new data is larger than the original allocation the page is left
        unchanged and the caller must tombstone the slot and re-insert elsewhere.

        Args:
            slot_id: Target slot (must be live — not tombstoned).
            data:    New raw tuple bytes from encode_tuple().

        Returns:
            True  — written in place; no further action needed.
            False — new data is larger than the allocated slot; caller must
                    call delete_tuple() and re-insert the tuple elsewhere.

        Raises:
            IndexError: If slot_id >= num_slots.
            ValueError: If the slot is tombstoned.
        """
        if slot_id >= self.num_slots:
            raise IndexError(
                f"slot_id {slot_id} out of range (num_slots={self.num_slots})."
            )
        offset, length = self._read_slot(slot_id)
        if length == 0:
            raise ValueError(f"Cannot update tombstoned slot {slot_id}.")
        if len(data) > length:
            return False
        self._buf[offset : offset + len(data)] = data
        self._write_slot(slot_id, offset, len(data))
        return True

    # ------------------------------------------------------------------
    # Iteration and serialisation
    # ------------------------------------------------------------------

    def iter_tuples(self):
        """Yield (slot_id, raw_bytes) for every live (non-tombstoned) tuple."""
        for slot_id in range(self.num_slots):
            data = self.get_tuple(slot_id)
            if data is not None:
                yield slot_id, data

    def get_data(self) -> bytes:
        """Return the full raw page as bytes for writing to disk."""
        return bytes(self._buf)


# ---------------------------------------------------------------------------
# Heap file
# ---------------------------------------------------------------------------

class PageFile:
    """A flat binary file treated as a sequence of fixed-size PAGE_SIZE pages.

    Pages are addressed by zero-based page_id; page P occupies bytes
    [P * PAGE_SIZE, (P+1) * PAGE_SIZE).  The file is created (empty) on first
    access if it does not already exist.

    All methods open and close the file independently so no file handle is
    held between calls.
    """

    def __init__(self, path: str) -> None:
        self._path = path
        dirpath = os.path.dirname(path)
        if dirpath:
            os.makedirs(dirpath, exist_ok=True)
        if not os.path.exists(path):
            open(path, "wb").close()

    def page_count(self) -> int:
        """Return the number of pages currently in the file."""
        return os.path.getsize(self._path) // PAGE_SIZE

    def read_page(self, page_id: int) -> bytearray:
        """Read and return page page_id as a bytearray.

        Raises:
            IndexError: If page_id >= page_count().
        """
        if page_id >= self.page_count():
            raise IndexError(
                f"page_id {page_id} out of range (page_count={self.page_count()})."
            )
        with open(self._path, "rb") as f:
            f.seek(page_id * PAGE_SIZE)
            return bytearray(f.read(PAGE_SIZE))

    def write_page(self, page_id: int, data: bytes | bytearray) -> None:
        """Overwrite page page_id with data.

        Args:
            page_id: Must be < page_count() — use append_page() to extend.
            data:    Must be exactly PAGE_SIZE bytes.

        Raises:
            IndexError: If page_id >= page_count().
            ValueError: If len(data) != PAGE_SIZE.
        """
        if len(data) != PAGE_SIZE:
            raise ValueError(
                f"Page data must be exactly {PAGE_SIZE} bytes, got {len(data)}."
            )
        if page_id >= self.page_count():
            raise IndexError(
                f"page_id {page_id} out of range (page_count={self.page_count()})."
            )
        with open(self._path, "r+b") as f:
            f.seek(page_id * PAGE_SIZE)
            f.write(data)

    def append_page(self) -> int:
        """Append one zero-filled page to the file and return its new page_id."""
        page_id = self.page_count()
        with open(self._path, "ab") as f:
            f.write(bytes(PAGE_SIZE))
        return page_id
