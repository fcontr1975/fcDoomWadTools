"""Dialog for converting a normal image into a Doom patch or flat."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Optional

from PIL import Image, ImageTk

from ...core.palette import PaletteSet
from ...prefs import Preferences


class GfxImportDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        prefs: Preferences,
        image: Image.Image,
        palettes: PaletteSet,
        suggested_name: str,
    ) -> None:
        super().__init__(parent)
        self.title("Import Doom Graphic")
        self.transient(parent)
        self.resizable(False, False)
        self.result: Optional[dict] = None
        self.prefs = prefs
        self.palettes = palettes
        self._preview_photo: Optional[ImageTk.PhotoImage] = None

        frame = ttk.Frame(self, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)

        preview = image.copy()
        preview.thumbnail((160, 160), Image.Resampling.NEAREST)
        self._preview_photo = ImageTk.PhotoImage(preview)
        ttk.Label(frame, image=self._preview_photo).grid(
            row=0, column=0, rowspan=8, padx=(0, 12), sticky="n"
        )
        ttk.Label(
            frame, text=f"{image.width}x{image.height} source image"
        ).grid(row=8, column=0, pady=(4, 0))

        self.kind_var = tk.StringVar(value="Patch")
        kind_frame = ttk.LabelFrame(frame, text="Target", padding=4)
        kind_frame.grid(row=0, column=1, sticky="ew", pady=(0, 6))
        ttk.Radiobutton(
            kind_frame, text="Patch / sprite", value="Patch", variable=self.kind_var
        ).pack(side=tk.LEFT)
        ttk.Radiobutton(
            kind_frame, text="Flat", value="Flat", variable=self.kind_var
        ).pack(side=tk.LEFT, padx=(8, 0))

        ttk.Label(frame, text="Lump name").grid(row=1, column=1, sticky="w")
        self.name_var = tk.StringVar(value=suggested_name[:8].upper())
        ttk.Entry(frame, textvariable=self.name_var, width=18).grid(
            row=1, column=2, sticky="ew", pady=1
        )

        ttk.Label(frame, text="Palette").grid(row=2, column=1, sticky="w")
        self.palette_var = tk.StringVar(value="0")
        ttk.Combobox(
            frame,
            textvariable=self.palette_var,
            values=[str(index) for index in range(palettes.palette_count())],
            state="readonly",
            width=16,
        ).grid(row=2, column=2, sticky="ew", pady=1)

        ttk.Label(frame, text="Dithering").grid(row=3, column=1, sticky="w")
        self.dither_var = tk.StringVar(value="nearest")
        ttk.Combobox(
            frame,
            textvariable=self.dither_var,
            values=["nearest", "floyd"],
            state="readonly",
            width=16,
        ).grid(row=3, column=2, sticky="ew", pady=1)

        ttk.Label(frame, text="Alpha threshold").grid(row=4, column=1, sticky="w")
        self.alpha_var = tk.StringVar(value="128")
        ttk.Entry(frame, textvariable=self.alpha_var, width=18).grid(
            row=4, column=2, sticky="ew", pady=1
        )

        ttk.Label(frame, text="Patch offset X / Y").grid(row=5, column=1, sticky="w")
        offsets = ttk.Frame(frame)
        offsets.grid(row=5, column=2, sticky="ew", pady=1)
        self.offset_x_var = tk.StringVar(value="0")
        self.offset_y_var = tk.StringVar(value="0")
        ttk.Entry(offsets, textvariable=self.offset_x_var, width=7).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Entry(offsets, textvariable=self.offset_y_var, width=7).pack(side=tk.LEFT)

        ttk.Label(frame, text="Flat size W x H").grid(row=6, column=1, sticky="w")
        size = ttk.Frame(frame)
        size.grid(row=6, column=2, sticky="ew", pady=1)
        self.size_w_var = tk.StringVar(value="64")
        self.size_h_var = tk.StringVar(value="64")
        ttk.Entry(size, textvariable=self.size_w_var, width=7).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Entry(size, textvariable=self.size_h_var, width=7).pack(side=tk.LEFT)

        ttk.Label(
            frame,
            text="Patches use alpha and offsets. Flats are opaque and resized.",
            foreground="#606060",
        ).grid(row=7, column=1, columnspan=2, sticky="w", pady=(6, 0))

        buttons = ttk.Frame(frame)
        buttons.grid(row=9, column=0, columnspan=3, sticky="e", pady=(10, 0))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Import", command=self._accept).pack(
            side=tk.RIGHT, padx=(0, 6)
        )
        self.grab_set()
        self.bind("<Return>", lambda _event: self._accept())
        self.bind("<Escape>", lambda _event: self.destroy())

    def _accept(self) -> None:
        name = self.name_var.get().strip().upper()[:8]
        if not name:
            messagebox.showerror("Import Graphic", "Enter a lump name", parent=self)
            return
        try:
            palette_index = int(self.palette_var.get())
            alpha = int(self.alpha_var.get(), 0)
            offset_x = int(self.offset_x_var.get(), 0)
            offset_y = int(self.offset_y_var.get(), 0)
            size_w = int(self.size_w_var.get(), 0)
            size_h = int(self.size_h_var.get(), 0)
        except ValueError:
            messagebox.showerror(
                "Import Graphic", "Numeric fields must contain integers", parent=self
            )
            return
        if not (0 <= alpha <= 255):
            messagebox.showerror(
                "Import Graphic", "Alpha threshold must be between 0 and 255", parent=self
            )
            return
        if self.kind_var.get() == "Flat" and (size_w <= 0 or size_h <= 0):
            messagebox.showerror(
                "Import Graphic", "Flat dimensions must be positive", parent=self
            )
            return
        self.result = {
            "kind": self.kind_var.get(),
            "name": name,
            "palette_index": palette_index,
            "dither": self.dither_var.get(),
            "alpha_threshold": alpha,
            "offsets": (offset_x, offset_y),
            "size": (size_w, size_h),
        }
        self.destroy()
