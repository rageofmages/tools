"""Appraise items instantiated in ground sacks in the original Rage of Mages."""

import math

import rageofmages.formats.alm
import rageofmages.formats.data


MYSTERY_MAX_EQUIPMENT_VALUE = 9_999_999
NECROMANCER_MAX_EQUIPMENT_VALUE = 19_999_999
FIXED_PRICE_EFFECT = 1
CAST_SPELL_EFFECT = 41


def _signed_dword(value: int) -> int:
    return value - 0x100000000 if value >= 0x80000000 else value


def _signed_word(value: int) -> int:
    return value - 0x10000 if value >= 0x8000 else value


def _spell_value(tables: rageofmages.formats.data.ItemTables, spell_id: int, column: int) -> int:
    if not 1 <= spell_id <= len(tables.spells):
        raise ValueError(f"Unknown spell {spell_id}")
    return _signed_dword(int(tables.spells[spell_id - 1].values[column]))


def _spell_price_multiplier(spell_level: int) -> float:
    return math.pow(2.0, math.log(_signed_word(spell_level) / 30.0 + 1.0) / math.log(1.2))


def _magic_value(
    tables: rageofmages.formats.data.ItemTables,
    code: int,
    extension: rageofmages.formats.alm.MapItemExtension | None,
    *,
    necromancer: bool,
) -> int:
    magic_id = code & 0xff
    if not 1 <= magic_id <= len(tables.magic_items):
        raise ValueError(f"Unknown magic item {code & 0xffff:#06x}")
    magic_item = tables.magic_items[magic_id - 1]
    spell_id = extension.spell_id if extension is not None else 0
    if magic_item.name.startswith("Book"):
        return _spell_value(tables, spell_id, 21) if spell_id else 0

    price = _signed_dword(int(magic_item.values[0]))
    # Necromancer prices each scroll directly from its own data.bin row.
    if not necromancer and extension is not None and spell_id and magic_item.name.startswith("Scroll"):
        spell_value = _spell_value(tables, spell_id, 20)
        spell_price = int(_spell_price_multiplier(extension.spell_level) * spell_value / 50.0)
        return spell_price or price
    return price


def _effect_points(tables: rageofmages.formats.data.ItemTables, effect_id: int, value: int) -> int:
    if effect_id == 0:
        return 0
    if 44 <= effect_id <= 48:
        magnitude = (value & 0xff) + ((value >> 8) & 0xff)
    else:
        magnitude = _signed_dword(value)
    return _signed_dword(int(tables.effects[effect_id].values[0])) * magnitude


def _equipment_extension_value(
    tables: rageofmages.formats.data.ItemTables,
    category: int,
    extension: rageofmages.formats.alm.MapItemExtension,
) -> int:
    points = sum(_effect_points(tables, modifier.effect_id, modifier.value) for modifier in extension.modifiers)
    if extension.special_effect_id is not None:
        special_value = extension.special_arg | (extension.special_parameter << 8)
        points += _effect_points(tables, extension.special_effect_id, special_value)

    spell_value = 0
    if extension.spell_id:
        if category == 1:
            spell_price = 10 * _spell_value(tables, extension.spell_id, 20)
            spell_value = int(_spell_price_multiplier(extension.spell_level) * spell_price)
        else:
            points += _effect_points(tables, CAST_SPELL_EFFECT, _signed_word(extension.spell_level))
    return spell_value + int((math.pow(1.5, points / 70.0) + 1.0) * points * 50.0)


def item_value(
    tables: rageofmages.formats.data.ItemTables,
    code: int,
    extension: rageofmages.formats.alm.MapItemExtension | None = None,
    *,
    necromancer: bool = False,
) -> int:
    """Return the item's game price with any applicable map effects."""
    if extension is not None and not extension.applies_to_sack_item:
        extension = None
    category = (code >> 8) & 0x0f
    if category == 0x0e:
        return _magic_value(tables, code, extension, necromancer=necromancer)
    if not 1 <= category <= 0x0d:
        return 0
    if category == 1:
        shapes = tables.weapons
    elif category == 2:
        shapes = tables.shields
    else:
        shapes = tables.armors

    shape_id = code & 0x1f
    if not 1 <= shape_id <= len(shapes):
        raise ValueError(f"Unknown equipment shape {code & 0xffff:#06x}")
    material = tables.materials[(code >> 12) & 0x0f]
    item_class = tables.classes[(code >> 5) & 7]
    shape_price = _signed_dword(int(shapes[shape_id - 1].values[2]))
    price = int(shape_price * material.values[2] * item_class.values[2] + 0.5)
    if extension is not None:
        if necromancer:
            for modifier in extension.modifiers:
                if modifier.effect_id == FIXED_PRICE_EFFECT:
                    return _signed_dword(modifier.value)
        price += _equipment_extension_value(tables, category, extension)
    limit = NECROMANCER_MAX_EQUIPMENT_VALUE if necromancer else MYSTERY_MAX_EQUIPMENT_VALUE
    return min(limit, price)
