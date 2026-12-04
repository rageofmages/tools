"""Load the original scenery sprite frames and animation cycles."""

import bisect
import dataclasses
import itertools

import PIL.Image

import rageofmages.formats.reg
import rageofmages.formats.res
import rageofmages.formats.sprite256


@dataclasses.dataclass(frozen=True)
class ObjectSprite:
    anchor_x: int
    anchor_y: int
    frames: tuple[PIL.Image.Image, ...]
    animation_ends: tuple[int, ...]
    animation_frames: tuple[int, ...]

    @property
    def period(self) -> int:
        return self.animation_ends[-1]

    def frame_at(self, tick: int) -> PIL.Image.Image:
        frame = bisect.bisect_right(self.animation_ends, tick % self.period)
        return self.frames[self.animation_frames[frame]]


def _align_frames(
    frames: list[PIL.Image.Image], width: int, height: int, center_x: int, center_y: int
) -> tuple[int, int, tuple[PIL.Image.Image, ...]]:
    offsets_x = [width // 2 - frame.width // 2 for frame in frames]
    offsets_y = [height // 2 - frame.height // 2 for frame in frames]
    left = min(0, *offsets_x)
    top = min(0, *offsets_y)
    right = max(width, *(x + frame.width for x, frame in zip(offsets_x, frames)))
    bottom = max(height, *(y + frame.height for y, frame in zip(offsets_y, frames)))
    aligned = []
    for frame, x, y in zip(frames, offsets_x, offsets_y):
        image = PIL.Image.new("RGBA", (right - left, bottom - top))
        image.paste(frame, (x - left, y - top))
        aligned.append(image)
    return center_x - left, center_y - top, tuple(aligned)


def _object_definitions(
    registry: dict[str, rageofmages.formats.reg.RegistryValue]
) -> dict[int, dict[str, rageofmages.formats.reg.RegistryValue]]:
    definitions = {}
    for index in range(int(registry["global/objectcount"])):
        prefix = f"object{index}/"
        own = {key[len(prefix) :]: value for key, value in registry.items() if key.startswith(prefix)}
        parent = definitions.get(own.get("parent"), {})
        inherited = {
            key: value
            for key, value in parent.items()
            if key in ("index", "width", "height", "centerx", "centery", "animationtime", "animationframe")
        }
        definitions[int(own["id"])] = inherited | own
    return definitions


def load_object_sprites(
    graphics: rageofmages.formats.res.ResourceArchive, class_ids: set[int]
) -> dict[int, ObjectSprite]:
    """Load scenery classes with available art, indexed by zero-based object ID."""
    if not class_ids:
        return {}
    registry = rageofmages.formats.reg.read_registry(graphics.read("objects/objects.reg"))
    definitions = _object_definitions(registry)
    sheets: dict[int, list[PIL.Image.Image]] = {}
    sprites = {}
    for class_id in sorted(class_ids & definitions.keys()):
        definition = definitions[class_id]
        file_index = int(definition["file"])
        if file_index not in sheets:
            filename = str(registry[f"files/file{file_index}"]).replace("\\", "/").lower()
            member = f"objects/{filename}.256"
            if member not in graphics.members:
                continue
            sheets[file_index] = rageofmages.formats.sprite256.read_frames(graphics.read(member))
        durations = definition.get("animationtime", ())
        frame_indexes = definition.get("animationframe", ())
        if not isinstance(durations, tuple) or not isinstance(frame_indexes, tuple):
            raise ValueError(f"Object {class_id} has invalid animation arrays")
        steps = [(duration, frame) for duration, frame in zip(durations, frame_indexes) if duration > 0]
        if not steps:
            steps = [(1, 0)]
        start = int(definition["index"])
        end = start + max(frame for _, frame in steps) + 1
        sheet = sheets[file_index]
        if start < 0 or end > len(sheet) or any(frame < 0 for _, frame in steps):
            raise ValueError(f"Object {class_id} animation frame is outside its sprite sheet")
        # Some static objects report several Phases but only use a single frame.
        anchor_x, anchor_y, frames = _align_frames(
            sheet[start:end],
            int(definition["width"]),
            int(definition["height"]),
            int(definition["centerx"]),
            int(definition["centery"]),
        )
        ends = tuple(itertools.accumulate(duration for duration, _ in steps))
        sprites[class_id] = ObjectSprite(anchor_x, anchor_y, frames, ends, tuple(frame for _, frame in steps))
    return sprites
