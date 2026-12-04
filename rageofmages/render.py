"""Render a cropped Rage of Mages map from the original terrain and structures."""

import argparse
import dataclasses
import hashlib
import io
import math
import pathlib

import numpy
import PIL.Image
import PIL.ImageDraw
import PIL.ImageFont

import rageofmages.formats.alm
import rageofmages.formats.data
import rageofmages.formats.res
import rageofmages.item_values
import rageofmages.objects
import rageofmages.sacks
import rageofmages.structures
import rageofmages.units


DEFAULT_SEED = 42


@dataclasses.dataclass(frozen=True)
class SpritePlacement:
    image: PIL.Image.Image
    x: float
    y: float
    depth: float
    anchor_x: float
    anchor_y: float
    shadow_pivot_y: float


@dataclasses.dataclass(frozen=True)
class TerrainProjection:
    heights: numpy.ndarray
    border: int
    scale: int

    def point(self, x: float, y: float) -> tuple[float, float]:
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
        return (
            (x - self.border) * self.scale,
            (y - self.border - altitude / rageofmages.structures.TILE_SIZE) * self.scale,
        )


def texture_map(
    map_data: rageofmages.formats.alm.AlmMap,
    graphics: rageofmages.formats.res.ResourceArchive,
    border: int,
    scale: int,
) -> PIL.Image.Image:
    width = map_data.width - 2 * border
    tile_size = rageofmages.structures.TILE_SIZE
    # Keep the outer rows available to fill the view above and below the playable terrain.
    height = map_data.height
    image = PIL.Image.new("RGB", (width * scale, height * scale))
    strips: dict[tuple[int, int], PIL.Image.Image] = {}
    textures: dict[int, PIL.Image.Image] = {}
    for y in range(height):
        for x in range(width):
            tile_id = map_data.tile_at(x + border, y) & 0x1fff
            if tile_id not in textures:
                bank, strip, row = (tile_id >> 8) + 1, (tile_id >> 4) & 15, tile_id & 15
                if (bank, strip) not in strips:
                    resource = graphics.read(f"terrain/tile{bank}-{strip:02d}.bmp")
                    with PIL.Image.open(io.BytesIO(resource)) as bitmap:
                        strips[bank, strip] = bitmap.convert("RGB")
                bitmap = strips[bank, strip]
                top = row * tile_size
                if bitmap.width != tile_size or top + tile_size > bitmap.height:
                    raise ValueError(f"Terrain tile {tile_id:#06x} is outside its strip")
                tile = bitmap.crop((0, top, tile_size, top + tile_size))
                textures[tile_id] = tile.resize((scale, scale), PIL.Image.Resampling.BOX)
            image.paste(textures[tile_id], (x * scale, y * scale))
    return image


def interpolate(field: numpy.ndarray, width: int, height: int, border: int, scale: int) -> numpy.ndarray:
    """Sample a shared vertex field at the centers of the output pixels."""
    x = border + (numpy.arange(width, dtype=numpy.float32) + 0.5) / scale
    y = (numpy.arange(height, dtype=numpy.float32) + 0.5) / scale
    column = x.astype(numpy.intp)
    row = y.astype(numpy.intp)
    fx = x - column.astype(numpy.float32)
    fy = (y - row.astype(numpy.float32))[:, None]
    top = field[row[:, None], column] * (1 - fx) + field[row[:, None], column + 1] * fx
    bottom = field[row[:, None] + 1, column] * (1 - fx) + field[row[:, None] + 1, column + 1] * fx
    return top * (1 - fy) + bottom * fy


def shade_terrain(image: PIL.Image.Image, heights: numpy.ndarray, border: int, scale: int) -> PIL.Image.Image:
    gradient_y, gradient_x = numpy.gradient(heights)
    slope_x = interpolate(gradient_x, *image.size, border, scale) / rageofmages.structures.TILE_SIZE
    slope_y = interpolate(gradient_y, *image.size, border, scale) / rageofmages.structures.TILE_SIZE

    # Interpolating the slopes before lighting avoids a change of illumination at each tile edge.
    light_z = numpy.sqrt(0.5)
    normal_length = numpy.sqrt(1 + slope_x**2 + slope_y**2)
    light = (light_z + 0.5 * (slope_x + slope_y)) / normal_length
    illumination = 1 + 0.45 * (light - light_z)
    terrain = numpy.asarray(image, dtype=numpy.float32) / 255
    shaded = terrain**0.67 * illumination[:, :, None]
    return PIL.Image.fromarray(numpy.rint(numpy.clip(shaded, 0, 1) * 255).astype(numpy.uint8))


def inverse_column(y: numpy.ndarray, projected_edges: numpy.ndarray, flat_edges: numpy.ndarray) -> numpy.ndarray:
    if numpy.all(numpy.diff(projected_edges) > 0):
        flat_y = numpy.interp(y, projected_edges, flat_edges, left=numpy.nan, right=numpy.nan)
        flat_y[y == projected_edges[-1]] = numpy.nan
        return flat_y

    # A steep rise can fold the projection. Draw from north to south so the
    # nearer row supplies the texture where two projected rows overlap.
    flat_y = numpy.full(y.shape, numpy.nan)
    for row, (north, south) in enumerate(zip(projected_edges[:-1], projected_edges[1:])):
        if north == south:
            continue
        covered = (min(north, south) <= y) & (y < max(north, south))
        fraction = (y[covered] - north) / (south - north)
        flat_y[covered] = flat_edges[row] + fraction * (flat_edges[row + 1] - flat_edges[row])
    return flat_y


def project_terrain(
    image: PIL.Image.Image, heights: numpy.ndarray, border: int, scale: int
) -> tuple[PIL.Image.Image, TerrainProjection]:
    width, height = image.size
    columns, rows = width // scale, height // scale
    vertices = heights[: rows + 1, border : border + columns + 1]
    flat_edges = numpy.arange(rows + 1) * scale
    projected = flat_edges[:, None] - border * scale - vertices * (scale / rageofmages.structures.TILE_SIZE)
    viewport_height = (rows - 2 * border) * scale
    screen_y = numpy.arange(viewport_height) + 0.5

    x = (numpy.arange(width) + 0.5) / scale
    left = x.astype(numpy.intp)
    fraction = x - left
    edges = projected[:, left] * (1 - fraction) + projected[:, left + 1] * fraction
    terrain = numpy.asarray(image)
    pixels = numpy.zeros((viewport_height, width, 4), dtype=numpy.uint8)
    for column in range(width):
        sample_y = inverse_column(screen_y, edges[:, column], flat_edges)
        visible = numpy.isfinite(sample_y)
        samples = numpy.clip(sample_y[visible] - 0.5, 0, height - 1)
        north = samples.astype(numpy.intp)
        south = numpy.minimum(north + 1, height - 1)
        weight = (samples - north)[:, None]
        color = terrain[north, column] * (1 - weight) + terrain[south, column] * weight
        pixels[visible, column, :3] = numpy.rint(color).astype(numpy.uint8)
        pixels[visible, column, 3] = 255
    return PIL.Image.fromarray(pixels), TerrainProjection(heights, border, scale)


def sprite_shadow(art: PIL.Image.Image, pivot: float) -> tuple[PIL.Image.Image, int]:
    # The game shears sprite silhouettes horizontally to cast shadows.
    slope = math.tan(math.pi / 6)
    left = math.floor(slope * (pivot - art.height))
    right = art.width + math.ceil(slope * pivot)
    mask = art.getchannel("A").transform(
        (right - left, art.height),
        PIL.Image.Transform.AFFINE,
        (1, slope, left - slope * pivot, 0, 1, 0),
        PIL.Image.Resampling.BILINEAR,
    )
    shadow = PIL.Image.new("RGBA", mask.size)
    shadow.putalpha(mask.point(lambda alpha: alpha / 4))
    return shadow, left


def stable_choice(seed: int, map_name: str, kind: str, placement_id: tuple[int, ...], count: int) -> int:
    key = f"{seed}\0{map_name}\0{kind}\0{placement_id}".encode()
    value = hashlib.blake2b(key, digest_size=8).digest()
    return int.from_bytes(value, "little") % count


def collect_sprites(
    map_data: rageofmages.formats.alm.AlmMap,
    graphics: rageofmages.formats.res.ResourceArchive,
    tick: int,
    seed: int,
    item_tables: rageofmages.formats.data.ItemTables | None = None,
) -> list[SpritePlacement]:
    map_name = map_data.path.name.casefold()
    tile_size = rageofmages.structures.TILE_SIZE
    placements = []

    placed_structures = rageofmages.formats.alm.read_structures(map_data)
    class_ids = {structure.class_id for structure in placed_structures}
    structure_sprites = rageofmages.structures.load_structure_sprites(graphics, class_ids)
    for structure in placed_structures:
        sprite = structure_sprites[structure.class_id]
        identity = (structure.object_id,) if structure.object_id else (structure.x, structure.y)
        phase = stable_choice(seed, map_name, "structure", identity, sprite.period)
        placements.append(
            SpritePlacement(
                sprite.frame_at(tick + phase),
                structure.x + sprite.tile_width / 2,
                structure.y + sprite.tile_height / 2,
                structure.y + sprite.tile_height,
                sprite.tile_width * tile_size / 2,
                (sprite.full_height - sprite.tile_height / 2) * tile_size,
                (sprite.full_height + 1) * tile_size - sprite.shadow_y,
            )
        )

    objects = rageofmages.formats.alm.read_objects(map_data)
    object_sprites = rageofmages.objects.load_object_sprites(graphics, {object_.class_id for object_ in objects})
    for object_ in objects:
        sprite = object_sprites.get(object_.class_id)
        if sprite is None:
            continue
        x, y = object_.x + 0.5, object_.y + 0.5
        phase = stable_choice(seed, map_name, "object", (object_.x, object_.y), sprite.period)
        art = sprite.frame_at(tick + phase)
        placements.append(SpritePlacement(art, x, y, y, sprite.anchor_x, sprite.anchor_y, sprite.anchor_y))

    units = rageofmages.formats.alm.read_units(map_data)
    unit_sprites = rageofmages.units.load_unit_sprites(graphics, {unit.class_id for unit in units})
    for unit in units:
        frames = unit_sprites[unit.class_id]
        direction = stable_choice(seed, map_name, "unit", (unit.unit_id,), len(frames))
        frame = frames[direction]
        pivot = frame.anchor_y + frame.image.height % 2
        placements.append(SpritePlacement(frame.image, unit.x, unit.y, unit.y, frame.anchor_x, frame.anchor_y, pivot))

    sack_sprites: dict[int, rageofmages.sacks.SackSprite] = {}
    extensions = rageofmages.formats.alm.read_item_extensions(map_data) if item_tables is not None else {}
    for sack in rageofmages.formats.alm.read_sacks(map_data):
        value = sack.gold
        if item_tables is not None:
            value += sum(
                rageofmages.item_values.item_value(item_tables, item.code, extensions.get(item.extension_id))
                for item in sack.items
            )
        frame_index = rageofmages.sacks.frame_for_value(value)
        if frame_index not in sack_sprites:
            sack_sprites[frame_index] = rageofmages.sacks.load_sack_sprite(graphics, frame_index)
        sprite = sack_sprites[frame_index]
        pivot = sprite.image.height - sprite.image.height // 2
        placements.append(
            SpritePlacement(sprite.image, sack.x, sack.y, sack.y, sprite.anchor_x, sprite.anchor_y, pivot)
        )
    return placements


def draw_sprites(image: PIL.Image.Image, placements: list[SpritePlacement], projection: TerrainProjection) -> None:
    ratio = projection.scale / rageofmages.structures.TILE_SIZE
    resized = {}
    shadows = {}
    layers = []
    for placement in sorted(placements, key=lambda item: (item.depth, item.x)):
        art = placement.image
        key = id(art)
        if key not in resized:
            dimensions = (max(1, round(art.width * ratio)), max(1, round(art.height * ratio)))
            resized[key] = art.resize(dimensions, PIL.Image.Resampling.BOX)
        x, y = projection.point(placement.x, placement.y)
        left, top = round(x - placement.anchor_x * ratio), round(y - placement.anchor_y * ratio)
        layers.append((resized[key], left, top))
        shadow_key = (key, placement.shadow_pivot_y)
        if shadow_key not in shadows:
            shadows[shadow_key] = sprite_shadow(resized[key], placement.shadow_pivot_y * ratio)
        shadow, offset = shadows[shadow_key]
        if -shadow.width < left + offset < image.width:
            image.alpha_composite(shadow, (left + offset, top))
    for art, left, top in layers:
        image.alpha_composite(art, (left, top))


def draw_markers(
    image: PIL.Image.Image, markers: list[tuple[str, int, int]], projection: TerrainProjection
) -> None:
    draw = PIL.ImageDraw.Draw(image)
    radius = max(3, round(image.width * 15 / 1024))
    font = PIL.ImageFont.load_default(size=max(6, round(image.width * 19 / 1024)))
    outline = max(1, round(image.width * 2 / 1024))
    for label, x, y in markers:
        center_x, center_y = projection.point(x + 0.5, y + 0.5)
        draw.ellipse(
            (center_x - radius, center_y - radius, center_x + radius, center_y + radius),
            fill="#ffdf88",
            outline="#1b1813",
            width=outline,
        )
        draw.text((center_x, center_y), label, font=font, fill="#1b1813", anchor="mm", stroke_width=0)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("map", type=pathlib.Path, help="Original .alm file")
    parser.add_argument("output", type=pathlib.Path, help="Output image (.png, .jpg, or .jpeg)")
    parser.add_argument("--graphics", type=pathlib.Path, required=True, help="Original GRAPHICS.RES")
    parser.add_argument("--world", type=pathlib.Path, help="Original WORLD.RES for item prices")
    parser.add_argument("--border", type=int, default=8, help="Tiles to crop from each edge (default: 8)")
    parser.add_argument("--scale", type=int, default=16, help="Output pixels per tile (default: 16)")
    parser.add_argument("--quality", type=int, default=82, help="JPEG quality (default: 82)")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Seed for placement choices (default: 42)")
    parser.add_argument("--tick", type=int, default=0, help="Animation tick for objects and structures")
    parser.add_argument("--mark", nargs=3, action="append", default=[], metavar=("LABEL", "X", "Y"))
    args = parser.parse_args()
    map_data = rageofmages.formats.alm.read_alm(args.map)
    if args.border < 0 or 2 * args.border >= min(map_data.width, map_data.height):
        parser.error("--border must leave a nonempty interior")
    if args.scale < 1:
        parser.error("--scale must be positive")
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
    image = texture_map(map_data, graphics, args.border, args.scale)
    image = shade_terrain(image, heights, args.border, args.scale)
    image, projection = project_terrain(image, heights, args.border, args.scale)
    item_tables = None
    if args.world is not None:
        world = rageofmages.formats.res.ResourceArchive(args.world)
        item_tables = rageofmages.formats.data.read_item_tables(world.read("data/data.bin"))
    placements = collect_sprites(map_data, graphics, args.tick, args.seed, item_tables)
    draw_sprites(image, placements, projection)
    draw_markers(image, markers, projection)
    if args.output.suffix.lower() in (".jpg", ".jpeg"):
        image.convert("RGB").save(args.output, quality=args.quality, subsampling=1, optimize=True, progressive=True)
    else:
        image.save(args.output, optimize=True)


if __name__ == "__main__":
    main()
