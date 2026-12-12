"""Load the art for units placed on original Rage of Mages maps."""

import bisect
import dataclasses
import enum
import itertools

import PIL.Image

import rageofmages.formats.reg
import rageofmages.formats.res
import rageofmages.formats.sprite256


UNIT_SETTINGS = (
    "file", "index", "width", "height", "centerx", "centery", "flip", "palette", "z",
    "dying", "movephases", "movebeginphases", "attackphases", "dyingphases", "bonephases", "idlephases", "tilesize",
)
DIRECTION_COUNT = 16
NO_PARENT = 0xffffffff
BMP_PALETTE_OFFSET = 54
PLAYER_PALETTE_COUNT = 16


class UnitPose(enum.Enum):
    STANDING = enum.auto()
    DOWNED = enum.auto()
    CORPSE = enum.auto()


UnitSpriteKey = (
    int
    | tuple[int, int]
    | tuple[int, int, UnitPose]
    | tuple[int, int, UnitPose, int | None]
    | tuple[int, int, UnitPose, int | None, str]
)


def initial_pose(hp: int) -> UnitPose:
    if hp <= -10:
        return UnitPose.CORPSE
    # The map uses `-1` to request the unit's default health.
    if hp <= 0 and hp != -1:
        return UnitPose.DOWNED
    return UnitPose.STANDING


@dataclasses.dataclass(frozen=True)
class UnitFrame:
    image: PIL.Image.Image
    anchor_x: int
    anchor_y: int
    secondary: PIL.Image.Image | None = None
    secondary_anchor_x: int | None = None
    secondary_anchor_y: int | None = None
    airborne: bool = False
    tile_size: int = 1


def _read_settings(
    registry: dict[str, rageofmages.formats.reg.RegistryValue], prefixes: dict[int, str], class_id: int, *, tick: int
) -> dict[str, int]:
    settings: dict[str, int] = {}
    idle_times: tuple[int, ...] = ()
    idle_frames: tuple[int, ...] = ()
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
        times = registry.get(prefix + "idleanimtime")
        frames = registry.get(prefix + "idleanimframe")
        if not idle_times and isinstance(times, tuple):
            idle_times = times
        if not idle_frames and isinstance(frames, tuple):
            idle_frames = frames
        current = int(registry.get(prefix + "parent", NO_PARENT))
    idle_phases = settings.get("idlephases", 0)
    if idle_phases:
        ends = tuple(itertools.accumulate(idle_times))
        if (
            not ends or ends[-1] <= 0 or len(idle_times) != len(idle_frames)
            or any(time < 0 for time in idle_times) or any(not 0 <= frame < idle_phases for frame in idle_frames)
        ):
            raise ValueError(f"Invalid idle animation for unit class {class_id}")
        settings["idleframe"] = idle_frames[bisect.bisect_right(ends, tick % ends[-1])]
    return settings


def _facing_indices(settings: dict[str, int], pose: UnitPose) -> list[tuple[int, bool]]:
    flip = bool(settings.get("flip", 0))
    first, phases, facings = 0, 1, DIRECTION_COUNT
    idle_frame = settings.get("idleframe") if pose is UnitPose.STANDING else None
    if pose is not UnitPose.STANDING or idle_frame is not None:
        facings = DIRECTION_COUNT // 2
        stored_facings = 5 if flip else facings
        standing_count = 9 if flip else DIRECTION_COUNT
        first = standing_count + stored_facings * (
            settings["movephases"] + settings["movebeginphases"] + settings["attackphases"]
        )
        dying_phases = settings["dyingphases"]
        if idle_frame is not None:
            phases = settings["idlephases"]
            first += stored_facings * dying_phases + idle_frame
        elif pose is UnitPose.DOWNED:
            phases = dying_phases
            first += dying_phases - 1
        else:
            # Use the first corpse frame for each facing in a static map.
            phases = settings["bonephases"]
            first += stored_facings * dying_phases

    indices = []
    for direction in range(DIRECTION_COUNT):
        # The frame groups start at game direction `8`.
        facing = ((direction - 8) % DIRECTION_COUNT) // (DIRECTION_COUNT // facings)
        mirrored = flip and facing > facings // 2
        if mirrored:
            facing = facings - facing
        indices.append((first + facing * phases, mirrored))
    return indices


def _facing_frames(
    frames: list[PIL.Image.Image],
    secondary_frames: list[PIL.Image.Image],
    indices: list[tuple[int, bool]],
    offset_x: int,
    offset_y: int,
    *,
    airborne: bool,
    tile_size: int,
) -> tuple[UnitFrame, ...]:
    directions = []
    for index, mirrored in indices:
        image = frames[index]
        secondary = secondary_frames[index] if secondary_frames else None
        if mirrored:
            image = image.transpose(PIL.Image.Transpose.FLIP_LEFT_RIGHT)
            if secondary is not None:
                secondary = secondary.transpose(PIL.Image.Transpose.FLIP_LEFT_RIGHT)
        directions.append(
            UnitFrame(
                image,
                image.width // 2 + offset_x,
                image.height // 2 + offset_y,
                secondary,
                secondary.width // 2 + offset_x if secondary is not None else None,
                secondary.height // 2 + offset_y if secondary is not None else None,
                airborne,
                tile_size,
            )
        )
    return tuple(directions)


def load_unit_sprites(
    graphics: rageofmages.formats.res.ResourceArchive, class_ids: set[UnitSpriteKey], *, tick: int = 0
) -> dict[UnitSpriteKey, tuple[UnitFrame, ...]]:
    """Return facing frames by class, grade, pose, and optional player palette."""
    if not class_ids:
        return {}
    registry = rageofmages.formats.reg.read_registry(graphics.read("units/units.reg"))
    prefixes = {
        int(registry[f"unit{index}/id"]): f"unit{index}/"
        for index in range(int(registry["global/unitcount"]))
    }

    sprites: dict[UnitSpriteKey, tuple[UnitFrame, ...]] = {}
    player_palettes = None
    palette_size = rageofmages.formats.sprite256.PALETTE_SIZE
    for key in class_ids:
        player_palette = None
        sprite_path = None
        if isinstance(key, int):
            class_id, grade, pose = key, None, UnitPose.STANDING
        elif len(key) == 2:
            class_id, grade = key
            pose = UnitPose.STANDING
        elif len(key) == 3:
            class_id, grade, pose = key
        elif len(key) == 4:
            class_id, grade, pose, player_palette = key
        else:
            class_id, grade, pose, player_palette, sprite_path = key
        settings = _read_settings(registry, prefixes, class_id, tick=tick)
        palette_count = settings.get("palette", 0)
        tile_size = settings.get("tilesize", 1)
        if pose is not UnitPose.STANDING:
            settings = _read_settings(registry, prefixes, settings["dying"], tick=tick)
        if settings.get("index") != 0:
            raise ValueError(f"Unsupported sprite atlas index for unit class {class_id}")
        filename = sprite_path or str(registry[f"files/file{settings['file']}"]).replace("\\", "/").lower()
        palette = None
        if grade is not None and palette_count:
            chosen = 1 if palette_count == 1 else grade
            if 1 <= chosen <= palette_count:
                parent = filename.rpartition("/")[0]
                name = "palette" if chosen == 1 else f"palette{chosen}"
                data = graphics.read(f"units/{parent}/{name}.pal")
                palette = data[BMP_PALETTE_OFFSET : BMP_PALETTE_OFFSET + palette_size]
        elif not palette_count and player_palette is not None and 0 <= player_palette < PLAYER_PALETTE_COUNT:
            if player_palettes is None:
                player_palettes = graphics.read("units/humans/human.pal")
            start = player_palette * palette_size
            palette = player_palettes[start : start + palette_size]
        indices = _facing_indices(settings, pose)
        count = max(index for index, _ in indices) + 1
        frames, secondary = rageofmages.formats.sprite256.read_sheet(graphics, f"units/{filename}", count, palette=palette)
        offset_x = settings["centerx"] - settings["width"] // 2
        offset_y = settings["centery"] - settings["height"] // 2
        sprites[key] = _facing_frames(
            frames, secondary, indices, offset_x, offset_y, airborne=bool(settings.get("z", 0)), tile_size=tile_size
        )
    return sprites
