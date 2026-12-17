"""Dialog for importing selected lumps from another WAD."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import List, Optional

from ...core.detect import detect_lump
from ...core.maps.mapgroup import detect_map_groups
from ...core.namespaces import compute_namespaces
from ...core.wad import WadFile
from ...util import format_size


class ImportWadDialog(tk.Toplevel):
    def __init__(self, parent, source: WadFile, destination_name: str) -> None:
        super().__init__(parent)
        self.title(f"Import Lumps from {source.name}")
        self.transient(parent)
        self.result: Optional[List[int]] = None
        self.source = source
        self.namespaces = compute_namespaces(source.lumps)
        self.groups = detect_map_groups(source.lumps)
        self.roles = {}
        for group in self.groups:
            self.roles[group.marker_index] = "marker"
            for index in group.element_lump_indices:
                self.roles[index] = "element"

        frame = ttk.Frame(self, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            frame,
            text=f"Select lumps to copy into {destination_name}",
            font=("TkDefaultFont", 10, "bold"),
        ).pack(anchor=tk.W, pady=(0, 6))

        filter_frame = ttk.Frame(frame)
        filter_frame.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(filter_frame, text="Filter:").pack(side=tk.LEFT)
        self.filter_var = tk.StringVar()
        entry = ttk.Entry(filter_frame, textvariable=self.filter_var, width=30)
        entry.pack(side=tk.LEFT, padx=(4, 0))
        entry.bind("<KeyRelease>", lambda _event: self.refresh())

        body = ttk.Frame(frame)
        body.pack(fill=tk.BOTH, expand=True)
        self.tree = ttk.Treeview(
            body,
            columns=("index", "name", "size", "type"),
            show="headings",
            selectmode="extended",
            height=16,
        )
        for key, label, width in (
            ("index", "#", 50),
            ("name", "Name", 110),
            ("size", "Size", 80),
            ("type", "Type", 150),
        ):
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, anchor=tk.W if key != "index" else tk.E)
        scroll = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.tag_configure("map_marker", foreground="#008040", font=("TkDefaultFont", 9, "bold"))
        self.tree.tag_configure("map_lump", foreground="#306040")

        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(buttons, text="Select All", command=self.select_all).pack(
            side=tk.LEFT
        )
        ttk.Button(buttons, text="Clear", command=self.clear).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Import", command=self._accept).pack(
            side=tk.RIGHT, padx=(0, 6)
        )
        self.grab_set()
        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Return>", lambda _event: self._accept())
        self.refresh()
        self.tree.focus_set()

    def refresh(self) -> None:
        selected = set(self.tree.selection())
        self.tree.delete(*self.tree.get_children())
        needle = self.filter_var.get().strip().upper()
        for index, lump in enumerate(self.source.lumps):
            if needle and needle not in lump.name.upper():
                continue
            role = self.roles.get(index)
            detection = detect_lump(lump, self.namespaces[index], role)
            tag = ""
            if role == "marker":
                tag = "map_marker"
            elif role == "element":
                tag = "map_lump"
            self.tree.insert(
                "",
                tk.END,
                iid=str(index),
                values=(index, lump.name, format_size(lump.size), detection.type_label),
                tags=(tag,) if tag else (),
            )
        restored = [iid for iid in selected if self.tree.exists(iid)]
        if restored:
            self.tree.selection_set(restored)

    def select_all(self) -> None:
        self.tree.selection_set(*self.tree.get_children())

    def clear(self) -> None:
        self.tree.selection_remove(*self.tree.get_children())

    def _accept(self) -> None:
        indices = sorted(int(iid) for iid in self.tree.selection())
        if not indices:
            return
        self.result = indices
        self.destroy()
