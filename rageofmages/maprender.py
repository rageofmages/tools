"""Render original Rage of Mages and Necromancer maps."""

import argparse
import collections.abc
import dataclasses
import hashlib
import io
import math
import pathlib

import numpy
import PIL.Image
import PIL.ImageDraw
import PIL.ImageFont

import rageofmages.contours
import rageofmages.formats.alm
import rageofmages.formats.data
import rageofmages.formats.reg
import rageofmages.formats.res
import rageofmages.hero_equipment
import rageofmages.item_values
import rageofmages.objects
import rageofmages.sacks
import rageofmages.shadows
import rageofmages.structures
import rageofmages.terrain
import rageofmages.units


DEFAULT_SEED = 42
ATLAS_IMAGE_SIZE = 1024
PLAYER_TEMPLATE_ID = 26
ArtLayer = tuple[PIL.Image.Image, tuple[int, int], bool]
ShadowLayer = tuple[PIL.Image.Image, tuple[int, int], int]
CellLayers = tuple[tuple[int, int, int], list[ShadowLayer], list[ArtLayer]]


@dataclasses.dataclass(frozen=True)
class SpritePlacement:
    image: PIL.Image.Image
    x: float
    y: float
    depth: float
    anchor_x: float
    anchor_y: float
    shadow_pivot_y: float | None
    flat: bool = False
    shadow_before_flat: bool = False
    secondary: PIL.Image.Image | None = None
    secondary_anchor: tuple[float, float] | None = None
    footprint: tuple[int, int] | None = None
    elevation_center: tuple[float, float] | None = None
    scenery_shadows: tuple[rageofmages.objects.ObjectShadowFrame | None, ...] = ()
    ground_item: bool = False
    airborne: bool = False
    is_unit: bool = False


@dataclasses.dataclass(frozen=True)
class TerrainProjection:
    heights: numpy.ndarray
    border: int
    scale: int

    def point(self, x: float, y: float, *, truncate_altitude: bool = False) -> tuple[float, float]:
        """Project a point in the original map's tile coordinates."""
        sample_x = min(max(x, 0), self.heights.shape[1] - 1)
        sample_y = min(max(y, 0), self.heights.shape[0] - 1)
        column = min(math.floor(sample_x), self.heights.shape[1] - 2)
        row = min(math.floor(sample_y), self.heights.shape[0] - 2)
        fx = sample_x - column
        fy = sample_y - row
        north = self.heights[row, column] * (1 - fx) + self.heights[row, column + 1] * fx
        south = self.heights[row + 1, column] * (1 - fx) + self.heights[row + 1, column + 1] * fx
        altitude = float(north * (1 - fy) + south * fy)
        if truncate_altitude:
            altitude = math.trunc(altitude)
        return (
            (x - self.border) * self.scale,
            (y - self.border - altitude / rageofmages.structures.TILE_SIZE) * self.scale,
        )


def texture_map(
    map_data: rageofmages.formats.alm.AlmMap,
    graphics: rageofmages.formats.res.ResourceArchive,
    border: int,
    scale: int,
    *,
    tick: int = 0,
) -> PIL.Image.Image:
    """Draw terrain textures for the selected animation tick."""
    width = map_data.width - 2 * border
    tile_size = rageofmages.structures.TILE_SIZE
    height = map_data.height
    image = PIL.Image.new("RGB", (width * scale, height * scale))
    # Outer rows can project into the crop. Only sample artwork from rows that reach it.
    heights = numpy.frombuffer(map_data.heights, dtype=numpy.int8).reshape(height, map_data.width)
    vertices = heights[:, border : map_data.width - border + 1]
    north = numpy.arange(height) * tile_size - vertices.max(axis=1)
    south = numpy.arange(1, height + 1) * tile_size - numpy.r_[vertices[1:].min(axis=1), vertices[-1].min()]
    visible_rows = numpy.flatnonzero((north < (height - border) * tile_size) & (south > border * tile_size))
    strips: dict[tuple[int, int], PIL.Image.Image] = {}
    textures: dict[int, PIL.Image.Image] = {}
    for y in visible_rows.tolist():
        for x in range(width):
            world_x = x + border
            tile_id = map_data.tile_at(world_x, y) & 0x1fff
            tile_group = tile_id >> 6
            if 8 <= tile_group < 12:
                # Water uses the same tile shape in four groups, with a phase based on map coordinates.
                phase = ((tick >> 2) + y * (world_x + 1) + tile_group) & 3
                tile_id = ((8 + phase) << 6) | (tile_id & 0x3f)
            if tile_id not in textures:
                bank, strip, row = (tile_id >> 8) + 1, (tile_id >> 4) & 15, tile_id & 15
                if (bank, strip) not in strips:
                    resource = graphics.read(f"terrain/tile{bank}-{strip:02d}.bmp")
                    with PIL.Image.open(io.BytesIO(resource)) as bitmap:
                        strips[bank, strip] = bitmap.copy()
                bitmap = strips[bank, strip]
                top = row * tile_size
                if bitmap.width != tile_size or top + tile_size > bitmap.height:
                    raise ValueError(f"Terrain tile {tile_id:#06x} at ({world_x}, {y}) is outside its strip")
                tile = bitmap.crop((0, top, tile_size, top + tile_size))
                textures[tile_id] = tile.convert("RGB").resize((scale, scale), PIL.Image.Resampling.BOX)
            image.paste(textures[tile_id], (x * scale, y * scale))
    return image


def stable_choice(seed: int, map_name: str, kind: str, placement_id: tuple[int, ...], count: int) -> int:
    key = f"{seed}\0{map_name}\0{kind}\0{placement_id}".encode()
    value = hashlib.blake2b(key, digest_size=8).digest()
    return int.from_bytes(value, "little") % count


def apply_structure_light(
    light_levels: numpy.ndarray,
    structure: rageofmages.formats.alm.MapStructure,
    sprite: rageofmages.structures.StructureSprite,
    tick: int,
) -> None:
    radius = sprite.light_radius
    if not radius or structure.health_percent <= 0:
        return

    pulse = sprite.light_pulse
    level = 32
    if pulse > 0:
        phase = tick % (2 * pulse)
        offset = phase % pulse - pulse // 2
        level += offset if phase < pulse else -offset

    width, height = structure.size_override or (sprite.tile_width, sprite.tile_height)
    scale = rageofmages.formats.alm.FIXED_POINT_SCALE
    half_tile = scale // 2
    x, y = structure.position_fixed or (structure.x * scale + half_tile, structure.y * scale + half_tile)
    # The game stamps a rectangle of vertices using the structure's fixed-point footprint.
    left = max(0, (x - half_tile) // scale + radius - 1)
    top = max(0, (y - half_tile) // scale + radius - 1)
    right = min(light_levels.shape[1], (x + width * scale - half_tile - 1) // scale + radius + 1)
    bottom = min(light_levels.shape[0], (y + height * scale - half_tile - 1) // scale + radius + 1)
    if left < right and top < bottom:
        light_levels[top:bottom, left:right] = level & 0xFF


def collect_sprites(
    map_data: rageofmages.formats.alm.AlmMap,
    graphics: rageofmages.formats.res.ResourceArchive,
    tick: int,
    seed: int,
    item_tables: rageofmages.formats.data.ItemTables | None = None,
    *,
    light_levels: numpy.ndarray | None = None,
    scenario: rageofmages.formats.res.ResourceArchive | None = None,
) -> list[SpritePlacement]:
    """Resolve sprite frames and optionally populate the terrain's light levels."""
    map_name = map_data.path.name.casefold()
    tile_size = rageofmages.structures.TILE_SIZE
    placements = []

    placed_structures = rageofmages.formats.alm.read_structures(map_data)
    class_ids = {structure.class_id for structure in placed_structures}
    structure_sprites = rageofmages.structures.load_structure_sprites(graphics, class_ids)
    for structure in placed_structures:
        sprite = structure_sprites[structure.class_id]
        if light_levels is not None:
            apply_structure_light(light_levels, structure, sprite, tick)
        width, height = structure.size_override or (sprite.tile_width, sprite.tile_height)
        center = structure.x + width / 2, structure.y + height / 2
        elevation_center = center
        if structure.position_fixed is not None:
            fixed_scale = rageofmages.formats.alm.FIXED_POINT_SCALE
            fixed_x, fixed_y = structure.position_fixed
            elevation_center = (fixed_x / fixed_scale + (width - 1) / 2, fixed_y / fixed_scale + (height - 1) / 2)
        shadow_pivot: float | None = (sprite.full_height + 1) * tile_size - sprite.shadow_y
        secondary = None
        if sprite.bridge_frames:
            art = rageofmages.structures.assemble_bridge(sprite.bridge_frames, structure.class_id, width, height, tick)
            if sprite.bridge_secondary_frames:
                secondary = rageofmages.structures.assemble_bridge(
                    sprite.bridge_secondary_frames, structure.class_id, width, height, tick
                )
            shadow_pivot = None
        else:
            ruins = sprite.destroyed_image if structure.health_percent <= 0 else None
            art = ruins if ruins is not None else sprite.frame_at(tick)
            secondary = sprite.secondary_at(tick, destroyed=ruins is not None)
            # Stock flat art suppresses its shadow by moving it far outside the game viewport.
            if sprite.flat and sprite.shadow_y in (10000, 20000):
                shadow_pivot = None
        placements.append(
            SpritePlacement(
                art,
                *center,
                structure.y + height,
                width * tile_size / 2,
                art.height - height * tile_size / 2,
                shadow_pivot,
                flat=sprite.flat,
                shadow_before_flat=True,
                secondary=secondary,
                footprint=(width, height),
                elevation_center=elevation_center,
            )
        )

    objects = rageofmages.formats.alm.read_objects(map_data)
    object_sprites = rageofmages.objects.load_object_sprites(graphics, {object_.class_id for object_ in objects})
    for object_ in objects:
        sprite = object_sprites.get(object_.class_id)
        if sprite is None:
            continue
        x, y = object_.x + 0.5, object_.y + 0.5
        scenery_tick = tick + object_.x * (object_.y + 1)
        placements.append(
            SpritePlacement(
                sprite.frame_at(scenery_tick), x, y, y, sprite.anchor_x, sprite.anchor_y, sprite.anchor_y,
                secondary=sprite.secondary_at(scenery_tick),
                scenery_shadows=sprite.shadow_at(scenery_tick),
            )
        )

    units = rageofmages.formats.alm.read_units(map_data)
    player_palettes = rageofmages.formats.alm.read_player_palettes(map_data) if units else {}
    npc_profiles = {}
    monster_art = {}
    hero_profiles = {}
    if item_tables is not None:
        npc_profiles = {npc.server_id: npc for npc in item_tables.npcs}
        if map_data.is_necromancer:
            monster_art = {monster.server_id: (monster.class_id, monster.grade) for monster in item_tables.monsters}
            for unit in units:
                npc = npc_profiles.get(unit.server_id) if unit.is_npc else None
                if npc is not None and npc.name.find("_Hero") > 0:
                    hero_profiles[unit.unit_id] = npc
        elif scenario is not None and "npc.reg" in scenario.members:
            registry = rageofmages.formats.reg.read_registry(scenario.read("npc.reg"))
            for unit in units:
                npc_id = unit.scenario_npc_id
                if npc_id is None:
                    continue
                flags = str(registry.get(f"npc{npc_id}/flags", ""))
                data_id = registry.get(f"npc{npc_id}/databinid", 0)
                # The player template depends on the selected character and campaign state.
                if (
                    isinstance(data_id, int) and data_id != PLAYER_TEMPLATE_ID
                    and "Hero" in flags and "!Hero" not in flags
                ):
                    npc = npc_profiles.get(data_id)
                    if npc is not None:
                        hero_profiles[unit.unit_id] = npc

    equipment = rageofmages.formats.alm.read_unit_equipment(map_data, units) if hero_profiles else {}
    unit_keys: list[rageofmages.units.UnitSpriteKey] = []
    for unit in units:
        class_id, grade = unit.class_id, unit.grade
        npc = npc_profiles.get(unit.server_id) if unit.is_npc else None
        if npc is not None:
            class_id = npc.class_id
        elif not unit.is_npc:
            class_id, grade = monster_art.get(unit.server_id, (class_id, grade))
        pose = rageofmages.units.initial_pose(unit.initial_hp)
        hero = hero_profiles.get(unit.unit_id)
        if hero is not None and item_tables is not None:
            style = rageofmages.hero_equipment.hero_sprite(
                graphics, item_tables, hero, equipment.get(unit.unit_id, ()), pose
            )
            if style is not None:
                hero_class, path = style
                unit_keys.append((hero_class, grade, pose, player_palettes.get(unit.owner), path))
                continue
        player_palette = player_palettes.get(unit.owner) if class_id < 26 else None
        unit_keys.append((class_id, grade, pose, player_palette))
    unit_sprites = rageofmages.units.load_unit_sprites(graphics, set(unit_keys), tick=tick)
    for unit, key in zip(units, unit_keys, strict=True):
        frames = unit_sprites[key]
        direction = stable_choice(seed, map_name, "unit", (unit.unit_id,), len(frames))
        frame = frames[direction]
        pivot = frame.anchor_y + frame.image.height % 2
        # Center artwork and shadows on the unit's footprint at native pixel precision.
        center_offset = (frame.tile_size - 1) / 2
        x = math.floor((unit.x + center_offset) * tile_size) / tile_size
        y = math.floor((unit.y + center_offset) * tile_size) / tile_size
        secondary_anchor = None
        if frame.secondary_anchor_x is not None and frame.secondary_anchor_y is not None:
            secondary_anchor = frame.secondary_anchor_x, frame.secondary_anchor_y
        placements.append(
            SpritePlacement(
                frame.image, x, y, y, frame.anchor_x, frame.anchor_y, pivot,
                secondary=frame.secondary,
                secondary_anchor=secondary_anchor,
                elevation_center=(x, y),
                airborne=frame.airborne,
                is_unit=True,
            )
        )

    sack_sprites: dict[int, rageofmages.sacks.SackSprite] = {}
    extensions = rageofmages.formats.alm.read_item_extensions(map_data) if item_tables is not None else {}
    for sack in rageofmages.formats.alm.read_sacks(map_data, units=units):
        value = sack.gold
        if item_tables is not None:
            value += sum(
                rageofmages.item_values.item_value(
                    item_tables, item.code, extensions.get(item.extension_id), necromancer=map_data.is_necromancer
                )
                for item in sack.items
            )
        frame_index = rageofmages.sacks.frame_for_value(value)
        if frame_index not in sack_sprites:
            sack_sprites[frame_index] = rageofmages.sacks.load_sack_sprite(graphics, frame_index)
        sprite = sack_sprites[frame_index]
        pivot = sprite.image.height - sprite.image.height // 2
        placements.append(
            SpritePlacement(
                sprite.image, sack.x, sack.y, sack.y, sprite.anchor_x, sprite.anchor_y, pivot,
                secondary=sprite.secondary,
                ground_item=True,
            )
        )
    return placements


def placement_shades(placement: SpritePlacement, shades: numpy.ndarray | None) -> tuple[tuple[int, ...], ...]:
    if shades is None:
        return ()
    if placement.footprint is None:
        width = height = 1
        left, top = math.floor(placement.x), math.floor(placement.y)
    else:
        width, height = placement.footprint
        left, top = round(placement.x - width / 2), round(placement.y - height / 2)
    columns = numpy.clip(numpy.arange(left, left + width), 0, shades.shape[1] - 1)
    rows = numpy.clip(numpy.arange(top, top + height), 0, shades.shape[0] - 1)
    return tuple(tuple(map(int, row)) for row in shades[numpy.ix_(rows, columns)])


def shade_placed_sprite(
    art: PIL.Image.Image, shades: tuple[tuple[int, ...], ...], daylight: rageofmages.terrain.Daylight
) -> PIL.Image.Image:
    if not shades:
        return art
    first = shades[0][0]
    if all(shade == first for row in shades for shade in row):
        return rageofmages.terrain.shade_sprite(art, first, daylight)

    tile = rageofmages.structures.TILE_SIZE
    rows_above_footprint = art.height // tile - len(shades)
    image = PIL.Image.new("RGBA", art.size)
    # The upper rows of a tall structure use the light at the first occupied map row.
    for row in range(art.height // tile):
        for column, shade in enumerate(shades[max(0, row - rows_above_footprint)]):
            left, top = column * tile, row * tile
            cell = art.crop((left, top, left + tile, top + tile))
            image.paste(rageofmages.terrain.shade_sprite(cell, shade, daylight), (left, top))
    return image


def blend_secondary(
    image: PIL.Image.Image, art: PIL.Image.Image, offset: tuple[int, int], *, native: bool
) -> None:
    if not native:
        half = art.copy()
        half.putalpha(art.getchannel("A").point(lambda value: (value + 1) // 2))
        image.alpha_composite(half, offset)
        return

    x, y = offset
    left, top = max(x, 0), max(y, 0)
    right, bottom = min(x + art.width, image.width), min(y + art.height, image.height)
    if left >= right or top >= bottom:
        return
    box = left, top, right, bottom
    destination = numpy.array(image.crop(box), dtype=numpy.uint8)
    source = numpy.asarray(art.crop((left - x, top - y, right - x, bottom - y)))
    covered = source[..., 3] != 0
    if not covered.any():
        return
    shifts = numpy.array((3, 2, 3), dtype=numpy.uint8)
    # The original masks off the low bit of each packed channel before adding the two halves.
    halves = (destination[covered, :3] >> (shifts + 1)) + (source[covered, :3] >> (shifts + 1))
    destination[covered, :3] = halves << shifts
    destination[covered, 3] = 255
    image.paste(PIL.Image.fromarray(destination), (left, top))


def structure_cells(
    placement: SpritePlacement,
    layers: list[ArtLayer],
    scale: int,
) -> collections.abc.Iterator[CellLayers]:
    assert placement.footprint is not None
    width, height = placement.footprint
    origin_x, origin_y = round(placement.x - width / 2), round(placement.y - height / 2)
    for row in range(height):
        for column in range(width):
            cell_layers = []
            for art, (left, top), secondary in layers:
                # The first footprint row draws the roof and the artwork directly beneath it.
                roof_rows = art.height // scale - height
                x = column * scale
                y = 0 if row == 0 else (row + roof_rows) * scale
                bottom = (row + roof_rows + 1) * scale
                piece = art.crop((x, y, x + scale, bottom))
                cell_layers.append((piece, (left + x, top + y), secondary))
            yield (origin_y + row, -(origin_x + column), 0), [], cell_layers


def draw_sprites(
    image: PIL.Image.Image,
    placements: list[SpritePlacement],
    projection: TerrainProjection,
    *,
    daylight: rageofmages.terrain.Daylight | None = None,
    shades: numpy.ndarray | None = None,
    unit_contours: bool = False,
) -> None:
    tile = rageofmages.structures.TILE_SIZE
    ratio = projection.scale / tile
    native = projection.scale == tile
    if daylight is None:
        daylight = rageofmages.terrain.daylight_at()
    resized = {}
    shadow_cache = {}
    contour_cache = {}
    flat = []
    ground_items = []
    foreground = []
    airborne = []
    air_shadows = []
    # Native air shadows translate the whole silhouette using the fixed-point shear coefficient.
    fixed_shear = int(math.tan(daylight.shadow_angle) * 65536)
    air_shadow_offset = int(fixed_shear / 2000)

    def resize(art: PIL.Image.Image) -> PIL.Image.Image:
        if native:
            return art
        dimensions = max(1, round(art.width * ratio)), max(1, round(art.height * ratio))
        return art.resize(dimensions, PIL.Image.Resampling.BOX)

    def composite_pass(cells: list[CellLayers]) -> None:
        for _, cast_shadows, artwork in sorted(cells, key=lambda item: item[0]):
            for shadow, position, strength in cast_shadows:
                rageofmages.shadows.composite_shadow(image, shadow, position, strength, native=native)
            for art, position, secondary in artwork:
                if secondary:
                    blend_secondary(image, art, position, native=native)
                else:
                    image.alpha_composite(art, position)

    for placement in sorted(placements, key=lambda item: (math.floor(item.y), -math.floor(item.x), item.depth)):
        # Both games truncate the average of the four terrain heights under scenery.
        x, y = projection.point(placement.x, placement.y, truncate_altitude=bool(placement.scenery_shadows))
        if placement.elevation_center is not None:
            altitude = rageofmages.terrain.structure_elevation(projection.heights, *placement.elevation_center)
            y = (placement.y - projection.border) * projection.scale - altitude * ratio
        anchors = placement.anchor_x, placement.anchor_y
        sprites = [(placement.image, anchors, daylight.shadow_strength, False)]
        if placement.secondary is not None:
            sprites.append((
                placement.secondary,
                placement.secondary_anchor or anchors,
                daylight.secondary_shadow_strength,
                True,
            ))
        lighting = placement_shades(placement, shades)
        layers = []
        local_shadows = []
        for art, (anchor_x, anchor_y), strength, secondary in sprites:
            key = id(art), lighting
            if key not in resized:
                resized[key] = resize(shade_placed_sprite(art, lighting, daylight))
            left, top = round(x - anchor_x * ratio), round(y - anchor_y * ratio)
            layers.append((resized[key], (left, top), secondary))
            pivot = placement.shadow_pivot_y
            if pivot is None or strength == 0:
                continue
            tile_height = tile if placement.footprint is not None else None
            shadow_source = art
            native_frame = placement.scenery_shadows[int(secondary)] if placement.scenery_shadows else None
            if native_frame is not None:
                shadow_source = native_frame.image
                left = round(x - native_frame.anchor_x * ratio)
                top = round(y - native_frame.anchor_y * ratio)
                pivot = native_frame.pivot_y
            elif secondary and tile_height is None:
                # The secondary frame keeps the primary frame's intercept, even when its height differs.
                pivot += art.height - placement.image.height
            shadow_key = id(shadow_source), pivot, tile_height, strength, placement.airborne
            if shadow_key not in shadow_cache:
                angle = 0 if placement.airborne else daylight.shadow_angle
                shadow, offset = rageofmages.shadows.cast_shadow(
                    shadow_source, pivot, angle, round(255 * strength / 16), tile_height=tile_height
                )
                if placement.airborne:
                    offset += air_shadow_offset
                shadow_cache[shadow_key] = resize(shadow), round(offset * ratio)
            shadow, offset = shadow_cache[shadow_key]
            position = left + offset, top
            if placement.shadow_before_flat:
                rageofmages.shadows.composite_shadow(image, shadow, position, strength, native=native)
            else:
                local_shadows.append((shadow, position, strength))

        if unit_contours and placement.is_unit:
            origin_x, origin_y = layers[0][1]
            frames = tuple(
                (sprite[0], (left - origin_x, top - origin_y), art.size)
                for sprite, (art, (left, top), _) in zip(sprites, layers, strict=True)
            )
            contour_key = tuple((id(art), offset, size) for art, offset, size in frames)
            if contour_key not in contour_cache:
                contour_cache[contour_key] = rageofmages.contours.unit_contour(frames, image.width)
            contour, (left, top) = contour_cache[contour_key]
            layers.insert(0, (contour, (origin_x + left, origin_y + top), False))

        if placement.footprint is not None:
            (flat if placement.flat else foreground).extend(structure_cells(placement, layers, projection.scale))
        else:
            # Within a foreground tile, grounded units precede scenery.
            priority = 2 if placement.scenery_shadows else 1
            cell = math.floor(placement.y), -math.floor(placement.x), priority
            if placement.airborne:
                air_shadows.extend(local_shadows)
                airborne.append((cell, [], layers))
            else:
                (ground_items if placement.ground_item else foreground).append((cell, local_shadows, layers))

    for draw_pass in (flat, ground_items, foreground):
        composite_pass(draw_pass)
    for shadow, position, strength in air_shadows:
        rageofmages.shadows.composite_shadow(image, shadow, position, strength, native=native)
    composite_pass(airborne)


def draw_markers(
    image: PIL.Image.Image, markers: list[tuple[str, int, int]], projection: TerrainProjection
) -> None:
    if not markers:
        return
    supersample = 4
    reference_scale = image.width / ATLAS_IMAGE_SIZE
    radius = max(3, round(17 * reference_scale))
    font = PIL.ImageFont.load_default(size=supersample * max(6, round(21 * reference_scale)))
    outline = max(supersample, round(2.5 * reference_scale * supersample))
    high_radius = supersample * radius + supersample // 2
    ink = "#1b1813"
    measure = PIL.ImageDraw.Draw(image)
    text_options = {"font": font, "spacing": 4 * supersample, "align": "center"}
    for label, x, y in markers:
        # Center the pixels the font actually draws, including their bearings.
        left, top, right, bottom = measure.textbbox((0, 0), label, **text_options)
        left, top = math.floor(left), math.floor(top)
        text = PIL.Image.new("L", (math.ceil(right) - left, math.ceil(bottom) - top))
        PIL.ImageDraw.Draw(text).text((-left, -top), label, fill=255, **text_options)
        bounds = text.getbbox()
        if bounds is not None:
            text = text.crop(bounds)

        center_x, center_y = projection.point(x + 0.5, y + 0.5)
        pad_x = max(radius, math.ceil(text.width / (2 * supersample))) + 2
        pad_y = max(radius, math.ceil(text.height / (2 * supersample))) + 2
        origin = math.floor(center_x) - pad_x, math.floor(center_y) - pad_y
        size = 2 * pad_x + 1, 2 * pad_y + 1
        cx = round(supersample * (center_x - origin[0] + 0.5))
        cy = round(supersample * (center_y - origin[1] + 0.5))
        marker = PIL.Image.new("RGBA", (supersample * size[0], supersample * size[1]))
        PIL.ImageDraw.Draw(marker).ellipse(
            (cx - high_radius, cy - high_radius, cx + high_radius - 1, cy + high_radius - 1),
            fill="#ffdf88",
            outline=ink,
            width=outline,
        )
        if bounds is not None:
            lettering = PIL.Image.new("RGBA", text.size, ink)
            lettering.putalpha(text)
            marker.alpha_composite(lettering, (cx - text.width // 2, cy - text.height // 2))
        marker = marker.resize(size, PIL.Image.Resampling.BOX)
        if image.mode == "RGBA":
            image.alpha_composite(marker, origin)
        else:
            image.paste(marker, origin, marker)


def parse_time(value: str) -> int:
    try:
        hours, minutes = map(int, value.split(":"))
        if 0 <= hours < 24 and 0 <= minutes < 60:
            return 60 * hours + minutes
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("expected a game time such as 14:30")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("map", type=pathlib.Path, help="Original `.alm` file")
    parser.add_argument("output", type=pathlib.Path, help="Output image (`.png`, `.jpg`, or `.jpeg`)")
    parser.add_argument("--chapter", choices=("mystery", "necromancer"), required=True, help="Game to render")
    parser.add_argument(
        "--scenario", type=pathlib.Path, help="Use `SCENARIO.RES` for campaign maps and NPC definitions"
    )
    parser.add_argument("--graphics", type=pathlib.Path, required=True, help="Original `GRAPHICS.RES`")
    parser.add_argument("--world", type=pathlib.Path, help="Original `WORLD.RES` for item prices and Necromancer unit variants")
    parser.add_argument("--border", type=int, default=8, help="Tiles to crop from each edge (default: 8)")
    parser.add_argument("--scale", type=int, help="Output pixels per tile (default: fit the playable map in 1024 px)")
    parser.add_argument("--quality", type=int, default=82, help="JPEG quality (default: 82)")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Seed for standing unit facing (default: 42)")
    parser.add_argument("--tick", type=int, default=0, help="Shared game tick for water, sprites, and lights (default: 0)")
    parser.add_argument("--time", type=parse_time, metavar="HH:MM", help="Game time of day (default: fixed daylight)")
    parser.add_argument("--unit-contours", action="store_true", help="Draw light, antialiased outlines around units")
    parser.add_argument("--mark", nargs=3, action="append", default=[], metavar=("LABEL", "X", "Y"))
    args = parser.parse_args()
    try:
        scenario = rageofmages.formats.res.ResourceArchive(args.scenario) if args.scenario is not None else None
        member = args.map.as_posix().replace("\\", "/")
        if scenario is None or (member.lower() not in scenario.members and args.map.is_file()):
            map_data = rageofmages.formats.alm.read_alm(args.map)
        else:
            map_data = rageofmages.formats.alm.read_alm_member(scenario, member)
    except (OSError, KeyError, ValueError) as error:
        parser.error(str(error))
    if not map_data.is_necromancer and map_data.version > rageofmages.formats.alm.FIRST_GAME_MAP_VERSION:
        parser.error(f"Unsupported map version {map_data.version} in {map_data.path}")
    map_chapter = "necromancer" if map_data.is_necromancer else "mystery"
    if args.chapter != map_chapter:
        parser.error(f"{map_data.path} is map version {map_data.version}. Use --chapter {map_chapter}.")
    if args.border < 0 or 2 * args.border >= min(map_data.width, map_data.height):
        parser.error("--border must leave a nonempty interior")
    if args.scale is not None and args.scale < 1:
        parser.error("--scale must be positive")
    playable_span = max(map_data.width, map_data.height) - 2 * args.border
    scale = args.scale or max(1, min(rageofmages.structures.TILE_SIZE, ATLAS_IMAGE_SIZE // playable_span))
    if not 1 <= args.quality <= 100:
        parser.error("--quality must be between 1 and 100")
    try:
        markers = [(label, int(x), int(y)) for label, x, y in args.mark]
    except ValueError:
        parser.error("--mark requires integer X and Y coordinates")
    for label, x, y in markers:
        if not (args.border <= x < map_data.width - args.border and args.border <= y < map_data.height - args.border):
            parser.error(f"marker {label!r} is outside the cropped map")
    # Map vertex heights are signed. Repeat the last row and column so
    # interpolation reaches the outer edge with `--border 0`.
    samples = numpy.frombuffer(map_data.heights, dtype=numpy.int8)
    heights = samples.reshape(map_data.height, map_data.width).astype(numpy.float32)
    heights = numpy.pad(heights, ((0, 1), (0, 1)), mode="edge")
    graphics = rageofmages.formats.res.ResourceArchive(args.graphics)
    item_tables = None
    if args.world is not None:
        try:
            world = rageofmages.formats.res.ResourceArchive(args.world)
            item_tables = rageofmages.formats.data.read_item_tables(world.read("data/data.bin"), chapter=args.chapter)
        except (OSError, KeyError, ValueError) as error:
            parser.error(f"{args.world}: {error}")
    light_levels = numpy.full(heights.shape, 255, dtype=numpy.uint8)
    placements = collect_sprites(
        map_data, graphics, args.tick, args.seed, item_tables, light_levels=light_levels, scenario=scenario
    )
    daylight = rageofmages.terrain.daylight_at(args.time)
    texture = texture_map(
        map_data, graphics, args.border, rageofmages.structures.TILE_SIZE, tick=args.tick
    )
    image = rageofmages.terrain.render_terrain(
        texture, heights, args.border, scale, light_levels, daylight, necromancer=args.chapter == "necromancer"
    )
    del texture
    projection = TerrainProjection(heights, args.border, scale)
    shades = rageofmages.terrain.sprite_shades(light_levels, daylight)
    draw_sprites(image, placements, projection, daylight=daylight, shades=shades, unit_contours=args.unit_contours)
    draw_markers(image, markers, projection)
    if args.output.suffix.lower() in (".jpg", ".jpeg"):
        image.convert("RGB").save(args.output, quality=args.quality, subsampling=1, optimize=True, progressive=True)
    else:
        image.save(args.output, optimize=True)


if __name__ == "__main__":
    main()
