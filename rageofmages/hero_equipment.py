"""Select a placed hero's sprite sheet from their equipped items."""

import collections.abc
import itertools

import rageofmages.formats.data
import rageofmages.formats.reg
import rageofmages.formats.res
import rageofmages.portrait_equipment
import rageofmages.units


# Sprite modes for the stock weapon shapes, indexed by item shape ID.
WEAPON_MODES = (
    "unarmed", "unarmed", "swordsman", "swordsman", "swordsman", "swordsman", "swordsman2h",
    "clubman", "clubman", "clubman", "clubman", "axeman", "axeman2h", "mage_st", "mage_st",
    "pikeman", "pikeman", "pikeman", "axeman", "axeman2h", "archer", "archer", "xbowman",
    "", "", "", "swordsman",
)
MODE_CLASSES = {
    "unarmed": 1, "unarmed_": 2, "swordsman": 3, "swordsman_": 4, "swordsman2h": 5,
    "axeman": 7, "axeman_": 8, "axeman2h": 9, "clubman": 10, "clubman_": 11,
    "pikeman": 12, "pikeman_": 13, "archer": 14, "xbowman": 15, "mage": 23, "mage_st": 24,
}
WEAPON, SHIELD, CHEST_ARMOR = 1, 2, 8


def hero_sprite(
    graphics: rageofmages.formats.res.ResourceArchive,
    tables: rageofmages.formats.data.ItemTables,
    npc: rageofmages.formats.data.NpcEntry,
    map_equipment: collections.abc.Iterable[int],
    pose: rageofmages.units.UnitPose,
) -> tuple[int, str] | None:
    """Resolve the animation class and sprite sheet for a placed hero."""
    defaults = (
        code
        for index, name in enumerate(npc.equipment)
        if name and (code := rageofmages.portrait_equipment.item_code(tables, name))
        and (code >> 8 & 15) == (index + 1 if index < 2 else CHEST_ARMOR)
    )
    hand_slots = {WEAPON: tables.weapons, SHIELD: tables.shields}
    role = 2 if npc.is_mage else 1
    equipped: dict[int, int] = {}
    for code in itertools.chain(defaults, map_equipment):
        category, shape = (code >> 8) & 15, code & 31
        if not 1 <= category <= 13:
            continue
        entries = hand_slots.get(category, tables.armors)
        if not 1 <= shape <= len(entries):
            continue
        values = entries[shape - 1].values
        if category not in hand_slots:
            category = int(values[4])
            if category != CHEST_ARMOR:
                continue
        if not int(values[15]) & role:
            continue
        if category == WEAPON and values[14] == 2:
            equipped.pop(SHIELD, None)
        elif category == SHIELD and WEAPON in equipped:
            if tables.weapons[(equipped[WEAPON] & 31) - 1].values[14] == 2:
                del equipped[WEAPON]
        equipped[category] = code

    if pose is rageofmages.units.UnitPose.STANDING:
        weapon_shape = equipped.get(WEAPON, 0) & 31
        mode = WEAPON_MODES[weapon_shape] if weapon_shape < len(WEAPON_MODES) else ""
        if SHIELD in equipped:
            mode += "_"
        if npc.is_mage and mode == "unarmed":
            mode = "mage"
    else:
        mode = "mage_st" if npc.is_mage else "unarmed"
    class_id = MODE_CLASSES.get(mode)
    if class_id is None:
        return None

    directory = "heroes" if npc.is_mage else "heroes_l"
    if not npc.is_mage and CHEST_ARMOR in equipped:
        material_paths = rageofmages.formats.reg.read_registry(graphics.read("units/material.reg"))
        material = (equipped[CHEST_ARMOR] >> 12) & 15
        directory = str(material_paths.get(f"material{material}/path", "heroes")).lower()
    path = f"{directory}/{mode}/sprites"
    if f"units/{path}.256" not in graphics.members:
        return None
    return class_id, path
