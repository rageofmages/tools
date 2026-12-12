"""Rasterize the horizontal sprite shadows used by the original software renderer."""

import math

import numpy
import PIL.Image


def cast_shadow(
    image: PIL.Image.Image,
    pivot_y: float,
    angle: float,
    opacity: int,
    *,
    tile_height: int | None = None,
) -> tuple[PIL.Image.Image, int]:
    """Return a black RGBA shadow and its horizontal offset from the native sprite.

    Each structure tile starts a new fixed-point shear. Other sprites shear
    continuously from the top of the frame. The angle is in radians.
    """
    slope = math.tan(angle)
    fixed_slope = int(slope * 0x10000)
    tile_height = tile_height or image.height
    offsets = []
    for top in range(0, image.height, tile_height):
        height = min(tile_height, image.height - top)
        # The caller aligns the bottom of the shear with the sprite's shadow pivot.
        start = int(slope * (pivot_y - top - height)) + int(height * fixed_slope / 0x10000)
        offsets.extend(start - ((row * fixed_slope) >> 16) for row in range(height))

    coverage = image if image.mode == "L" else image.getchannel("A")
    coverage = numpy.asarray(coverage.point([round(value * opacity / 255) for value in range(256)]))
    left = min(offsets)
    alpha = numpy.zeros((image.height, image.width + max(offsets) - left), dtype=numpy.uint8)
    for row, offset in enumerate(offsets):
        start = offset - left
        alpha[row, start : start + image.width] = coverage[row]

    shadow = PIL.Image.new("RGBA", (alpha.shape[1], image.height))
    shadow.putalpha(PIL.Image.fromarray(alpha))
    return shadow, left


def composite_shadow(
    destination: PIL.Image.Image,
    shadow: PIL.Image.Image,
    offset: tuple[int, int],
    strength: int,
    *,
    native: bool,
) -> None:
    """Darken RGB565 channels at native scale and blend resampled coverage otherwise."""
    if not native:
        destination.alpha_composite(shadow, offset)
        return
    if not strength:
        return

    x, y = offset
    left, top = max(x, 0), max(y, 0)
    right, bottom = min(x + shadow.width, destination.width), min(y + shadow.height, destination.height)
    if left >= right or top >= bottom:
        return

    coverage = shadow.getchannel("A").crop((left - x, top - y, right - x, bottom - y))
    pixels = numpy.array(destination.crop((left, top, right, bottom)))
    covered = (numpy.asarray(coverage) != 0) & (pixels[:, :, 3] != 0)
    # The native lookup table scales the 5/6/5-bit values before expanding them back to RGB8.
    shifts = (3, 2, 3)
    channels = pixels[covered, :3] >> shifts
    channels = channels * (16 - strength) // 16
    pixels[covered, :3] = channels << shifts
    destination.paste(PIL.Image.fromarray(pixels), (left, top))
