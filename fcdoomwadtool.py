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

from fcdoomwad.core.detect import detect_lump
from fcdoomwad.core.maps.io_doom import read_doom_map
from fcdoomwad.core.maps.mapgroup import detect_map_groups
from fcdoomwad.core.namespaces import compute_namespaces, namespace_label
from fcdoomwad.core.wad import Lump, WadFile
from fcdoomwad.errors import WadError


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
    output.write_bytes(wad.lumps[index].data)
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
    if args.name:
        name = args.name
    else:
        name = Path(args.file).stem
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
    p_add.add_argument("name", nargs="?", help="lump name (default: file stem)")
    p_add.add_argument("--force", action="store_true", help="allow modifying an IWAD")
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
    except (WadError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
