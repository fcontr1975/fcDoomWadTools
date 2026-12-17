"""Compact texture picker with preview used by map properties."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional, Set

from PIL import Image, ImageDraw, ImageTk

from ...core.gfx.imageio import flat_to_image, patch_to_image
from ..dialogs.texture_chooser import TextureChooserDialog


class TexturePickerWidget(ttk.Frame):
    def __init__(
        self,
        parent,
        editor,
        wad_tab,
        kind: str,
        variable: tk.StringVar,
        preview_size: int = 48,
        on_change: Optional[Callable[[], None]] = None,
        used_texture_provider: Optional[Callable[[str], Set[str]]] = None,
    ) -> None:
        super().__init__(parent)
        self.editor = editor
        self.wad_tab = wad_tab
        self.kind = kind
        self.variable = variable
        self.preview_size = preview_size
        self.on_change = on_change
        self.used_texture_provider = used_texture_provider
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._preview_cache = {}

        self.preview = tk.Label(
            self,
            width=preview_size,
            height=preview_size,
            background="#202020",
            relief=tk.SUNKEN,
            borderwidth=1,
            cursor="hand2",
        )
        self.preview.pack(side=tk.LEFT, padx=(0, 4))
        self.button = ttk.Button(self, textvariable=variable, command=self.choose)
        self.button.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.preview.bind("<ButtonRelease-1>", lambda _event: self.choose())
        self.variable.trace_add("write", self._variable_changed)
        self._update_preview()

    def _variable_changed(self, *_args) -> None:
        if self.winfo_exists():
            self._update_preview()

    def choose(self) -> None:
        dialog = TextureChooserDialog(
            self,
            self.editor,
            self.wad_tab,
            self.kind,
            current=self.variable.get(),
            used_texture_provider=self.used_texture_provider,
        )
        self.wait_window(dialog)
        if dialog.result is not None:
            changed = dialog.result != self.variable.get()
            self.variable.set(dialog.result)
            if changed and self.on_change is not None:
                self.on_change()

    def _update_preview(self) -> None:
        name = self.variable.get().strip()
        key = (name.upper(), self.kind)
        image = self._preview_cache.get(key)
        if image is None:
            image = self._make_preview(name)
            if image is not None:
                self._preview_cache[key] = image
        if image is None:
            self._photo = None
            self.preview.configure(image="", text="")
            return
        self._photo = ImageTk.PhotoImage(image)
        self.preview.configure(image=self._photo, text="")

    def _make_preview(self, name: str) -> Optional[Image.Image]:
        if not name or name == "-":
            image = self._checker(self.preview_size, self.preview_size)
            draw = ImageDraw.Draw(image)
            draw.line(
                (5, self.preview_size - 5, self.preview_size - 5, 5),
                fill=(180, 80, 80, 255),
                width=2,
            )
            return image
        palettes = self.editor.resources.palette_set(self.wad_tab.wad)
        try:
            if self.kind == "flat":
                flat = self.editor.resources.flat_image(self.wad_tab.wad, name)
                if flat is None:
                    return None
                source = flat_to_image(flat, palettes)
            else:
                patch = self.editor.resources.composite_texture(self.wad_tab.wad, name)
                if patch is None:
                    return None
                source = patch_to_image(patch, palettes)
        except Exception:
            return None
        background = self._checker(source.width, source.height)
        background.alpha_composite(source.convert("RGBA"))
        background.thumbnail(
            (self.preview_size, self.preview_size), Image.Resampling.NEAREST
        )
        return background

    def _checker(self, width: int, height: int) -> Image.Image:
        image = Image.new("RGBA", (width, height), (36, 36, 36, 255))
        draw = ImageDraw.Draw(image)
        cell = max(4, min(width, height) // 8)
        for y in range(0, height, cell):
            for x in range(0, width, cell):
                if (x // cell + y // cell) % 2 == 0:
                    draw.rectangle(
                        (
                            x,
                            y,
                            min(width - 1, x + cell - 1),
                            min(height - 1, y + cell - 1),
                        ),
                        fill=(52, 52, 52, 255),
                    )
        return image
