"""Viewer and editor tabs: images, text, palettes, hex data and map summaries."""

from __future__ import annotations

import codecs
import struct
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk
from typing import Callable, List, Optional

from PIL import Image, ImageTk

from ..external_edit import ExternalEditSession
from ..safe_fs import save_image_preserving, write_bytes_preserving
from ..core.palette import PaletteSet
from ..core.palette_io import (
    load_palette_file,
    palette_to_csv,
    palette_to_gimp,
    palette_to_image_png,
    palette_to_jasc,
)
from ..core.wad import Lump, WadFile
from ..errors import GfxError


class ViewerTab(tk.Frame):
    def __init__(self, parent, editor, wad_tab, title: str) -> None:
        super().__init__(parent)
        self.editor = editor
        self.wad_tab = wad_tab
        self._title = title

    def tab_title(self) -> str:
        return self._title

    @property
    def is_modified(self) -> bool:
        return False

    def request_close(self) -> bool:
        return True


class ImageViewerTab(ViewerTab):
    def __init__(
        self,
        parent,
        editor,
        wad_tab,
        title: str,
        image_provider: Callable[[int], Image.Image],
        palettes: PaletteSet,
        metadata: str,
    ) -> None:
        super().__init__(parent, editor, wad_tab, title)
        self.palettes = palettes
        self.image_provider = image_provider
        self.metadata = metadata
        self.palette_index = 0
        self.zoom = 1.0
        self.tiled = True
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._pan_start: Optional[tuple[int, int]] = None
        self._pan_scroll: Optional[tuple[float, float]] = None

        toolbar = ttk.Frame(self)
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=4, pady=3)
        ttk.Label(toolbar, text=metadata).pack(side=tk.LEFT)
        ttk.Button(toolbar, text="Fit", command=self.fit_to_window).pack(
            side=tk.RIGHT, padx=2
        )
        ttk.Button(toolbar, text="Export PNG", command=self.export_png).pack(
            side=tk.RIGHT, padx=2
        )
        self.tiled_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            toolbar,
            text="Tile",
            variable=self.tiled_var,
            command=self._toggle_tiled,
        ).pack(side=tk.RIGHT, padx=6)
        ttk.Button(toolbar, text="+", width=3, command=self.zoom_in).pack(
            side=tk.RIGHT, padx=1
        )
        ttk.Button(toolbar, text="-", width=3, command=self.zoom_out).pack(
            side=tk.RIGHT, padx=1
        )
        self.zoom_label = ttk.Label(toolbar, text="100%")
        self.zoom_label.pack(side=tk.RIGHT, padx=4)
        if palettes.palette_count() > 1:
            ttk.Label(toolbar, text="Palette:").pack(side=tk.RIGHT, padx=(8, 2))
            self.palette_var = tk.StringVar(value="0")
            combo = ttk.Combobox(
                toolbar,
                textvariable=self.palette_var,
                values=[str(index) for index in range(palettes.palette_count())],
                width=4,
                state="readonly",
            )
            combo.pack(side=tk.RIGHT)
            combo.bind("<<ComboboxSelected>>", self._palette_changed)
        else:
            self.palette_var = None

        body = ttk.Frame(self)
        body.pack(fill=tk.BOTH, expand=True)
        self.canvas = tk.Canvas(body, background="#202020", highlightthickness=0)
        hbar = ttk.Scrollbar(body, orient=tk.HORIZONTAL, command=self.canvas.xview)
        vbar = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=hbar.set, yscrollcommand=vbar.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vbar.grid(row=0, column=1, sticky="ns")
        hbar.grid(row=1, column=0, sticky="ew")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)

        self.canvas.bind("<ButtonPress-1>", self._pan_begin)
        self.canvas.bind("<B1-Motion>", self._pan_move)
        self.canvas.bind("<ButtonRelease-1>", self._pan_end)
        self.canvas.bind("<Control-MouseWheel>", self._wheel_zoom)
        self.canvas.bind("<Control-Button-4>", self._wheel_zoom_linux)
        self.canvas.bind("<Control-Button-5>", self._wheel_zoom_linux)
        self.canvas.bind("<Configure>", self._on_resize)
        self.after_idle(self.render)

    def _set_image(self, image: Image.Image) -> None:
        self.image = image

    def _current_image(self) -> Image.Image:
        return self.image_provider(self.palette_index)

    def render(self) -> None:
        try:
            image = self._current_image()
        except Exception as exc:
            messagebox.showerror("Image", str(exc), parent=self)
            return
        width, height = image.size
        zoom = max(0.05, min(16.0, self.zoom))
        scaled_w = max(1, int(width * zoom))
        scaled_h = max(1, int(height * zoom))
        if scaled_w * scaled_h > 16_000_000:
            zoom = max(0.05, (16_000_000 / (width * height)) ** 0.5)
            scaled_w = max(1, int(width * zoom))
            scaled_h = max(1, int(height * zoom))
        scale_filter = (
            Image.Resampling.NEAREST
            if zoom >= 1.0
            else Image.Resampling.BILINEAR
        )
        scaled = image.resize((scaled_w, scaled_h), scale_filter)
        self._photo = ImageTk.PhotoImage(scaled)
        self.canvas.delete("all")
        tiles_x = tiles_y = 1
        if self.tiled and self.tiled_var.get():
            if scaled_w * 3 <= 4096 and scaled_h * 3 <= 4096:
                tiles_x = tiles_y = 3
        gap = 2
        for ty in range(tiles_y):
            for tx in range(tiles_x):
                x = tx * (scaled_w + gap)
                y = ty * (scaled_h + gap)
                self.canvas.create_image(x, y, anchor=tk.NW, image=self._photo)
        total_w = tiles_x * scaled_w + (tiles_x - 1) * gap
        total_h = tiles_y * scaled_h + (tiles_y - 1) * gap
        self.canvas.configure(scrollregion=(0, 0, total_w, total_h))
        self.zoom_label.configure(text=f"{int(round(zoom * 100))}%")

    def _on_resize(self, _event=None) -> None:
        if self.editor.prefs.get("auto_fit_images", True) and self.zoom == 1.0:
            return

    def _toggle_tiled(self) -> None:
        self.render()

    def _palette_changed(self, _event=None) -> None:
        if self.palette_var is None:
            return
        try:
            self.palette_index = int(self.palette_var.get())
        except ValueError:
            self.palette_index = 0
        self.render()

    def _wheel_zoom(self, event) -> None:
        self.zoom *= 1.15 if event.delta > 0 else 1 / 1.15
        self.render()

    def _wheel_zoom_linux(self, event) -> None:
        self.zoom *= 1.15 if event.num == 4 else 1 / 1.15
        self.render()

    def zoom_in(self) -> None:
        self.zoom *= 1.25
        self.render()

    def zoom_out(self) -> None:
        self.zoom /= 1.25
        self.render()

    def fit_to_window(self) -> None:
        try:
            image = self._current_image()
        except Exception:
            return
        width, height = image.size
        canvas_w = max(50, self.canvas.winfo_width())
        canvas_h = max(50, self.canvas.winfo_height())
        self.zoom = max(0.05, min(canvas_w / width, canvas_h / height) * 0.95)
        self.render()

    def _pan_begin(self, event) -> None:
        self.canvas.scan_mark(event.x, event.y)
        self._pan_start = (event.x, event.y)

    def _pan_move(self, event) -> None:
        if self._pan_start is None:
            return
        dx = self._pan_start[0] - event.x
        dy = self._pan_start[1] - event.y
        self.canvas.xview_scroll(dx, "units")
        self.canvas.yview_scroll(dy, "units")

    def _pan_end(self, _event=None) -> None:
        self._pan_start = None

    def export_png(self) -> None:
        try:
            image = self._current_image()
        except Exception as exc:
            messagebox.showerror("Export PNG", str(exc), parent=self)
            return
        initial = self.editor.prefs.last_folder_path() / (self._title + ".png")
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Export PNG",
            initialdir=str(initial.parent),
            initialfile=initial.name,
            defaultextension=".png",
            filetypes=[("PNG images", "*.png")],
        )
        if not path:
            return
        try:
            save_image_preserving(path, image, "PNG")
        except OSError as exc:
            messagebox.showerror("Export PNG", str(exc), parent=self)
            return
        self.editor.set_status(f"Exported {Path(path).name}")
        self.editor.prefs.update_last_folder(path)


class TextViewerTab(ViewerTab):
    def __init__(
        self,
        parent,
        editor,
        wad_tab,
        title: str,
        lump: Lump,
        lump_index: int,
        on_save: Callable[[bytes], bool],
    ) -> None:
        super().__init__(parent, editor, wad_tab, title)
        self.lump_index = lump_index
        self.on_save_callback = on_save
        self._encoding = self._detect_encoding(lump.data)
        self._newline = self._detect_newline(lump.data)
        self._modified = False

        toolbar = ttk.Frame(self)
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=4, pady=3)
        ttk.Button(toolbar, text="Save", command=self.save).pack(side=tk.LEFT)
        ttk.Button(toolbar, text="Revert", command=self.revert).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(
            toolbar,
            text="Edit Externally",
            command=self.open_external,
        ).pack(side=tk.LEFT, padx=4)
        self._external_session: Optional[ExternalEditSession] = None
        self._external_watch_id: Optional[str] = None
        ttk.Label(toolbar, text=f"Encoding: {self._encoding}").pack(
            side=tk.LEFT, padx=8
        )
        self.position_label = ttk.Label(toolbar, text="Ln 1, Col 1")
        self.position_label.pack(side=tk.RIGHT)

        body = ttk.Frame(self)
        body.pack(fill=tk.BOTH, expand=True)
        self.line_numbers = tk.Canvas(body, width=42, background="#f0f0f0", highlightthickness=0)
        self.text = tk.Text(
            body,
            wrap=tk.NONE,
            undo=True,
            maxundo=200,
            font=("TkFixedFont", 10),
            borderwidth=1,
            relief=tk.SUNKEN,
        )
        vbar = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self._scroll)
        hbar = ttk.Scrollbar(body, orient=tk.HORIZONTAL, command=self.text.xview)
        self.text.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)
        self.line_numbers.grid(row=0, column=0, sticky="ns")
        self.text.grid(row=0, column=1, sticky="nsew")
        vbar.grid(row=0, column=2, sticky="ns")
        hbar.grid(row=1, column=1, sticky="ew")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)

        content = lump.data.decode(self._encoding)
        content = content.replace("\r\n", "\n").replace("\r", "\n")
        self.text.insert("1.0", content)
        self._original_content = content
        self.text.edit_reset()
        self.text.bind("<<Modified>>", self._on_modified)
        self.text.bind("<KeyRelease>", self._on_cursor)
        self.text.bind("<ButtonRelease-1>", self._on_cursor)
        self.text.bind("<Configure>", lambda _event: self._update_line_numbers())
        self.text.bind("<MouseWheel>", lambda _event: self.after_idle(self._update_line_numbers))
        self.text.bind("<Button-4>", lambda _event: self.after_idle(self._update_line_numbers))
        self.text.bind("<Button-5>", lambda _event: self.after_idle(self._update_line_numbers))
        self.text.bind("<Control-f>", self._open_find)
        self._find_window: Optional[tk.Toplevel] = None
        self.after_idle(self._update_line_numbers)

    def _detect_encoding(self, data: bytes) -> str:
        if data.startswith(codecs.BOM_UTF8):
            return "utf-8-sig"
        try:
            data.decode("utf-8")
            return "utf-8"
        except UnicodeDecodeError:
            return "latin-1"

    def _detect_newline(self, data: bytes) -> str:
        crlf = data.count(b"\r\n")
        cr = data.replace(b"\r\n", b"").count(b"\r")
        lf = data.replace(b"\r\n", b"").count(b"\n")
        styles = sum(count > 0 for count in (crlf, cr, lf))
        if styles > 1:
            return "mixed"
        if cr:
            return "\r"
        if crlf:
            return "\r\n"
        return "\n"

    def _scroll(self, *args) -> None:
        self.text.yview(*args)
        self._update_line_numbers()

    def _on_modified(self, _event=None) -> None:
        if self.text.edit_modified():
            current = self.text.get("1.0", "end-1c")
            modified = current != self._original_content
            if modified != self._modified:
                self._modified = modified
                self.editor.refresh_tab_title(self)
            self.text.edit_modified(False)

    def _on_cursor(self, _event=None) -> None:
        index = self.text.index(tk.INSERT)
        line, column = index.split(".")
        self.position_label.configure(text=f"Ln {line}, Col {int(column) + 1}")
        self._update_line_numbers()

    def _update_line_numbers(self) -> None:
        self.line_numbers.delete("all")
        if not self.line_numbers.winfo_exists():
            return
        height = self.text.winfo_height()
        if height <= 1:
            return
        first_visible = int(self.text.index("@0,0").split(".")[0])
        total = int(self.text.index("end-1c").split(".")[0])
        y = 0
        line = first_visible
        while y < height and line <= total:
            info = self.text.dlineinfo(f"{line}.0")
            if info is None:
                break
            self.line_numbers.create_text(
                38,
                info[1] + info[3] // 2,
                anchor=tk.E,
                text=str(line),
                fill="#606060",
                font=("TkFixedFont", 9),
            )
            y = info[1] + info[3]
            line += 1
        digits = max(2, len(str(total)))
        width = 12 + digits * 8
        if int(self.line_numbers["width"]) != width:
            self.line_numbers.configure(width=width)

    @property
    def is_modified(self) -> bool:
        return self._modified

    def save(self) -> bool:
        content = self.text.get("1.0", "end-1c")
        if not self._modified and content == self._original_content:
            return True
        newline = self._newline
        if newline == "mixed":
            newline = "\n"
            if not messagebox.askyesno(
                "Mixed Line Endings",
                "This text lump has mixed line endings. Saving will normalize "
                "all lines to LF. Continue?",
                parent=self,
            ):
                return False
        if newline == "\r\n":
            content = content.replace("\n", "\r\n")
        elif newline == "\r":
            content = content.replace("\n", "\r")
        try:
            data = content.encode(self._encoding, errors="strict")
        except (LookupError, UnicodeEncodeError) as exc:
            messagebox.showerror(
                "Save Text",
                f"Could not encode text as {self._encoding}: {exc}",
                parent=self,
            )
            return False
        if not self.on_save_callback(data):
            return False
        self._original_content = self.text.get("1.0", "end-1c")
        self._modified = False
        self.text.edit_reset()
        self.editor.refresh_tab_title(self)
        self.editor.set_status(f"Saved {self._title}")
        return True

    def revert(self) -> None:
        if self._modified and not messagebox.askyesno(
            "Revert", "Discard unsaved changes?", parent=self
        ):
            return
        self.text.delete("1.0", tk.END)
        self.text.insert("1.0", self._original_content)
        self._modified = False
        self.text.edit_reset()
        self.text.edit_modified(False)
        self.editor.refresh_tab_title(self)
        self._update_line_numbers()

    def open_external(self) -> None:
        command = self.editor.prefs.get("external_editor", "").strip()
        if not command:
            messagebox.showerror(
                "External Editor",
                "Configure an external editor in Preferences first.",
                parent=self,
            )
            return
        if self._modified:
            if not messagebox.askyesno(
                "External Editor",
                "Discard unsaved internal text edits and export the saved lump?",
                parent=self,
            ):
                return
        try:
            content = self.text.get("1.0", "end-1c")
            data = content.encode(self._encoding, errors="strict")
        except (LookupError, UnicodeEncodeError) as exc:
            messagebox.showerror(
                "External Editor",
                f"Could not prepare entry for external editing: {exc}",
                parent=self,
            )
            return
        try:
            if self._external_session is not None:
                self._external_session.close()
            self._external_session = ExternalEditSession(
                self._title, data, suffix=".txt"
            )
            self._external_session.launch(command)
        except (OSError, RuntimeError, ValueError) as exc:
            messagebox.showerror("External Editor", str(exc), parent=self)
            return
        self._start_external_watch()
        self.editor.set_status(f"Watching {self._external_session.path.name}")

    def _start_external_watch(self) -> None:
        if self._external_watch_id is not None:
            self.after_cancel(self._external_watch_id)
        self._external_watch_id = self.after(500, self._poll_external)

    def _poll_external(self) -> None:
        self._external_watch_id = None
        if self._external_session is None:
            return
        data, changed = self._external_session.read_if_changed()
        if changed:
            try:
                data.decode(self._encoding)
            except UnicodeDecodeError as exc:
                messagebox.showerror(
                    "External Editor",
                    f"The external file is not valid in {self._encoding}: {exc}",
                    parent=self,
                )
            else:
                if self._modified:
                    replace = messagebox.askyesno(
                        "External Editor",
                        "External edits conflict with newer unsaved text in this tab.\n"
                        "Replace internal edits with the external file?",
                        parent=self,
                    )
                    if not replace:
                        self.editor.set_status("External changes left unapplied")
                        self._start_external_watch()
                        return
                if self.on_save_callback(data):
                    content = data.decode(self._encoding)
                    content = content.replace("\r\n", "\n").replace("\r", "\n")
                    self.text.delete("1.0", tk.END)
                    self.text.insert("1.0", content)
                    self._original_content = content
                    self._modified = False
                    self.text.edit_reset()
                    self.editor.refresh_tab_title(self)
                    self.editor.set_status("Reimported external text")
                else:
                    self.editor.set_status("External text was not reimported")
        self._start_external_watch()

    def stop_external_watch(self) -> None:
        if self._external_watch_id is not None:
            self.after_cancel(self._external_watch_id)
            self._external_watch_id = None
        if self._external_session is not None:
            self._external_session.close()
            self._external_session = None

    def request_close(self) -> bool:
        if not self._modified:
            self.stop_external_watch()
            return True
        answer = messagebox.askyesnocancel(
            "Unsaved Text",
            f"Save changes to {self._title} before closing?",
            parent=self,
        )
        if answer is None:
            return False
        if answer:
            saved = self.save()
            if saved:
                self.stop_external_watch()
            return saved
        self.stop_external_watch()
        return True

    def _open_find(self, _event=None) -> None:
        if self._find_window is not None and self._find_window.winfo_exists():
            self._find_window.lift()
            return
        window = tk.Toplevel(self)
        window.title("Find")
        window.transient(self)
        self._find_window = window
        frame = ttk.Frame(window, padding=8)
        frame.pack(fill=tk.BOTH, expand=True)
        value = tk.StringVar()
        entry = ttk.Entry(frame, textvariable=value, width=30)
        entry.pack(fill=tk.X)
        entry.focus_set()

        def find_next() -> None:
            needle = value.get()
            if not needle:
                return
            start = self.text.index(tk.INSERT)
            position = self.text.search(needle, start, stopindex=tk.END)
            if not position:
                position = self.text.search(needle, "1.0", stopindex=tk.END)
            if position:
                end = f"{position}+{len(needle)}c"
                self.text.tag_remove(tk.SEL, "1.0", tk.END)
                self.text.tag_add(tk.SEL, position, end)
                self.text.mark_set(tk.INSERT, end)
                self.text.see(position)

        ttk.Button(frame, text="Find Next", command=find_next).pack(
            side=tk.LEFT, pady=(8, 0)
        )
        ttk.Button(frame, text="Close", command=window.destroy).pack(
            side=tk.RIGHT, pady=(8, 0)
        )
        window.bind("<Return>", lambda _event: find_next())


class PaletteViewerTab(ViewerTab):
    def __init__(
        self,
        parent,
        editor,
        wad_tab,
        title: str,
        data: bytes,
        on_save: Callable[[bytes], bool],
        lump_index: int = -1,
    ) -> None:
        super().__init__(parent, editor, wad_tab, title)
        self.on_save_callback = on_save
        self._lump_index = lump_index
        self._modified = False
        self.palette_set = PaletteSet.from_playpal(data)
        self.current_palette = 0
        self.selected_index = 0
        self._swatches = []

        toolbar = ttk.Frame(self)
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=4, pady=3)
        ttk.Button(toolbar, text="Save", command=self.save).pack(side=tk.LEFT)
        ttk.Button(toolbar, text="Revert", command=self.revert).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(toolbar, text="Edit Color", command=self.edit_color).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(toolbar, text="Import From...", command=self.import_palette).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(toolbar, text="Export As...", command=self.export_palette).pack(
            side=tk.LEFT, padx=4
        )
        if self.palette_set.palette_count() > 1:
            ttk.Label(toolbar, text="Palette:").pack(side=tk.LEFT, padx=(12, 2))
            self.palette_var = tk.StringVar(value="0")
            combo = ttk.Combobox(
                toolbar,
                textvariable=self.palette_var,
                values=[str(index) for index in range(self.palette_set.palette_count())],
                width=4,
                state="readonly",
            )
            combo.pack(side=tk.LEFT)
            combo.bind("<<ComboboxSelected>>", self._palette_changed)
        else:
            self.palette_var = None
        self.info_label = ttk.Label(toolbar, text="")
        self.info_label.pack(side=tk.RIGHT)

        self.canvas = tk.Canvas(self, background="#303030", highlightthickness=0)
        self.canvas.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<Configure>", lambda _event: self.draw())
        self.draw()

    def _palette(self):
        return self.palette_set.palette(self.current_palette)

    def _palette_changed(self, _event=None) -> None:
        if self.palette_var is None:
            return
        try:
            self.current_palette = int(self.palette_var.get())
        except ValueError:
            self.current_palette = 0
        self.draw()

    def draw(self) -> None:
        self.canvas.delete("all")
        self._swatches.clear()
        if not self.canvas.winfo_exists():
            return
        width = max(16, self.canvas.winfo_width() - 16)
        cell = max(10, min(28, width // 16))
        palette = self._palette()
        for index in range(256):
            x = (index % 16) * cell
            y = (index // 16) * cell
            r, g, b = palette[index]
            color = f"#{r:02x}{g:02x}{b:02x}"
            outline = "#ffffff" if index == self.selected_index else "#101010"
            rectangle = self.canvas.create_rectangle(
                x, y, x + cell, y + cell, fill=color, outline=outline
            )
            self._swatches.append((rectangle, index))
        self.info_label.configure(text=f"{len(self._swatches)} colors")
        self._update_info()

    def _update_info(self) -> None:
        palette = self._palette()
        r, g, b = palette[self.selected_index]
        self.info_label.configure(
            text=(
                f"Index {self.selected_index}: #{r:02x}{g:02x}{b:02x} "
                f"({r}, {g}, {b})"
            )
        )

    def _click(self, event) -> None:
        width = max(16, self.canvas.winfo_width() - 16)
        cell = max(10, min(28, width // 16))
        x = int(self.canvas.canvasx(event.x))
        y = int(self.canvas.canvasy(event.y))
        column = x // cell
        row = y // cell
        index = row * 16 + column
        if 0 <= index < 256:
            self.selected_index = index
            self.draw()

    def edit_color(self) -> None:
        palette = self._palette()
        current = palette[self.selected_index]
        rgb, _hex = colorchooser.askcolor(
            color=current,
            parent=self,
            title=f"Palette color {self.selected_index}",
        )
        if rgb is None:
            return
        palette[self.selected_index] = (
            int(rgb[0]),
            int(rgb[1]),
            int(rgb[2]),
        )
        self._modified = True
        self.editor.refresh_tab_title(self)
        self.draw()

    def _palette_bytes(self) -> bytes:
        return self.palette_set.to_playpal_bytes()

    def save(self) -> bool:
        if not self._modified:
            return True
        if not self.on_save_callback(self._palette_bytes()):
            return False
        self._modified = False
        self.editor.refresh_tab_title(self)
        self.editor.set_status(f"Saved {self._title}")
        return True

    def revert(self) -> None:
        if self._modified and not messagebox.askyesno(
            "Revert", "Discard unsaved palette changes?", parent=self
        ):
            return
        if not (0 <= self._lump_index < len(self.wad_tab.wad.lumps)):
            messagebox.showerror(
                "Revert Palette",
                "The palette lump no longer exists. Reopen it and try again.",
                parent=self,
            )
            return
        lump = self.wad_tab.wad.lumps[self._lump_index]
        try:
            self.palette_set = PaletteSet.from_playpal(lump.data)
        except GfxError as exc:
            messagebox.showerror("Revert Palette", str(exc), parent=self)
            return
        self._modified = False
        self.editor.refresh_tab_title(self)
        self.draw()

    def request_close(self) -> bool:
        if not self._modified:
            return True
        answer = messagebox.askyesnocancel(
            "Unsaved Palette",
            f"Save changes to {self._title} before closing?",
            parent=self,
        )
        if answer is None:
            return False
        if answer:
            return self.save()
        return True

    def import_palette(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Import Palette",
            initialdir=str(self.editor.prefs.last_folder_path()),
            filetypes=[
                (
                    "Palette files",
                    "*.pal *.lmp *.gpl *.csv *.png *.bmp *.gif *.jpg *.jpeg "
                    "*.pcx *.tga *.tif *.tiff",
                ),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        try:
            data = Path(path).read_bytes()
            colors = load_palette_file(data)
        except (OSError, GfxError) as exc:
            messagebox.showerror("Import Palette", str(exc), parent=self)
            return
        if not self.palette_set.palettes:
            self.palette_set = PaletteSet([colors])
        else:
            self.palette_set.palettes[self.current_palette] = colors
        self._modified = True
        self.editor.refresh_tab_title(self)
        self.draw()
        self.editor.prefs.update_last_folder(path)

    def export_palette(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Export Palette As",
            initialdir=str(self.editor.prefs.last_folder_path()),
            initialfile=self._title + ".pal",
            defaultextension=".pal",
            filetypes=[
                ("Raw Palette", "*.pal *.lmp"),
                ("PNG Image", "*.png"),
                ("CSV Palette", "*.csv"),
                ("JASC Palette", "*.jasc"),
                ("GIMP Palette", "*.gpl"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        colors = self._palette()
        suffix = Path(path).suffix.lower()
        try:
            if suffix == ".gpl":
                payload = palette_to_gimp(colors, self._title).encode("utf-8")
            elif suffix == ".csv":
                payload = palette_to_csv(colors).encode("utf-8")
            elif suffix == ".jasc":
                payload = palette_to_jasc(colors).encode("utf-8")
            elif suffix == ".png":
                payload = palette_to_image_png(colors)
            else:
                payload = bytes(channel for color in colors for channel in color)
            write_bytes_preserving(path, payload)
        except (OSError, GfxError) as exc:
            messagebox.showerror("Export Palette", str(exc), parent=self)
            return
        self.editor.prefs.update_last_folder(path)


class HexViewerTab(ViewerTab):
    PAGE_SIZE = 64 * 1024

    def __init__(
        self,
        parent,
        editor,
        wad_tab,
        title: str,
        data: bytes,
        metadata: str = "",
    ) -> None:
        super().__init__(parent, editor, wad_tab, title)
        self.data = data
        self.page_offset = 0
        toolbar = ttk.Frame(self)
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=4, pady=3)
        ttk.Label(toolbar, text=metadata or f"{len(data)} bytes").pack(side=tk.LEFT)
        ttk.Button(toolbar, text="Previous", command=self._previous_page).pack(
            side=tk.LEFT, padx=(8, 2)
        )
        ttk.Button(toolbar, text="Next", command=self._next_page).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Label(toolbar, text="Offset:").pack(side=tk.LEFT, padx=(8, 2))
        self.offset_var = tk.StringVar(value="0")
        self.offset_entry = ttk.Entry(toolbar, textvariable=self.offset_var, width=12)
        self.offset_entry.pack(side=tk.LEFT)
        self.offset_entry.bind("<Return>", lambda _event: self._jump_to_offset())
        ttk.Button(toolbar, text="Go", command=self._jump_to_offset).pack(
            side=tk.LEFT, padx=2
        )
        self.endian_var = tk.StringVar(value="little")
        ttk.Radiobutton(
            toolbar, text="LE", variable=self.endian_var, value="little",
            command=self._update_inspector,
        ).pack(side=tk.LEFT, padx=(8, 2))
        ttk.Radiobutton(
            toolbar, text="BE", variable=self.endian_var, value="big",
            command=self._update_inspector,
        ).pack(side=tk.LEFT)
        self.inspector_label = ttk.Label(toolbar, text="")
        self.inspector_label.pack(side=tk.RIGHT)

        self.text = tk.Text(
            self,
            wrap=tk.NONE,
            font=("TkFixedFont", 10),
            background="#111111",
            foreground="#e0e0e0",
            insertbackground="#ffffff",
        )
        vbar = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.text.yview)
        self.text.configure(yscrollcommand=vbar.set, state=tk.NORMAL)
        self.text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.text.bind("<ButtonRelease-1>", lambda _event: self._sync_inspector())
        self._render_page()

    def _render_page(self) -> None:
        if not self.data:
            self.page_offset = 0
        else:
            self.page_offset = max(
                0, min(self.page_offset, len(self.data) - 1)
            )
            self.page_offset -= self.page_offset % 16
        end = min(len(self.data), self.page_offset + self.PAGE_SIZE)
        lines: List[str] = []
        for offset in range(self.page_offset, end, 16):
            chunk = self.data[offset:min(end, offset + 16)]
            hex_part = " ".join(f"{byte:02x}" for byte in chunk)
            hex_part = hex_part.ljust(16 * 3 - 1)
            ascii_part = "".join(
                chr(byte) if 32 <= byte <= 126 else "." for byte in chunk
            )
            lines.append(f"{offset:08x}  {hex_part}  |{ascii_part}|")
        self.text.configure(state=tk.NORMAL)
        self.text.delete("1.0", tk.END)
        self.text.insert("1.0", "\n".join(lines))
        self.text.configure(state=tk.DISABLED)
        self.offset_var.set(str(self.page_offset))
        self._update_inspector()

    def _previous_page(self) -> None:
        self.page_offset = max(0, self.page_offset - self.PAGE_SIZE)
        self._render_page()

    def _next_page(self) -> None:
        if self.page_offset + self.PAGE_SIZE < len(self.data):
            self.page_offset += self.PAGE_SIZE
            self._render_page()

    def _jump_to_offset(self) -> None:
        text = self.offset_var.get().strip()
        try:
            if text.lower().startswith(("0x", "+0x")):
                offset = int(text, 16)
            else:
                offset = int(text, 0)
        except ValueError:
            messagebox.showerror("Hex Viewer", "Invalid offset", parent=self)
            return
        if offset < 0 or offset >= len(self.data):
            messagebox.showerror(
                "Hex Viewer",
                f"Offset must be between 0 and {max(0, len(self.data) - 1)}",
                parent=self,
            )
            return
        self.page_offset = offset - (offset % self.PAGE_SIZE)
        self._render_page()
        line = 1 + (offset - self.page_offset) // 16
        self.text.configure(state=tk.NORMAL)
        self.text.mark_set(tk.INSERT, f"{line}.0")
        self.text.see(tk.INSERT)
        self.text.configure(state=tk.DISABLED)
        self.offset_var.set(str(offset))
        self._update_inspector(offset)

    def _sync_inspector(self) -> None:
        try:
            line = int(self.text.index(tk.INSERT).split(".", 1)[0])
            offset = self.page_offset + (line - 1) * 16
        except (TypeError, ValueError):
            offset = self.page_offset
        self._update_inspector(offset)

    def _update_inspector(self, offset: Optional[int] = None) -> None:
        if offset is None:
            try:
                offset = int(self.offset_var.get(), 0)
            except ValueError:
                offset = self.page_offset
        if offset < 0:
            offset = 0
        if offset >= len(self.data):
            self.inspector_label.configure(text="")
            return
        available = len(self.data) - offset
        endian = self.endian_var.get()
        prefix = ">" if endian == "big" else "<"
        values: List[str] = []
        if available >= 1:
            values.append(f"u8={self.data[offset]} s8={struct.unpack('b', self.data[offset:offset+1])[0]}")
        if available >= 2:
            raw = self.data[offset:offset+2]
            values.append(
                f"u16={struct.unpack(prefix+'H', raw)[0]} "
                f"s16={struct.unpack(prefix+'h', raw)[0]}"
            )
        if available >= 4:
            raw = self.data[offset:offset+4]
            values.append(
                f"u32={struct.unpack(prefix+'I', raw)[0]} "
                f"s32={struct.unpack(prefix+'i', raw)[0]} "
                f"f32={struct.unpack(prefix+'f', raw)[0]:g}"
            )
        if available >= 8:
            raw = self.data[offset:offset+8]
            values.append(f"f64={struct.unpack(prefix+'d', raw)[0]:g}")
        self.inspector_label.configure(
            text=f"@0x{offset:x}  " + "  ".join(values)
        )


class MapSummaryTab(ViewerTab):
    """Temporary map tab used until the full map editor is attached."""

    def __init__(self, parent, editor, wad_tab, group, wad: WadFile) -> None:
        super().__init__(parent, editor, wad_tab, f"{group.marker_name} (map)")
        self.group = group
        self.wad = wad
        toolbar = ttk.Frame(self)
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=4, pady=4)
        ttk.Label(
            toolbar,
            text=f"Map {group.marker_name} - format {group.format}",
            font=("TkDefaultFont", 12, "bold"),
        ).pack(side=tk.LEFT)
        ttk.Button(toolbar, text="Close", command=self._close).pack(side=tk.RIGHT)

        text = tk.Text(self, wrap=tk.WORD, padx=12, pady=12)
        text.pack(fill=tk.BOTH, expand=True)
        lines = [
            f"Map marker: {group.marker_name}",
            f"Format: {group.format}",
            f"Lump span: {group.span} lumps starting at index {group.marker_index}",
            "",
        ]
        if group.required_missing:
            lines.append("Missing required lumps: " + ", ".join(group.required_missing))
        else:
            lines.append("All required map lumps are present.")
        lines.append("")
        lines.append("Lumps:")
        for index in group.indices:
            lump = wad.lumps[index]
            role = "marker" if index == group.marker_index else "data"
            lines.append(f"  {index:5d}  {lump.name:<8}  {lump.size:8d} bytes  {role}")
        lines.append("")
        lines.append(
            "The full 2D map editor will be attached to this tab in the next "
            "implementation phase."
        )
        text.insert("1.0", "\n".join(lines))
        text.configure(state=tk.DISABLED)

    def _close(self) -> None:
        self.editor.close_tab(str(self))
