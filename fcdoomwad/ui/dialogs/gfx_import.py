"""SLADE-style graphic import and conversion dialog.

The dialog previews the source artwork and the converted result, and applies
one target format/transparency configuration to a batch of source images.
It is used both for importing files as new WAD entries and for converting
existing Doom patch/flat/image lumps in place.
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from tkinter import colorchooser, messagebox, ttk
from typing import List, Optional, Sequence

from PIL import Image, ImageTk

from ...core.gfx.flat import decode_flat
from ...core.gfx.importing import (
    DITHER_FLOYD,
    DITHER_NEAREST,
    FLAT,
    PATCH,
    TARGET_LABELS,
    TRANSPARENCY_ALPHA,
    TRANSPARENCY_LABELS,
    GfxSource,
    convert_source,
    load_source_image,
)
from ...core.gfx.imageio import flat_to_image, patch_to_image
from ...core.gfx.patch import decode_patch
from ...core.palette import PaletteSet
from ...core.wad import normalized_name
from ...errors import GfxError
from ...prefs import Preferences

PREVIEW_SIZE = 180


@dataclass
class GfxImportItem:
    name: str
    source: GfxSource
    origin: str = ""
    data: Optional[bytes] = None
    error: str = ""


def _checkerboard(width: int, height: int) -> Image.Image:
    image = Image.new("RGB", (width, height), (70, 70, 74))
    pixels = image.load()
    for y in range(height):
        for x in range(width):
            if ((x // 8) + (y // 8)) % 2:
                pixels[x, y] = (94, 94, 98)
    return image


def _decorate(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    background = _checkerboard(rgba.width, rgba.height).convert("RGBA")
    background.alpha_composite(rgba)
    return background


def _preview_image(
    data: bytes, target: str, palettes: PaletteSet, palette_index: int
) -> Image.Image:
    if target == PATCH:
        return patch_to_image(decode_patch(data), palettes, palette_index)
    if target == FLAT:
        return flat_to_image(decode_flat(data), palettes, palette_index)
    source = load_source_image(data, palettes, palette_index)
    return source.to_image()


class GfxImportDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        prefs: Preferences,
        items: Sequence[GfxImportItem],
        palettes: PaletteSet,
        *,
        title: str = "Import Graphic",
        default_target: str = PATCH,
    ) -> None:
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.resizable(False, False)
        self.result: Optional[List[GfxImportItem]] = None
        self.failures: List[str] = []
        self.prefs = prefs
        self.palettes = palettes
        self.items = list(items)
        if not self.items:
            raise GfxError("No source images were supplied")
        self._current = 0
        self._preview_job = None
        self._updating_list = False
        self._source_photo: Optional[ImageTk.PhotoImage] = None
        self._target_photo: Optional[ImageTk.PhotoImage] = None

        frame = ttk.Frame(self, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)

        list_frame = ttk.Frame(frame)
        list_frame.grid(row=0, column=0, rowspan=11, sticky="ns", padx=(0, 10))
        ttk.Label(list_frame, text="Source files", font=("TkDefaultFont", 9, "bold")).pack(
            anchor=tk.W
        )
        self.item_list = tk.Listbox(
            list_frame, width=30, height=20, exportselection=False
        )
        self.item_list.pack(fill=tk.BOTH, expand=True, pady=(4, 0))
        self.item_list.bind("<<ListboxSelect>>", self._on_item_selected)
        for item in self.items:
            self.item_list.insert(
                tk.END, f"{item.name}  [{item.source.format_name}]"
            )

        preview_frame = ttk.Frame(frame)
        preview_frame.grid(row=0, column=1, columnspan=2, sticky="w")
        self.source_canvas = tk.Canvas(
            preview_frame,
            width=PREVIEW_SIZE,
            height=PREVIEW_SIZE,
            background="#202020",
            highlightthickness=1,
            highlightbackground="#505050",
        )
        self.source_canvas.grid(row=0, column=0, padx=(0, 8))
        self.target_canvas = tk.Canvas(
            preview_frame,
            width=PREVIEW_SIZE,
            height=PREVIEW_SIZE,
            background="#202020",
            highlightthickness=1,
            highlightbackground="#505050",
        )
        self.target_canvas.grid(row=0, column=1)
        ttk.Label(preview_frame, text="Source").grid(row=1, column=0, pady=(2, 0))
        ttk.Label(preview_frame, text="Converted").grid(row=1, column=1, pady=(2, 0))

        ttk.Label(frame, text="Target format").grid(
            row=1, column=1, sticky="w", pady=(8, 0)
        )
        self.target_var = tk.StringVar(value=TARGET_LABELS[default_target])
        target_combo = ttk.Combobox(
            frame,
            textvariable=self.target_var,
            values=list(TARGET_LABELS.values()),
            state="readonly",
            width=22,
        )
        target_combo.grid(row=1, column=2, sticky="ew", pady=(8, 0))
        target_combo.bind("<<ComboboxSelected>>", lambda _event: self._update_preview())

        ttk.Label(frame, text="Lump name").grid(row=2, column=1, sticky="w")
        self.name_var = tk.StringVar()
        name_entry = ttk.Entry(frame, textvariable=self.name_var, width=24)
        name_entry.grid(row=2, column=2, sticky="ew", pady=1)

        ttk.Label(frame, text="Palette").grid(row=3, column=1, sticky="w")
        self.palette_var = tk.StringVar(value="0")
        palette_combo = ttk.Combobox(
            frame,
            textvariable=self.palette_var,
            values=[str(index) for index in range(palettes.palette_count())],
            state="readonly",
            width=22,
        )
        palette_combo.grid(row=3, column=2, sticky="ew", pady=1)
        palette_combo.bind("<<ComboboxSelected>>", lambda _event: self._update_preview())

        ttk.Label(frame, text="Dithering").grid(row=4, column=1, sticky="w")
        self.dither_var = tk.StringVar(value=DITHER_NEAREST)
        dither_combo = ttk.Combobox(
            frame,
            textvariable=self.dither_var,
            values=[DITHER_NEAREST, DITHER_FLOYD],
            state="readonly",
            width=22,
        )
        dither_combo.grid(row=4, column=2, sticky="ew", pady=1)
        dither_combo.bind("<<ComboboxSelected>>", lambda _event: self._update_preview())

        ttk.Label(frame, text="Transparency").grid(row=5, column=1, sticky="w")
        self.transparency_var = tk.StringVar(
            value=TRANSPARENCY_LABELS[TRANSPARENCY_ALPHA]
        )
        transparency_combo = ttk.Combobox(
            frame,
            textvariable=self.transparency_var,
            values=list(TRANSPARENCY_LABELS.values()),
            state="readonly",
            width=22,
        )
        transparency_combo.grid(row=5, column=2, sticky="ew", pady=1)
        transparency_combo.bind(
            "<<ComboboxSelected>>", lambda _event: self._update_preview()
        )

        ttk.Label(frame, text="Alpha threshold").grid(row=6, column=1, sticky="w")
        self.alpha_var = tk.StringVar(value="128")
        alpha_entry = ttk.Entry(frame, textvariable=self.alpha_var, width=24)
        alpha_entry.grid(row=6, column=2, sticky="ew", pady=1)
        alpha_entry.bind("<KeyRelease>", lambda _event: self._schedule_preview())

        ttk.Label(frame, text="Colour key").grid(row=7, column=1, sticky="w")
        key_frame = ttk.Frame(frame)
        key_frame.grid(row=7, column=2, sticky="ew", pady=1)
        self.colour_key = (0, 255, 0)
        self.colour_key_button = tk.Button(
            key_frame,
            width=4,
            background="#00ff00",
            command=self._choose_colour_key,
            relief=tk.GROOVE,
        )
        self.colour_key_button.pack(side=tk.LEFT)
        self.colour_key_label = ttk.Label(key_frame, text="#00ff00")
        self.colour_key_label.pack(side=tk.LEFT, padx=(6, 0))

        ttk.Label(frame, text="Patch offsets X / Y").grid(row=8, column=1, sticky="w")
        offsets = ttk.Frame(frame)
        offsets.grid(row=8, column=2, sticky="ew", pady=1)
        self.offset_x_var = tk.StringVar(value="0")
        self.offset_y_var = tk.StringVar(value="0")
        offset_x_entry = ttk.Entry(offsets, textvariable=self.offset_x_var, width=8)
        offset_x_entry.pack(side=tk.LEFT, padx=(0, 4))
        offset_y_entry = ttk.Entry(offsets, textvariable=self.offset_y_var, width=8)
        offset_y_entry.pack(side=tk.LEFT)
        offset_x_entry.bind("<KeyRelease>", lambda _event: self._schedule_preview())
        offset_y_entry.bind("<KeyRelease>", lambda _event: self._schedule_preview())

        ttk.Label(frame, text="Flat size W / H").grid(row=9, column=1, sticky="w")
        size = ttk.Frame(frame)
        size.grid(row=9, column=2, sticky="ew", pady=1)
        self.size_w_var = tk.StringVar(value="64")
        self.size_h_var = tk.StringVar(value="64")
        size_w_entry = ttk.Entry(size, textvariable=self.size_w_var, width=8)
        size_w_entry.pack(side=tk.LEFT, padx=(0, 4))
        size_h_entry = ttk.Entry(size, textvariable=self.size_h_var, width=8)
        size_h_entry.pack(side=tk.LEFT)
        size_w_entry.bind("<KeyRelease>", lambda _event: self._schedule_preview())
        size_h_entry.bind("<KeyRelease>", lambda _event: self._schedule_preview())

        ttk.Label(
            frame,
            text=(
                "Patches keep transparency and offsets. Flats are opaque and "
                "resized. PNG targets write palette/transparency and grAb offsets."
            ),
            foreground="#606060",
            wraplength=380,
        ).grid(row=10, column=1, columnspan=2, sticky="w", pady=(6, 0))

        buttons = ttk.Frame(frame)
        buttons.grid(row=11, column=0, columnspan=3, sticky="e", pady=(10, 0))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Convert", command=self._accept).pack(
            side=tk.RIGHT, padx=(0, 6)
        )

        self.item_list.selection_set(0)
        self._load_item(0)
        self.grab_set()
        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Return>", lambda _event: self._accept())

    def destroy(self) -> None:
        if self._preview_job is not None:
            try:
                self.after_cancel(self._preview_job)
            except tk.TclError:
                pass
            self._preview_job = None
        super().destroy()

    # ------------------------------------------------------------------ helpers

    def _target(self) -> str:
        label = self.target_var.get()
        for key, value in TARGET_LABELS.items():
            if value == label:
                return key
        return PATCH

    def _transparency(self) -> str:
        label = self.transparency_var.get()
        for key, value in TRANSPARENCY_LABELS.items():
            if value == label:
                return key
        return TRANSPARENCY_ALPHA

    def _palette_index(self) -> int:
        try:
            return max(0, int(self.palette_var.get()))
        except ValueError:
            return 0

    def _ints(self, *values: str) -> List[int]:
        result = []
        for value in values:
            try:
                result.append(int(value, 0))
            except ValueError as exc:
                raise GfxError("Numeric fields must contain integers") from exc
        return result

    def _commit_current_name(self) -> None:
        if not (0 <= self._current < len(self.items)):
            return
        item = self.items[self._current]
        item.name = normalized_name(self.name_var.get().strip())
        self._updating_list = True
        try:
            selection = self.item_list.curselection()
            self.item_list.delete(self._current)
            self.item_list.insert(
                self._current, f"{item.name}  [{item.source.format_name}]"
            )
            if selection:
                self.item_list.selection_set(selection[0])
        finally:
            self._updating_list = False

    def _on_item_selected(self, _event=None) -> None:
        if self._updating_list:
            return
        selection = self.item_list.curselection()
        if not selection:
            return
        index = int(selection[0])
        if index != self._current:
            self._commit_current_name()
            self._load_item(index)

    def _load_item(self, index: int) -> None:
        if not (0 <= index < len(self.items)):
            return
        self._current = index
        item = self.items[index]
        self.name_var.set(item.name)
        self.offset_x_var.set(str(item.source.offset_x))
        self.offset_y_var.set(str(item.source.offset_y))
        if self._target() == FLAT:
            self.size_w_var.set(str(item.source.width))
            self.size_h_var.set(str(item.source.height))
        self._update_preview()

    def _choose_colour_key(self) -> None:
        rgb, hex_value = colorchooser.askcolor(
            color="#%02x%02x%02x" % self.colour_key,
            parent=self,
            title="Transparent colour key",
        )
        if rgb is None:
            return
        self.colour_key = (int(rgb[0]), int(rgb[1]), int(rgb[2]))
        self.colour_key_button.configure(
            background="#%02x%02x%02x" % self.colour_key
        )
        self.colour_key_label.configure(text=hex_value or "")
        self._update_preview()

    def _schedule_preview(self) -> None:
        if self._preview_job is not None:
            try:
                self.after_cancel(self._preview_job)
            except tk.TclError:
                pass
        self._preview_job = self.after(180, self._update_preview)

    def _draw_preview(
        self, canvas: tk.Canvas, image: Optional[Image.Image], name: str
    ) -> None:
        canvas.delete("all")
        if image is None:
            return
        preview = image.copy()
        preview.thumbnail((PREVIEW_SIZE - 4, PREVIEW_SIZE - 4), Image.Resampling.NEAREST)
        preview = _decorate(preview)
        photo = ImageTk.PhotoImage(preview)
        if canvas is self.source_canvas:
            self._source_photo = photo
        else:
            self._target_photo = photo
        canvas.create_image(
            PREVIEW_SIZE // 2, PREVIEW_SIZE // 2, image=photo, anchor=tk.CENTER
        )
        canvas.create_text(
            4,
            PREVIEW_SIZE - 4,
            anchor=tk.SW,
            text=name,
            fill="#d0d0d0",
        )

    def _update_preview(self) -> None:
        self._preview_job = None
        if not self.winfo_exists() or not self.items:
            return
        item = self.items[self._current]
        self._draw_preview(
            self.source_canvas,
            item.source.to_image(),
            f"{item.source.width}x{item.source.height}",
        )
        try:
            data = self._convert_item(item)
        except Exception as exc:
            self.target_canvas.delete("all")
            self.target_canvas.create_text(
                8,
                8,
                anchor=tk.NW,
                width=PREVIEW_SIZE - 16,
                text=str(exc),
                fill="#ffb0b0",
            )
            return
        try:
            image = _preview_image(
                data, self._target(), self.palettes, self._palette_index()
            )
            self._draw_preview(
                self.target_canvas,
                image,
                f"{image.width}x{image.height} · {len(data)} bytes",
            )
        except Exception as exc:
            self.target_canvas.delete("all")
            self.target_canvas.create_text(
                8,
                8,
                anchor=tk.NW,
                width=PREVIEW_SIZE - 16,
                text=f"Converted, preview unavailable: {exc}",
                fill="#ffd080",
            )

    def _convert_options(self) -> dict:
        offset_x, offset_y = self._ints(
            self.offset_x_var.get(), self.offset_y_var.get()
        )
        alpha = self._ints(self.alpha_var.get())[0]
        if not (0 <= alpha <= 255):
            raise GfxError("Alpha threshold must be between 0 and 255")
        width, height = self._ints(self.size_w_var.get(), self.size_h_var.get())
        if width <= 0 or height <= 0:
            raise GfxError("Flat dimensions must be positive")
        return {
            "palette_index": self._palette_index(),
            "transparency": self._transparency(),
            "alpha_threshold": alpha,
            "colour_key": self.colour_key,
            "dither": self.dither_var.get(),
            "offsets": (offset_x, offset_y),
            "flat_size": (width, height),
        }

    def _source_for_preview(self, source: GfxSource) -> GfxSource:
        pixel_count = source.width * source.height
        if pixel_count <= 1_000_000:
            return source
        scale = (1_000_000 / pixel_count) ** 0.5
        width = max(1, int(source.width * scale))
        height = max(1, int(source.height * scale))
        image = source.to_image().resize(
            (width, height), Image.Resampling.NEAREST
        )
        return GfxSource(
            width=width,
            height=height,
            rgba=image.tobytes(),
            offset_x=source.offset_x,
            offset_y=source.offset_y,
            kind=source.kind,
            format_name=source.format_name,
        )

    def _convert_item(self, item: GfxImportItem) -> bytes:
        return convert_source(
            self._source_for_preview(item.source),
            self._target(),
            self.palettes,
            **self._convert_options(),
        )

    # ------------------------------------------------------------------- result

    def _accept(self) -> None:
        self._commit_current_name()
        for item in self.items:
            if not item.name:
                messagebox.showerror(
                    "Import Graphic",
                    f"Enter a lump name for {item.origin or 'each source'}",
                    parent=self,
                )
                return
        try:
            options = self._convert_options()
        except GfxError as exc:
            messagebox.showerror("Import Graphic", str(exc), parent=self)
            return
        failures: List[str] = []
        succeeded: List[GfxImportItem] = []
        for item in self.items:
            try:
                item.data = convert_source(
                    item.source,
                    self._target(),
                    self.palettes,
                    **options,
                )
                item.error = ""
                succeeded.append(item)
            except Exception as exc:
                item.error = str(exc)
                failures.append(f"{item.name}: {exc}")
        if not succeeded:
            messagebox.showerror(
                "Import Graphic",
                "No graphics could be converted:\n\n" + "\n".join(failures[:20]),
                parent=self,
            )
            return
        self.failures = failures
        self.result = succeeded
        self.destroy()
