"""Load assembled structure art and animation from the game registry and indexed sprites."""

import dataclasses

import PIL.Image

import rageofmages.formats.reg
import rageofmages.formats.res
import rageofmages.formats.sprite256


TILE_SIZE = 32


@dataclasses.dataclass(frozen=True)
class StructureSprite:
    name: str
    tile_width: int
    tile_height: int
    full_height: int
    shadow_y: int
    image: PIL.Image.Image
    _cycle: tuple[PIL.Image.Image, ...] = dataclasses.field(default=(), repr=False)
    light_radius: int = 0
    light_pulse: int = 0
    flat: bool = False
    destroyed_image: PIL.Image.Image | None = None
    bridge_frames: tuple[PIL.Image.Image, ...] = dataclasses.field(default=(), repr=False)
    secondary_image: PIL.Image.Image | None = None
    _secondary_cycle: tuple[PIL.Image.Image, ...] = dataclasses.field(default=(), repr=False)
    destroyed_secondary: PIL.Image.Image | None = None
    bridge_secondary_frames: tuple[PIL.Image.Image, ...] = dataclasses.field(default=(), repr=False)

    @property
    def period(self) -> int:
        """Return the length of the animation cycle in game ticks."""
        return len(self._cycle) or 1

    def frame_at(self, tick: int) -> PIL.Image.Image:
        """Return the assembled sprite at the given game tick."""
        if self._cycle:
            return self._cycle[tick % self.period]
        return self.image

    def secondary_at(self, tick: int, *, destroyed: bool = False) -> PIL.Image.Image | None:
        """Return the blend companion for the selected animation or rubble frame."""
        if destroyed and self.destroyed_image is not None:
            return self.destroyed_secondary
        if self._secondary_cycle:
            return self._secondary_cycle[tick % self.period]
        return self.secondary_image


def _assemble_sprite(frames: list[PIL.Image.Image], tile_width: int, full_height: int) -> PIL.Image.Image:
    image = PIL.Image.new("RGBA", (tile_width * TILE_SIZE, full_height * TILE_SIZE))
    for index, frame in enumerate(frames):
        if frame.size != (TILE_SIZE, TILE_SIZE):
            raise ValueError("Invalid structure sprite frame dimensions")
        row, column = divmod(index, tile_width)
        image.paste(frame, (column * TILE_SIZE, row * TILE_SIZE))
    return image


def _vertical_bridge_frame(column: int, row: int, width: int, height: int) -> int:
    # The bridge frames form a row-major 3 by 3 tile template.
    if column == 0:
        horizontal = 0
    elif column == width - 1:
        horizontal = 2
    else:
        horizontal = 1
    if row == 0:
        return horizontal
    if row == height - 1:
        return horizontal + 6
    return horizontal + 3


def _horizontal_bridge_frame(column: int, row: int, width: int, height: int, tick: int) -> int:
    # Alternate the rail patterns and animate the south edge.
    if row == 0:
        if column == 0:
            return 0
        if column == width - 1:
            return 3
        return (column & 1) + 1
    if row == height - 1:
        if column == 0:
            return 7
        if column == width - 1:
            return 13
        if column & 1:
            return 12
        return (tick & 3) + 8
    if column == 0:
        return 4
    if column == width - 1:
        return 6
    return 5


def assemble_bridge(
    frames: tuple[PIL.Image.Image, ...], class_id: int, width: int, height: int, tick: int
) -> PIL.Image.Image:
    """Return the bridge art on a uniform grid at 32 pixels per map tile."""
    if class_id not in (33, 37):
        raise ValueError(f"Unsupported wooden bridge class {class_id}")
    if not 1 <= width <= 255 or not 1 <= height <= 255:
        raise ValueError("Wooden bridge width and height must each be between 1 and 255 tiles")
    if len(frames) < (9 if class_id == 33 else 14):
        raise ValueError(f"Missing tile frames for wooden bridge class {class_id}")

    tiles = []
    for row in range(height):
        for column in range(width):
            if class_id == 33:
                index = _vertical_bridge_frame(column, row, width, height)
            else:
                index = _horizontal_bridge_frame(column, row, width, height, tick)
            tiles.append(frames[index])
    return _assemble_sprite(tiles, width, height)


def _animation_schedule(
    registry: dict[str, int | str | tuple[int, ...]], prefix: str, tile_count: int
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    phases = int(registry.get(prefix + "phases", 1))
    times = registry.get(prefix + "animtime", ())
    phase_indices = registry.get(prefix + "animframe", ())
    if phases <= 1 or not times or not phase_indices:
        return (), ()

    mask = str(registry.get(prefix + "animmask", ""))
    if (
        not isinstance(times, tuple)
        or not isinstance(phase_indices, tuple)
        or len(times) != len(phase_indices)
        or len(mask) != tile_count
        or any(time < 0 for time in times)
        or any(not 0 <= phase < phases for phase in phase_indices)
    ):
        raise ValueError(f"Invalid structure animation in {prefix.rstrip('/')}")

    animated_tiles = tuple(index for index, character in enumerate(mask) if character != "-")
    schedule = tuple(phase for time, phase in zip(times, phase_indices) for _ in range(time))
    if not animated_tiles or not any(schedule):
        return (), ()
    return animated_tiles, schedule


def _assemble_animation(
    frames: list[PIL.Image.Image],
    tile_width: int,
    full_height: int,
    animated_tiles: tuple[int, ...],
    schedule: tuple[int, ...],
) -> tuple[PIL.Image.Image, tuple[PIL.Image.Image, ...]]:
    tile_count = tile_width * full_height
    supplemental_count = len(animated_tiles) * max(schedule, default=0)
    if len(frames) < tile_count + supplemental_count:
        raise ValueError("Missing structure sprite frames")
    base_frames = frames[:tile_count]
    base_image = _assemble_sprite(base_frames, tile_width, full_height)
    phase_images = {0: base_image}
    for phase in set(schedule) - {0}:
        phase_frames = base_frames.copy()
        # Phase zero is full art. Other phases contain only the tiles enabled by the mask.
        start = tile_count + (phase - 1) * len(animated_tiles)
        for offset, tile in enumerate(animated_tiles):
            phase_frames[tile] = frames[start + offset]
        phase_images[phase] = _assemble_sprite(phase_frames, tile_width, full_height)
    return base_image, tuple(phase_images[phase] for phase in schedule)


def load_structure_sprites(
    graphics: rageofmages.formats.res.ResourceArchive, class_ids: set[int]
) -> dict[int, StructureSprite]:
    """Load structure artwork and metadata at 32 pixels per map tile."""
    if not class_ids:
        return {}
    registry = rageofmages.formats.reg.read_registry(graphics.read("structures/structures.reg"))
    classes = {
        int(registry[f"structure{index}/id"]): f"structure{index}/"
        for index in range(int(registry["global/count"]))
    }
    sprites: dict[int, StructureSprite] = {}
    for class_id in sorted(class_ids):
        prefix = classes[class_id]
        file = str(registry[prefix + "file"]).replace("\\", "/").lower()
        tile_width = int(registry[prefix + "tilewidth"])
        tile_height = int(registry[prefix + "tileheight"])
        full_height = int(registry[prefix + "fullheight"])
        if tile_width <= 0 or full_height <= 0:
            raise ValueError("Invalid structure sprite dimensions")
        shadow_y = int(registry.get(prefix + "shadowy", 0))
        tile_count = tile_width * full_height
        animated_tiles, schedule = _animation_schedule(registry, prefix, tile_count)
        frames, secondary_frames = rageofmages.formats.sprite256.read_sheet(graphics, f"structures/{file}")
        image, cycle = _assemble_animation(frames, tile_width, full_height, animated_tiles, schedule)
        secondary_image, secondary_cycle = None, ()
        if secondary_frames:
            secondary_image, secondary_cycle = _assemble_animation(
                secondary_frames, tile_width, full_height, animated_tiles, schedule
            )
        destroyed_image = None
        destroyed_secondary = None
        if not int(registry.get(prefix + "indestructible", 0)):
            # The original uses the final full set of tiles, with the same canvas and anchor.
            destroyed_image = image
            destroyed_secondary = secondary_image
            if len(frames) > tile_count:
                destroyed_image = _assemble_sprite(frames[-tile_count:], tile_width, full_height)
                if secondary_frames:
                    destroyed_secondary = _assemble_sprite(secondary_frames[-tile_count:], tile_width, full_height)
        name = str(registry[prefix + "desctext"])
        wooden_bridge = class_id in (33, 37)
        sprites[class_id] = StructureSprite(
            name,
            tile_width,
            tile_height,
            full_height,
            shadow_y,
            image,
            cycle,
            light_radius=int(registry.get(prefix + "lightradius", 0)),
            light_pulse=int(registry.get(prefix + "lightpulse", 0)),
            flat=bool(int(registry.get(prefix + "flat", 0))),
            destroyed_image=destroyed_image,
            bridge_frames=tuple(frames) if wooden_bridge else (),
            secondary_image=secondary_image,
            _secondary_cycle=secondary_cycle,
            destroyed_secondary=destroyed_secondary,
            bridge_secondary_frames=tuple(secondary_frames) if wooden_bridge else (),
        )
    return sprites
