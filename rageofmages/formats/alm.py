"""Read terrain and placements from original Rage of Mages `.alm` files."""

import collections.abc
import dataclasses
import pathlib
import struct

import rageofmages.formats.res


MAP_HEADER = struct.Struct("<4s4I")
SECTION_HEADER = struct.Struct("<5I")
STRUCTURE_RECORD = struct.Struct("<iiIHIH")
PLAYER_RECORD = struct.Struct("<I72x")
UNIT_PREFIX = struct.Struct("<iih")
NECROMANCER_UNIT_RECORD = struct.Struct("<iih2xI4xih10xhhH6x")
SACK_HEADER = struct.Struct("<Iiii")
SACK_ITEM = struct.Struct("<IHI")
ITEM_EXTENSION_HEADER = struct.Struct("<ii5HI")
ITEM_MODIFIER = struct.Struct("<HI")
FIRST_GAME_MAP_VERSION = 0x3de
NECROMANCER_MAP_VERSIONS = (1300, 1600)
NECROMANCER_NPC_FLAG = 0x10
VARIABLE_STRUCTURE_FLAG = 0x01000000
UNIT_COUNT_OFFSET = 36
SACK_COUNT_OFFSET = 44
FIXED_POINT_SCALE = 256


@dataclasses.dataclass(frozen=True)
class Section:
    type: int
    size: int
    payload_offset: int


@dataclasses.dataclass(frozen=True)
class AlmMap:
    path: pathlib.Path
    width: int
    height: int
    tiles: tuple[int, ...]
    heights: bytes
    sections: tuple[Section, ...]
    version: int = FIRST_GAME_MAP_VERSION
    _member_data: bytes | None = dataclasses.field(default=None, compare=False, repr=False)

    @property
    def is_necromancer(self) -> bool:
        return self.version in NECROMANCER_MAP_VERSIONS

    def tile_at(self, x: int, y: int) -> int:
        return self.tiles[y * self.width + x]

    def read_section(self, kind: int) -> bytes | None:
        section = next((section for section in self.sections if section.type == kind), None)
        if section is None:
            return None

        if self._member_data is None:
            with self.path.open("rb") as source:
                source.seek(section.payload_offset)
                data = source.read(section.size)
        else:
            start = section.payload_offset
            data = self._member_data[start : start + section.size]
        if len(data) != section.size:
            raise ValueError(f"Truncated map section {kind} in {self.path}")
        return data


@dataclasses.dataclass(frozen=True)
class MapObject:
    x: int
    y: int
    class_id: int


@dataclasses.dataclass(frozen=True)
class MapStructure:
    x: int
    y: int
    class_id: int
    health_percent: int
    owner: int
    object_id: int
    size_override: tuple[int, int] | None = None
    position_fixed: tuple[int, int] | None = dataclasses.field(default=None, compare=False, repr=False)


@dataclasses.dataclass(frozen=True)
class MapUnit:
    x_fixed: int
    y_fixed: int
    class_id: int
    unit_id: int
    owner: int
    raw: bytes
    initial_hp: int = -1
    server_id: int | None = None
    is_npc: bool = False

    @property
    def x(self) -> float:
        return self.x_fixed / FIXED_POINT_SCALE

    @property
    def y(self) -> float:
        return self.y_fixed / FIXED_POINT_SCALE

    @property
    def grade(self) -> int:
        if self.server_id is not None:
            return struct.unpack_from("<h", self.raw, UNIT_PREFIX.size)[0]
        return self.raw[10]

    @property
    def scenario_npc_id(self) -> int | None:
        if self.server_id is None and self.class_id < 26 and struct.unpack_from("<I", self.raw, 12)[0] & 1:
            return self.grade
        return None


@dataclasses.dataclass(frozen=True)
class MapSackItem:
    code: int
    flags: int
    extension_id: int


@dataclasses.dataclass(frozen=True)
class MapItemModifier:
    raw_effect_id: int
    value: int

    @property
    def effect_id(self) -> int:
        return 49 if self.raw_effect_id == 41 else self.raw_effect_id & 0xff


@dataclasses.dataclass(frozen=True)
class MapItemExtension:
    extension_id: int
    stored_slot: int | None
    map_x: int
    map_y: int
    special_effect_id: int | None
    special_arg: int
    special_parameter: int
    spell_id: int
    spell_level: int
    modifiers: tuple[MapItemModifier, ...]

    @property
    def applies_to_sack_item(self) -> bool:
        """Return whether the position permits applying this extension to a linked item."""
        return self.map_x == 0 and self.map_y == 0


@dataclasses.dataclass(frozen=True)
class MapSack:
    x_fixed: int
    y_fixed: int
    sack_id: int
    items: tuple[MapSackItem, ...]
    gold: int

    @property
    def x(self) -> float:
        return self.x_fixed / FIXED_POINT_SCALE

    @property
    def y(self) -> float:
        return self.y_fixed / FIXED_POINT_SCALE


def read_alm(path: pathlib.Path) -> AlmMap:
    return _parse_alm(path, path.read_bytes())


def read_alm_member(archive: rageofmages.formats.res.ResourceArchive, name: str) -> AlmMap:
    """Read an `.alm` member directly from a resource archive."""
    name = name.replace("\\", "/")
    data = archive.read(name.lower())
    map_data = _parse_alm(pathlib.Path(name), data)
    return dataclasses.replace(map_data, _member_data=data)


def _parse_alm(path: pathlib.Path, data: bytes) -> AlmMap:
    if len(data) < MAP_HEADER.size:
        raise ValueError(f"Truncated map header in {path}")
    magic, header_size, _, section_count, version = MAP_HEADER.unpack_from(data)
    if magic != b"M7R\0" or header_size != MAP_HEADER.size:
        raise ValueError(f"Invalid map header in {path}")

    sections = []
    offset = header_size
    is_necromancer = version in NECROMANCER_MAP_VERSIONS
    section_markers = (5, 7) if is_necromancer else (7,)
    for _ in range(section_count):
        if offset + SECTION_HEADER.size > len(data):
            raise ValueError(f"Truncated map section at {offset:#x} in {path}")
        marker, size_of_header, size, kind, _ = SECTION_HEADER.unpack_from(data, offset)
        payload_offset = offset + size_of_header
        if is_necromancer and kind == 0:
            # The stored length omits four of Necromancer's added metadata words.
            size += 16
        if marker not in section_markers or size_of_header != SECTION_HEADER.size or payload_offset + size > len(data):
            raise ValueError(f"Invalid map section at {offset:#x} in {path}")
        sections.append(Section(kind, size, payload_offset))
        offset = payload_offset + size
    if offset != len(data):
        raise ValueError(f"Unexpected data after the last map section in {path}")

    by_kind = {section.type: section for section in sections}
    if not {0, 1, 2} <= by_kind.keys() or by_kind[0].size < 8:
        raise ValueError(f"Required terrain sections are missing in {path}")
    width, height = struct.unpack_from("<II", data, by_kind[0].payload_offset)
    size = width * height
    if not size or by_kind[1].size != 2 * size or by_kind[2].size != size:
        raise ValueError(f"Invalid terrain dimensions or section sizes in {path}")

    tiles = struct.unpack_from(f"<{size}H", data, by_kind[1].payload_offset)
    start = by_kind[2].payload_offset
    return AlmMap(path, width, height, tiles, data[start : start + size], tuple(sections), version)


def read_objects(map_data: AlmMap) -> list[MapObject]:
    """Read the section 3 object grid using zero-based registry IDs."""
    data = map_data.read_section(3)
    if data is None:
        return []
    if len(data) != map_data.width * map_data.height:
        raise ValueError(f"Invalid object grid size in {map_data.path}")
    return [
        MapObject(index % map_data.width, index // map_data.width, value - 1)
        for index, value in enumerate(data)
        if value
    ]


def read_structures(map_data: AlmMap) -> list[MapStructure]:
    """Return section 4 structure placements in integer tile coordinates."""
    data = map_data.read_section(4)
    if data is None:
        return []

    structures: list[MapStructure] = []
    offset = 0
    while offset < len(data):
        if offset + STRUCTURE_RECORD.size > len(data):
            raise ValueError(f"Truncated structure record in {map_data.path}")
        x, y, class_id, health, owner, object_id = STRUCTURE_RECORD.unpack_from(data, offset)
        offset += STRUCTURE_RECORD.size
        size_override = None
        if class_id == 33 or (map_data.is_necromancer and class_id & VARIABLE_STRUCTURE_FLAG):
            if offset + 8 > len(data):
                raise ValueError(f"Truncated variable structure size in {map_data.path}")
            class_id = 33
            size_override = struct.unpack_from("<II", data, offset)
            offset += 8
        structures.append(MapStructure(x >> 8, y >> 8, class_id, health, owner, object_id, size_override, (x, y)))
    return structures


def _has_stripped_addon_sections(map_data: AlmMap) -> bool:
    # Nival's stripped RoM1 add-ons contain only metadata, terrain, heights, and scenery.
    section_types = tuple(section.type for section in map_data.sections)
    return map_data.version == FIRST_GAME_MAP_VERSION and section_types == (0, 1, 2, 3)


def read_player_palettes(map_data: AlmMap) -> dict[int, int]:
    """Read the section 5 palette indices by one-based player ID."""
    data = map_data.read_section(5)
    if data is None:
        return {}
    if len(data) % PLAYER_RECORD.size:
        raise ValueError(f"Invalid player section size in {map_data.path}")
    return {
        player_id: palette
        for player_id, (palette,) in enumerate(PLAYER_RECORD.iter_unpack(data), start=1)
    }


def read_units(map_data: AlmMap) -> list[MapUnit]:
    """Read section 6 placements and keep their original records for other consumers."""
    data = map_data.read_section(6)
    metadata = map_data.read_section(0)
    if metadata is None or len(metadata) < UNIT_COUNT_OFFSET + 4:
        if not data:
            return []
        raise ValueError(f"Missing unit count in {map_data.path}")

    (count,) = struct.unpack_from("<I", metadata, UNIT_COUNT_OFFSET)
    if not count and not data:
        return []
    if map_data.version > FIRST_GAME_MAP_VERSION and not map_data.is_necromancer:
        raise ValueError(f"Unsupported unit record version {map_data.version} in {map_data.path}")
    if data is None:
        # The stripped add-ons are technically invalid as full maps: their metadata still
        # counts units whose placement section was removed. Render the data they supply.
        if _has_stripped_addon_sections(map_data):
            return []
        raise ValueError(f"Missing unit section in {map_data.path}")

    if map_data.is_necromancer:
        return _read_necromancer_units(map_data, data, count)

    # Versions 951, 985, and 987 each introduced additional fields.
    record_size = 61
    if map_data.version >= 951:
        record_size += 4
    if map_data.version >= 985:
        record_size += 1
    owner_offset = 16
    if map_data.version >= 987:
        record_size += 4
        owner_offset += 4
    if len(data) != count * record_size:
        raise ValueError(f"Invalid unit section size in {map_data.path}")

    units = []
    for offset in range(0, len(data), record_size):
        record = data[offset : offset + record_size]
        x, y, class_id = UNIT_PREFIX.unpack_from(record)
        (owner,) = struct.unpack_from("<i", record, owner_offset)
        (initial_hp,) = struct.unpack_from("<h", record, owner_offset + 12)
        (unit_id,) = struct.unpack_from("<H", record, record_size - 6)
        units.append(MapUnit(x, y, class_id, unit_id, owner, record, initial_hp))
    return units


def _read_necromancer_units(map_data: AlmMap, data: bytes, count: int) -> list[MapUnit]:
    record_size = NECROMANCER_UNIT_RECORD.size
    if len(data) != count * record_size:
        raise ValueError(f"Invalid unit section size in {map_data.path}")

    units = []
    for offset in range(0, len(data), record_size):
        record = data[offset : offset + record_size]
        x, y, class_id, flags, server_id, owner, initial_hp, max_hp, unit_id = NECROMANCER_UNIT_RECORD.unpack(record)
        is_npc = bool(flags & NECROMANCER_NPC_FLAG)
        if is_npc and initial_hp == max_hp:
            initial_hp = -1
        units.append(MapUnit(x, y, class_id, unit_id, owner, record, initial_hp, server_id, is_npc))
    return units


def _read_sack_records(
    map_data: AlmMap, units: list[MapUnit] | None
) -> collections.abc.Iterator[tuple[int, MapSack]]:
    data = map_data.read_section(8)
    metadata = map_data.read_section(0)
    if metadata is None or len(metadata) < SACK_COUNT_OFFSET + 4:
        if not data:
            return
        raise ValueError(f"Missing sack count in {map_data.path}")

    (count,) = struct.unpack_from("<I", metadata, SACK_COUNT_OFFSET)
    if not count and not data:
        return
    if map_data.version > FIRST_GAME_MAP_VERSION and not map_data.is_necromancer:
        raise ValueError(f"Unsupported sack record version {map_data.version} in {map_data.path}")
    if data is None:
        # Quest and Twins have the same invalid metadata for sacks: a count but no section.
        if _has_stripped_addon_sections(map_data):
            return
        raise ValueError(f"Missing sack section in {map_data.path}")

    # The unit section can replace the sack's original owner tag.
    inventory_offset = 20
    if map_data.is_necromancer:
        inventory_offset = 28
    elif map_data.version >= 987:
        inventory_offset = 24
    owners = {
        struct.unpack_from("<I", unit.raw, inventory_offset)[0]: unit.unit_id
        for unit in (read_units(map_data) if units is None else units)
    }

    has_gold = map_data.version >= 989
    header_size = SACK_HEADER.size + 4 * has_gold
    offset = 0
    for sack_id in range(1, count + 1):
        if offset + header_size > len(data):
            raise ValueError(f"Truncated sack header in {map_data.path}")
        item_count, owner, x, y = SACK_HEADER.unpack_from(data, offset)
        gold = struct.unpack_from("<i", data, offset + SACK_HEADER.size)[0] if has_gold else 0
        offset += header_size
        end = offset + item_count * SACK_ITEM.size
        if end > len(data):
            raise ValueError(f"Truncated sack items in {map_data.path}")

        items = tuple(MapSackItem(*item) for item in SACK_ITEM.iter_unpack(data[offset:end]))
        yield owners.get(sack_id, owner), MapSack(x, y, sack_id, items, gold)
        offset = end

    if offset != len(data):
        raise ValueError(f"Unexpected data after the last sack in {map_data.path}")


def read_sacks(map_data: AlmMap, *, units: list[MapUnit] | None = None) -> list[MapSack]:
    """Read section 8 ground sacks and merge sacks on the same tile."""
    sacks: dict[tuple[int, int], MapSack] = {}
    for owner, sack in _read_sack_records(map_data, units):
        if owner:
            continue
        # The game places each ground sack at the center of its tile.
        tile = (sack.x_fixed >> 8 & 0xff, sack.y_fixed >> 8 & 0xff)
        existing = sacks.get(tile)
        if existing is None:
            center_x = tile[0] * FIXED_POINT_SCALE + FIXED_POINT_SCALE // 2
            center_y = tile[1] * FIXED_POINT_SCALE + FIXED_POINT_SCALE // 2
            sacks[tile] = dataclasses.replace(sack, x_fixed=center_x, y_fixed=center_y)
        else:
            sacks[tile] = dataclasses.replace(
                existing, items=existing.items + sack.items, gold=existing.gold + sack.gold
            )
    return list(sacks.values())


def read_unit_equipment(map_data: AlmMap, units: list[MapUnit]) -> dict[int, list[int]]:
    """Read the item codes marked as equipped in unit inventories."""
    equipment: dict[int, list[int]] = {}
    for owner, sack in _read_sack_records(map_data, units):
        if owner:
            equipment.setdefault(owner, []).extend(item.code for item in sack.items if item.flags)
    return equipment


def read_item_extensions(map_data: AlmMap) -> dict[int, MapItemExtension]:
    """Read section 9 of an `.alm` file, keyed by the one-based sack item references."""
    data = map_data.read_section(9)
    if data is None:
        return {}
    if map_data.version > FIRST_GAME_MAP_VERSION and not map_data.is_necromancer:
        raise ValueError(f"Unsupported item extension version {map_data.version} in {map_data.path}")
    if len(data) < 4:
        raise ValueError(f"Truncated item extension count in {map_data.path}")

    (count,) = struct.unpack_from("<I", data)
    slot_size = 4 if map_data.version >= 0x3de else 0
    extensions = {}
    offset = 4
    for extension_id in range(1, count + 1):
        header_offset = offset + slot_size
        start = header_offset + ITEM_EXTENSION_HEADER.size
        if start > len(data):
            raise ValueError(f"Truncated item extension header in {map_data.path}")
        stored_slot = struct.unpack_from("<i", data, offset)[0] if slot_size else None
        x, y, special, arg, parameter, spell, level, modifier_count = ITEM_EXTENSION_HEADER.unpack_from(
            data, header_offset
        )
        end = start + modifier_count * ITEM_MODIFIER.size
        if end > len(data):
            raise ValueError(f"Truncated item extension modifiers in {map_data.path}")
        modifiers = tuple(MapItemModifier(*modifier) for modifier in ITEM_MODIFIER.iter_unpack(data[start:end]))
        extensions[extension_id] = MapItemExtension(
            extension_id,
            stored_slot,
            x,
            y,
            (special + 43) & 0xff if special else None,
            arg & 0xff,
            parameter & 0xff,
            spell,
            level,
            modifiers,
        )
        offset = end

    if offset != len(data):
        raise ValueError(f"Unexpected data after the last item extension in {map_data.path}")
    return extensions
