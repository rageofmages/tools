"""Read frames from Rage of Mages indexed `.256` files with embedded palettes."""

import struct

import PIL.Image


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


def read_frames(data: bytes, count: int | None = None) -> list[PIL.Image.Image]:
    """Decode all RGBA frames, or only the first count frames when requested."""
    footer = len(data) - FRAME_COUNT.size
    if footer < 0:
        raise ValueError("Truncated Sprite256 footer")
    (frame_word,) = FRAME_COUNT.unpack_from(data, footer)
    if not frame_word & EMBEDDED_PALETTE:
        raise ValueError("Sprite256 files without an embedded palette are unsupported")
    if footer < PALETTE_SIZE:
        raise ValueError("Truncated Sprite256 palette")

    frame_count = frame_word & (EMBEDDED_PALETTE - 1)
    max_frames = (footer - PALETTE_SIZE) // FRAME_HEADER.size
    if not 1 <= frame_count <= max_frames:
        raise ValueError("Invalid Sprite256 frame count")
    if count is None:
        count = frame_count
    if not 0 <= count <= frame_count:
        raise ValueError("Requested Sprite256 frame count is out of range")

    # Palette entries are BGRX. The packet stream records transparent runs.
    palette = [
        bytes((red, green, blue, 255))
        for blue, green, red, _ in struct.iter_unpack("4B", data[:PALETTE_SIZE])
    ]
    frames = []
    position = PALETTE_SIZE
    for _ in range(count):
        if position + FRAME_HEADER.size > footer:
            raise ValueError("Truncated Sprite256 frame header")
        width, height, size = FRAME_HEADER.unpack_from(data, position)
        position += FRAME_HEADER.size
        end = position + size
        if not width or not height or end > footer:
            raise ValueError("Invalid Sprite256 frame dimensions or packet size")
        frames.append(_decode_frame(data[position:end], width, height, palette))
        position = end
    if count == frame_count and position != footer:
        raise ValueError("Unexpected data after the last Sprite256 frame")
    return frames
