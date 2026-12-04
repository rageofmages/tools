"""Read Rage of Mages `.res` archives and their hierarchical directories."""

import collections.abc
import pathlib
import struct


MAGIC = b"&YA1"
HEADER = struct.Struct("<4s5I")
DIRECTORY_ENTRY = struct.Struct("<4I16s")


def directory_entries(
    data: bytes, table: int, count: int, root: int, root_count: int
) -> collections.abc.Iterator[tuple[str, int, int, int]]:
    """Yield each leaf as its lowercase path, offset, length, and kind."""
    if table + count * DIRECTORY_ENTRY.size > len(data):
        raise ValueError("Truncated resource directory")
    seen: set[int] = set()

    def walk(start: int, size: int, prefix: str) -> collections.abc.Iterator[tuple[str, int, int, int]]:
        if start + size > count:
            raise ValueError("Invalid resource directory range")
        for index in range(start, start + size):
            if index in seen:
                raise ValueError("Repeated resource directory entry")
            seen.add(index)
            entry_offset = table + index * DIRECTORY_ENTRY.size
            _, offset, length, kind, label = DIRECTORY_ENTRY.unpack_from(data, entry_offset)
            name = prefix + label.split(b"\0", 1)[0].decode("ascii").lower()
            if kind == 1:
                yield from walk(offset, length, name + "/")
            else:
                yield name, offset, length, kind

    yield from walk(root, root_count, "")
    if len(seen) != count:
        raise ValueError("Unreachable resource directory entries")


class ResourceArchive:
    """Read archive members by their lowercase, slash-separated paths."""

    def __init__(self, path: pathlib.Path) -> None:
        self.data = path.read_bytes()
        if len(self.data) < HEADER.size:
            raise ValueError(f"Truncated resource archive {path}")
        magic, root, root_count, _, table, count = HEADER.unpack_from(self.data)
        if magic != MAGIC:
            raise ValueError(f"Invalid resource archive {path}")
        self.members = {
            name: (offset, size)
            for name, offset, size, kind in directory_entries(self.data, table, count, root, root_count)
            if kind == 0
        }

    def read(self, name: str) -> bytes:
        offset, size = self.members[name]
        if offset + size > len(self.data):
            raise ValueError(f"Truncated resource archive member {name}")
        return self.data[offset : offset + size]
