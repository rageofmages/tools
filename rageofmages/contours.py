"""Draw an antialiased outer contour for a unit's silhouette."""

import math
import collections.abc

import numpy
import PIL.Image


_SUPERSAMPLE = 6
_COLOR = (250, 239, 213)
_OPACITY = 176


def _outer_ring(mask: numpy.ndarray, radius: int) -> numpy.ndarray:
    # Each row of the disk covers a contiguous horizontal interval.
    width = mask.shape[1]
    prefix = numpy.zeros((mask.shape[0], width + 1), dtype=numpy.int32)
    numpy.cumsum(mask, axis=1, out=prefix[:, 1:])
    columns = numpy.arange(width)
    expanded = numpy.zeros_like(mask)
    reach = -1
    for dy in range(radius + 1):
        horizontal = math.isqrt(radius * radius - dy * dy)
        if horizontal != reach:
            reach = horizontal
            left = numpy.maximum(columns - reach, 0)
            right = numpy.minimum(columns + reach + 1, width)
            spans = prefix[:, right] != prefix[:, left]
        if dy == 0:
            expanded |= spans
        else:
            expanded[dy:] |= spans[:-dy]
            expanded[:-dy] |= spans[dy:]
    return expanded & ~mask


def unit_contour(
    frames: collections.abc.Sequence[tuple[PIL.Image.Image, tuple[int, int], tuple[int, int]]], output_width: int
) -> tuple[PIL.Image.Image, tuple[int, int]]:
    """Outline the union of placed frames and return its relative top-left corner."""
    if not frames:
        raise ValueError("A unit contour needs at least one frame")
    radius = max(1, round(7 * output_width / 1008))
    pad = (radius + _SUPERSAMPLE - 1) // _SUPERSAMPLE
    left = min(x for _, (x, _), _ in frames) - pad
    top = min(y for _, (_, y), _ in frames) - pad
    right = max(x + width for _, (x, _), (width, _) in frames) + pad
    bottom = max(y + height for _, (_, y), (_, height) in frames) + pad
    size = right - left, bottom - top

    mask = numpy.zeros((size[1] * _SUPERSAMPLE, size[0] * _SUPERSAMPLE), dtype=numpy.bool_)
    for image, (x, y), (width, height) in frames:
        high_size = width * _SUPERSAMPLE, height * _SUPERSAMPLE
        alpha = image.getchannel("A").resize(high_size, PIL.Image.Resampling.BILINEAR)
        px, py = (x - left) * _SUPERSAMPLE, (y - top) * _SUPERSAMPLE
        mask[py : py + high_size[1], px : px + high_size[0]] |= numpy.asarray(alpha) >= 128

    ring = _outer_ring(mask, radius)
    alpha = PIL.Image.fromarray(ring.astype(numpy.uint8) * _OPACITY)
    contour = PIL.Image.new("RGBA", size, _COLOR)
    contour.putalpha(alpha.resize(size, PIL.Image.Resampling.BOX))
    return contour, (left, top)
