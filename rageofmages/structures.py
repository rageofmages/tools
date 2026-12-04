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

    @property
    def period(self) -> int:
        """Return the length of the animation cycle in game ticks."""
        return len(self._cycle) or 1

    def frame_at(self, tick: int) -> PIL.Image.Image:
        """Return the assembled sprite at the given game tick."""
        if self._cycle:
            return self._cycle[tick % self.period]
        return self.image


def _assemble_sprite(frames: list[PIL.Image.Image], tile_width: int, full_height: int) -> PIL.Image.Image:
    image = PIL.Image.new("RGBA", (tile_width * TILE_SIZE, full_height * TILE_SIZE))
    for index, frame in enumerate(frames):
        if frame.size != (TILE_SIZE, TILE_SIZE):
            raise ValueError("Invalid structure sprite frame dimensions")
        row, column = divmod(index, tile_width)
        image.paste(frame, (column * TILE_SIZE, row * TILE_SIZE))
    return image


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


def _read_images(
    data: bytes, tile_width: int, full_height: int, animated_tiles: tuple[int, ...], schedule: tuple[int, ...]
) -> tuple[PIL.Image.Image, tuple[PIL.Image.Image, ...]]:
    tile_count = tile_width * full_height
    supplemental_count = len(animated_tiles) * max(schedule, default=0)
    frames = rageofmages.formats.sprite256.read_frames(data, count=tile_count + supplemental_count)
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
    """Load upright RGBA artwork at 32 pixels per map tile for the requested classes."""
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
        animated_tiles, schedule = _animation_schedule(registry, prefix, tile_width * full_height)
        image, cycle = _read_images(
            graphics.read(f"structures/{file}.256"), tile_width, full_height, animated_tiles, schedule
        )
        name = str(registry[prefix + "desctext"])
        sprites[class_id] = StructureSprite(name, tile_width, tile_height, full_height, shadow_y, image, cycle)
    return sprites
