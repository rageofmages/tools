# Rage of Mages tools

Install the `rageofmages` package and its command-line tools from this directory.

```sh
python3 -m pip install -e .
```

## Format readers

| Module | Reads |
| --- | --- |
| `rageofmages.formats.alm` | Terrain, altitude samples, objects, structures, units, and ground sacks in `.alm` maps |
| `rageofmages.formats.data` | Items, spells, NPCs, and Necromancer monster variants in `data.bin` |
| `rageofmages.formats.res` | Files stored in `.res` archives |
| `rageofmages.formats.reg` | Strings, integers, and integer arrays stored in `.reg` files |
| `rageofmages.formats.sprite256` | Indexed `.256` sprite frames with an embedded palette |

## Map rendering

Render a map from *Rage of Mages* or *Rage of Mages II: Necromancer* using an
original `.alm` file and that game's retail `GRAPHICS.RES`. Select the game
with the required `--chapter mystery` or `--chapter necromancer` option.
Terrain uses the game's software projection, slope lighting, and palette shading.
The renderer draws structures, scenery, units and ground sacks with their
secondary artwork, lighting, and cast shadows. Units use their owner's
palette or their authored monster grade where the artwork supplies a matching
palette. Unit sprites are centered on their footprints. Units that start at
zero HP use their downed sprite, and preplaced corpses use the game's first
corpse frame for their facing. Ruins use rubble frames, and ground-level
structures draw underneath upright sprites.

```sh
maprender map.alm map.jpg --chapter mystery --graphics GRAPHICS.RES --world WORLD.RES
```

Read a campaign map directly by passing its member name and the scenario archive.

```sh
maprender 81.alm map.png --chapter mystery --scenario SCENARIO.RES --graphics GRAPHICS.RES --world WORLD.RES
```

`--world` resolves equipped hero artwork from the NPC profiles and items placed
in the map. For Mystery, also pass `--scenario` to resolve the NPC definitions.
You can supply `--scenario` alongside a loose `.alm` path for those definitions.

Necromancer campaign, multiplayer, and dedicated-server maps use versions
1300 and 1600. Use the matching Necromancer archives. `--world` resolves NPC
sprites and monster palettes from the game's unit tables.

```sh
maprender 42.alm map.png --chapter necromancer --scenario scenario.res --graphics graphics.res --world world.res
```

The stripped Nival add-ons `Kids2`, `Quest`, `Twins`, and `Valley` can be
rendered from their extracted `.alm` files. They contain terrain and scenery
only, so the renderer skips the unit and sack counts left in their headers.

The game limits the camera to an eight-tile inset on each side.
The default crop uses the same bounds. The renderer automatically chooses an
integer scale to fit the longest playable side within 1024 pixels, up to 32
pixels per tile. For a 64 × 64 playable area this gives a 1024 × 1024 image.
Use `--scale` to set the output pixels per tile manually.

Use `--unit-contours` to draw pale, antialiased outlines around units. Stroke
width scales with the output image width so outlines look the same thickness
when maps are displayed at the same width.

At the game's native scale of 32 pixels per tile, each altitude unit shifts
a terrain vertex one pixel upward. The export clips the projected terrain
to the camera bounds and samples neighboring rows where they project into
the frame. The same signed heights drive hillshade and place structures
at the height of their footprint centers.

`--tick` is the shared clock for structures, scenery, water, unit idle animations, and light pulses.
Tick 0 starts the structure animation cycles. Scenery and water use their
original tile-coordinate phase offsets, and water changes frames every four
ticks. Standing unit facing uses a stable hash of the map filename, unit ID,
and `--seed` (42 by default). For a sequence, advance the tick with the same
seed. A structure's light comes from `LightRadius` and `LightPulse` in the
original registry. A structure with a light radius and zero pulse shines
steadily. Supply labels with repeatable `--mark LABEL X Y` options.

The default is the game's fixed daylight. Use `--time HH:MM` to set the sun
direction, shadow strength, and palette tint to a chosen time of day.

Use a `.png` or `.jpg` output path. For JPEG, `--quality` controls
compression at the same image dimensions.

With `--world`, sack sizes use gold, original item prices, and any
authored item modifiers. With only `--graphics`, sack sizes use their gold.

## Portrait frames

`framerender` composes a portrait with UI artwork from *Rage of Mages* or
*Rage of Mages II: Necromancer*. The default oval layout joins both pieces
of the portrait panel, trims four pixels from each side, and crops the HUD
separator below the ornament. The PNG is 168 × 236 for *Rage of Mages* or
168 × 237 for *Necromancer*, with antialiased 12-pixel corners. Use
`--layout dialogue` for the 88 × 108 dialogue frame and `--scale` for
integer enlargement.

```sh
framerender unit 64 goblin.png --graphics GRAPHICS.RES --grade 2
framerender npc 510 sarindar.png --graphics GRAPHICS.RES --world WORLD.RES
framerender speaker 109 ogre.png --graphics GRAPHICS.RES --scenario SCENARIO.RES --layout dialogue
```

- `unit` takes a class ID from `units/units.reg` and uses its stored
  information-window picture. The default `--grade` is 1
- `npc` takes the NPC's `serverID` from the NPC table in
  `WORLD.RES:data/data.bin`. It composes human portraits from the NPC's
  face, body type, and authored equipment
- `speaker` takes an ID from `SCENARIO.RES:npc.reg` and applies its dialogue
  portrait crop in the first game. Supply `--world` for a human speaker whose
  equipment is referenced by `DataBinID`

For Necromancer, supply its own `graphics.res` and `world.res` to select the
sequel's panel artwork, portraits, and equipment.

```sh
framerender unit 99 necromancer.png --graphics graphics.res
framerender npc 2004 ambusher.png --graphics graphics.res --world world.res
```
