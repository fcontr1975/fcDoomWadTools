#!/usr/bin/env python3
"""fcDoomWadTools GUI launcher."""

from __future__ import annotations

import argparse
import sys
import tkinter as tk
from pathlib import Path

from fcdoomwad.prefs import Preferences
from fcdoomwad.ui.app import FCWadEditor, TkinterDnD
from fcdoomwad.version import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="fcDoomWadTools - Tkinter Doom WAD editor"
    )
    parser.add_argument("files", nargs="*", help="WAD files to open")
    parser.add_argument(
        "--options", help="Path to options.cfg (default: next to the package)"
    )
    parser.add_argument(
        "--version", action="version", version=f"fcDoomWadTools {__version__}"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = TkinterDnD.Tk() if TkinterDnD is not None else tk.Tk()
    prefs = Preferences(args.options) if args.options else Preferences()
    app = FCWadEditor(root, prefs)
    for filename in args.files:
        path = Path(filename)
        if path.exists():
            app.open_wad(path)
        else:
            app.set_status(f"File not found: {path}")
    try:
        root.mainloop()
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
