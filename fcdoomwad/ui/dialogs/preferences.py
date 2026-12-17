"""Application preferences dialog."""

from __future__ import annotations

import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk
from ...prefs import GRID_SIZES, Preferences


class PreferencesDialog(tk.Toplevel):
    def __init__(self, parent, editor) -> None:
        super().__init__(parent)
        self.title("Preferences")
        self.transient(parent)
        self.resizable(False, False)
        self.editor = editor
        self.prefs: Preferences = editor.prefs
        self.result = False

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        frame.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(frame, text="Base IWAD").grid(row=row, column=0, sticky="w", pady=2)
        self.base_iwad_var = tk.StringVar(value=self.prefs.get("base_iwad", ""))
        ttk.Entry(frame, textvariable=self.base_iwad_var, width=48).grid(
            row=row, column=1, sticky="ew", pady=2
        )
        ttk.Button(frame, text="Browse...", command=self._browse_iwad).grid(
            row=row, column=2, padx=(6, 0)
        )
        row += 1

        ttk.Label(frame, text="Resource WADs").grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(8, 2)
        )
        row += 1
        list_frame = ttk.Frame(frame)
        list_frame.grid(row=row, column=0, columnspan=3, sticky="ew")
        list_frame.columnconfigure(0, weight=1)
        self.resource_list = tk.Listbox(list_frame, height=4, width=60)
        self.resource_list.grid(row=0, column=0, sticky="ew")
        scroll = ttk.Scrollbar(
            list_frame, orient=tk.VERTICAL, command=self.resource_list.yview
        )
        scroll.grid(row=0, column=1, sticky="ns")
        self.resource_list.configure(yscrollcommand=scroll.set)
        for path in self.prefs.get("resource_wads", []):
            self.resource_list.insert(tk.END, path)
        buttons = ttk.Frame(list_frame)
        buttons.grid(row=0, column=2, padx=(6, 0), sticky="n")
        ttk.Button(buttons, text="Add...", command=self._add_resource).pack(
            fill=tk.X, pady=1
        )
        ttk.Button(buttons, text="Remove", command=self._remove_resource).pack(
            fill=tk.X, pady=1
        )
        row += 1

        game_frame = ttk.LabelFrame(frame, text="Doom Game", padding=6)
        game_frame.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        game_frame.columnconfigure(1, weight=1)
        row += 1
        ttk.Label(game_frame, text="Executable").grid(
            row=0, column=0, sticky="w", pady=2
        )
        self.game_executable_var = tk.StringVar(
            value=self.prefs.get("game_executable", "")
        )
        ttk.Entry(game_frame, textvariable=self.game_executable_var, width=46).grid(
            row=0, column=1, sticky="ew", pady=2
        )
        ttk.Button(
            game_frame, text="Browse...", command=self._browse_game_executable
        ).grid(row=0, column=2, padx=(6, 0))
        ttk.Label(game_frame, text="Command line arguments").grid(
            row=1, column=0, sticky="w", pady=(4, 0)
        )
        self.game_arguments_var = tk.StringVar(
            value=self.prefs.get("game_arguments", "")
        )
        ttk.Entry(game_frame, textvariable=self.game_arguments_var, width=46).grid(
            row=1, column=1, columnspan=2, sticky="ew", pady=(4, 0)
        )
        ttk.Label(
            game_frame,
            text="Extra arguments are placed before -iwad and -file.",
            foreground="#606060",
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 0))

        settings = ttk.LabelFrame(frame, text="Editor", padding=6)
        settings.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        self.grid_var = tk.StringVar(value=str(self.prefs.get("grid_size", 16)))
        self.thumb_var = tk.StringVar(
            value=str(self.prefs.get("thumbnail_size", 128))
        )
        self.undo_var = tk.StringVar(value=str(self.prefs.get("undo_limit", 500)))
        self.backup_var = tk.BooleanVar(
            value=bool(self.prefs.get("backup_on_save", True))
        )
        self.auto_fit_var = tk.BooleanVar(
            value=bool(self.prefs.get("auto_fit_images", True))
        )
        for index, (label, variable) in enumerate(
            (
                ("Grid size", self.grid_var),
                ("Thumbnail size", self.thumb_var),
                ("Undo limit", self.undo_var),
            )
        ):
            ttk.Label(settings, text=label).grid(
                row=index, column=0, sticky="w", pady=2
            )
            ttk.Entry(settings, textvariable=variable, width=10).grid(
                row=index, column=1, sticky="w", pady=2
            )
        ttk.Checkbutton(
            settings, text="Create .bak backups when saving", variable=self.backup_var
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(
            settings,
            text="Auto-fit images in new image tabs",
            variable=self.auto_fit_var,
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=2)
        row += 1

        visual = ttk.LabelFrame(frame, text="Visual Mode", padding=6)
        visual.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        row += 1
        self.visual_sync_cameras_var = tk.BooleanVar(
            value=bool(self.prefs.get("visual_sync_cameras", True))
        )
        self.visual_sync_selection_var = tk.BooleanVar(
            value=bool(self.prefs.get("visual_sync_selection", False))
        )
        self.visual_invert_y_var = tk.BooleanVar(
            value=bool(self.prefs.get("visual_invert_y", False))
        )
        self.visual_show_highlight_var = tk.BooleanVar(
            value=bool(self.prefs.get("visual_show_highlight", True))
        )
        ttk.Checkbutton(
            visual,
            text="Synchronize 2D/3D camera position",
            variable=self.visual_sync_cameras_var,
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=1)
        ttk.Checkbutton(
            visual,
            text="Synchronize selection between 2D and 3D",
            variable=self.visual_sync_selection_var,
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=1)
        ttk.Checkbutton(
            visual, text="Invert mouse Y axis", variable=self.visual_invert_y_var
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=1)
        ttk.Checkbutton(
            visual,
            text="Show highlight and selection in Visual Mode",
            variable=self.visual_show_highlight_var,
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=1)
        self.visual_highlight_color_var = tk.StringVar(
            value=self.prefs.get("visual_highlight_color", "#ffac00")
        )
        self.visual_selection_color_var = tk.StringVar(
            value=self.prefs.get("visual_selection_color", "#ff4000")
        )
        self.visual_highlight_alpha_var = tk.DoubleVar(
            value=float(self.prefs.get("visual_highlight_alpha", 0.42)) * 100
        )
        self.visual_selection_alpha_var = tk.DoubleVar(
            value=float(self.prefs.get("visual_selection_alpha", 0.32)) * 100
        )
        self._add_visual_color_control(
            visual, 4, "Highlight color", "highlight"
        )
        self._add_visual_alpha_control(
            visual, 5, "Highlight alpha", self.visual_highlight_alpha_var
        )
        self._add_visual_color_control(
            visual, 6, "Selection color", "selection"
        )
        self._add_visual_alpha_control(
            visual, 7, "Selection alpha", self.visual_selection_alpha_var
        )
        self.visual_mouse_speed_var = tk.StringVar(
            value=str(self.prefs.get("visual_mouse_speed", 500))
        )
        self.visual_move_speed_var = tk.StringVar(
            value=str(self.prefs.get("visual_move_speed", 600))
        )
        self.visual_view_distance_var = tk.StringVar(
            value=str(self.prefs.get("visual_view_distance", 3000))
        )
        for index, (label, variable) in enumerate(
            (
                ("Mouse speed", self.visual_mouse_speed_var),
                ("Move speed", self.visual_move_speed_var),
                ("View distance", self.visual_view_distance_var),
            ),
            start=8,
        ):
            ttk.Label(visual, text=label).grid(
                row=index, column=0, sticky="w", pady=1
            )
            ttk.Entry(visual, textvariable=variable, width=10).grid(
                row=index, column=1, sticky="w", pady=1
            )

        node_frame = ttk.LabelFrame(frame, text="Node Builder", padding=6)
        node_frame.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        row += 1
        ttk.Label(node_frame, text="Executable").grid(row=0, column=0, sticky="w")
        self.node_path_var = tk.StringVar(value=self.prefs.get("node_builder_path", ""))
        ttk.Entry(node_frame, textvariable=self.node_path_var, width=46).grid(
            row=0, column=1, sticky="ew"
        )
        ttk.Button(node_frame, text="Browse...", command=self._browse_node).grid(
            row=0, column=2, padx=(6, 0)
        )
        ttk.Label(node_frame, text="Command template").grid(
            row=1, column=0, sticky="w", pady=(4, 0)
        )
        self.node_command_var = tk.StringVar(
            value=self.prefs.get("node_builder_command", "")
        )
        ttk.Entry(node_frame, textvariable=self.node_command_var, width=46).grid(
            row=1, column=1, columnspan=2, sticky="ew", pady=(4, 0)
        )
        ttk.Label(
            node_frame,
            text="Leave empty for automatic ZDBSP/ZenNode arguments. "
            "Use {exe}, {input} and {output} in a custom command.",
            foreground="#606060",
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 0))

        buttons = ttk.Frame(frame)
        buttons.grid(row=row, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(
            buttons,
            text="Keyboard Shortcuts...",
            command=self._open_keybinds,
        ).pack(side=tk.LEFT)
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Save", command=self._save).pack(
            side=tk.RIGHT, padx=(0, 6)
        )
        self.grab_set()
        self.bind("<Escape>", lambda _event: self.destroy())

    def _add_visual_color_control(
        self, parent, row: int, label: str, kind: str
    ) -> None:
        variable = (
            self.visual_highlight_color_var
            if kind == "highlight"
            else self.visual_selection_color_var
        )
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=1)
        swatch = tk.Label(parent, width=5, background=variable.get(), relief=tk.SUNKEN)
        swatch.grid(row=row, column=1, sticky="w", padx=(0, 4))

        def choose() -> None:
            _rgb, color = colorchooser.askcolor(
                color=variable.get(), parent=self, title=f"Choose {label.lower()}"
            )
            if color:
                variable.set(color.lower())
                swatch.configure(background=color)

        ttk.Button(parent, text="Choose...", command=choose).grid(
            row=row, column=2, sticky="w", pady=1
        )

    def _add_visual_alpha_control(
        self, parent, row: int, label: str, variable: tk.DoubleVar
    ) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=1)
        ttk.Scale(
            parent,
            from_=0,
            to=100,
            variable=variable,
            orient=tk.HORIZONTAL,
            length=150,
        ).grid(row=row, column=1, sticky="ew", pady=1)
        ttk.Label(parent, textvariable=variable, width=5).grid(
            row=row, column=2, sticky="w", padx=(6, 0)
        )

    def _open_keybinds(self) -> None:
        from .keybinds import KeybindsDialog

        dialog = KeybindsDialog(self, self.editor)
        self.wait_window(dialog)

    def _browse_iwad(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Select base IWAD",
            initialdir=str(self.prefs.last_folder_path()),
            filetypes=[("Doom WAD files", "*.wad"), ("All files", "*.*")],
        )
        if path:
            self.base_iwad_var.set(path)
            self.prefs.update_last_folder(path)

    def _add_resource(self) -> None:
        paths = filedialog.askopenfilenames(
            parent=self,
            title="Add resource WADs",
            initialdir=str(self.prefs.last_folder_path()),
            filetypes=[("Doom WAD files", "*.wad"), ("All files", "*.*")],
        )
        for path in paths:
            if path not in self.resource_list.get(0, tk.END):
                self.resource_list.insert(tk.END, path)

    def _remove_resource(self) -> None:
        selected = list(self.resource_list.curselection())
        for index in reversed(selected):
            self.resource_list.delete(index)

    def _browse_game_executable(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Select Doom game executable",
            initialdir=str(self.prefs.last_folder_path()),
            filetypes=[("Executables", "*"), ("All files", "*.*")],
        )
        if path:
            self.game_executable_var.set(path)
            self.prefs.update_last_folder(path)

    def _browse_node(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Select node builder executable",
            initialdir=str(self.prefs.last_folder_path()),
            filetypes=[("Executables", "*"), ("All files", "*.*")],
        )
        if path:
            self.node_path_var.set(path)
            self.prefs.update_last_folder(path)

    def _save(self) -> None:
        try:
            grid = int(self.grid_var.get())
            thumb = int(self.thumb_var.get())
            undo = int(self.undo_var.get())
        except ValueError:
            messagebox.showerror(
                "Preferences", "Grid, thumbnail and undo values must be integers", parent=self
            )
            return
        if grid < 1 or thumb < 16 or undo < 10:
            messagebox.showerror(
                "Preferences", "Grid/thumbnail/undo values are out of range", parent=self
            )
            return
        if grid not in GRID_SIZES:
            messagebox.showerror(
                "Preferences",
                "Grid size must be one of: "
                + ", ".join(str(size) for size in GRID_SIZES),
                parent=self,
            )
            return
        self.prefs.set("base_iwad", self.base_iwad_var.get().strip())
        self.prefs.set("resource_wads", list(self.resource_list.get(0, tk.END)))
        self.prefs.set("game_executable", self.game_executable_var.get().strip())
        self.prefs.set("game_arguments", self.game_arguments_var.get().strip())
        self.prefs.set("grid_size", grid)
        self.prefs.set("thumbnail_size", thumb)
        self.prefs.set("undo_limit", undo)
        self.prefs.set("backup_on_save", bool(self.backup_var.get()))
        self.prefs.set("auto_fit_images", bool(self.auto_fit_var.get()))
        self.prefs.set("visual_sync_cameras", bool(self.visual_sync_cameras_var.get()))
        self.prefs.set("visual_sync_selection", bool(self.visual_sync_selection_var.get()))
        self.prefs.set("visual_invert_y", bool(self.visual_invert_y_var.get()))
        self.prefs.set("visual_show_highlight", bool(self.visual_show_highlight_var.get()))
        self.prefs.set(
            "visual_highlight_color", self.visual_highlight_color_var.get()
        )
        self.prefs.set(
            "visual_highlight_alpha",
            max(0.0, min(1.0, float(self.visual_highlight_alpha_var.get()) / 100)),
        )
        self.prefs.set(
            "visual_selection_color", self.visual_selection_color_var.get()
        )
        self.prefs.set(
            "visual_selection_alpha",
            max(0.0, min(1.0, float(self.visual_selection_alpha_var.get()) / 100)),
        )
        try:
            self.prefs.set("visual_mouse_speed", int(self.visual_mouse_speed_var.get()))
            self.prefs.set("visual_move_speed", int(self.visual_move_speed_var.get()))
            self.prefs.set("visual_view_distance", int(self.visual_view_distance_var.get()))
        except ValueError:
            messagebox.showerror(
                "Preferences", "Visual mode speed values must be integers", parent=self
            )
            return
        self.prefs.set("node_builder_path", self.node_path_var.get().strip())
        self.prefs.set("node_builder_command", self.node_command_var.get().strip())
        self.prefs.save()
        self.result = True
        self.destroy()
