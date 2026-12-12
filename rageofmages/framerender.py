"""Render a portrait in a Rage of Mages UI frame."""

import argparse
import io
import pathlib

import numpy
import PIL.Image
import PIL.ImageDraw

import rageofmages.formats.data
import rageofmages.formats.reg
import rageofmages.formats.res
import rageofmages.formats.sprite256
import rageofmages.portrait_equipment
import rageofmages.portraits


DEFAULT_CROP = (36, 8, 108, 100)
OVAL_CORNER_RADIUS = 12
OVAL_SIDE_TRIM = 4


def _bitmap(graphics: rageofmages.formats.res.ResourceArchive, member: str) -> PIL.Image.Image:
    with PIL.Image.open(io.BytesIO(graphics.read(member))) as image:
        return image.convert("RGBA")


def _key_rgb565(image: PIL.Image.Image) -> PIL.Image.Image:
    # The game's picture blit skips zero pixels in its RGB565 surface.
    pixels = numpy.array(image.convert("RGBA"))
    pixels[(pixels[..., :3] < (8, 4, 8)).all(axis=-1)] = 0
    return PIL.Image.fromarray(pixels)


def _round_frame_corners(image: PIL.Image.Image) -> PIL.Image.Image:
    samples_per_pixel = 4
    width = image.width * samples_per_pixel
    height = image.height * samples_per_pixel
    mask = PIL.Image.new("L", (width, height))
    PIL.ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, width - 1, height - 1), radius=OVAL_CORNER_RADIUS * samples_per_pixel, fill=255
    )
    image.putalpha(mask.resize(image.size, PIL.Image.Resampling.BOX))
    return image


def _unit_picture(
    graphics: rageofmages.formats.res.ResourceArchive, class_id: int, grade: int
) -> PIL.Image.Image:
    registry = rageofmages.formats.reg.read_registry(graphics.read("units/units.reg"))
    prefixes = {
        int(registry[f"unit{index}/id"]): f"unit{index}/"
        for index in range(int(registry["global/unitcount"]))
    }
    visited = set()
    current = class_id
    while current in prefixes and current not in visited:
        visited.add(current)
        prefix = prefixes[current]
        name = registry.get(prefix + "infopicture")
        if isinstance(name, str) and name:
            break
        current = int(registry.get(prefix + "parent", -1))
    else:
        raise ValueError(f"No portrait defined for unit class {class_id}")

    variant = str(grade) if grade > 1 else ""
    member = f"infowindow/{name.lower()}{variant}.bmp"
    if member not in graphics.members:
        raise ValueError(f"No static portrait for unit class {class_id}, grade {grade}")
    return _bitmap(graphics, member)


def _npc_crop(
    registry: dict[str, rageofmages.formats.reg.RegistryValue], prefix: str,
) -> tuple[int, int, int, int]:
    y = int(registry.get(prefix + "portraity1", -1))
    if y in (-1, 0xFFFFFFFF):
        return DEFAULT_CROP
    x = int(registry[prefix + "portraitx1"])
    return x, y, x + 72, y + 96


def render_frame(
    graphics: rageofmages.formats.res.ResourceArchive,
    picture: PIL.Image.Image,
    *,
    layout: str = "oval",
    crop: tuple[int, int, int, int] = DEFAULT_CROP,
) -> PIL.Image.Image:
    """Place a full-size portrait in the original dialogue or oval frame."""
    if picture.size != rageofmages.portraits.PORTRAIT_SIZE:
        raise ValueError("Expected a 160 × 240 portrait")
    picture = _key_rgb565(picture)
    if layout == "oval":
        left = _bitmap(graphics, "interface/humanbackl.bmp")
        right = _bitmap(graphics, "interface/humanbackr.bmp")
        image = PIL.Image.new("RGBA", (left.width + right.width, right.height))
        image.paste(left, (0, 0))
        image.paste(right, (left.width, 0))
        image.alpha_composite(picture, (left.width, 2))
        # The lower ornament sits closer to the HUD separator in Necromancer.
        bottom_trim = 5 if "infowindow/mainnecro.bmp" in graphics.members else 6
        image = image.crop((OVAL_SIDE_TRIM, 0, image.width - OVAL_SIDE_TRIM, image.height - bottom_trim))
        return _round_frame_corners(image)
    if layout != "dialogue":
        raise ValueError(f"Unknown portrait layout {layout}")

    left, top, right, bottom = crop
    if not (0 <= left < right <= picture.width and 0 <= top < bottom <= picture.height):
        raise ValueError(f"Portrait crop {crop} is outside the picture")
    (border,) = rageofmages.formats.sprite256.read_frames(graphics.read("interface/t_border.256"), 1)
    # The game draws the border into a bitmap that the dialogue widget reads bottom-up.
    border = border.transpose(PIL.Image.Transpose.FLIP_TOP_BOTTOM)
    image = PIL.Image.new("RGBA", border.size)
    background = _bitmap(graphics, "interface/t_back.bmp")
    position = (8, border.height - 7 - (bottom - top))
    image.paste(background.crop(crop), position)
    image.alpha_composite(picture.crop(crop), position)
    image.alpha_composite(border)
    return _key_rgb565(image)


def _read_npc(
    world_path: pathlib.Path | None, data_id: int, *, chapter: rageofmages.formats.data.Chapter
) -> rageofmages.portrait_equipment.PortraitEquipment:
    if world_path is None:
        raise ValueError(f"--world is required to load data.bin NPC {data_id}")
    world = rageofmages.formats.res.ResourceArchive(world_path)
    return rageofmages.portrait_equipment.read_portrait_equipment(world, data_id, chapter=chapter)


def _speaker_picture(
    graphics: rageofmages.formats.res.ResourceArchive,
    registry: dict[str, rageofmages.formats.reg.RegistryValue],
    npc_id: int,
    *,
    world_path: pathlib.Path | None,
    chapter: rageofmages.formats.data.Chapter,
) -> PIL.Image.Image:
    prefix = f"npc{npc_id}/"
    flags = {flag.strip().lower() for flag in str(registry.get(prefix + "flags", "")).split(",")}
    if flags == {""}:
        raise ValueError(f"Unknown NPC {npc_id} in npc.reg")
    face = int(registry.get(prefix + "face", 0))
    if "picture" in flags:
        return _unit_picture(graphics, int(registry[prefix + "picture"]), max(1, face))
    if not flags & {"human", "hero"}:
        raise ValueError(f"No portrait defined for NPC {npc_id}")
    if flags & {"me", "myclass", "!myclass", "mysex", "!mysex"}:
        raise ValueError(f"Speaker {npc_id} depends on the player character. Supply a data.bin ID in npc mode.")

    data_id = int(registry.get(prefix + "databinid", 0))
    npc = _read_npc(world_path, data_id, chapter=chapter) if data_id else None
    return rageofmages.portraits.render_human(
        graphics,
        female="female" in flags,
        mage="mage" in flags,
        hero="hero" in flags,
        face=face,
        mounted=npc is not None and 17 <= npc.class_id <= 21,
        equipment=npc.item_codes if npc is not None else (),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("unit", "npc", "speaker"), help="Stock unit, data.bin NPC, or scenario speaker")
    parser.add_argument("id", type=int, help="Class ID, data.bin NPC serverID, or npc.reg speaker ID")
    parser.add_argument("output", type=pathlib.Path, help="Output PNG")
    parser.add_argument("--graphics", type=pathlib.Path, required=True, help="Original GRAPHICS.RES")
    parser.add_argument("--scenario", type=pathlib.Path, help="SCENARIO.RES containing npc.reg")
    parser.add_argument("--world", type=pathlib.Path, help="WORLD.RES containing the data.bin NPC list")
    parser.add_argument("--layout", choices=("oval", "dialogue"), default="oval", help="UI frame (default: oval)")
    parser.add_argument("--grade", type=int, help="Unit portrait grade (default: 1)")
    parser.add_argument("--scale", type=int, default=1, help="Integer pixel enlargement (default: 1)")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".png":
        parser.error("output must end in .png")
    if args.scale < 1:
        parser.error("--scale must be positive")
    if args.id < 1:
        parser.error("ID must be positive")
    if args.grade is not None and (args.kind != "unit" or args.grade < 1):
        parser.error("--grade must be positive and applies only to unit portraits")
    if args.kind == "speaker" and args.scenario is None:
        parser.error("--scenario is required for scenario speakers")

    try:
        graphics = rageofmages.formats.res.ResourceArchive(args.graphics)
        chapter = "necromancer" if "infowindow/mainnecro.bmp" in graphics.members else "mystery"
        crop = DEFAULT_CROP
        if args.kind == "unit":
            picture = _unit_picture(graphics, args.id, args.grade or 1)
        elif args.kind == "speaker":
            scenario = rageofmages.formats.res.ResourceArchive(args.scenario)
            registry = rageofmages.formats.reg.read_registry(scenario.read("npc.reg"))
            picture = _speaker_picture(graphics, registry, args.id, world_path=args.world, chapter=chapter)
            if args.layout == "dialogue":
                crop = _npc_crop(registry, f"npc{args.id}/")
        else:
            npc = _read_npc(args.world, args.id, chapter=chapter)
            picture = rageofmages.portraits.render_human(
                graphics,
                female=npc.female,
                mage=npc.class_id in (23, 24),
                face=npc.face,
                mounted=17 <= npc.class_id <= 21,
                equipment=npc.item_codes,
            )
        image = render_frame(graphics, picture, layout=args.layout, crop=crop)
        if args.scale != 1:
            size = image.width * args.scale, image.height * args.scale
            image = image.resize(size, PIL.Image.Resampling.NEAREST)
        image.save(args.output, optimize=True)
    except KeyError as error:
        parser.error(f"Missing resource entry {error}")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
