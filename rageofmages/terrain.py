"""Draw terrain with the original software shade tables and tile spans."""

import dataclasses
import math

import numpy
import PIL.Image

import rageofmages.structures


_SUN_ANGLE = 0.78539815
_SUN_ELEVATION = 0.5235987666666667
_MORNING_ANGLE_STEP = 0.002181661527777778
_NIGHT_ANGLE_STEP = 0.006544984583333333
_TERRAIN_LEVELS = 96
_NO_LIGHT = 255
_STRIP_HEIGHT = 128
_PIXEL_COLUMNS = numpy.arange(rageofmages.structures.TILE_SIZE, dtype=numpy.int32)


@dataclasses.dataclass(frozen=True)
class Daylight:
    tint: tuple[int, int, int]
    ambient: int
    slope_strength: int
    sun_angle: float
    shadow_strength: int
    secondary_shadow_strength: int

    @property
    def shadow_angle(self) -> float:
        # Keep shadows off the centerline when the sun is nearly centered.
        if 0 < abs(self.sun_angle) < 0.05:
            return math.copysign(0.05, self.sun_angle)
        return self.sun_angle * (2 / 3)


def daylight_at(minutes: int | None = None) -> Daylight:
    """Return the game's ambient light for a time of day in minutes since midnight."""
    if minutes is None:
        return Daylight((0, 0, 0), 14, 32, _SUN_ANGLE, 4, 2)

    minutes %= 24 * 60
    hour = minutes // 60
    transition = minutes % 120
    red = 24 * transition // 120
    green = 12 * transition // 120
    if 6 <= hour < 18:
        angle = -_SUN_ANGLE + ((minutes + 360) % 720) * _MORNING_ANGLE_STEP
        return Daylight((0, 0, 0), 14, 32, angle, 4, 2)
    if hour < 2 or hour >= 22:
        angle = _SUN_ANGLE - ((minutes + 120) % 240) * _NIGHT_ANGLE_STEP
        return Daylight((0, 12, 48), 32, 8, angle, 8, 4)
    if hour < 4:
        tint = red, 12, 48 - 48 * transition // 120
        return Daylight(tint, 32 - 4 * transition // 120, 8 + green, -_SUN_ANGLE, 6, 3)
    if hour < 6:
        tint = 24 - red, 12 - green, 0
        return Daylight(tint, 28 - 14 * transition // 120, 20 + green, -_SUN_ANGLE, 6, 3)
    if hour < 20:
        tint = red, 0, 8 * transition // 120
        return Daylight(tint, 14 + 10 * transition // 120, 32 - green, _SUN_ANGLE, 6, 3)

    tint = 24 - red, green, 8 + 40 * transition // 120
    return Daylight(tint, 24 + 8 * transition // 120, 20 - green, _SUN_ANGLE, 6, 3)


def structure_elevation(heights: numpy.ndarray, center_x: float, center_y: float) -> int:
    """Sample the original integer elevation at a structure's footprint center."""
    max_row, max_column = heights.shape[0] - 1, heights.shape[1] - 1
    tile_size = rageofmages.structures.TILE_SIZE
    x = math.floor(min(max(center_x, 0), max_column) * tile_size)
    y = math.floor(min(max(center_y, 0), max_row) * tile_size)
    column, x_offset = divmod(x, tile_size)
    row, y_offset = divmod(y, tile_size)
    east, south_row = min(column + 1, max_column), min(row + 1, max_row)

    # Truncate each interpolation step independently.
    northwest = int(heights[row, column])
    northeast = int(heights[row, east])
    southwest = int(heights[south_row, column])
    southeast = int(heights[south_row, east])
    north = northwest + math.trunc(x_offset * (northeast - northwest) / tile_size)
    south = southwest + math.trunc(x_offset * (southeast - southwest) / tile_size)
    return north + math.trunc(y_offset * (south - north) / tile_size)


def vertex_shades(heights: numpy.ndarray, daylight: Daylight, *, necromancer: bool = False) -> numpy.ndarray:
    """Calculate the native terrain palette index at each world vertex."""
    angle = abs(daylight.sun_angle)
    tangent = math.tan(angle)
    elevation_run = rageofmages.structures.TILE_SIZE / math.cos(angle)
    base = 32 + daylight.ambient + (daylight.slope_strength >> 1)

    # Extend the edge samples so uncropped exports can shade the outer tiles.
    padded = numpy.pad(heights.astype(numpy.float64, copy=False), 1, mode="edge")
    north = padded[:-2, 1:-1]
    south = padded[2:, 1:-1]
    # Necromancer chooses the north diagonal from the sign of the sun angle.
    north_diagonal = padded[:-2, 2:] if necromancer and daylight.sun_angle >= 0 else padded[:-2, :-2]
    north = north + (north_diagonal - north) * tangent
    # Mystery uses the northeast diagonal on the first interior row only.
    if not necromancer and heights.shape[0] > 1:
        north[1] = padded[1, 1:-1] + (padded[1, 2:] - padded[1, 1:-1]) * tangent
    neighbor = padded[2:, :-2] if daylight.sun_angle >= 0 else padded[2:, 2:]
    south = south + (neighbor - south) * tangent

    incoming_angle = numpy.arctan2(heights - north, elevation_run)
    outgoing_angle = numpy.arctan2(south - heights, elevation_run)
    incoming = base - daylight.slope_strength * numpy.sin(_SUN_ELEVATION - incoming_angle)
    outgoing = base - daylight.slope_strength * numpy.sin(_SUN_ELEVATION - outgoing_angle)
    return ((numpy.clip(incoming, 0, 94) + numpy.clip(outgoing, 0, 94)) * 0.5).astype(numpy.uint8)


def sprite_shades(light_levels: numpy.ndarray, daylight: Daylight) -> numpy.ndarray:
    """Convert local vertex light into the original sprite palette row per tile."""
    # Sum the four corners after excluding the terrain table's first 32 rows.
    corners = numpy.maximum(light_levels.astype(numpy.int16) - 32, 0)
    corners[light_levels == _NO_LIGHT] = daylight.ambient
    total = corners[:-1, :-1] + corners[:-1, 1:] + corners[1:, :-1] + corners[1:, 1:]
    return numpy.minimum(total >> 4, daylight.ambient >> 2).astype(numpy.uint8)


def _palette_rows(weights: numpy.ndarray, tint: tuple[int, int, int], divisor: int) -> numpy.ndarray:
    colors = numpy.arange(256, dtype=numpy.int32) + numpy.asarray(tint, dtype=numpy.int32)[:, None]
    colors = ((weights[:, None, None] * colors[None, :, :]) // divisor).clip(0, 255)
    # The game's BMP export moves each RGB565 channel to the high bits of its byte.
    shifts = numpy.asarray([3, 2, 3], dtype=numpy.int32)[None, :, None]
    return ((colors >> shifts) << shifts).astype(numpy.uint8)


def shade_sprite(image: PIL.Image.Image, shade: int, daylight: Daylight) -> PIL.Image.Image:
    """Apply a native 16-level sprite palette row and keep the original coverage."""
    if not 0 <= shade < 16:
        raise ValueError(f"Invalid sprite shade index {shade}")
    palette = _palette_rows(numpy.asarray([16 - shade]), daylight.tint, 8)[0]
    return image.point(palette.ravel().tolist() + list(range(256)))


def _edge_steps() -> tuple[numpy.ndarray, numpy.ndarray]:
    """Precompute screen-column offsets for projected tile edges."""
    tile_size = rageofmages.structures.TILE_SIZE
    forward = numpy.zeros((256, tile_size), dtype=numpy.int16)
    reverse = numpy.zeros_like(forward)
    for distance in range(1, len(forward)):
        increment = 0x200000 // (distance + 1)
        thresholds = (0x8000 + numpy.arange(1, distance + 1) * increment) >> 16
        forward[distance] = numpy.searchsorted(thresholds, _PIXEL_COLUMNS, side="right")
        reverse[distance] = numpy.searchsorted(tile_size - thresholds[::-1], _PIXEL_COLUMNS, side="right")
    return forward, reverse


_FORWARD_EDGE, _REVERSE_EDGE = _edge_steps()


def _projected_edges(corners: numpy.ndarray, *, south: bool) -> numpy.ndarray:
    """Return native top or bottom screen Y for each textured column."""
    difference = numpy.diff(corners, axis=1)
    distance = numpy.abs(difference)
    forward = _FORWARD_EDGE[distance]
    reverse = _REVERSE_EDGE[distance]
    use_forward = difference < 0 if south else difference > 0
    offsets = numpy.where(use_forward[:, :, None], forward, reverse)
    return (corners[:, :-1, None] + numpy.sign(difference)[:, :, None] * offsets).reshape(len(corners), -1)


def _horizontal_shades(corners: numpy.ndarray) -> numpy.ndarray:
    top = corners[:, :-1, None] << 9
    steps = numpy.diff(corners, axis=1)[:, :, None] * 16
    return (top + steps * _PIXEL_COLUMNS).reshape(len(corners), -1)


def render_terrain(
    image: PIL.Image.Image,
    heights: numpy.ndarray,
    border: int,
    scale: int,
    light_levels: numpy.ndarray,
    daylight: Daylight,
    *,
    necromancer: bool = False,
) -> PIL.Image.Image:
    """Project a native-resolution terrain texture, then resize to the export scale."""
    tile_size = rageofmages.structures.TILE_SIZE
    rows = heights.shape[0] - 1
    columns = heights.shape[1] - 1 - 2 * border
    if image.size != (columns * tile_size, rows * tile_size):
        raise ValueError("Terrain texture must use the original 32 pixels per tile")
    height = (rows - 2 * border) * tile_size
    width = image.width

    elevations = heights[:, border : border + columns + 1].astype(numpy.int32)
    screen_y = (numpy.arange(rows + 1, dtype=numpy.int32) - border) * tile_size
    corners = screen_y[:, None] - elevations
    north = _projected_edges(corners[:-1], south=False)
    south = _projected_edges(corners[1:], south=True)
    first_y = north.min(axis=1)
    last_y = south.max(axis=1)
    del elevations, corners

    # Original dynamic light selects the brighter (lower) shade before interpolation.
    levels = numpy.minimum(vertex_shades(heights, daylight, necromancer=necromancer), light_levels)
    shade = _horizontal_shades(levels[:, border : border + columns + 1].astype(numpy.int32))
    lookup = _palette_rows(numpy.arange(_TERRAIN_LEVELS, 0, -1), daylight.tint, 32)
    result = PIL.Image.new("RGBA", (columns * scale, (rows - 2 * border) * scale))

    for strip_top in range(0, height, _STRIP_HEIGHT):
        strip_bottom = min(strip_top + _STRIP_HEIGHT, height)
        strip = numpy.zeros((strip_bottom - strip_top, width, 4), dtype=numpy.uint8)
        for row in numpy.flatnonzero((first_y < strip_bottom) & (last_y > strip_top)):
            top = numpy.maximum(north[row], strip_top)
            bottom = numpy.minimum(south[row], strip_bottom)
            lengths = bottom - top
            sample, x = numpy.nonzero(numpy.arange(lengths.max())[:, None] < lengths)
            y = top[x] + sample
            from_top = y - north[row, x]
            span = south[row, x] - north[row, x]

            # Use truncated steps with 16 fractional bits for texels and 9 for shades.
            texture_y = (from_top * (0x200000 // span)) >> 16
            shade_difference = shade[row + 1, x] - shade[row, x]
            shade_step = numpy.sign(shade_difference) * (numpy.abs(shade_difference) // span)
            shade_index = (shade[row, x] + 256 + from_top * shade_step) >> 9

            texture_top = row * tile_size
            texture = numpy.asarray(image.crop((0, texture_top, width, texture_top + tile_size)))
            color = texture[texture_y, x, :3]
            strip[y - strip_top, x, :3] = lookup[shade_index[:, None], (0, 1, 2), color]
            strip[y - strip_top, x, 3] = 255
        strip_image = PIL.Image.fromarray(strip)
        if scale != tile_size:
            # Strip boundaries are whole tile rows, so box sampling stays inside each strip.
            strip_size = result.width, strip_image.height * scale // tile_size
            strip_image = strip_image.resize(strip_size, PIL.Image.Resampling.BOX)
        result.paste(strip_image, (0, strip_top * scale // tile_size))
    return result
