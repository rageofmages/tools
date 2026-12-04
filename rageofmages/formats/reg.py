"""Read strings, integers, and integer arrays from Rage of Mages `.reg` files."""

import struct

import rageofmages.formats.res


RegistryValue = int | str | tuple[int, ...]


def read_registry(data: bytes, *, encoding: str = "cp1252") -> dict[str, RegistryValue]:
    """Return registry settings keyed by their lowercase, slash-separated paths."""
    if len(data) < rageofmages.formats.res.HEADER.size:
        raise ValueError("Truncated registry header")
    magic, root, root_count, tag, count, _ = rageofmages.formats.res.HEADER.unpack_from(data)
    size_offset = rageofmages.formats.res.HEADER.size + count * rageofmages.formats.res.DIRECTORY_ENTRY.size
    if magic != rageofmages.formats.res.MAGIC or tag != 17 or size_offset + 4 > len(data):
        raise ValueError("Invalid registry header")
    (size,) = struct.unpack_from("<I", data, size_offset)
    base = size_offset + 4
    if base + size != len(data):
        raise ValueError("Invalid registry payload size")

    result: dict[str, RegistryValue] = {}
    for name, offset, length, kind in rageofmages.formats.res.directory_entries(
        data, rageofmages.formats.res.HEADER.size, count, root, root_count
    ):
        if kind == 0:
            if offset + length > size:
                raise ValueError(f"Invalid registry string {name}")
            value = data[base + offset : base + offset + length].split(b"\0", 1)[0]
            result[name] = value.decode(encoding)
        elif kind == 2:
            result[name] = offset
        elif kind == 6:
            if length % 4 or offset + length > size:
                raise ValueError(f"Invalid registry integer array {name}")
            result[name] = struct.unpack_from(f"<{length // 4}i", data, base + offset)
    return result
