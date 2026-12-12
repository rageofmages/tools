"""Read item, spell, and unit tables in the original Rage of Mages `data.bin`."""

import dataclasses
import struct
import typing


Chapter = typing.Literal["mystery", "necromancer"]


@dataclasses.dataclass(frozen=True)
class TableEntry:
    name: str
    values: tuple[float | int, ...]


@dataclasses.dataclass(frozen=True)
class EquipmentEntry(TableEntry):
    allowed: frozenset[tuple[int, int]]
    strings: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class MagicItemEntry(TableEntry):
    flag: int
    text: str


@dataclasses.dataclass(frozen=True)
class SpellEntry(TableEntry):
    text: str


@dataclasses.dataclass(frozen=True)
class MonsterEntry:
    server_id: int
    class_id: int
    grade: int


@dataclasses.dataclass(frozen=True)
class NpcEntry:
    name: str
    server_id: int
    class_id: int
    face: int
    female: bool
    equipment: tuple[str, ...]
    is_mage: bool = False


@dataclasses.dataclass(frozen=True)
class ItemTables:
    classes: tuple[TableEntry, ...]
    materials: tuple[TableEntry, ...]
    effects: tuple[TableEntry, ...]
    armors: tuple[EquipmentEntry, ...]
    shields: tuple[EquipmentEntry, ...]
    weapons: tuple[EquipmentEntry, ...]
    magic_items: tuple[MagicItemEntry, ...]
    spells: tuple[SpellEntry, ...]
    npcs: tuple[NpcEntry, ...] = ()
    monsters: tuple[MonsterEntry, ...] = ()


class _ArchiveReader:
    def __init__(self, data: bytes, encoding: str) -> None:
        self.data = data
        self.encoding = encoding
        self.offset = 0

    def _read(self, size: int) -> bytes:
        end = self.offset + size
        if end > len(self.data):
            raise ValueError(f"Truncated data.bin at offset {self.offset:#x}")
        data = self.data[self.offset:end]
        self.offset = end
        return data

    def _uint(self, size: int) -> int:
        return int.from_bytes(self._read(size), "little")

    def _count(self) -> int:
        count = self._uint(2)
        return self._uint(4) if count == 0xffff else count

    def _string_length(self) -> int | None:
        length = self._uint(1)
        if length != 0xff:
            return length
        length = self._uint(2)
        if length == 0xfffe:
            return None
        return self._uint(4) if length == 0xffff else length

    def _string(self) -> str:
        length = self._string_length()
        if length is not None:
            return self._read(length).decode(self.encoding)

        length = self._string_length()
        if length is None:
            raise ValueError(f"Invalid Unicode string length in data.bin at offset {self.offset:#x}")
        return self._read(length * 2).decode("utf-16le")

    def string_array(self) -> tuple[str, ...]:
        return tuple(self._string() for _ in range(self._count()))

    def read_shapes(self) -> tuple[TableEntry, ...]:
        return tuple(TableEntry(self._string(), struct.unpack("<9d", self._read(72))) for _ in range(self._uint(4)))

    def _read_values(self) -> tuple[int, ...]:
        count = self._count()
        return struct.unpack(f"<{count}I", self._read(count * 4))

    def read_effects(self) -> tuple[TableEntry, ...]:
        return tuple(TableEntry(self._string(), self._read_values()) for _ in range(self._uint(4)))

    def _read_equipment(self, class_count: int) -> EquipmentEntry:
        name, values = self._string(), self._read_values()
        masks = struct.unpack(f"<{class_count}H", self._read(class_count * 2))
        allowed = frozenset(
            (class_index, material_index)
            for class_index, mask in enumerate(masks)
            for material_index in range(16)
            if mask & (1 << material_index)
        )
        return EquipmentEntry(name, values, allowed, self.string_array())

    def read_equipment(self, class_count: int) -> tuple[EquipmentEntry, ...]:
        return tuple(self._read_equipment(class_count) for _ in range(1, self._uint(4)))

    def read_magic_items(self) -> tuple[MagicItemEntry, ...]:
        return tuple(
            MagicItemEntry(self._string(), self._read_values(), self._uint(1), self._string())
            for _ in range(1, self._uint(4))
        )

    def skip_buildings(self) -> None:
        self.string_array()
        for _ in range(1, self._uint(4)):
            self._string()
            self._read(self._count() * 4)

    def read_monsters(self, chapter: Chapter) -> tuple[MonsterEntry, ...]:
        self.string_array()
        monsters = []
        value_count = 62 if chapter == "necromancer" else 55
        for _ in range(1, self._uint(4)):
            name, values = self._string(), self._read_values()
            self._string()
            self._string()
            expected = value_count if name else 0
            if len(values) != expected:
                raise ValueError(f"Invalid {chapter} monster {name!r}: expected {expected} values, got {len(values)}")
            if name and chapter == "necromancer":
                monsters.append(MonsterEntry(values[55], values[29], values[30]))
        return tuple(monsters)

    def read_npcs(self) -> tuple[NpcEntry, ...]:
        self.string_array()
        npcs = []
        for _ in range(1, self._uint(4)):
            name, values = self._string(), self._read_values()
            equipment = tuple(self._string() for _ in range(10))
            expected = 26 if name else 0
            if len(values) != expected:
                raise ValueError(f"Invalid NPC {name!r}: expected {expected} values, got {len(values)}")
            if name:
                # The serialized server ID is independent of the NPC's row number.
                is_mage = 0 < (values[5] & 0xffff) < 0x8000
                npcs.append(NpcEntry(name, values[24], values[16], values[17], values[18] == 1, equipment, is_mage))
        return tuple(npcs)

    def read_spells(self) -> tuple[SpellEntry, ...]:
        return tuple(SpellEntry(self._string(), self._read_values(), self._string()) for _ in range(1, self._uint(4)))


def read_item_tables(data: bytes, *, chapter: Chapter, encoding: str = "cp1252") -> ItemTables:
    """Read item, spell, and unit tables in `data.bin`.

    Equipment, magic item, and spell tuples start with game entry 1 because entry 0 is not serialized.
    """
    if chapter not in ("mystery", "necromancer"):
        raise ValueError(f"Unknown chapter {chapter!r}")
    reader = _ArchiveReader(data, encoding)
    reader.string_array()
    classes = reader.read_shapes()
    materials = reader.read_shapes()
    reader.string_array()
    effects = reader.read_effects()
    reader.string_array()
    armors = reader.read_equipment(len(classes))
    shields = reader.read_equipment(len(classes))
    weapons = reader.read_equipment(len(classes))
    reader.string_array()
    magic_items = reader.read_magic_items()
    monsters = reader.read_monsters(chapter)
    npcs = reader.read_npcs()
    reader.skip_buildings()
    reader.string_array()
    spells = reader.read_spells()
    return ItemTables(classes, materials, effects, armors, shields, weapons, magic_items, spells, npcs, monsters)
