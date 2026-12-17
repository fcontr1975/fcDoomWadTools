"""WAD tab: detailed lump list, filtering, drag-reorder and WAD commands."""

from __future__ import annotations

import subprocess
import hashlib
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Dict, List, Optional, Sequence, Set, Tuple

from PIL import Image, ImageTk

from ..core.audio import (
    AudioError,
    doom_sound_to_wav,
    is_doom_sound,
    is_wav,
    wav_to_doom_sound,
)
from ..core.detect import DetectionResult, detect_lump
from ..core.gfx.flat import decode_flat
from ..core.gfx.imageio import flat_to_image, load_image, patch_to_image
from ..core.gfx.importing import (
    FLAT,
    PATCH,
    load_source_image,
    read_offsets,
    write_offsets,
)
from ..core.gfx.patch import decode_patch
from ..core.gfx.texture_edit import (
    add_patches_to_pnames as add_patches_to_pnames_core,
)
from ..core.gfx.texture_edit import (
    create_wall_textures as create_wall_textures_core,
)
from ..core.lump_export import raw_export_suffix, safe_export_name
from ..core.maps.io_doom import write_doom_map
from ..core.maps.mapgroup import (
    MapGroup,
    create_map_group_lumps,
    detect_map_groups,
    is_map_marker,
)
from ..core.maps.model import MapSet
from ..core.namespaces import compute_namespaces, namespace_label, split_marker
from ..core.wad import Lump, WadFile, lump_name_from_filename, normalized_name
from ..errors import WadError
from ..launch import LaunchError, launch_game
from ..util import ensure_unique_path, format_size
from .lump_preview import (
    render_colormap_preview,
    render_endoom_preview,
    render_palette_preview,
)
from .map_preview import render_empty_preview, render_map_preview
from .dialogs.gfx_import import GfxImportDialog, GfxImportItem
from .dialogs.import_wad import ImportWadDialog

PREVIEW_LUMP_TYPES = {
    "patch",
    "sprite",
    "flat",
    "image_file",
    "palette",
    "colormap",
    "endoom",
}


class WadTab(tk.Frame):
    COLUMNS = ("index", "name", "size", "type", "namespace", "map")

    def __init__(self, parent, editor, wad: WadFile) -> None:
        super().__init__(parent)
        self.editor = editor
        self.wad = wad
        self.selected_indices: Set[int] = set()
        self.anchor_index: Optional[int] = None
        self.visible_indices: List[int] = []
        self.detections: Dict[int, DetectionResult] = {}
        self.map_groups: List[MapGroup] = []
        self.group_by_index: Dict[int, MapGroup] = {}
        self.namespaces: List[Optional[str]] = []
        self._press_index: Optional[int] = None
        self._press_y = 0
        self._press_mods = 0
        self._drag_active = False
        self._drag_destination: Optional[int] = None
        self._syncing_selection = False
        self._updating_filter = False
        self._preview_photo = None
        self._preview_image: Optional[Image.Image] = None
        self._preview_zoom = 1.0
        self._preview_pan = (0.0, 0.0)
        self._preview_pan_start: Optional[tuple[int, int, float, float]] = None
        self._preview_height = 190
        self._preview_resize_start: Optional[tuple[int, int]] = None
        self._map_preview_cache: Dict[str, Image.Image] = {}
        self._image_preview_cache: Dict[tuple, Image.Image] = {}
        self._preview_cache_pointer: Optional[int] = None
        self._game_processes: List[subprocess.Popen] = []
        self._game_reap_id: Optional[str] = None

        self._build_ui()
        self.refresh()

    # ------------------------------------------------------------------- build

    def _build_ui(self) -> None:
        toolbar = ttk.Frame(self)
        self.toolbar = toolbar
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=4, pady=3)
        ttk.Label(toolbar, text="Filter:").pack(side=tk.LEFT)
        self.filter_var = tk.StringVar()
        self.filter_entry = ttk.Entry(toolbar, textvariable=self.filter_var, width=24)
        self.filter_entry.pack(side=tk.LEFT, padx=(2, 8))
        self.filter_entry.bind("<KeyRelease>", lambda _event: self.refresh())
        ttk.Label(toolbar, text="Type:").pack(side=tk.LEFT)
        self.type_var = tk.StringVar(value="All")
        self.type_combo = ttk.Combobox(
            toolbar,
            textvariable=self.type_var,
            values=[
                "All",
                "Maps",
                "Graphics",
                "Text",
                "Data",
                "Audio",
            ],
            width=10,
            state="readonly",
        )
        self.type_combo.pack(side=tk.LEFT, padx=(2, 8))
        self.type_combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh())
        self.count_label = ttk.Label(toolbar, text="")
        self.count_label.pack(side=tk.LEFT, padx=(0, 8))
        self.run_wad_button = ttk.Button(
            toolbar, text="Run Wad", command=self.run_wad
        )
        self.run_wad_button.pack(side=tk.LEFT)

        paned = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=4, pady=(0, 4))

        list_frame = ttk.Frame(paned)
        self.tree = ttk.Treeview(
            list_frame,
            columns=self.COLUMNS,
            show="headings",
            selectmode="extended",
        )
        headings = {
            "index": ("#", 50, tk.E),
            "name": ("Name", 120, tk.W),
            "size": ("Size", 90, tk.E),
            "type": ("Type", 140, tk.W),
            "namespace": ("Namespace", 90, tk.W),
            "map": ("Map", 70, tk.W),
        }
        for key, (label, width, anchor) in headings.items():
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, anchor=anchor, stretch=key in ("name", "type"))
        vbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.tree.yview)
        hbar = ttk.Scrollbar(list_frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vbar.grid(row=0, column=1, sticky="ns")
        hbar.grid(row=1, column=0, sticky="ew")
        list_frame.rowconfigure(0, weight=1)
        list_frame.columnconfigure(0, weight=1)
        self.tree.tag_configure("map_marker", foreground="#008040", font=("TkDefaultFont", 9, "bold"))
        self.tree.tag_configure("map_lump", foreground="#306040")
        self.tree.tag_configure("ns_marker", foreground="#5050a0")
        self.tree.tag_configure("drop_target", background="#d0e8ff")

        self.drop_indicator = tk.Frame(self.tree, height=2, background="#2080ff")

        details_container = ttk.Frame(paned)
        self.preview_canvas = tk.Canvas(
            details_container,
            height=1,
            background="#202020",
            highlightthickness=0,
        )
        self.preview_canvas.pack(side=tk.TOP, fill=tk.X, padx=6, pady=(6, 0))
        self.preview_canvas.bind(
            "<Double-Button-1>", lambda _event: self.open_selected()
        )
        self.preview_canvas.bind("<MouseWheel>", self._preview_wheel)
        self.preview_canvas.bind("<Button-4>", self._preview_wheel)
        self.preview_canvas.bind("<Button-5>", self._preview_wheel)
        self.preview_canvas.bind("<ButtonPress-1>", self._preview_pan_begin)
        self.preview_canvas.bind("<B1-Motion>", self._preview_pan_move)
        self.preview_canvas.bind("<ButtonRelease-1>", self._preview_pan_end)
        self.preview_canvas.bind(
            "<Configure>", lambda _event: self._render_preview()
        )
        self.preview_handle = tk.Frame(
            details_container,
            height=7,
            background="#50505a",
            cursor="sb_v_double_arrow",
        )
        self.preview_handle.bind("<ButtonPress-1>", self._preview_resize_begin)
        self.preview_handle.bind("<B1-Motion>", self._preview_resize_move)
        self.preview_handle.bind("<ButtonRelease-1>", self._preview_resize_end)
        text_frame = ttk.Frame(details_container)
        self._details_text_frame = text_frame
        text_frame.pack(fill=tk.BOTH, expand=True)
        self.details = tk.Text(text_frame, width=42, wrap=tk.WORD, padx=8, pady=8)
        self.details.configure(state=tk.DISABLED)
        details_scroll = ttk.Scrollbar(
            text_frame, orient=tk.VERTICAL, command=self.details.yview
        )
        self.details.configure(yscrollcommand=details_scroll.set)
        self.details.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        details_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        details_container.bind(
            "<Configure>", self._on_details_container_configure
        )
        paned.add(list_frame, weight=3)
        paned.add(details_container, weight=1)

        self.tree.bind("<ButtonPress-1>", self._on_press)
        self.tree.bind("<B1-Motion>", self._on_motion)
        self.tree.bind("<ButtonRelease-1>", self._on_release)
        self.tree.bind("<Double-Button-1>", self._on_double)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Button-3>", self._show_context)
        self.tree.bind("<MouseWheel>", self._on_mousewheel)
        self.tree.bind("<Button-4>", self._on_mousewheel)
        self.tree.bind("<Button-5>", self._on_mousewheel)
        self.filter_entry.bind("<Escape>", lambda _event: self._clear_filter())

        self._context_menu = tk.Menu(self, tearoff=0)
        self._context_menu.add_command(label="Copy", command=self.copy_selection)
        self._context_menu.add_command(label="Cut", command=self.cut_selection)
        self._context_menu.add_command(label="Paste", command=self.paste_clipboard)
        self._context_menu.add_command(label="Delete", command=self.delete_selection)
        self._context_menu.add_command(label="Rename...", command=self.rename_selected)
        self._context_menu.add_separator()
        self._context_menu.add_command(label="Move Up", command=self.move_selected_up)
        self._context_menu.add_command(label="Move Down", command=self.move_selected_down)
        self._context_menu.add_command(label="Sort Selected", command=self.sort_selected)
        self._context_menu.add_command(label="Revert Selected", command=self.revert_selected)
        self._context_menu.add_command(label="Toggle Bookmark", command=self.toggle_bookmark)
        self._context_menu.add_command(label="Next Bookmark", command=self.next_bookmark)
        self._context_menu.add_separator()
        self._context_menu.add_command(label="Open Selected", command=self.open_selected)
        self._context_menu.add_command(label="View as Text", command=self.view_selected_as_text)
        self._context_menu.add_command(label="View as Hex", command=self.view_selected_as_hex)
        self._context_menu.add_separator()
        (
            self._context_convert_menu,
            self._context_textures_menu,
        ) = self.editor._populate_wad_menu(self._context_menu)

    # ------------------------------------------------------------------- model

    @property
    def is_modified(self) -> bool:
        return self.wad.is_modified

    def tab_title(self) -> str:
        return self.wad.name

    def _detect(self) -> None:
        self.namespaces = compute_namespaces(self.wad.lumps)
        self.map_groups = detect_map_groups(self.wad.lumps)
        self.group_by_index = {}
        roles: Dict[int, str] = {}
        for group in self.map_groups:
            for index in group.indices:
                self.group_by_index[index] = group
            roles[group.marker_index] = "marker"
            for index in group.element_lump_indices:
                roles[index] = "element"
        self.detections = {}
        for index, lump in enumerate(self.wad.lumps):
            self.detections[index] = detect_lump(
                lump, self.namespaces[index], roles.get(index)
            )

    def _filtered_indices(self) -> List[int]:
        needle = self.filter_var.get().strip().upper()
        type_filter = self.type_var.get()
        result: List[int] = []
        for index, lump in enumerate(self.wad.lumps):
            if needle and needle not in lump.name.upper():
                continue
            detection = self.detections.get(index)
            if type_filter != "All" and detection is not None:
                if detection.category != type_filter:
                    continue
            result.append(index)
        return result

    def refresh(self) -> None:
        if self._updating_filter:
            return
        self._updating_filter = True
        try:
            if self._preview_cache_pointer != self.wad.undo.pointer:
                self._preview_cache_pointer = self.wad.undo.pointer
                self._map_preview_cache.clear()
                self._image_preview_cache.clear()
            self._detect()
            self.visible_indices = self._filtered_indices()
            previous_selection = set(self.selected_indices)
            self.tree.delete(*self.tree.get_children())
            for index in self.visible_indices:
                lump = self.wad.lumps[index]
                detection = self.detections[index]
                group = self.group_by_index.get(index)
                map_label = ""
                tag = ""
                if group is not None:
                    map_label = group.marker_name
                    tag = "map_marker" if index == group.marker_index else "map_lump"
                elif split_marker(lump.name):
                    tag = "ns_marker"
                self.tree.insert(
                    "",
                    tk.END,
                    iid=str(index),
                    values=(
                        index,
                        lump.name,
                        format_size(lump.size),
                        detection.type_label,
                        namespace_label(detection.namespace),
                        map_label,
                    ),
                    tags=(tag,) if tag else (),
                )
            restored = [
                str(index) for index in self.visible_indices if index in previous_selection
            ]
            if restored:
                self.tree.selection_set(restored)
            self.selected_indices = set(
                int(iid) for iid in self.tree.selection() if iid.isdigit()
            )
            self.count_label.configure(
                text=f"{len(self.visible_indices)} shown / {len(self.wad)} lumps"
            )
            self._update_details()
            self.editor.refresh_tab_title(self)
        finally:
            self._updating_filter = False

    # --------------------------------------------------------------- selection

    def _iid_to_index(self, iid: str) -> Optional[int]:
        try:
            return int(iid)
        except (TypeError, ValueError):
            return None

    def _row_at(self, y: int) -> Optional[int]:
        iid = self.tree.identify_row(y)
        if not iid:
            return None
        return self._iid_to_index(iid)

    def _set_selection(self, indices: Set[int], anchor: Optional[int] = None) -> None:
        self.selected_indices = set(indices)
        if anchor is not None:
            self.anchor_index = anchor
        iids = [str(index) for index in sorted(self.selected_indices) if index in self.visible_indices]
        self._syncing_selection = True
        try:
            self.tree.selection_set(iids)
            if iids:
                self.tree.focus(iids[-1])
        finally:
            self._syncing_selection = False
        self._update_details()

    def _on_tree_select(self, _event=None) -> None:
        if self._syncing_selection or self._updating_filter:
            return
        selected = set()
        for iid in self.tree.selection():
            index = self._iid_to_index(iid)
            if index is not None:
                selected.add(index)
        self.selected_indices = selected
        focused = self.tree.focus()
        if focused:
            anchor = self._iid_to_index(focused)
            if anchor is not None:
                self.anchor_index = anchor
        self._update_details()

    def _on_press(self, event) -> str:
        self.tree.focus_set()
        index = self._row_at(event.y)
        mods = event.state
        shift = bool(mods & 0x0001)
        ctrl = bool(mods & 0x0004)
        self._press_mods = mods
        self._press_index = index
        self._press_y = event.y
        self._drag_active = False
        self._drag_destination = None
        if index is None:
            if not shift and not ctrl:
                self._set_selection(set())
            return "break"
        if shift and self.anchor_index is not None and self.anchor_index in self.visible_indices:
            start = self.visible_indices.index(self.anchor_index)
            end = self.visible_indices.index(index)
            if start > end:
                start, end = end, start
            selection = set(self.visible_indices[start : end + 1])
            self._set_selection(selection, self.anchor_index)
        elif ctrl:
            selection = set(self.selected_indices)
            if index in selection:
                selection.remove(index)
            else:
                selection.add(index)
            self._set_selection(selection, index)
        else:
            if index not in self.selected_indices:
                self._set_selection({index}, index)
            else:
                self.anchor_index = index
                self._set_selection(self.selected_indices, index)
        return "break"

    def _on_motion(self, event) -> str:
        if self._press_index is None:
            return "break"
        if self._filtered():
            return "break"
        if not self._drag_active:
            if abs(event.y - self._press_y) < 6:
                return "break"
            self._drag_active = True
        target_row = self._row_at(event.y)
        if target_row is None:
            children = self.tree.get_children()
            if children:
                first_bbox = self.tree.bbox(children[0])
                if first_bbox and event.y < first_bbox[1]:
                    destination = self.visible_indices[0] if self.visible_indices else 0
                    y = first_bbox[1]
                else:
                    destination = len(self.wad.lumps)
                    last_bbox = self.tree.bbox(children[-1])
                    y = last_bbox[1] + last_bbox[3] if last_bbox else 0
            else:
                destination = len(self.wad.lumps)
                y = 0
        else:
            bbox = self.tree.bbox(str(target_row))
            if not bbox:
                return "break"
            if event.y > bbox[1] + bbox[3] // 2:
                destination = target_row + 1
                y = bbox[1] + bbox[3]
            else:
                destination = target_row
                y = bbox[1]
        self._drag_destination = destination
        width = self.tree.winfo_width()
        self.drop_indicator.place(x=0, y=max(0, y - 1), width=max(1, width), height=2)
        self.editor.set_status(
            f"Move {len(self.selected_indices)} lump(s) to position {destination} (drop to apply)"
        )
        return "break"

    def _on_release(self, event) -> str:
        if self._press_index is None:
            return "break"
        was_dragging = self._drag_active
        destination = self._drag_destination
        press_index = self._press_index
        mods = self._press_mods
        self._press_index = None
        self._drag_active = False
        self._drag_destination = None
        self.drop_indicator.place_forget()
        if was_dragging and destination is not None:
            self._move_selection(destination)
            return "break"
        if not (mods & 0x0005) and len(self.selected_indices) > 1:
            self._set_selection({press_index}, press_index)
        self.editor.set_status("")
        return "break"

    def _move_selection(self, destination: int) -> None:
        indices = sorted(self.selected_indices)
        if not indices:
            return
        expanded = self._expand_map_groups(indices)
        moved_objects = [self.wad.lumps[index] for index in expanded]
        try:
            self.wad.move_lumps(expanded, destination, "Move lumps")
        except (IndexError, ValueError) as exc:
            messagebox.showerror("Move Lumps", str(exc), parent=self)
            return
        self.selected_indices.clear()
        self.refresh()
        new_selection = set()
        for index, lump in enumerate(self.wad.lumps):
            if any(lump is moved for moved in moved_objects):
                new_selection.add(index)
        self._set_selection(new_selection)
        self._after_edit("Moved lumps")

    def _expand_map_groups(self, indices: List[int]) -> List[int]:
        if len(indices) == 1:
            group = self.group_by_index.get(indices[0])
            if group is not None and indices[0] == group.marker_index:
                return list(group.indices)
        return indices

    def _filtered(self) -> bool:
        return bool(self.filter_var.get().strip()) or self.type_var.get() != "All"

    def _clear_filter(self) -> None:
        self.filter_var.set("")
        self.type_var.set("All")
        self.refresh()

    # ------------------------------------------------------------------ details

    def _update_details(self) -> None:
        self._set_preview(None)
        self.details.configure(state=tk.NORMAL)
        self.details.delete("1.0", tk.END)
        if not self.selected_indices:
            self.details.insert(
                tk.END,
                "Select a lump to see details.\n\n"
                "Double-click to open it in a viewer or editor.\n"
                "Drag selected lumps to reorder them.",
            )
            self.details.configure(state=tk.DISABLED)
            return
        if len(self.selected_indices) > 1:
            names = [
                self.wad.lumps[index].name
                for index in sorted(self.selected_indices)
                if 0 <= index < len(self.wad.lumps)
            ]
            self.details.insert(
                tk.END,
                f"{len(names)} lumps selected\n\n" + "\n".join(names[:40]),
            )
            if len(names) > 40:
                self.details.insert(tk.END, f"\n... and {len(names) - 40} more")
            self.details.configure(state=tk.DISABLED)
            return
        index = next(iter(self.selected_indices))
        if index < 0 or index >= len(self.wad.lumps):
            self.details.configure(state=tk.DISABLED)
            return
        lump = self.wad.lumps[index]
        detection = self.detections.get(index)
        group = self.group_by_index.get(index)
        if group is not None:
            self._show_map_preview(group)
        elif detection is not None and detection.lump_type.id in PREVIEW_LUMP_TYPES:
            self._show_image_preview(index, lump, detection)
        lines = [
            f"Name:       {lump.name}",
            f"Index:      {index}",
            f"Size:       {format_size(lump.size)} ({lump.size} bytes)",
            f"Offset:     {lump.original_offset if lump.original_offset is not None else '(new)'}",
            f"MD5:        {hashlib.md5(lump.data).hexdigest()}",
            f"SHA-256:    {hashlib.sha256(lump.data).hexdigest()}",
            f"Type:       {detection.type_label if detection else '?'}",
            f"Namespace:  {namespace_label(detection.namespace) if detection else ''}",
        ]
        if group is not None:
            lines.append(f"Map:        {group.marker_name} ({group.format})")
        if detection and detection.details:
            lines.append(f"Info:       {detection.details}")
        lines.append("")
        lines.append("First bytes:")
        preview = lump.data[:128]
        for offset in range(0, len(preview), 16):
            chunk = preview[offset : offset + 16]
            hex_part = " ".join(f"{byte:02x}" for byte in chunk)
            ascii_part = "".join(chr(byte) if 32 <= byte <= 126 else "." for byte in chunk)
            lines.append(f"{offset:04x}  {hex_part:<47}  {ascii_part}")
        self.details.insert("1.0", "\n".join(lines))
        self.details.configure(state=tk.DISABLED)

    def _set_preview(self, image: Optional[Image.Image]) -> None:
        self._preview_image = image
        self._preview_photo = None
        self._preview_pan = (0.0, 0.0)
        if image is None:
            self._preview_resize_start = None
            self.preview_handle.pack_forget()
            self.preview_canvas.delete("all")
            self.preview_canvas.configure(height=1)
            return
        self._preview_height = self._clamp_preview_height(self._preview_height)
        self.preview_canvas.configure(height=self._preview_height)
        if not self.preview_handle.winfo_manager():
            self.preview_handle.pack(
                side=tk.TOP, fill=tk.X, before=self._details_text_frame
            )
        self._render_preview()

    def _clamp_preview_height(self, height: int) -> int:
        available = self._details_text_frame.master.winfo_height()
        if available <= 1:
            return max(40, height)
        return max(40, min(height, max(40, available - 80)))

    def _on_details_container_configure(self, event) -> None:
        if self._preview_image is None:
            return
        max_height = max(40, event.height - 80)
        if self._preview_height > max_height:
            self._preview_height = max_height
            self.preview_canvas.configure(height=max_height)
            self._render_preview()

    def _preview_resize_begin(self, event) -> str:
        self._preview_resize_start = (event.y_root, self.preview_canvas.winfo_height())
        return "break"

    def _preview_resize_move(self, event) -> str:
        if self._preview_resize_start is None:
            return "break"
        start_y, start_height = self._preview_resize_start
        height = self._clamp_preview_height(
            start_height + event.y_root - start_y
        )
        if height != self._preview_height:
            self._preview_height = height
            self.preview_canvas.configure(height=height)
            self.preview_canvas.update_idletasks()
            self._render_preview()
        return "break"

    def _preview_resize_end(self, _event=None) -> str:
        self._preview_resize_start = None
        return "break"

    def _render_preview(self) -> None:
        if not self.preview_canvas.winfo_exists():
            return
        self.preview_canvas.delete("all")
        image = self._preview_image
        if image is None:
            return
        canvas_w = max(1, self.preview_canvas.winfo_width())
        canvas_h = max(1, self.preview_canvas.winfo_height())
        if canvas_h <= 2:
            canvas_h = 190
        fit = min(canvas_w / image.width, canvas_h / image.height, 1.0)
        scale = max(0.01, fit * self._preview_zoom)
        max_scale = min(
            8192 / image.width,
            8192 / image.height,
            (24_000_000 / (image.width * image.height)) ** 0.5,
        )
        scale = min(scale, max_scale)
        width = max(1, int(round(image.width * scale)))
        height = max(1, int(round(image.height * scale)))
        resample = (
            Image.Resampling.NEAREST if scale >= 1.0 else Image.Resampling.BILINEAR
        )
        self._preview_photo = ImageTk.PhotoImage(image.resize((width, height), resample))
        max_pan_x = max(0.0, (width - canvas_w) / 2)
        max_pan_y = max(0.0, (height - canvas_h) / 2)
        pan_x = max(-max_pan_x, min(max_pan_x, self._preview_pan[0]))
        pan_y = max(-max_pan_y, min(max_pan_y, self._preview_pan[1]))
        self._preview_pan = (pan_x, pan_y)
        self.preview_canvas.create_image(
            (canvas_w - width) / 2 + pan_x,
            (canvas_h - height) / 2 + pan_y,
            anchor=tk.NW,
            image=self._preview_photo,
        )

    def _preview_wheel(self, event) -> str:
        if event.num == 4 or getattr(event, "delta", 0) > 0:
            factor = 1.15
        elif event.num == 5 or getattr(event, "delta", 0) < 0:
            factor = 1 / 1.15
        else:
            return "break"
        if self._preview_image is not None:
            self._preview_zoom = max(0.1, min(16.0, self._preview_zoom * factor))
            self._render_preview()
        return "break"

    def _preview_pan_begin(self, event) -> str:
        self._preview_pan_start = (event.x, event.y, *self._preview_pan)
        return "break"

    def _preview_pan_move(self, event) -> str:
        if self._preview_pan_start is None:
            return "break"
        start_x, start_y, pan_x, pan_y = self._preview_pan_start
        self._preview_pan = (pan_x + event.x - start_x, pan_y + event.y - start_y)
        self._render_preview()
        return "break"

    def _preview_pan_end(self, _event=None) -> str:
        self._preview_pan_start = None
        return "break"

    def _show_map_preview(self, group: MapGroup) -> None:
        cache_key = f"{group.marker_name}:{self.wad.undo.pointer}"
        image = self._map_preview_cache.get(cache_key)
        if image is None:
            image = render_map_preview(self.wad, group, (300, 190))
            self._map_preview_cache[cache_key] = image
        self._set_preview(image)

    def _show_image_preview(self, index: int, lump: Lump, detection) -> None:
        cache_key = (index, id(lump.data), self.wad.undo.pointer)
        image = self._image_preview_cache.get(cache_key)
        if image is None:
            try:
                image = self._render_lump_preview(lump, detection)
            except Exception as exc:
                detail = str(exc).splitlines()[0][:44]
                image = render_empty_preview(
                    f"Could not preview {lump.name}: {detail}", (300, 90)
                )
            self._image_preview_cache[cache_key] = image
        self._set_preview(image)

    def _render_lump_preview(self, lump: Lump, detection) -> Image.Image:
        palettes = self.editor.resources.palette_set(self.wad)
        lump_type = detection.lump_type.id
        if lump_type in ("patch", "sprite"):
            image = patch_to_image(decode_patch(lump.data), palettes)
        elif lump_type == "flat":
            image = flat_to_image(decode_flat(lump.data), palettes)
        elif lump_type == "image_file":
            image = load_image(lump.data).convert("RGBA")
        elif lump_type == "palette":
            return render_palette_preview(lump.data)
        elif lump_type == "colormap":
            return render_colormap_preview(lump.data, palettes)
        elif lump_type == "endoom":
            return render_endoom_preview(lump.data)
        else:
            raise ValueError(detection.type_label)
        if max(image.size) > 1024:
            image.thumbnail((1024, 1024), Image.Resampling.NEAREST)
        background = _checkerboard(image.width, image.height)
        background.alpha_composite(image.convert("RGBA"))
        return background

    # ------------------------------------------------------------------ actions

    def open_selected(self) -> None:
        indices = sorted(self.selected_indices)
        if not indices:
            self.editor.set_status("No lump selected")
            return
        for index in indices:
            self.editor.open_lump(self, index)

    def view_selected_as_text(self) -> None:
        indices = sorted(self.selected_indices)
        if not indices:
            return
        for index in indices:
            self.editor.open_lump(self, index, force_view="text")

    def view_selected_as_hex(self) -> None:
        indices = sorted(self.selected_indices)
        if not indices:
            return
        for index in indices:
            self.editor.open_lump(self, index, force_view="hex")

    def move_selected_up(self) -> None:
        indices = self._expand_map_groups(sorted(self.selected_indices))
        if not indices:
            return
        moved_objects = [self.wad.lumps[index] for index in indices]
        try:
            changed = self.wad.move_lumps_by(indices, -1, "Move lumps up")
        except (IndexError, ValueError) as exc:
            messagebox.showerror("Move Up", str(exc), parent=self)
            return
        if changed:
            self.refresh()
            self._set_selection({
                index
                for index, lump in enumerate(self.wad.lumps)
                if lump in moved_objects
            })
            self._after_edit("Moved lumps up")

    def move_selected_down(self) -> None:
        indices = self._expand_map_groups(sorted(self.selected_indices))
        if not indices:
            return
        try:
            changed = self.wad.move_lumps_by(indices, 1, "Move lumps down")
        except (IndexError, ValueError) as exc:
            messagebox.showerror("Move Down", str(exc), parent=self)
            return
        if changed:
            moved_names = {(lump.name, lump.data) for lump in [self.wad.lumps[index] for index in indices]}
            self.refresh()
            self._set_selection({
                index
                for index, lump in enumerate(self.wad.lumps)
                if (lump.name, lump.data) in moved_names
            })
            self._after_edit("Moved lumps down")

    def sort_selected(self) -> None:
        indices = sorted(self.selected_indices)
        indices = [index for index in indices if self.group_by_index.get(index) is None]
        if len(indices) < 2:
            messagebox.showinfo(
                "Sort Selected",
                "Select at least two lumps outside map groups.",
                parent=self,
            )
            return
        try:
            if self.wad.sort_lumps(indices, "Sort lumps"):
                self.refresh()
                self._set_selection(set(indices))
                self._after_edit("Sorted lumps")
        except (IndexError, ValueError) as exc:
            messagebox.showerror("Sort Selected", str(exc), parent=self)

    def revert_selected(self) -> None:
        indices = sorted(self.selected_indices)
        if not indices:
            return
        if not messagebox.askyesno(
            "Revert Selected",
            f"Revert {len(indices)} selected lump(s) to saved data?",
            parent=self,
        ):
            return
        try:
            removed = self.wad.revert_lumps(indices, "Revert lumps")
        except (IndexError, ValueError) as exc:
            messagebox.showerror("Revert Selected", str(exc), parent=self)
            return
        self.refresh()
        remaining = {index for index in indices if index not in removed}
        self._set_selection(remaining)
        self._after_edit(f"Reverted {len(indices)} lump(s)")

    def toggle_bookmark(self) -> None:
        if len(self.selected_indices) != 1:
            self.editor.set_status("Select exactly one lump to bookmark")
            return
        index = next(iter(self.selected_indices))
        lump = self.wad.lumps[index]
        path = str(self.wad.path.resolve()) if self.wad.path is not None else ""
        bookmark = {
            "path": path,
            "index": index,
            "name": lump.name,
            "sha256": hashlib.sha256(lump.data).hexdigest(),
        }
        bookmarks = [
            entry for entry in self.editor.prefs.get("lump_bookmarks", [])
            if not (
                entry.get("path") == path
                and entry.get("name") == lump.name
                and entry.get("sha256") == bookmark["sha256"]
            )
        ]
        if len(bookmarks) == len(self.editor.prefs.get("lump_bookmarks", [])):
            bookmarks.append(bookmark)
            self.editor.set_status(f"Bookmarked {lump.name}")
        else:
            self.editor.set_status(f"Removed bookmark {lump.name}")
        self.editor.prefs.set("lump_bookmarks", bookmarks[-100:])
        self.editor.prefs.save()

    def next_bookmark(self) -> None:
        path = str(self.wad.path.resolve()) if self.wad.path is not None else ""
        bookmarks = [
            entry for entry in self.editor.prefs.get("lump_bookmarks", [])
            if entry.get("path") == path
        ]
        if not bookmarks:
            self.editor.set_status("No bookmarks for this WAD")
            return
        indices = sorted(
            entry["index"]
            for entry in bookmarks
            if isinstance(entry.get("index"), int)
            and 0 <= entry["index"] < len(self.wad.lumps)
        )
        if not indices:
            self.editor.set_status("Bookmarked lumps are no longer present")
            return
        current = min(self.selected_indices) if self.selected_indices else -1
        target = next((index for index in indices if index > current), indices[0])
        self._set_selection({target})

    def _on_double(self, event) -> str:
        index = self._row_at(event.y)
        if index is not None:
            self.editor.open_lump(self, index)
        return "break"

    def copy_selection(self) -> None:
        indices = self._expand_map_groups(sorted(self.selected_indices))
        if not indices:
            return
        self.editor.clipboard_lumps = self.wad.copy_lumps(indices)
        self.editor.clipboard_source = self.tab_title()
        self.editor.set_status(f"Copied {len(indices)} lump(s)")

    def cut_selection(self) -> None:
        indices = self._expand_map_groups(sorted(self.selected_indices))
        if not indices:
            return
        self.copy_selection()
        self._remove_indices(indices, description="Cut lumps")

    def paste_clipboard(self) -> None:
        if not self.editor.clipboard_lumps:
            self.editor.set_status("Clipboard is empty")
            return
        selection = sorted(self.selected_indices)
        if selection:
            last = selection[-1]
            group = self.group_by_index.get(last)
            insertion = (group.end_index + 1) if group is not None and last in group.indices else last + 1
        else:
            insertion = len(self.wad.lumps)
        lumps = [lump.clone() for lump in self.editor.clipboard_lumps]
        try:
            self.wad.insert_lumps(insertion, lumps, "Paste lumps")
        except (IndexError, ValueError) as exc:
            messagebox.showerror("Paste", str(exc), parent=self)
            return
        self.refresh()
        self._set_selection(set(range(insertion, insertion + len(lumps))))
        self._after_edit(f"Pasted {len(lumps)} lump(s)")

    def delete_selection(self) -> None:
        indices = sorted(self.selected_indices)
        if not indices:
            return
        expanded = self._expand_map_groups(indices)
        if len(expanded) != len(indices):
            group = self.group_by_index.get(indices[0])
            if not messagebox.askyesno(
                "Delete Map",
                f"Delete the entire map group {group.marker_name if group else ''}?",
                parent=self,
            ):
                return
        self._remove_indices(expanded, description="Delete lumps")

    def _remove_indices(self, indices: List[int], description: str) -> None:
        try:
            self.wad.remove_lumps(indices, description)
        except IndexError as exc:
            messagebox.showerror("Delete Lumps", str(exc), parent=self)
            return
        self.selected_indices.clear()
        self.refresh()
        self._after_edit(f"Deleted {len(indices)} lump(s)")

    def rename_selected(self) -> None:
        indices = sorted(self.selected_indices)
        if len(indices) != 1:
            self.editor.set_status("Select exactly one lump to rename")
            return
        index = indices[0]
        lump = self.wad.lumps[index]
        new_name = simpledialog.askstring(
            "Rename Lump",
            "Lump name (max 8 characters):",
            initialvalue=lump.name,
            parent=self,
        )
        if new_name is None:
            return
        new_name = normalized_name(new_name.strip())
        if not new_name:
            messagebox.showerror("Rename Lump", "The name cannot be empty", parent=self)
            return
        for group in self.map_groups:
            if group.marker_index != index and group.marker_name.upper() == new_name:
                messagebox.showerror(
                    "Rename Lump", f"A map named {new_name} already exists", parent=self
                )
                return
        try:
            self.wad.rename_lump(index, new_name, "Rename lump")
        except (IndexError, ValueError) as exc:
            messagebox.showerror("Rename Lump", str(exc), parent=self)
            return
        self.refresh()
        self._set_selection({index})
        self._after_edit(f"Renamed lump to {new_name}")

    def new_map(self) -> None:
        name = simpledialog.askstring(
            "New Map",
            "Map marker name (for example MAP01 or E1M1):",
            parent=self,
            initialvalue="MAP01",
        )
        if name is None:
            return
        name = normalized_name(name.strip())
        if not is_map_marker(name):
            messagebox.showerror(
                "New Map",
                "Map names must use the ExMy or MAPxx convention.",
                parent=self,
            )
            return
        for group in self.map_groups:
            if group.marker_name.upper() == name:
                messagebox.showerror(
                    "New Map", f"A map named {name} already exists", parent=self
                )
                return
        mapset = MapSet(name)
        try:
            element_lumps = write_doom_map(mapset)
        except Exception as exc:
            messagebox.showerror("New Map", str(exc), parent=self)
            return
        group_lumps = create_map_group_lumps(
            name,
            element_lumps,
            format="doom",
            extra_lumps=[
                Lump.create("REJECT", b"\x00"),
                Lump.create("BLOCKMAP", b"\x00"),
            ],
        )
        selection = sorted(self.selected_indices)
        insertion = selection[-1] + 1 if selection else len(self.wad.lumps)
        self.wad.insert_lumps(insertion, group_lumps, "New map")
        self.refresh()
        marker_index = insertion
        self._set_selection({marker_index})
        self._after_edit(f"Created map {name}")
        self.editor.open_lump(self, marker_index)

    def add_lump(self) -> None:
        name = simpledialog.askstring(
            "New Lump",
            "Lump name (max 8 characters):",
            parent=self,
        )
        if name is None:
            return
        name = normalized_name(name.strip())
        if not name:
            messagebox.showerror("New Lump", "The name cannot be empty", parent=self)
            return
        selection = sorted(self.selected_indices)
        insertion = selection[-1] + 1 if selection else len(self.wad.lumps)
        try:
            self.wad.insert_lumps(insertion, [Lump.create(name, b"")], "Add lump")
        except ValueError as exc:
            messagebox.showerror("New Lump", str(exc), parent=self)
            return
        self.refresh()
        self._set_selection({insertion})
        self._after_edit(f"Added lump {name}")

    def import_files(self) -> None:
        paths = filedialog.askopenfilenames(
            parent=self,
            title="Import Files as Lumps",
            initialdir=str(self.editor.prefs.last_folder_path()),
        )
        if not paths:
            return
        self.import_paths(paths)

    def import_paths(
        self, paths: Sequence[str], description: str = "Import files"
    ) -> None:
        new_lumps: List[Lump] = []
        failures: List[str] = []
        for path_str in paths:
            path = Path(path_str)
            try:
                data = path.read_bytes()
            except OSError as exc:
                failures.append(f"{path.name}: {exc}")
                continue
            name = lump_name_from_filename(path.name)
            if not name:
                failures.append(f"{path.name}: empty lump name")
                continue
            new_lumps.append(Lump.create(name, data))
        if new_lumps:
            selection = sorted(self.selected_indices)
            insertion = selection[-1] + 1 if selection else len(self.wad.lumps)
            self.wad.insert_lumps(insertion, new_lumps, description)
            self.refresh()
            self._set_selection(set(range(insertion, insertion + len(new_lumps))))
            self._after_edit(f"Imported {len(new_lumps)} file(s)")
            self.editor.prefs.update_last_folder(paths[0])
        if failures:
            messagebox.showwarning(
                "Import Files",
                "Some files could not be imported:\n\n" + "\n".join(failures[:20]),
                parent=self,
            )

    def import_directory(self) -> None:
        folder = filedialog.askdirectory(
            parent=self,
            title="Import Directory as Lumps",
            initialdir=str(self.editor.prefs.last_folder_path()),
        )
        if not folder:
            return
        root = Path(folder)
        paths: List[str] = []
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(root)
            if any(part.startswith(".") for part in relative.parts):
                continue
            paths.append(str(path))
        if not paths:
            messagebox.showinfo(
                "Import Directory",
                "The selected directory contains no importable files.",
                parent=self,
            )
            return
        self.import_paths(paths, description="Import directory")

    def import_from_wad(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Import Lumps From WAD",
            initialdir=str(self.editor.prefs.last_folder_path()),
            filetypes=[("Doom WAD files", "*.wad"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            source = WadFile.load(path)
        except (WadError, OSError) as exc:
            messagebox.showerror("Import From WAD", str(exc), parent=self)
            return
        dialog = ImportWadDialog(self, source, self.tab_title())
        self.wait_window(dialog)
        if not dialog.result:
            return
        lumps = source.copy_lumps(dialog.result)
        selection = sorted(self.selected_indices)
        insertion = selection[-1] + 1 if selection else len(self.wad.lumps)
        self.wad.insert_lumps(insertion, lumps, "Import lumps from WAD")
        self.refresh()
        self._set_selection(set(range(insertion, insertion + len(lumps))))
        self._after_edit(f"Imported {len(lumps)} lump(s) from {source.name}")
        self.editor.prefs.update_last_folder(path)

    def import_graphic(self) -> None:
        paths = filedialog.askopenfilenames(
            parent=self,
            title="Import Graphics",
            initialdir=str(self.editor.prefs.last_folder_path()),
            filetypes=[
                (
                    "Images",
                    "*.png *.bmp *.gif *.jpg *.jpeg *.tga *.pcx *.tif *.tiff "
                    "*.webp *.lmp",
                ),
                ("All files", "*.*"),
            ],
        )
        if not paths:
            return
        palettes = self.editor.resources.palette_set(self.wad)
        items: List[GfxImportItem] = []
        failures: List[str] = []
        for path_str in paths:
            path = Path(path_str)
            try:
                data = path.read_bytes()
                source = load_source_image(data, palettes)
            except Exception as exc:
                failures.append(f"{path.name}: {exc}")
                continue
            items.append(
                GfxImportItem(
                    name=lump_name_from_filename(path.name),
                    source=source,
                    origin=path.name,
                )
            )
        if not items:
            messagebox.showerror(
                "Import Graphics",
                "No selected file could be decoded as an image:\n\n"
                + "\n".join(failures[:20]),
                parent=self,
            )
            return
        default_target = FLAT if items[0].source.kind == FLAT else PATCH
        dialog = GfxImportDialog(
            self,
            self.editor.prefs,
            items,
            palettes,
            title="Import Graphics",
            default_target=default_target,
        )
        self.wait_window(dialog)
        failures.extend(dialog.failures)
        if not dialog.result:
            if failures:
                messagebox.showwarning(
                    "Import Graphics",
                    "No graphics were imported:\n\n" + "\n".join(failures[:20]),
                    parent=self,
                )
            return
        new_lumps = [
            Lump.create(item.name, item.data or b"") for item in dialog.result
        ]
        selection = sorted(self.selected_indices)
        insertion = selection[-1] + 1 if selection else len(self.wad.lumps)
        self.wad.insert_lumps(insertion, new_lumps, "Import graphics")
        self.refresh()
        self._set_selection(set(range(insertion, insertion + len(new_lumps))))
        self._after_edit(f"Imported {len(new_lumps)} graphic(s)")
        self.editor.prefs.update_last_folder(paths[0])
        if failures:
            messagebox.showwarning(
                "Import Graphics",
                "Some graphics could not be imported:\n\n"
                + "\n".join(failures[:20]),
                parent=self,
            )

    def _load_selected_image_sources(
        self, indices: Sequence[int]
    ) -> Tuple[List[GfxImportItem], List[str]]:
        palettes = self.editor.resources.palette_set(self.wad)
        items: List[GfxImportItem] = []
        failures: List[str] = []
        for index in indices:
            if not (0 <= index < len(self.wad.lumps)):
                continue
            lump = self.wad.lumps[index]
            detection = self.detections.get(index)
            kind_hint = None
            if detection is not None:
                if detection.lump_type.id == FLAT:
                    kind_hint = FLAT
                elif detection.lump_type.id in ("patch", "sprite"):
                    kind_hint = PATCH
            try:
                source = load_source_image(lump.data, palettes, kind_hint=kind_hint)
            except Exception as exc:
                failures.append(f"{lump.name}: {exc}")
                continue
            items.append(
                GfxImportItem(
                    name=lump.name,
                    source=source,
                    origin=str(index),
                )
            )
        return items, failures

    def import_entry_data(self) -> None:
        indices = sorted(self.selected_indices)
        if not indices:
            self.editor.set_status("No lumps selected")
            return
        replacements = []
        replacement_indices = []
        failures: List[str] = []
        no_offsets: List[str] = []
        for index in indices:
            if not (0 <= index < len(self.wad.lumps)):
                continue
            lump = self.wad.lumps[index]
            path = filedialog.askopenfilename(
                parent=self,
                title=f'Import Data into "{lump.name}"',
                initialdir=str(self.editor.prefs.last_folder_path()),
                filetypes=[("All files", "*.*")],
            )
            if not path:
                continue
            try:
                data = Path(path).read_bytes()
            except OSError as exc:
                failures.append(f"{lump.name}: {exc}")
                continue
            old_offsets = read_offsets(lump.data)
            if old_offsets is not None:
                new_offsets = read_offsets(data)
                if new_offsets is not None and new_offsets != old_offsets:
                    keep = messagebox.askyesno(
                        "Conflicting Offsets",
                        f"Image {lump.name} had offset "
                        f"[{old_offsets[0]}, {old_offsets[1]}], imported file "
                        f"has offset [{new_offsets[0]}, {new_offsets[1]}].\n\n"
                        "Keep the old offset and override the new one?",
                        parent=self,
                    )
                    if keep:
                        rewritten = write_offsets(data, old_offsets)
                        if rewritten is None:
                            no_offsets.append(lump.name)
                        else:
                            data = rewritten
            replacements.append(lump.with_data(data))
            replacement_indices.append(index)
            self.editor.prefs.update_last_folder(path)
        if replacements:
            try:
                self.wad.replace_lumps(
                    replacement_indices,
                    replacements,
                    "Import entry data",
                )
            except (IndexError, ValueError) as exc:
                messagebox.showerror("Import Entry Data", str(exc), parent=self)
                return
            self.refresh()
            self._set_selection(set(replacement_indices))
            self._after_edit(f"Imported data into {len(replacements)} lump(s)")
        if no_offsets:
            messagebox.showwarning(
                "Import Entry Data",
                "Offsets could not be stored in the new data format for:\n\n"
                + "\n".join(no_offsets[:20]),
                parent=self,
            )
        if failures:
            messagebox.showwarning(
                "Import Entry Data",
                "Some entries could not be imported:\n\n"
                + "\n".join(failures[:20]),
                parent=self,
            )

    def _selected_patch_names(self) -> List[str]:
        names: List[str] = []
        seen = set()
        for index in sorted(self.selected_indices):
            if not (0 <= index < len(self.wad.lumps)):
                continue
            lump = self.wad.lumps[index]
            upper = lump.upper_name
            if not upper or upper in seen:
                continue
            try:
                decode_patch(lump.data)
            except Exception:
                continue
            seen.add(upper)
            names.append(lump.name)
        return names

    def _show_texture_registration_result(self, title: str, result) -> None:
        if result.created_textures:
            summary = f"Created {len(result.created_textures)} wall texture(s)"
        elif result.added_patches:
            summary = f"Added {len(result.added_patches)} patch(es) to PNAMES"
        else:
            summary = "No texture changes were needed"
        if result.skipped:
            summary += f"; {len(result.skipped)} skipped"
        if result.changed:
            self._after_edit(summary)
        else:
            self.editor.set_status(summary)
        if result.errors:
            messagebox.showwarning(
                title,
                "Some selected lumps could not be registered:\n\n"
                + "\n".join(result.errors[:20]),
                parent=self,
            )

    def _reselect_lumps(self, lumps: Sequence[Lump]) -> None:
        wanted = {id(lump) for lump in lumps}
        self._set_selection(
            {
                index
                for index, lump in enumerate(self.wad.lumps)
                if id(lump) in wanted
            }
        )

    def create_wall_textures(self) -> None:
        names = self._selected_patch_names()
        if not names:
            messagebox.showinfo(
                "Create Wall Textures",
                "Select one or more Doom patch lumps first.",
                parent=self,
            )
            return
        selected = [
            self.wad.lumps[index]
            for index in sorted(self.selected_indices)
            if 0 <= index < len(self.wad.lumps)
        ]
        result = create_wall_textures_core(self.wad, names)
        if result.changed:
            self.refresh()
            self._reselect_lumps(selected)
        self._show_texture_registration_result("Create Wall Textures", result)

    def add_patches_to_pnames(self) -> None:
        names = self._selected_patch_names()
        if not names:
            messagebox.showinfo(
                "Add Patches to PNAMES",
                "Select one or more Doom patch lumps first.",
                parent=self,
            )
            return
        selected = [
            self.wad.lumps[index]
            for index in sorted(self.selected_indices)
            if 0 <= index < len(self.wad.lumps)
        ]
        result = add_patches_to_pnames_core(self.wad, names)
        if result.changed:
            self.refresh()
            self._reselect_lumps(selected)
        self._show_texture_registration_result("Add Patches to PNAMES", result)

    def convert_graphics(self) -> None:
        indices = sorted(self.selected_indices)
        if not indices:
            self.editor.set_status("No lumps selected")
            return
        items, failures = self._load_selected_image_sources(indices)
        if not items:
            messagebox.showerror(
                "Convert Graphics",
                "None of the selected lumps could be decoded as graphics:\n\n"
                + "\n".join(failures[:20]),
                parent=self,
            )
            return
        first_detection = self.detections.get(indices[0])
        default_target = (
            FLAT
            if first_detection is not None
            and first_detection.lump_type.id == FLAT
            else PATCH
        )
        palettes = self.editor.resources.palette_set(self.wad)
        dialog = GfxImportDialog(
            self,
            self.editor.prefs,
            items,
            palettes,
            title="Convert Graphics",
            default_target=default_target,
        )
        self.wait_window(dialog)
        failures.extend(dialog.failures)
        if dialog.result:
            replacements = []
            replacement_indices = []
            for item in dialog.result:
                try:
                    index = int(item.origin)
                except ValueError:
                    continue
                if not (0 <= index < len(self.wad.lumps)):
                    continue
                replacements.append(
                    self.wad.lumps[index].with_data(item.data or b"")
                )
                replacement_indices.append(index)
            if replacements:
                try:
                    self.wad.replace_lumps(
                        replacement_indices,
                        replacements,
                        "Convert graphics",
                    )
                except (IndexError, ValueError) as exc:
                    messagebox.showerror("Convert Graphics", str(exc), parent=self)
                    return
                self.refresh()
                self._set_selection(set(replacement_indices))
                self._after_edit(
                    f"Converted {len(replacements)} graphic(s)"
                )
        if failures:
            messagebox.showwarning(
                "Convert Graphics",
                "Some graphics could not be converted:\n\n"
                + "\n".join(failures[:20]),
                parent=self,
            )

    def convert_wav_to_doom_sound(self) -> None:
        indices = sorted(self.selected_indices)
        candidates = [
            index
            for index in indices
            if 0 <= index < len(self.wad.lumps)
            and is_wav(self.wad.lumps[index].data)
        ]
        if not candidates:
            messagebox.showinfo(
                "Convert WAV to Doom Sound",
                "Select at least one WAV entry to convert.",
                parent=self,
            )
            return
        if not messagebox.askyesno(
            "Convert WAV to Doom Sound",
            "Doom sounds are 8-bit mono. Converting will lose audio quality "
            f"and metadata for {len(candidates)} entry/entries.\n\nProceed?",
            parent=self,
        ):
            return
        replacements = []
        replacement_indices = []
        failures: List[str] = []
        for index in candidates:
            lump = self.wad.lumps[index]
            try:
                data = wav_to_doom_sound(lump.data)
            except AudioError as exc:
                failures.append(f"{lump.name}: {exc}")
                continue
            replacements.append(lump.with_data(data))
            replacement_indices.append(index)
        if replacements:
            self.wad.replace_lumps(
                replacement_indices, replacements, "Convert WAV to Doom sound"
            )
            self.refresh()
            self._set_selection(set(replacement_indices))
            self._after_edit(f"Converted {len(replacements)} sound(s)")
        if failures:
            messagebox.showwarning(
                "Convert WAV to Doom Sound",
                "Some entries could not be converted:\n\n"
                + "\n".join(failures[:20]),
                parent=self,
            )

    def convert_doom_sound_to_wav(self) -> None:
        indices = sorted(self.selected_indices)
        candidates = [
            index
            for index in indices
            if 0 <= index < len(self.wad.lumps)
            and is_doom_sound(self.wad.lumps[index].data)
        ]
        if not candidates:
            messagebox.showinfo(
                "Convert Doom Sound to WAV",
                "Select at least one Doom sound entry to convert.",
                parent=self,
            )
            return
        replacements = []
        replacement_indices = []
        failures: List[str] = []
        for index in candidates:
            lump = self.wad.lumps[index]
            try:
                data = doom_sound_to_wav(lump.data)
            except AudioError as exc:
                failures.append(f"{lump.name}: {exc}")
                continue
            replacements.append(lump.with_data(data))
            replacement_indices.append(index)
        if replacements:
            self.wad.replace_lumps(
                replacement_indices, replacements, "Convert Doom sound to WAV"
            )
            self.refresh()
            self._set_selection(set(replacement_indices))
            self._after_edit(f"Converted {len(replacements)} sound(s)")
        if failures:
            messagebox.showwarning(
                "Convert Doom Sound to WAV",
                "Some entries could not be converted:\n\n"
                + "\n".join(failures[:20]),
                parent=self,
            )

    def export_selected(self) -> None:
        indices = sorted(self.selected_indices)
        if not indices:
            self.editor.set_status("No lumps selected")
            return
        folder = filedialog.askdirectory(
            parent=self,
            title="Export Lumps",
            initialdir=str(self.editor.prefs.last_folder_path()),
        )
        if not folder:
            return
        folder_path = Path(folder)
        count = 0
        failures: List[str] = []
        for index in indices:
            lump = self.wad.lumps[index]
            detection = self.detections.get(index)
            suffix = raw_export_suffix(lump, detection)
            name = safe_export_name(lump.name, index)
            target = ensure_unique_path(folder_path / (name + suffix))
            try:
                target.write_bytes(lump.data)
                count += 1
            except OSError as exc:
                failures.append(f"{lump.name}: {exc}")
        if failures:
            messagebox.showerror(
                "Export Lumps",
                "Could not export:\n" + "\n".join(failures),
                parent=self,
            )
        if failures:
            self.editor.set_status(
                f"Exported {count} lump(s); {len(failures)} failed"
            )
        else:
            self.editor.set_status(f"Exported {count} lump(s)")
        self.editor.prefs.update_last_folder(folder)

    def validate_wad(self) -> None:
        warnings = self.wad.validate()
        if not warnings:
            messagebox.showinfo("Validate WAD", "No structural problems found.", parent=self)
            return
        messagebox.showwarning(
            "Validate WAD",
            "Warnings:\n\n" + "\n".join(warnings[:50]),
            parent=self,
        )

    def run_wad(self) -> None:
        if self.wad.path is None:
            messagebox.showerror(
                "Run WAD",
                "Save this WAD to disk before running it.",
                parent=self,
            )
            return
        if self.wad.is_modified:
            answer = messagebox.askyesnocancel(
                "Run WAD",
                "This WAD has unsaved changes.\n\nSave before running?",
                parent=self,
            )
            if answer is None:
                return
            if answer and not self.save():
                return
        try:
            process = launch_game(self.editor.prefs, self.wad)
        except LaunchError as exc:
            messagebox.showerror("Run WAD", str(exc), parent=self)
            return
        self._game_processes.append(process)
        self._schedule_game_reap()
        executable = Path(
            str(self.editor.prefs.get("game_executable", ""))
        ).name
        self.editor.set_status(f"Launched {executable} with {self.wad.name}")

    def _schedule_game_reap(self) -> None:
        if self._game_reap_id is None:
            self._game_reap_id = self.after(1000, self._reap_game_processes)

    def _reap_game_processes(self) -> None:
        self._game_reap_id = None
        if not self.winfo_exists():
            return
        remaining = []
        for process in self._game_processes:
            if process.poll() is None:
                remaining.append(process)
            else:
                temporary = getattr(process, "_temp_wad_path", None)
                if temporary:
                    try:
                        Path(temporary).unlink(missing_ok=True)
                    except OSError:
                        pass
        self._game_processes = remaining
        if self._game_processes:
            self._schedule_game_reap()

    # ------------------------------------------------------------------- saving

    def save(self) -> bool:
        if self.wad.path is None or self.wad.is_iwad:
            return self.save_as()
        return self._save_to(self.wad.path)

    def save_as(self) -> bool:
        if self.wad.path is not None:
            initial = self.wad.path
        else:
            initial = self.editor.prefs.last_folder_path() / "Untitled.wad"
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Save WAD As",
            initialdir=str(initial.parent),
            initialfile=initial.name,
            defaultextension=".wad",
            filetypes=[("Doom WAD files", "*.wad"), ("All files", "*.*")],
        )
        if not path:
            return False
        if self.wad.is_iwad and Path(path) == self.wad.path:
            messagebox.showerror(
                "Save As",
                "IWAD files cannot be overwritten. Choose a different filename.",
                parent=self,
            )
            return False
        return self._save_to(Path(path))

    def _save_to(self, path: Path) -> bool:
        dirty_maps = [
            widget
            for widget in self.editor.tabs_by_id.values()
            if getattr(widget, "wad_tab", None) is self
            and hasattr(widget, "save_map")
            and getattr(widget, "is_modified", False)
        ]
        for map_tab in dirty_maps:
            answer = messagebox.askyesnocancel(
                "Unsaved Map",
                f"Map {map_tab.marker_name} has changes that are not in the WAD.\n\n"
                "Apply the map changes before saving the WAD?",
                parent=self,
            )
            if answer is None:
                return False
            if answer and not map_tab.save_map():  # type: ignore[attr-defined]
                return False
        try:
            self.wad.save(
                path,
                create_backup=bool(self.editor.prefs.get("backup_on_save", True)),
            )
        except WadError as exc:
            messagebox.showerror("Save WAD", str(exc), parent=self)
            return False
        self.editor.prefs.add_recent_file(path)
        self.editor.prefs.update_last_folder(path)
        self.editor.prefs.save()
        self.editor.refresh_tab_title(self)
        self.editor.set_status(f"Saved {path.name}")
        self.refresh()
        return True

    def request_close(self) -> bool:
        if not self.wad.is_modified:
            return True
        answer = messagebox.askyesnocancel(
            "Unsaved WAD",
            f"Save changes to {self.tab_title()} before closing?",
            parent=self,
        )
        if answer is None:
            return False
        if answer:
            return self.save()
        return True

    # ------------------------------------------------------------------ helpers

    def _after_edit(self, message: str, invalidate_resources: bool = True) -> None:
        if invalidate_resources:
            self.editor.resources.invalidate(self.wad)
        self._map_preview_cache.clear()
        self._image_preview_cache.clear()
        self.editor.refresh_tab_title(self)
        self.editor.set_status(message)
        self.editor.prefs.save()

    def resolve_lump_index(self, original: Lump, original_name: str) -> Optional[int]:
        for index, lump in enumerate(self.wad.lumps):
            if lump is original:
                return index
        matches = [
            index
            for index, lump in enumerate(self.wad.lumps)
            if lump.upper_name == original_name.upper()
        ]
        if len(matches) == 1:
            return matches[0]
        return None

    def _on_mousewheel(self, event) -> str:
        if event.num == 4 or getattr(event, "delta", 0) > 0:
            self.tree.yview_scroll(-3, "units")
        elif event.num == 5 or getattr(event, "delta", 0) < 0:
            self.tree.yview_scroll(3, "units")
        return "break"

    def _show_context(self, event) -> None:
        row = self._row_at(event.y)
        if row is not None and row not in self.selected_indices:
            self._set_selection({row}, row)
        self._context_menu.tk_popup(event.x_root, event.y_root)

    def focus_filter(self) -> None:
        self.filter_entry.focus_set()
        self.filter_entry.select_range(0, tk.END)


def _checkerboard(width: int, height: int) -> Image.Image:
    image = Image.new("RGBA", (width, height), (36, 36, 36, 255))
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    cell = max(4, min(width, height) // 8)
    for y in range(0, height, cell):
        for x in range(0, width, cell):
            if (x // cell + y // cell) % 2 == 0:
                draw.rectangle(
                    (x, y, min(width - 1, x + cell - 1), min(height - 1, y + cell - 1)),
                    fill=(52, 52, 52, 255),
                )
    return image
