"""Compose the original human portraits from their body and equipment artwork."""

import collections.abc
import io

import PIL.Image

import rageofmages.formats.res
import rageofmages.formats.sprite256


PORTRAIT_SIZE = (160, 240)

# Positive entries draw primary equipment artwork, negative entries draw
# secondary artwork, and zero draws the body.
MAGE_LAYERS = (8, 0, 12, 10, -10, 4, -4, 7, 5, 1, 6, -8)
FIGHTER_LAYERS = (0, 12, 11, 7, 4, 5, 9, 10, 1, 8, -4, 6, -9, -10, 2)
# The game's two-handed weapon check uses the names in text/heropicture.txt.
TWO_HANDED_SHAPES = frozenset((6, 12, 13, 14, 19, 20, 21, 22))


def _draw_layer(
    image: PIL.Image.Image, graphics: rageofmages.formats.res.ResourceArchive, member: str
) -> None:
    if member not in graphics.members:
        raise ValueError(f"No portrait artwork for {member} in GRAPHICS.RES")
    data = graphics.read(member)
    # Retail archives include empty artwork for two fighter necklaces.
    if data:
        image.alpha_composite(rageofmages.formats.sprite256.read_frames(data, 1)[0])


def render_human(
    graphics: rageofmages.formats.res.ResourceArchive,
    *,
    female: bool,
    mage: bool,
    face: int,
    hero: bool = False,
    mounted: bool = False,
    equipment: collections.abc.Iterable[int] = (),
) -> PIL.Image.Image:
    """Draw a human NPC with the supplied equipped item codes."""
    sex = "f" if female else "m"
    character_class = "mage" if mage else "fighter"
    directory = f"equipment/{sex}{character_class}"
    image = PIL.Image.new("RGBA", PORTRAIT_SIZE)
    if mounted:
        # The game draws the horse at the same origin, under every other layer.
        with PIL.Image.open(io.BytesIO(graphics.read("infowindow/horse.bmp"))) as horse:
            image.paste(horse.convert("RGBA"))
    if hero and not mage:
        _draw_layer(image, graphics, f"interface/heroback/back{sex}.256")

    equipped: dict[int, int] = {}
    for code in equipment:
        if not 0 <= code <= 0xffff:
            raise ValueError(f"Equipment code {code!r} is outside the 16-bit range")
        category = (code >> 8) & 0x0f
        if category and category in equipped:
            raise ValueError(f"Multiple equipped items in category {category}")
        equipped[category] = code
    layers = MAGE_LAYERS if mage else FIGHTER_LAYERS
    weapon_shape = equipped.get(1, 0) & 0x1f
    if not mage and weapon_shape in TWO_HANDED_SHAPES:
        layers = tuple(layer for layer in layers if layer not in (1, 2)) + (1,)

    for layer in layers:
        if layer == 0:
            _draw_layer(image, graphics, f"{directory}/{face}.256")
            continue
        category = abs(layer)
        if category not in equipped:
            continue
        code = equipped[category]
        material, item_class, shape = code >> 12, (code >> 5) & 7, code & 0x1f
        part = "secondary" if layer < 0 else "primary"
        member = f"{directory}/{part}/{material:02d}{category:02d}{item_class}{shape:02d}.256"
        _draw_layer(image, graphics, member)
    return image
