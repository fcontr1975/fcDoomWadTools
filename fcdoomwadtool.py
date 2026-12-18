#!/usr/bin/env python3
"""Command-line companion for fcDoomWadTools.

Examples:
    python3 fcdoomwadtool.py list my.wad
    python3 fcdoomwadtool.py validate my.wad
    python3 fcdoomwadtool.py info my.wad
    python3 fcdoomwadtool.py extract my.wad MAP01 out.lmp
    python3 fcdoomwadtool.py add my.wad lump.bin NAME
    python3 fcdoomwadtool.py create new.wad
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from fcdoomwad.core.audio import wav_to_doom_sound
from fcdoomwad.core.detect import detect_lump
from fcdoomwad.core.gfx.importing import (
    FLAT,
    PATCH,
    PNG,
    PNG_ALPHA,
    PNG_TRUECOLOUR,
    DITHER_FLOYD,
    DITHER_NEAREST,
    TRANSPARENCY_ALPHA,
    TRANSPARENCY_COLOUR,
    TRANSPARENCY_NONE,
    convert_source,
    load_source_image,
)
from fcdoomwad.core.maps.io_doom import read_doom_map
from fcdoomwad.core.maps.mapgroup import detect_map_groups
from fcdoomwad.core.namespaces import compute_namespaces, namespace_label
from fcdoomwad.core.palette import PaletteSet
from fcdoomwad.core.wad import Lump, WadFile, lump_name_from_filename
from fcdoomwad.errors import FCError, GfxError, WadError
from fcdoomwad.safe_fs import write_bytes_preserving

_CONVERT_TARGETS = {
    "patch": PATCH,
    "flat": FLAT,
    "png": PNG,
    "png-rgba": PNG_TRUECOLOUR,
    "png-alpha": PNG_ALPHA,
    "doom-sound": "doom-sound",
}


def _read_playpal(path: str) -> bytes:
    source = Path(path)
    if source.suffix.lower() == ".wad":
        wad = WadFile.load(source)
        index = wad.find_lump("PLAYPAL")
        if index < 0:
            raise WadError(f"No PLAYPAL lump in {source}")
        return wad.lumps[index].data
    data = source.read_bytes()
    if data.startswith(b"\x89PNG"):
        from fcdoomwad.core.palette_io import load_palette_file

        colors = load_palette_file(data)
        palette = PaletteSet([colors])
        return palette.to_playpal_bytes()
    return data


def _cli_palettes(wad: WadFile, args) -> PaletteSet:
    if getattr(args, "playpal", None):
        return PaletteSet.from_playpal(_read_playpal(args.playpal))
    for source in [wad, *getattr(args, "base_wads", [])]:
        if isinstance(source, WadFile):
            index = source.find_lump("PLAYPAL")
            if index >= 0:
                try:
                    return PaletteSet.from_playpal(source.lumps[index].data)
                except GfxError:
                    continue
        else:
            try:
                other = WadFile.load(source)
            except (WadError, OSError):
                continue
            index = other.find_lump("PLAYPAL")
            if index >= 0:
                try:
                    return PaletteSet.from_playpal(other.lumps[index].data)
                except GfxError:
                    continue
    return PaletteSet.fallback()


def cmd_list(args) -> int:
    wad = WadFile.load(args.wad)
    namespaces = compute_namespaces(wad.lumps)
    groups = detect_map_groups(wad.lumps)
    role = {}
    for group in groups:
        role[group.marker_index] = "marker"
        for index in group.element_lump_indices:
            role[index] = "element"
    print(f"{wad.kind} {wad.path} ({len(wad)} lumps)")
    print(f"{'Idx':>5}  {'Name':<8}  {'Size':>10}  {'Type':<18}  Namespace")
    for index, lump in enumerate(wad.lumps):
        detection = detect_lump(lump, namespaces[index], role.get(index))
        print(
            f"{index:5d}  {lump.name:<8}  {lump.size:10d}  "
            f"{detection.type_label:<18}  {namespace_label(detection.namespace)}"
        )
    return 0


def cmd_validate(args) -> int:
    wad = WadFile.load(args.wad)
    warnings = wad.validate()
    if not warnings:
        print("No structural problems found.")
        return 0
    for warning in warnings:
        print(warning)
    return 1


def cmd_info(args) -> int:
    wad = WadFile.load(args.wad)
    print(f"Path: {wad.path}")
    print(f"Kind: {wad.kind}")
    print(f"Lumps: {len(wad)}")
    groups = wad.map_groups()
    print(f"Maps: {len(groups)}")
    for group in groups:
        missing = group.required_missing
        suffix = ""
        if missing:
            suffix = " missing: " + ", ".join(missing)
        print(
            f"  {group.marker_name:<8} {group.format:<6} "
            f"{group.span} lumps at index {group.marker_index}{suffix}"
        )
    return 0


def cmd_map_info(args) -> int:
    wad = WadFile.load(args.wad)
    groups = [group for group in wad.map_groups() if group.marker_name.upper() == args.map.upper()]
    if not groups:
        print(f"Map not found: {args.map}", file=sys.stderr)
        return 1
    group = groups[0]
    print(f"Map: {group.marker_name} ({group.format})")
    print(f"Group: {group.span} lumps at index {group.marker_index}")
    if group.required_missing:
        print("Missing required lumps: " + ", ".join(group.required_missing))
    if group.format != "doom":
        print("Detailed element counts are only implemented for Doom binary maps.")
        return 0
    mapset = read_doom_map(wad, group)
    print(
        f"Elements: {len(mapset.vertices)} vertices, {len(mapset.linedefs)} lines, "
        f"{len(mapset.sidedefs)} sides, {len(mapset.sectors)} sectors, "
        f"{len(mapset.things)} things"
    )
    print(f"Bounds: {mapset.bounds()}")
    textures = sorted(
        {
            texture
            for sector in mapset.sectors
            for texture in (sector.floor_texture, sector.ceiling_texture)
            if texture not in ("-", "")
        }
        | {
            texture
            for side in mapset.sidedefs
            for texture in (side.upper, side.middle, side.lower)
            if texture not in ("-", "")
        }
    )
    print("Textures: " + (", ".join(textures) if textures else "(none)"))
    return 0


def cmd_extract(args) -> int:
    wad = WadFile.load(args.wad)
    indices = [
        index
        for index, lump in enumerate(wad.lumps)
        if lump.upper_name == args.name.upper()
    ]
    if not indices:
        print(f"Lump not found: {args.name}", file=sys.stderr)
        return 1
    index = indices[args.index]
    output = Path(args.output)
    write_bytes_preserving(output, wad.lumps[index].data)
    print(f"Extracted {wad.lumps[index].name} ({wad.lumps[index].size} bytes) to {output}")
    return 0


def cmd_add(args) -> int:
    wad = WadFile.load(args.wad)
    if wad.is_iwad and not args.force:
        print(
            "Refusing to modify an IWAD in place. Use --force only if you are "
            "certain you want to overwrite it.",
            file=sys.stderr,
        )
        return 1
    payload = Path(args.file).read_bytes()
    target = _CONVERT_TARGETS.get(args.convert) if args.convert else None
    if target == "doom-sound":
        payload = wav_to_doom_sound(payload, dmx_padding=not args.no_dmx_padding)
    elif target:
        palettes = _cli_palettes(wad, args)
        source = load_source_image(payload, palettes)
        colour_key = tuple(args.colour_key)
        payload = convert_source(
            source,
            target,
            palettes,
            palette_index=args.palette,
            transparency=args.transparency,
            alpha_threshold=args.alpha_threshold,
            colour_key=colour_key,
            dither=args.dither,
            offsets=tuple(args.offset) if args.offset else None,
            flat_size=tuple(args.flat_size),
        )
    if args.name:
        name = args.name
    else:
        name = lump_name_from_filename(args.file)
    index = wad.insert_lumps(len(wad.lumps), [Lump.create(name, payload)], "CLI add")
    wad.save(create_backup=True)
    print(f"Added {wad.lumps[index].name} ({len(payload)} bytes) at index {index}")
    return 0


def cmd_create(args) -> int:
    path = Path(args.wad)
    if path.exists() and not args.force:
        print(f"File already exists: {path} (use --force)", file=sys.stderr)
        return 1
    wad = WadFile(kind="IWAD" if args.iwad else "PWAD")
    wad.save(path, create_backup=False)
    print(f"Created {wad.kind} {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fcdoomwadtool.py",
        description="Doom WAD inspection and editing companion",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="list lumps with detected types")
    p_list.add_argument("wad")
    p_list.set_defaults(func=cmd_list)

    p_validate = sub.add_parser("validate", help="validate WAD structure")
    p_validate.add_argument("wad")
    p_validate.set_defaults(func=cmd_validate)

    p_info = sub.add_parser("info", help="show WAD and map group summary")
    p_info.add_argument("wad")
    p_info.set_defaults(func=cmd_info)

    p_map_info = sub.add_parser("map-info", help="show detailed map element info")
    p_map_info.add_argument("wad")
    p_map_info.add_argument("map")
    p_map_info.set_defaults(func=cmd_map_info)

    p_extract = sub.add_parser("extract", help="extract a lump by name")
    p_extract.add_argument("wad")
    p_extract.add_argument("name")
    p_extract.add_argument("output")
    p_extract.add_argument(
        "--index", type=int, default=0, help="which duplicate to extract (0-based)"
    )
    p_extract.set_defaults(func=cmd_extract)

    p_add = sub.add_parser("add", help="append a file as a lump and save")
    p_add.add_argument("wad")
    p_add.add_argument("file")
    p_add.add_argument(
        "name", nargs="?", help="lump name (default: SLADE-style file name)"
    )
    p_add.add_argument("--force", action="store_true", help="allow modifying an IWAD")
    p_add.add_argument(
        "--convert",
        choices=sorted(_CONVERT_TARGETS),
        help="convert the source asset before importing",
    )
    p_add.add_argument(
        "--palette", type=int, default=0, help="PLAYPAL index for conversion"
    )
    p_add.add_argument(
        "--playpal", help="WAD or PAL file providing the conversion palette"
    )
    p_add.add_argument(
        "--base-wad",
        dest="base_wads",
        action="append",
        default=[],
        help="additional WAD to search for PLAYPAL (repeatable)",
    )
    p_add.add_argument(
        "--transparency",
        choices=[
            TRANSPARENCY_ALPHA,
            TRANSPARENCY_COLOUR,
            TRANSPARENCY_NONE,
        ],
        default=TRANSPARENCY_ALPHA,
        help="image transparency source",
    )
    p_add.add_argument(
        "--alpha-threshold", type=int, default=128, help="alpha cutoff (0-255)"
    )
    p_add.add_argument(
        "--colour-key",
        type=int,
        nargs=3,
        default=[0, 255, 0],
        metavar=("R", "G", "B"),
        help="transparent colour for --transparency colour",
    )
    p_add.add_argument(
        "--dither",
        choices=[DITHER_NEAREST, DITHER_FLOYD],
        default=DITHER_NEAREST,
    )
    p_add.add_argument(
        "--offset",
        type=int,
        nargs=2,
        metavar=("X", "Y"),
        help="patch/PNG offsets",
    )
    p_add.add_argument(
        "--flat-size",
        type=int,
        nargs=2,
        default=[64, 64],
        metavar=("W", "H"),
        help="target flat dimensions",
    )
    p_add.add_argument(
        "--no-dmx-padding",
        action="store_true",
        help="do not add the original DMX 16+16 sample padding",
    )
    p_add.set_defaults(func=cmd_add)

    p_create = sub.add_parser("create", help="create an empty WAD")
    p_create.add_argument("wad")
    p_create.add_argument("--iwad", action="store_true")
    p_create.add_argument("--force", action="store_true")
    p_create.set_defaults(func=cmd_create)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (FCError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
