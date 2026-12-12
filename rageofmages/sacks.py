"""Load the original ground sack sprites."""

import dataclasses

import PIL.Image

import rageofmages.formats.res
import rageofmages.formats.sprite256


@dataclasses.dataclass(frozen=True)
class SackSprite:
    image: PIL.Image.Image
    anchor_x: int
    anchor_y: int
    secondary: PIL.Image.Image | None = None


def frame_for_value(value: int) -> int:
    """Choose one of the six native appearance frames by total sack value."""
    return min(5, len(str(max(value, 1))) - 1)


def load_sack_sprite(graphics: rageofmages.formats.res.ResourceArchive, frame: int = 0) -> SackSprite:
    """Load a native sack appearance, capped at the largest in-game size."""
    if frame < 0:
        raise ValueError("Sack frame cannot be negative")
    frame = min(frame, 5)
    frames, secondary = rageofmages.formats.sprite256.read_sheet(graphics, "backpack/sprites", frame + 1)
    base = frames[0]
    return SackSprite(frames[frame], base.width // 2, base.height // 2 + 4, secondary[frame] if secondary else None)
