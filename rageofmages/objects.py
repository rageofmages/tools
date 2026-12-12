"""Load the original scenery sprite frames and animation cycles."""

import bisect
import dataclasses
import itertools

import PIL.Image

import rageofmages.formats.reg
import rageofmages.formats.res
import rageofmages.formats.sprite256


@dataclasses.dataclass(frozen=True)
class ObjectShadowFrame:
    image: PIL.Image.Image
    anchor_x: int
    anchor_y: int
    pivot_y: int


ObjectShadows = tuple[ObjectShadowFrame | None, ObjectShadowFrame | None]


@dataclasses.dataclass(frozen=True)
class ObjectSprite:
    anchor_x: int
    anchor_y: int
    frames: tuple[PIL.Image.Image, ...]
    animation_ends: tuple[int, ...]
    animation_frames: tuple[int, ...]
    secondary_frames: tuple[PIL.Image.Image, ...] = dataclasses.field(default=(), repr=False)
    _shadow_frames: tuple[ObjectShadows, ...] = dataclasses.field(default=(), repr=False)

    @property
    def period(self) -> int:
        return self.animation_ends[-1]

    def _frame_index_at(self, tick: int) -> int:
        frame = bisect.bisect_right(self.animation_ends, tick % self.period)
        return self.animation_frames[frame]

    def frame_at(self, tick: int) -> PIL.Image.Image:
        return self.frames[self._frame_index_at(tick)]

    def secondary_at(self, tick: int) -> PIL.Image.Image | None:
        if self.secondary_frames:
            return self.secondary_frames[self._frame_index_at(tick)]
        return None

    def shadow_at(self, tick: int) -> ObjectShadows:
        """Return the unpadded primary and secondary shadow frames."""
        if self._shadow_frames:
            return self._shadow_frames[self._frame_index_at(tick)]
        return None, None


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


def _shadow_pairs(
    primary: list[PIL.Image.Image],
    secondary: list[PIL.Image.Image],
    first_primary: PIL.Image.Image,
    first_secondary: PIL.Image.Image | None,
    offset_x: int,
    offset_y: int,
) -> tuple[ObjectShadows, ...]:
    primary_x = offset_x + first_primary.width // 2
    primary_y = offset_y + first_primary.height // 2
    pairs = []
    for index, image in enumerate(primary):
        # The sheet's first frame sets each origin. Both shears start from the selected primary frame's intercept.
        intercept = offset_y - image.height // 2
        primary_shadow = ObjectShadowFrame(image, primary_x, primary_y, image.height + intercept)
        secondary_shadow = None
        if first_secondary is not None:
            blend = secondary[index]
            secondary_shadow = ObjectShadowFrame(
                blend,
                offset_x + first_secondary.width // 2,
                offset_y + first_secondary.height // 2,
                blend.height + intercept,
            )
        pairs.append((primary_shadow, secondary_shadow))
    return tuple(pairs)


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
    sheets: dict[int, tuple[list[PIL.Image.Image], list[PIL.Image.Image]]] = {}

    def read_sheet(file_index: int) -> tuple[list[PIL.Image.Image], list[PIL.Image.Image]]:
        if file_index not in sheets:
            filename = str(registry[f"files/file{file_index}"]).replace("\\", "/").lower()
            path = f"objects/{filename}"
            if f"{path}.256" in graphics.members:
                sheets[file_index] = rageofmages.formats.sprite256.read_sheet(graphics, path)
            else:
                sheets[file_index] = ([], [])
        return sheets[file_index]

    sprites = {}
    for class_id in sorted(class_ids & definitions.keys()):
        definition = definitions[class_id]
        sheet, blend_sheet = read_sheet(int(definition["file"]))
        if not sheet:
            continue
        durations = definition.get("animationtime", ())
        frame_indexes = definition.get("animationframe", ())
        if not isinstance(durations, tuple) or not isinstance(frame_indexes, tuple):
            raise ValueError(f"Object {class_id} has invalid animation arrays")
        steps = [(duration, frame) for duration, frame in zip(durations, frame_indexes) if duration > 0]
        # Some static objects report several phases but only use a single frame.
        if not steps:
            steps = [(1, 0)]
        start = int(definition["index"])
        end = start + max(frame for _, frame in steps) + 1
        if start < 0 or end > len(sheet) or any(frame < 0 for _, frame in steps):
            raise ValueError(f"Object {class_id} animation frame is outside its sprite sheet")
        primary = sheet[start:end]
        secondary = blend_sheet[start:end]
        width, height = int(definition["width"]), int(definition["height"])
        center_x, center_y = int(definition["centerx"]), int(definition["centery"])
        offset_x, offset_y = center_x - width // 2, center_y - height // 2
        anchor_x, anchor_y, aligned = _align_frames(primary + secondary, width, height, center_x, center_y)
        shadow_frames = _shadow_pairs(
            primary, secondary, sheet[0], blend_sheet[0] if blend_sheet else None, offset_x, offset_y
        )
        ends = tuple(itertools.accumulate(duration for duration, _ in steps))
        sprites[class_id] = ObjectSprite(
            anchor_x,
            anchor_y,
            aligned[: len(primary)],
            ends,
            tuple(frame for _, frame in steps),
            secondary_frames=aligned[len(primary) :],
            _shadow_frames=shadow_frames,
        )
    return sprites
