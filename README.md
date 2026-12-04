# Rage of Mages tools

Install the `rageofmages` package and its command-line tools from this directory.

```sh
python3 -m pip install -e .
```

## Format readers

| Module | Reads |
| --- | --- |
| `rageofmages.formats.alm` | Terrain, altitude samples, objects, structures, units, and ground sacks in `.alm` maps |
| `rageofmages.formats.data` | Item tables in the original `data.bin` |
| `rageofmages.formats.res` | Files stored in `.res` archives |
| `rageofmages.formats.reg` | Strings, integers, and integer arrays stored in `.reg` files |
| `rageofmages.formats.sprite256` | Indexed `.256` sprite frames with an embedded palette |

## Map rendering

Render a Rage of Mages map from an original `.alm` file and retail
`GRAPHICS.RES`. The output includes projected terrain, hillshade,
and cast shadows for objects, units, structures, and ground sacks.

```sh
rageofmages-render map.alm map.jpg --graphics GRAPHICS.RES --world WORLD.RES
```

The game limits the camera to an eight-tile inset on each side.
The default crop uses the same bounds.
At 16 pixels per tile, a 64 × 64 playable area renders at 1024 × 1024 pixels.

At the game's native scale of 32 pixels per tile, each altitude unit shifts
a terrain vertex one pixel upward. The export clips the projected terrain
to the camera bounds and samples neighboring rows where they project into
the frame. The same signed heights drive hillshade and place structures
at the height of their footprint centers.

Unit facing and object and structure animation phases use a stable hash of
the map filename, placement identity, and `--seed` (42 by default). Use
`--tick` to advance the authored animation cycles. Supply any labels with
repeatable `--mark LABEL X Y` options.

Use a `.png` or `.jpg` output path. For JPEG, `--quality` controls
compression at the same image dimensions.

With `--world`, sack sizes use gold, original item prices, and any
authored item modifiers. With only `--graphics`, sack sizes use their gold.
