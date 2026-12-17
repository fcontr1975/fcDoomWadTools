"""Thumbnail browser for textures, flats, sprites and patches."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import List, Optional, Tuple

from PIL import Image, ImageTk

from ..core.gfx.imageio import flat_to_image, patch_to_image
from ..resources import ResourceManager
from .viewers import ViewerTab

CHECKER_LIGHT = (52, 52, 52, 255)
CHECKER_DARK = (36, 36, 36, 255)


class BrowserTab(ViewerTab):
    def __init__(self, parent, editor, wad_tab, title: str = "Textures") -> None:
        super().__init__(parent, editor, wad_tab, f"{title} - {wad_tab.wad.name}")
        self.category = "Textures"
        self.thumb_size = 96
        self._after_id: Optional[str] = None
        self._pending: List[Tuple[str, tk.Label]] = []
        self._photos: List[ImageTk.PhotoImage] = []
        self._tiles: List[tk.Widget] = []
        self._columns = 1

        toolbar = ttk.Frame(self)
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=4, pady=3)
        ttk.Label(toolbar, text="Category:").pack(side=tk.LEFT)
        self.category_var = tk.StringVar(value=self.category)
        self.category_combo = ttk.Combobox(
            toolbar,
            textvariable=self.category_var,
            values=["Textures", "Flats", "Sprites", "Patches"],
            width=12,
            state="readonly",
        )
        self.category_combo.pack(side=tk.LEFT, padx=(2, 8))
        self.category_combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh())
        ttk.Label(toolbar, text="Filter:").pack(side=tk.LEFT)
        self.filter_var = tk.StringVar()
        entry = ttk.Entry(toolbar, textvariable=self.filter_var, width=24)
        entry.pack(side=tk.LEFT, padx=(2, 8))
        entry.bind("<KeyRelease>", lambda _event: self.refresh())
        self.count_label = ttk.Label(toolbar, text="")
        self.count_label.pack(side=tk.RIGHT)

        body = ttk.Frame(self)
        body.pack(fill=tk.BOTH, expand=True)
        self.canvas = tk.Canvas(body, background="#282828", highlightthickness=0)
        vbar = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=vbar.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vbar.grid(row=0, column=1, sticky="ns")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.inner = tk.Frame(self.canvas, background="#282828")
        self.inner_id = self.canvas.create_window(0, 0, anchor=tk.NW, window=self.inner)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", self._on_wheel)
        self.canvas.bind("<Button-5>", self._on_wheel)
        self.refresh()

    def _names(self) -> List[str]:
        category = self.category
        resources: ResourceManager = self.editor.resources
        if category == "Textures":
            return resources.texture_names(self.wad_tab.wad)
        if category == "Flats":
            return resources.flat_names(self.wad_tab.wad)
        if category == "Sprites":
            return resources.sprite_names(self.wad_tab.wad)
        return resources.patch_names(self.wad_tab.wad)

    def refresh(self) -> None:
        self._cancel_pending()
        self.category = self.category_var.get()
        for tile in self._tiles:
            tile.destroy()
        self._tiles.clear()
        self._photos.clear()
        self._pending.clear()
        needle = self.filter_var.get().strip().upper()
        names = [name for name in self._names() if not needle or needle in name.upper()]
        self.count_label.configure(text=f"{len(names)} items")
        for name in names:
            tile = tk.Frame(self.inner, background="#303030", padx=4, pady=4)
            image_label = tk.Label(
                tile,
                text="...",
                width=12,
                height=6,
                background="#202020",
                foreground="#909090",
            )
            image_label.pack()
            text_label = tk.Label(
                tile,
                text=name,
                background="#303030",
                foreground="#e0e0e0",
                font=("TkDefaultFont", 8),
            )
            text_label.pack()
            for widget in (tile, image_label, text_label):
                widget.bind("<Double-Button-1>", lambda _event, n=name: self._open(n))
            self._tiles.append(tile)
            self._pending.append((name, image_label))
        self._arrange()
        self._schedule_batch()

    def _arrange(self) -> None:
        width = max(1, self.canvas.winfo_width())
        columns = max(1, width // (self.thumb_size + 24))
        self._columns = columns
        for index, tile in enumerate(self._tiles):
            tile.grid(row=index // columns, column=index % columns, padx=4, pady=4)
        self.inner.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_resize(self, event) -> None:
        columns = max(1, event.width // (self.thumb_size + 24))
        if columns != self._columns:
            self._arrange()
        self.canvas.itemconfigure(self.inner_id, width=event.width)

    def _schedule_batch(self) -> None:
        if self._pending:
            self._after_id = self.after(1, self._process_batch)

    def _cancel_pending(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _process_batch(self) -> None:
        self._after_id = None
        for _ in range(6):
            if not self._pending:
                break
            name, label = self._pending.pop(0)
            if not label.winfo_exists():
                continue
            try:
                photo = self._make_thumbnail(name)
            except Exception:
                photo = None
            if photo is not None:
                label.configure(image=photo, text="", width=self.thumb_size, height=self.thumb_size)
                label.image = photo  # type: ignore[attr-defined]
                self._photos.append(photo)
            else:
                label.configure(text="missing", width=12, height=6)
        if self._pending:
            self._schedule_batch()
        else:
            self.inner.update_idletasks()
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _make_thumbnail(self, name: str) -> Optional[ImageTk.PhotoImage]:
        if self.editor.thumbnail_cache is None:
            return self._build_thumbnail(name)
        return self.editor.thumbnail_cache.get(
            self.wad_tab.wad,
            self.category,
            name,
            self.thumb_size,
            lambda: self._build_thumbnail(name),
        )

    def _build_thumbnail(self, name: str) -> Optional[ImageTk.PhotoImage]:
        resources: ResourceManager = self.editor.resources
        wad = self.wad_tab.wad
        palettes = resources.palette_set(wad)
        if self.category == "Textures":
            patch = resources.composite_texture(wad, name)
            if patch is None:
                return None
            image = patch_to_image(patch, palettes)
        elif self.category == "Flats":
            flat = resources.flat_image(wad, name)
            if flat is None:
                return None
            image = flat_to_image(flat, palettes)
        else:
            patch = resources.patch_image(wad, name)
            if patch is None:
                return None
            image = patch_to_image(patch, palettes)
        background = self._checker(image.width, image.height)
        background.alpha_composite(image)
        background.thumbnail((self.thumb_size, self.thumb_size), Image.Resampling.NEAREST)
        return ImageTk.PhotoImage(background)

    def _checker(self, width: int, height: int) -> Image.Image:
        image = Image.new("RGBA", (width, height), CHECKER_DARK)
        from PIL import ImageDraw

        draw = ImageDraw.Draw(image)
        cell = max(4, min(width, height) // 8)
        for y in range(0, height, cell):
            for x in range(0, width, cell):
                if (x // cell + y // cell) % 2 == 0:
                    draw.rectangle(
                        (x, y, min(width - 1, x + cell - 1), min(height - 1, y + cell - 1)),
                        fill=CHECKER_LIGHT,
                    )
        return image

    def _open(self, name: str) -> None:
        self.editor.open_resource(self.wad_tab, name, self.category)

    def _on_wheel(self, event) -> str:
        if event.num == 4 or getattr(event, "delta", 0) > 0:
            self.canvas.yview_scroll(-3, "units")
        elif event.num == 5 or getattr(event, "delta", 0) < 0:
            self.canvas.yview_scroll(3, "units")
        return "break"

    def destroy(self) -> None:
        self._cancel_pending()
        super().destroy()
