"""Read frames from Rage of Mages indexed `.256` files."""

import struct

import PIL.Image

import rageofmages.formats.res


FRAME_COUNT = struct.Struct("<I")
FRAME_HEADER = struct.Struct("<3I")
PALETTE_SIZE = 256 * 4
EMBEDDED_PALETTE = 0x80000000


def _decode_frame(packets: bytes, width: int, height: int, palette: list[bytes]) -> PIL.Image.Image:
    pixels = bytearray(width * height * 4)
    x = y = position = 0
    while y < height and position < len(packets):
        command = packets[position]
        position += 1
        count = command & 0x3f
        operation = command & 0xc0
        if operation == 0x40:
            if y + count > height:
                raise ValueError("Sprite256 packet skips beyond the frame")
            y += count
            continue
        if x + count > width:
            raise ValueError("Sprite256 packet crosses a frame row")
        if operation == 0:
            if position + count > len(packets):
                raise ValueError("Truncated Sprite256 color run")
            start = (y * width + x) * 4
            indices = packets[position : position + count]
            pixels[start : start + 4 * count] = b"".join(palette[index] for index in indices)
            position += count
        x += count
        if x == width:
            x = 0
            y += 1
    if y != height or position != len(packets):
        raise ValueError("Invalid end of Sprite256 frame")
    return PIL.Image.frombytes("RGBA", (width, height), bytes(pixels))


def read_frames(
    data: bytes, count: int | None = None, *, palette: bytes | None = None
) -> list[PIL.Image.Image]:
    """Decode all RGBA frames, or only the first count frames when requested."""
    footer = len(data) - FRAME_COUNT.size
    if footer < 0:
        raise ValueError("Truncated Sprite256 footer")
    (frame_word,) = FRAME_COUNT.unpack_from(data, footer)
    palette_size = PALETTE_SIZE if frame_word & EMBEDDED_PALETTE else 0
    if not palette_size and palette is None:
        raise ValueError("Sprite256 files without an embedded palette are unsupported")
    if footer < palette_size or (palette is not None and len(palette) != PALETTE_SIZE):
        raise ValueError("Truncated Sprite256 palette")

    frame_count = frame_word & (EMBEDDED_PALETTE - 1)
    max_frames = (footer - palette_size) // FRAME_HEADER.size
    if not 1 <= frame_count <= max_frames:
        raise ValueError("Invalid Sprite256 frame count")
    if count is None:
        count = frame_count
    if not 0 <= count <= frame_count:
        raise ValueError("Requested Sprite256 frame count is out of range")

    # Palette entries are BGRX. The packet stream records transparent runs.
    colors = [
        bytes((red, green, blue, 255))
        for blue, green, red, _ in struct.iter_unpack("4B", data[:palette_size] if palette is None else palette)
    ]
    frames = []
    position = palette_size
    for _ in range(count):
        if position + FRAME_HEADER.size > footer:
            raise ValueError("Truncated Sprite256 frame header")
        width, height, size = FRAME_HEADER.unpack_from(data, position)
        position += FRAME_HEADER.size
        end = position + size
        if not width or not height or end > footer:
            raise ValueError("Invalid Sprite256 frame dimensions or packet size")
        frames.append(_decode_frame(data[position:end], width, height, colors))
        position = end
    if count == frame_count and position != footer:
        raise ValueError("Unexpected data after the last Sprite256 frame")
    return frames


def read_sheet(
    graphics: rageofmages.formats.res.ResourceArchive,
    path: str,
    count: int | None = None,
    *,
    palette: bytes | None = None,
) -> tuple[list[PIL.Image.Image], list[PIL.Image.Image]]:
    """Return the base and optional blend sheets using the same palette."""
    data = graphics.read(f"{path}.256")
    frames = read_frames(data, count, palette=palette)
    secondary_path = f"{path}b.256"
    if secondary_path not in graphics.members:
        return frames, []
    colors = data[:PALETTE_SIZE] if palette is None else palette
    secondary = read_frames(graphics.read(secondary_path), count, palette=colors)
    if len(secondary) != len(frames):
        raise ValueError(f"Sprite sheet frame counts differ for {path}")
    return frames, secondary
