"""Visual wall-texture / flat chooser dialog."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, List, Optional, Set, Tuple

from PIL import Image, ImageDraw, ImageTk

from ...core.gfx.imageio import flat_to_image, patch_to_image
from ..browser_tab import CHECKER_DARK, CHECKER_LIGHT


class TextureChooserDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        editor,
        wad_tab,
        kind: str,
        current: str = "",
        used_texture_provider: Optional[Callable[[str], Set[str]]] = None,
    ) -> None:
        super().__init__(parent)
        self.editor = editor
        self.wad_tab = wad_tab
        self.kind = kind
        self.used_texture_provider = used_texture_provider
        self.result: Optional[str] = None
        self.title("Choose Flat" if kind == "flat" else "Choose Wall Texture")
        self.transient(parent)
        self.geometry("720x520")
        self.minsize(520, 360)
        self._after_id: Optional[str] = None
        self._pending: List[Tuple[str, tk.Label]] = []
        self._photos: List[ImageTk.PhotoImage] = []
        self._tiles: List[Tuple[str, tk.Frame, tk.Label, tk.Label]] = []
        self._columns = 1
        self._selected = (current or "").upper()
        self._thumb_size = 64

        header = ttk.Frame(self, padding=(8, 6))
        header.pack(side=tk.TOP, fill=tk.X)
        ttk.Label(
            header,
            text="Wall textures" if kind == "wall" else "Flats",
            font=("TkDefaultFont", 11, "bold"),
        ).pack(side=tk.LEFT)
        ttk.Label(header, text="Filter:").pack(side=tk.LEFT, padx=(16, 4))
        self.filter_var = tk.StringVar()
        filter_entry = ttk.Entry(header, textvariable=self.filter_var, width=24)
        filter_entry.pack(side=tk.LEFT)
        filter_entry.bind("<KeyRelease>", lambda _event: self.refresh())
        self.used_first_var = tk.BooleanVar(
            value=bool(editor.prefs.get("texture_chooser_used_first", False))
        )
        ttk.Checkbutton(
            header,
            text="Place used textures first",
            variable=self.used_first_var,
            command=self._used_first_changed,
        ).pack(side=tk.LEFT, padx=(10, 0))
        self.count_label = ttk.Label(header, text="")
        self.count_label.pack(side=tk.RIGHT)

        body = ttk.Frame(self)
        body.pack(fill=tk.BOTH, expand=True, padx=8)
        self.canvas = tk.Canvas(body, background="#282828", highlightthickness=0)
        scroll = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.inner = tk.Frame(self.canvas, background="#282828")
        self.inner_id = self.canvas.create_window(0, 0, anchor=tk.NW, window=self.inner)
        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", self._on_wheel)
        self.canvas.bind("<Button-5>", self._on_wheel)

        buttons = ttk.Frame(self, padding=8)
        buttons.pack(side=tk.BOTTOM, fill=tk.X)
        self.selection_label = ttk.Label(buttons, text="")
        self.selection_label.pack(side=tk.LEFT)
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="OK", command=self._accept).pack(
            side=tk.RIGHT, padx=(0, 6)
        )

        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Return>", lambda _event: self._accept())
        self.refresh()
        self.update_idletasks()
        try:
            self.grab_set()
        except tk.TclError:
            self.after(50, self._grab)

    def _used_first_changed(self) -> None:
        self.editor.prefs.set(
            "texture_chooser_used_first", self.used_first_var.get()
        )
        self.editor.prefs.save()
        self.refresh()

    def _grab(self) -> None:
        if not self.winfo_exists():
            return
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _names(self) -> List[str]:
        if self.kind == "flat":
            names = self.editor.resources.flat_names(self.wad_tab.wad)
        else:
            names = self.editor.resources.texture_names(self.wad_tab.wad)
        return ["-"] + names

    def refresh(self) -> None:
        self._cancel_pending()
        for _name, frame, _image_label, _text_label in self._tiles:
            frame.destroy()
        self._tiles.clear()
        self._photos.clear()
        self._pending.clear()
        needle = self.filter_var.get().strip().upper()
        names = [
            name for name in self._names() if not needle or needle in name.upper()
        ]
        used_names: Set[str] = set()
        if self.used_texture_provider is not None:
            try:
                used_names = {
                    name.upper()
                    for name in self.used_texture_provider(self.kind)
                }
            except Exception:
                used_names = set()
        if self.used_first_var.get():
            names.sort(
                key=lambda name: (
                    0
                    if name == "-"
                    else 1
                    if name.upper() in used_names
                    else 2,
                    name.upper(),
                )
            )
        self.count_label.configure(text=f"{len(names)} items")
        for name in names:
            frame = tk.Frame(self.inner, background="#303030", padx=3, pady=3)
            image_label = tk.Label(
                frame,
                text="...",
                width=8,
                height=4,
                background="#202020",
                foreground="#909090",
            )
            image_label.pack()
            text_label = tk.Label(
                frame,
                text=name,
                background="#303030",
                foreground="#e0e0e0",
                font=("TkDefaultFont", 8),
            )
            text_label.pack()
            for widget in (frame, image_label, text_label):
                widget.bind("<Button-1>", lambda _event, n=name: self._select(n))
                widget.bind("<Double-Button-1>", lambda _event, n=name: self._choose(n))
            if name.upper() == self._selected:
                self._highlight(frame, text_label, True)
            self._tiles.append((name, frame, image_label, text_label))
            self._pending.append((name, image_label))
        self._arrange()
        self._schedule_batch()

    def _arrange(self) -> None:
        width = max(1, self.canvas.winfo_width())
        columns = max(1, width // (self._thumb_size + 26))
        self._columns = columns
        for index, (_name, frame, _image_label, _text_label) in enumerate(self._tiles):
            frame.grid(row=index // columns, column=index % columns, padx=3, pady=3)
        self.inner.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_configure(self, event) -> None:
        columns = max(1, event.width // (self._thumb_size + 26))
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
        for _ in range(32):
            if not self._pending:
                break
            name, label = self._pending.pop(0)
            if not label.winfo_exists():
                continue
            photo = self._thumbnail(name)
            if photo is not None:
                label.configure(
                    image=photo, text="", width=self._thumb_size, height=self._thumb_size
                )
                label.image = photo  # type: ignore[attr-defined]
                self._photos.append(photo)
            else:
                label.configure(text="missing", width=8, height=4)
        if self._pending:
            self._schedule_batch()
        else:
            self.inner.update_idletasks()
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _thumbnail(self, name: str) -> Optional[ImageTk.PhotoImage]:
        return self.editor.thumbnail_cache.get(
            self.wad_tab.wad,
            self.kind,
            name,
            self._thumb_size,
            lambda: self._make_thumbnail(name),
        )

    def _make_thumbnail(self, name: str) -> Optional[ImageTk.PhotoImage]:
        if name == "-":
            image = self._checker(self._thumb_size, self._thumb_size)
            draw = ImageDraw.Draw(image)
            draw.line(
                (
                    5,
                    self._thumb_size - 5,
                    self._thumb_size - 5,
                    5,
                ),
                fill=(180, 80, 80, 255),
                width=2,
            )
            return ImageTk.PhotoImage(image)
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
            (self._thumb_size, self._thumb_size), Image.Resampling.NEAREST
        )
        return ImageTk.PhotoImage(background)

    def _checker(self, width: int, height: int) -> Image.Image:
        image = Image.new("RGBA", (width, height), CHECKER_DARK)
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
                        fill=CHECKER_LIGHT,
                    )
        return image

    def _highlight(self, frame: tk.Frame, text_label: tk.Label, active: bool) -> None:
        color = "#305090" if active else "#303030"
        frame.configure(background=color)
        text_label.configure(background=color)

    def _select(self, name: str) -> None:
        self._selected = name.upper()
        for tile_name, frame, _image_label, text_label in self._tiles:
            self._highlight(frame, text_label, tile_name.upper() == self._selected)
        self.selection_label.configure(text=f"Selected: {name}")

    def _choose(self, name: str) -> None:
        self.result = name
        self.destroy()

    def _accept(self) -> None:
        if self._selected and (self._selected == "-" or self._tiles):
            self.result = self._selected
            self.destroy()

    def _on_wheel(self, event) -> str:
        if event.num == 4 or getattr(event, "delta", 0) > 0:
            self.canvas.yview_scroll(-3, "units")
        elif event.num == 5 or getattr(event, "delta", 0) < 0:
            self.canvas.yview_scroll(3, "units")
        return "break"

    def destroy(self) -> None:
        self._cancel_pending()
        super().destroy()
