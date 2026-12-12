"""Resolve the equipment authored for a Rage of Mages NPC portrait."""

import dataclasses

import rageofmages.formats.data
import rageofmages.formats.res


@dataclasses.dataclass(frozen=True)
class PortraitEquipment:
    name: str
    class_id: int
    face: int
    female: bool
    item_codes: tuple[int, ...]


def _named_prefix(
    text: str, entries: tuple[rageofmages.formats.data.TableEntry, ...], default: int
) -> tuple[int, str]:
    # Later entries take precedence, as in the game's class and material lookup.
    for index in reversed(range(len(entries))):
        prefix = entries[index].name.casefold() + " "
        if text.startswith(prefix):
            return index, text[len(prefix):]
    return default, text


def _shape_id(name: str, entries: tuple[rageofmages.formats.data.TableEntry, ...]) -> int:
    for index in reversed(range(len(entries))):
        if name == entries[index].name.casefold():
            return index + 1
    return 0


def item_code(tables: rageofmages.formats.data.ItemTables, item: str) -> int:
    """Resolve an authored equipment name to its item code."""
    # Effects change item statistics but use the same picture as the base item.
    name = " ".join(item.partition("{")[0].casefold().split())
    quality, name = _named_prefix(name, tables.classes, 0)
    material, name = _named_prefix(name, tables.materials, 15)
    material_name = tables.materials[material].name.casefold()
    shape_prefix = ""
    if "leather" in material_name:
        shape_prefix = "soft "
    elif "wood" in material_name:
        shape_prefix = "wooden "

    base = material << 12 | quality << 5
    armor = _shape_id(shape_prefix + name, tables.armors)
    if armor:
        category = int(tables.armors[armor - 1].values[4])
        return base | category << 8 | armor
    weapon = _shape_id(name, tables.weapons)
    if weapon:
        return base | 0x100 | weapon
    shield = _shape_id(shape_prefix + name.removesuffix(" shield"), tables.shields)
    if shield:
        return base | 0x200 | shield
    magic = _shape_id(name, tables.magic_items)
    return 0xe00 | magic if magic else 0


def read_portrait_equipment(
    world: rageofmages.formats.res.ResourceArchive, data_id: int, *, chapter: rageofmages.formats.data.Chapter
) -> PortraitEquipment:
    """Return the NPC profile and original item codes for a data.bin server ID."""
    tables = rageofmages.formats.data.read_item_tables(world.read("data/data.bin"), chapter=chapter)
    for npc in tables.npcs:
        if npc.server_id == data_id:
            # The original item parser skips names it cannot resolve.
            codes = tuple(code for item in npc.equipment if item and (code := item_code(tables, item)))
            return PortraitEquipment(npc.name, npc.class_id, npc.face, npc.female, codes)
    raise ValueError(f"No NPC with data.bin ID {data_id}")
