"""Load the standing art for units placed on original Rage of Mages maps."""

import dataclasses

import PIL.Image

import rageofmages.formats.reg
import rageofmages.formats.res
import rageofmages.formats.sprite256


UNIT_SETTINGS = ("file", "index", "width", "height", "centerx", "centery", "flip")
DIRECTION_COUNT = 16
NO_PARENT = 0xffffffff


@dataclasses.dataclass(frozen=True)
class UnitFrame:
    image: PIL.Image.Image
    anchor_x: int
    anchor_y: int


def _read_settings(
    registry: dict[str, rageofmages.formats.reg.RegistryValue], prefixes: dict[int, str], class_id: int
) -> dict[str, int]:
    settings: dict[str, int] = {}
    seen = set()
    current = class_id
    while current != NO_PARENT:
        if current in seen or current not in prefixes:
            raise ValueError(f"Invalid unit registry parent chain for class {class_id}")
        seen.add(current)
        prefix = prefixes[current]
        for field in UNIT_SETTINGS:
            value = registry.get(prefix + field)
            if field not in settings and isinstance(value, int):
                settings[field] = value - 0x100000000 if value >= 0x80000000 else value
        current = int(registry.get(prefix + "parent", NO_PARENT))
    return settings


def _facing_frames(
    frames: list[PIL.Image.Image], flip: bool, offset_x: int, offset_y: int
) -> tuple[UnitFrame, ...]:
    directions = []
    for direction in range(DIRECTION_COUNT):
        # The standing frames begin with game direction `8`.
        index = (direction - 8) & 15
        mirrored = flip and index > 8
        if mirrored:
            index = DIRECTION_COUNT - index
        image = frames[index]
        if mirrored:
            image = image.transpose(PIL.Image.Transpose.FLIP_LEFT_RIGHT)
        directions.append(UnitFrame(image, image.width // 2 + offset_x, image.height // 2 + offset_y))
    return tuple(directions)


def load_unit_sprites(
    graphics: rageofmages.formats.res.ResourceArchive, class_ids: set[int]
) -> dict[int, tuple[UnitFrame, ...]]:
    """Return sixteen RGBA standing frames per class, indexed by game direction."""
    if not class_ids:
        return {}
    registry = rageofmages.formats.reg.read_registry(graphics.read("units/units.reg"))
    prefixes = {
        int(registry[f"unit{index}/id"]): f"unit{index}/"
        for index in range(int(registry["global/unitcount"]))
    }

    sprites: dict[int, tuple[UnitFrame, ...]] = {}
    for class_id in sorted(class_ids):
        settings = _read_settings(registry, prefixes, class_id)
        if settings.get("index") != 0:
            raise ValueError(f"Unsupported sprite atlas index for unit class {class_id}")
        filename = str(registry[f"files/file{settings['file']}"]).replace("\\", "/").lower()
        flip = bool(settings.get("flip", 0))
        frames = rageofmages.formats.sprite256.read_frames(
            graphics.read(f"units/{filename}.256"), count=9 if flip else DIRECTION_COUNT
        )
        offset_x = settings["centerx"] - settings["width"] // 2
        offset_y = settings["centery"] - settings["height"] // 2
        sprites[class_id] = _facing_frames(frames, flip, offset_x, offset_y)
    return sprites
