# fcDoomWadTools

A Doom WAD editor written in Python with Tkinter, inspired by
[fcQuakeWadTools](../fcQuakeWadTools/), SLADE and Ultimate Doom Builder.

The long-term goal is a single application that can browse and edit Doom WAD
contents, copy lumps between WADs, and edit maps with a UDB-style 2D editor and
a pygame-powered 3D preview. See `implementation-plan.txt` for the detailed
roadmap and current status.

## Current features

- Open multiple IWAD/PWAD files, each in its own tab.
- Detailed lump list with index, name, size, detected type, namespace and map
  grouping; filtering and multi-selection. Selecting a map lump shows a 2D map
  thumbnail, and graphics lumps show a preview thumbnail. Scroll the mouse wheel
  over a preview to zoom it in and out, and drag the divider below it to resize
  the preview area vertically.
- Double-click routing:
  - Doom patches, sprites, flats and embedded PNG/BMP/JPEG images open in an
    image viewer with zoom, pan, tiling, palette selection and PNG export.
  - Text lumps (DEHACKED, MAPINFO, ACS, DECORATE, README, etc.) open in an
    editable text tab with save-back into the WAD.
  - PLAYPAL/palette lumps open in a palette editor (edit colors, save back to
    the WAD; import raw/JASC/GIMP/CSV/palette-image files and export raw, PNG,
    CSV, JASC or GIMP palettes).
  - Doom binary maps open in a 2D map editor.
  - Unknown/binary lumps open in a read-only hex viewer.
- Texture/flat/sprite browser with thumbnails, sourced from the current WAD and
  an optional base IWAD.
- Run Wad button in the lump view launches the configured Doom executable with
  the base IWAD, resource WADs and the current WAD loaded.
- The lump filter bar contains only the filter, type selector, count and Run Wad
  button. Entry commands live in the Wad menu, which is shared by the menu bar
  and the lump right-click menu. The Map menu appears only while editing a map.
- Visual wall-texture and flat choosers with thumbnails and filtering. Map
  properties show a preview and name for each selected texture/flat; click the
  preview or the texture name to open the full visual chooser. Generated
  thumbnails are cached for the lifetime of each opened WAD, and the chooser
  can place textures already used by the current map first.
- Lump editing:
  - Copy/cut/paste between open WADs.
  - Drag-reorder lumps and map groups in the list.
  - Create, import, export, rename and delete lumps.
  - Import selected lumps from another WAD.
  - Import a directory tree as lumps (flattened into the WAD).
  - Import Doom patches/flats and PNG/BMP/GIF/JPEG/TGA/PCX/TIFF/WebP images as
    Doom patches/sprites, flats, indexed/truecolour PNGs or alpha-map PNGs,
    with source/converted previews, palette, dithering, alpha-threshold or
    colour-key transparency, offsets and flat size. PNG grAb offsets and alPh
    chunks are read and written. Batch files are supported.
  - Convert selected existing graphics in place with the same dialog, or
    replace selected entry data from a file while preserving patch/PNG offsets.
  - Convert WAV sounds to Doom DMX sound entries and back (8-bit mono downmix,
    A-law/mu-law input, optional DMX padding).
  - Register imported Doom patches as wall textures: Wad > Textures offers
    "Create Wall Texture from Selected Patches" (adds PNAMES and TEXTURE1
    entries in one undoable edit) and "Add Selected Patches to PNAMES".
  - Create a new empty map group.
  - Undo/redo with save-point dirty tracking.
- Safe saving:
  - Atomic writes with optional `.bak` backups.
  - IWAD files are never overwritten in place; Save redirects to Save As.
  - Unknown lumps and untouched lump bytes are preserved.
  - Map saves repair stale sector/sidedef reference caches; Map Analysis
    reports them and offers a repair action.
  - No production code deletes files. Replaced files are copied to a
    recoverable trash directory first, directory archives move their old tree
    to trash, and temporary artifacts are moved to trash or left in place.
    Exports also preserve any existing destination file before replacing it.
    Trash is never purged automatically; it lives in
    `$XDG_DATA_HOME/fcDoomWadTools/trash` (or
    `~/.local/share/fcDoomWadTools/trash`) unless
    `$FCDOOMWAD_TRASH_DIR` is set. If an item cannot be moved safely, the
    operation fails rather than deleting it.
- Map editing (Doom binary format):
  - UDB-style 2D view: adaptive grid (powers of two from 1 to 1024),
    zoom-at-cursor, Space panning, hover highlight, UDB selection colours,
    direction ticks, vertices/things, and V/L/S/T mode shortcuts.
  - UDB-style mouse semantics: left select/marquee, right edit/drag, middle
    paint selection, Shift/Ctrl/Ctrl+Shift add/subtract/intersect, Alt grid
    increment/cardinal snapping. Selected sectors are shaded and all of their
    boundary linedefs are highlighted.
  - Linedef properties include named flag checkboxes with a raw flag value,
    plus named action-special and sector-tag selectors alongside raw numeric
    fields. Front/Back side controls create or remove sidedefs; the Two Sided
    flag is derived from sidedef presence, and Map Analysis reports/fixes
    mismatches.
  - Thing properties show the thing name plus a sprite preview loaded from the
    WAD/base IWAD, with a coloured fallback when the sprite is unavailable.
    Things also have a named type selector and named flag checkboxes with a raw
    flag value.
  - Property edits apply automatically: Enter or leaving a field commits text
    and numeric changes, while texture, flag, special and type selectors commit
    immediately.
  - Move vertices and things, add vertices/things, delete elements.
  - Draw line chains and closed sectors. Newly drawn two-sided lines default to
    no middle textures; new single-sided boundary walls keep the wall texture.
  - Make Sector from selected linedefs (M) validates a closed polygon, merges
    coincident vertices/edges, and repairs sidedef ownership for enclosed
    sectors while preserving their sector properties. It stays in Linedefs
    mode with the boundary lines selected.
  - Map > Repair Sectors re-sectors selected enclosing sectors and all fully
    enclosed descendants as one undoable edit; new sectors are repaired when
    created or pasted.
  - Map > Cleanup Loose Geometry merges coincident vertices and compatible
    duplicate linedefs, splits at intersections, repairs references and removes
    unreferenced vertices as one undoable edit.
  - Per-map undo/redo, save map into the WAD, map validation on write.
  - Optional external node builder integration (ZDBSP/ZenNode style) through
    Preferences.
- Optional 3D preview:
  - OpenGL renderer (Linux/X11 GLX) writing directly into the tab at the full
    window resolution; no offscreen downscaling or CPU readback.
  - Textureless or unresolved wall surfaces render magenta with a thin black
    outline and remain pickable in visual mode.
  - Textured BSP geometry: walls, floors, ceilings, sky and static things use
    the WAD's actual textures, COLORMAP lighting and Doom texture alignment.
  - First-person free-fly camera: E/S/D/F move, Shift runs, and forward/back
    travel along the full look direction including pitch, so looking up or
    down and moving changes altitude. There is no gravity. A pygame/software
    fallback is retained for systems without a usable OpenGL context.
  - The 2D and 3D views stay synchronized: map edits, property changes, adds,
    deletes and undo/redo rebuild the 3D geometry immediately without resetting
    the camera.
  - Switching to a 3D tab captures the mouse. Editing a surface opens the
    properties window centered on the screen until you move it; moved
    positions are remembered per property type and reused in both 2D and 3D.
    Closing the window returns to the mode you were in (fly or released).
- Preferences dialog for base IWAD, extra resource WADs, Doom game executable
  and command-line arguments, grid/thumbnail sizes, backup behavior, undo depth
  and node builder configuration.
- Command-line companion for inspection, validation, lump extraction/import
  (including patch/flat/PNG/Doom-sound conversion) and map summaries.

## Installation

Requirements:

- Python 3.10 or newer
- Tkinter (on Debian/Ubuntu: `sudo apt install python3-tk`)
- Pillow
- tkinterdnd2 (optional, enables dropping files onto the window)
- PyOpenGL (optional, enables the full-resolution OpenGL 3D preview)
- pygame (optional, enables the software 3D fallback)

Install the Python dependencies:

```bash
python3 -m pip install -r requirements.txt
```

Optional extras:

```bash
python3 -m pip install -r requirements-3d.txt   # pygame, numpy
python3 -m pip install -r requirements-dev.txt   # pytest
```

No Doom IWAD is bundled. Use your own legally obtained IWAD (doom.wad,
doom2.wad, etc.) or a free replacement such as FreeDoom. Set the base IWAD in
File > Preferences to enable texture, flat and palette lookup for PWAD-only
editing.

## Running the editor

```bash
python3 fcdoomwadeditor.py
python3 fcdoomwadeditor.py mymod.wad
```

The first launch creates `options.cfg` next to the launcher. You can point the
editor at a base IWAD from File > Preferences.

## Command-line tool

```bash
python3 fcdoomwadtool.py list mymod.wad
python3 fcdoomwadtool.py info mymod.wad
python3 fcdoomwadtool.py validate mymod.wad
python3 fcdoomwadtool.py map-info mymod.wad MAP01
python3 fcdoomwadtool.py extract mymod.wad MAP01 map01.lmp
python3 fcdoomwadtool.py add mymod.wad newlump.png NEWLUMP
python3 fcdoomwadtool.py add mymod.wad sprite.png --convert patch --offset 8 40
python3 fcdoomwadtool.py add mymod.wad flat.png --convert flat --flat-size 64 64
python3 fcdoomwadtool.py add mymod.wad shot.wav --convert doom-sound
python3 fcdoomwadtool.py create empty.wad
```

## Keyboard shortcuts

The complete list, including planned/unbound UDB parity actions, is in
`keyboard-shortcut-help.txt`. The tables below summarize the main bindings.

| Shortcut | Action |
| --- | --- |
| Ctrl+O / Ctrl+N | Open WAD / new empty WAD |
| Ctrl+S / Ctrl+Shift+S | Save / Save As |
| Ctrl+W | Close the active tab |
| Ctrl+Z / Ctrl+Y | Undo / redo |
| Ctrl+C / Ctrl+X / Ctrl+V | Copy / cut / paste lumps |
| Delete / F2 | Delete / rename selected lump |
| Ctrl+F | Focus the lump filter (or text find) |
| Ctrl+, | Preferences |
| Ctrl+Q | Quit |

Map editor (UDB-style defaults; see `udb-parity-plan.txt`):

Keyboard actions can be rebound for the application, 2D editor, and 3D visual
mode in File > Preferences > Keyboard Shortcuts. Actions with the same meaning
in both map views (clear selection, highlight, full brightness, undo/redo,
copy/paste properties, go to coordinates, test from position) share one
binding. Reset to Defaults restores UDB bindings; this workspace's saved
profile uses WASD for 3D movement.

| Input | Action |
| --- | --- |
| V / L / S / T | Vertices / Linedefs / Sectors / Things mode |
| W | Open the 3D visual mode |
| Left click | Select/toggle highlighted element |
| Left drag | Marquee select (Shift add, Ctrl subtract, Ctrl+Shift intersect) |
| Middle drag | Paint selection (Shift add, Ctrl subtract) |
| Right click | Edit/drag selection; empty space starts drawing/inserting |
| Ctrl+right click on a highlighted vertex | Start drawing a line from that vertex |
| Right drag | Move selection (Shift/Ctrl invert grid/geometry snap, Alt grid increment, Shift+Alt cardinal) |
| Mouse wheel | Zoom at cursor |
| Space + mouse | Pan view |
| Home | Fit map to screen |
| [ / ] | Increase / decrease grid size |
| Alt+G / Ctrl+Alt+G | Toggle grid / dynamic grid |
| H / B / C | Highlight / full brightness / clear selection |
| Insert / Delete / Backspace | Insert / delete / dissolve |
| Ctrl+D | Draw lines |
| Ctrl+Shift+D / Shift+Alt+D / Ctrl+Alt+D | Draw rectangle / ellipse / curve |
| Ctrl+C / Ctrl+X / Ctrl+V | Copy / cut / paste geometry (paste enters Edit Selection) |
| Enter / Esc | Finish / cancel drawing or action |
| Ctrl+Z / Ctrl+Y | Undo / redo map edits |
| Shift+T | Toggle synchronized things editing |
| F / Shift+F | Flip linedefs / sidedefs |
| J / Shift+J | Join / merge selected sectors |
| G / Ctrl+G / Shift+G | Brightness / floor / ceiling gradient |
| Shift+C / Shift+D | Curve linedefs / make door dialogs |
| M / E | Make Sector from selected closed lines (3+ selected) / Edit Selection mode |
| 1-0 / Ctrl+1-0 / Ctrl+Shift+1-0 | Select / assign / clear selection group |
| Ctrl+Shift+C / Ctrl+Alt+V / Ctrl+Shift+V | Copy / paste / paste-special properties |
| F3 / F4 | Find & Replace / Map Analysis |
| Ctrl+F9 | Test map from cursor position |

3D visual mode (current saved key profile; reset defaults are UDB ESDF):

| Input | Action |
| --- | --- |
| W / S / A / D | Move forward / backward / left / right |
| Escape | Capture / release the mouse (relative look) |
| Shift | Double movement speed |
| Move mouse | Look around (pitch clamped to +/-89 degrees) |
| Left click | Select/toggle the target surface or thing |
| Shift/Ctrl + click | Flood select same texture/height |
| Right click | Edit properties (2D sidebar) |
| Mouse wheel / Shift+wheel | Raise/lower target floor/ceiling by 8 / 1 |
| Ctrl+wheel | Previous/next brightness level |
| Ctrl+right click | Choose texture/flat |
| Ctrl+C / middle click | Copy / paste texture |
| Arrow keys | Move texture offsets or selected things |
| U / L | Toggle upper/lower unpegged |
| T / H / B / C | Thing visibility / highlight / fullbright / clear selection |
| Insert / Delete | Insert thing / delete target geometry or thing |
| Y | Look through selected thing |
| PgUp / PgDn | Raise/lower to nearest adjacent surface |
| Q / Shift+Q / Ctrl+Q / Ctrl+Shift+Q | Auto-align texture X / Y / X / both |
| Shift+C / Shift+V | Copy / paste texture offsets |
| Ctrl+Shift+C / Ctrl+Alt+V | Copy / paste properties |
| Ctrl+MMB | Move selected things to the crosshair location |
| F9 | Test map from the Player 1 start |
| Ctrl+F9 | Test map from the current camera position |

The Map menu also exposes unbound UDB actions: split/align linedefs, curve
linedefs, make door, draw grid, select similar, thing filters, change element
index, radial/continuous/auto-close drawing options, and the visual-mode split
linedef / select opposite surface actions.

Additional UDB camera actions have no default keys and can be bound in
Preferences: move camera up/down, orbit around the cursor target, and move
camera to the cursor. The 2D Always Show Vertices and Fixed Things Scale
toggles are bindable there as well.

Use the "2D Map" toolbar button to return to the 2D editor. The mouse is
captured automatically when entering or switching to 3D mode; press Escape
to release or capture it. Rebind actions in Preferences > Keyboard Shortcuts;
Reset to Defaults restores the UDB-based bindings.

## Limitations

- Map editing currently supports Doom binary maps only. Hexen and UDMF maps are
  detected and reported but not yet editable.
- Node lumps are preserved but not rebuilt automatically. Use Build Nodes with
  an external node builder after geometry changes for source-port-safe output.
- The 3D visual mode currently supports Doom binary maps with valid BSP node
  lumps. Picking/editing covers Doom flats, wall parts and things; slopes,
  3D floors, UDMF-only fields and dynamic lights are not implemented yet. The
  OpenGL path uses simplified full-screen sky scrolling and static sprite
  rotation. Systems without a usable GLX context fall back to the slower
  pygame/textured software preview (currently without visual-mode overlays).
- The 2D renderer draws all visible elements with Tk canvas items; very large
  maps may need the planned culling/spatial-index optimizations.
- No PK3/ZIP archive support yet.
- IWAD files are protected from in-place overwrite, but editing a PWAD that
  references resources only available in an unconfigured IWAD will show limited
  previews.

## Development

Run the test suite:

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m pytest
```

UI smoke tests create real Tk windows and are marked `ui`. They require a
display; on headless systems use `xvfb-run -a python3 -m pytest`.

Project layout:

- `fcdoomwadeditor.py` - GUI launcher
- `fcdoomwadtool.py` - CLI tool
- `fcdoomwad/` - implementation package
- `fcdoomwad/core/` - WAD, palette, graphics, map model and map IO
- `fcdoomwad/ui/` - Tkinter tabs, dialogs, 2D and 3D map views
- `tests/` - pytest suite and deterministic fixture generator
- `implementation-plan.txt` - living roadmap and status

## License and third-party data

No Doom game data is included. The project currently has no final license
decision; see the open decisions in `implementation-plan.txt`. The compact
thing metadata table in `fcdoomwad/core/config/data/doom_things.json` contains
names, sprite names and dimensions for interoperability; it was generated from
the Doom/Doom II game configuration definitions used by Ultimate Doom Builder
(and SLADE). The linedef names in `fcdoomwad/core/config/linedefs.py` were
derived from the Doom game configuration definitions used by Ultimate Doom
Builder. Review licensing and provenance before redistributing the project.
