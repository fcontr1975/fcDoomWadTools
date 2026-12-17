"""Main application controller and Tkinter window."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional
from urllib.parse import unquote, urlparse

from ..core.detect import detect_lump
from ..core.gfx.imageio import flat_to_image, load_image, patch_to_image
from ..core.maps.mapgroup import group_for_lump
from ..core.wad import Lump, WadFile
from ..errors import FCError, GfxError, MapError, MapFormatError, WadError
from ..prefs import Preferences
from ..resources import ResourceManager
from .actions import KeyAction, KeyBindingManager
from .browser_tab import BrowserTab
from .dialogs.preferences import PreferencesDialog
from .map3d_tab import MAP3D_AVAILABLE, Map3DTab
from .map_tab import MapTab
from .thumbnail_cache import TextureThumbnailCache
from .viewers import (
    HexViewerTab,
    ImageViewerTab,
    PaletteViewerTab,
    TextViewerTab,
)
from .wad_tab import WadTab

try:  # Optional dependency.
    from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore
except Exception:  # pragma: no cover - optional import
    DND_FILES = None  # type: ignore
    TkinterDnD = None  # type: ignore


class FCWadEditor:
    def __init__(self, root: tk.Misc, prefs: Optional[Preferences] = None) -> None:
        self.root = root
        self.prefs = prefs or Preferences()
        self.keybindings = KeyBindingManager(self.prefs)
        self.resources = ResourceManager(self.prefs)
        self.thumbnail_cache = TextureThumbnailCache()
        self.resources.add_invalidate_listener(self.thumbnail_cache.invalidate)
        self.clipboard_lumps: List[Lump] = []
        self.clipboard_source = ""
        self.tabs_by_id: Dict[str, tk.Widget] = {}
        self.wad_tabs: List[WadTab] = []
        self._last_status = ""
        self._restore_geometry()
        self._build_ui()
        self._build_menu()
        self._bind_shortcuts()
        self._setup_file_drop()
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        self.refresh_recent_menu()
        self.set_status("Ready. Open a WAD with Ctrl+O.")

    # --------------------------------------------------------------------- UI

    def _build_ui(self) -> None:
        self.root.title("fcDoomWadTools - Doom WAD Editor")
        self.root.minsize(900, 560)
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.BOTH, expand=True)
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self.notebook.bind("<Button-2>", self._on_tab_middle_click)
        self.notebook.bind("<Button-3>", self._on_tab_right_click)

        self.status_label = ttk.Label(
            self.root, text="", anchor=tk.W, relief=tk.SUNKEN, padding=(6, 2)
        )
        self.status_label.pack(side=tk.BOTTOM, fill=tk.X)
        self._tab_menu = tk.Menu(self.root, tearoff=0)
        self._tab_menu.add_command(label="Close Tab", command=self.close_active_tab)
        self._tab_menu.add_command(
            label="Close Other Tabs", command=self.close_other_tabs
        )

    def _build_menu(self) -> None:
        menu_bar = tk.Menu(self.root, tearoff=0)
        self.menu_bar = menu_bar
        self._map_menu_visible = False

        file_menu = tk.Menu(menu_bar, tearoff=0)
        file_menu.add_command(
            label="New WAD", accelerator="Ctrl+N", command=self.new_wad
        )
        file_menu.add_command(
            label="Open WAD...", accelerator="Ctrl+O", command=self.open_wad_dialog
        )
        self.recent_menu = tk.Menu(file_menu, tearoff=0)
        file_menu.add_cascade(label="Open Recent", menu=self.recent_menu)
        file_menu.add_separator()
        file_menu.add_command(
            label="Save", accelerator="Ctrl+S", command=self.save_active
        )
        file_menu.add_command(
            label="Save As...",
            accelerator="Ctrl+Shift+S",
            command=self.save_active_as,
        )
        file_menu.add_command(label="Save All", command=self.save_all)
        file_menu.add_command(
            label="Close Tab", accelerator="Ctrl+W", command=self.close_active_tab
        )
        file_menu.add_command(label="Close All", command=self.close_all)
        file_menu.add_separator()
        file_menu.add_command(
            label="Preferences...", accelerator="Ctrl+,", command=self.show_preferences
        )
        file_menu.add_separator()
        file_menu.add_command(label="Exit", accelerator="Ctrl+Q", command=self.on_closing)
        menu_bar.add_cascade(label="File", menu=file_menu)

        edit_menu = tk.Menu(menu_bar, tearoff=0)
        edit_menu.add_command(label="Undo", accelerator="Ctrl+Z", command=self.undo)
        edit_menu.add_command(label="Redo", accelerator="Ctrl+Y", command=self.redo)
        edit_menu.add_command(label="Undo History...", command=self.show_undo_history)
        edit_menu.add_separator()
        edit_menu.add_command(label="Cut", accelerator="Ctrl+X", command=self.cut)
        edit_menu.add_command(label="Copy", accelerator="Ctrl+C", command=self.copy)
        edit_menu.add_command(label="Paste", accelerator="Ctrl+V", command=self.paste)
        edit_menu.add_command(label="Delete", accelerator="Del", command=self.delete)
        edit_menu.add_command(label="Rename...", accelerator="F2", command=self.rename)
        edit_menu.add_separator()
        edit_menu.add_command(
            label="Select All", accelerator="Ctrl+A", command=self.select_all
        )
        edit_menu.add_command(
            label="Find Filter", accelerator="Ctrl+F", command=self.focus_find
        )
        self.edit_menu = edit_menu
        menu_bar.add_cascade(label="Edit", menu=edit_menu)

        map_menu = tk.Menu(menu_bar, tearoff=0)
        map_menu.add_command(
            label="Find and Replace...",
            accelerator="F3",
            command=self._map_action("show_find_replace"),
        )
        map_menu.add_command(
            label="Map Analysis...",
            accelerator="F4",
            command=self._map_action("show_map_analysis"),
        )
        map_menu.add_command(
            label="Repair Sectors...",
            command=self._map_action("show_repair_sectors"),
        )
        map_menu.add_command(
            label="Cleanup Loose Geometry...",
            command=self._map_action("cleanup_loose_geometry"),
        )
        map_menu.add_separator()
        map_menu.add_command(
            label="Make Sector from Selected Lines",
            accelerator="M",
            command=self._map_action("make_sector_from_selection"),
        )
        map_menu.add_command(
            label="Make Sector Mode (click inside)",
            command=self._map_action("toggle_make_sector_mode"),
        )
        map_menu.add_command(
            label="Draw Grid",
            command=self._map_action("begin_draw_grid"),
        )
        map_menu.add_command(
            label="Radial Shape Drawing",
            command=self._map_action("toggle_shape_radial"),
        )
        map_menu.add_command(
            label="Place Things at Shape Vertices",
            command=self._map_action("toggle_place_things_at_vertices"),
        )
        map_menu.add_command(
            label="Continuous Drawing",
            command=self._map_action("toggle_continuous_drawing"),
        )
        map_menu.add_command(
            label="Auto-Close Drawing",
            command=self._map_action("toggle_auto_close_drawing"),
        )
        map_menu.add_command(
            label="Edit Selection",
            accelerator="E",
            command=self._map_action("begin_edit_selection"),
        )
        map_menu.add_command(
            label="Flip Selection Horizontally",
            command=self._map_flip_action(True),
        )
        map_menu.add_command(
            label="Flip Selection Vertically",
            command=self._map_flip_action(False),
        )
        map_menu.add_separator()
        map_menu.add_command(
            label="Split Linedefs",
            command=self._map_action("split_selected_linedefs"),
        )
        map_menu.add_command(
            label="Align Linedefs",
            command=self._map_action("align_linedefs"),
        )
        map_menu.add_command(
            label="Split Linedef (Visual Mode)",
            command=self._map_action("split_linedef_visual"),
        )
        map_menu.add_command(
            label="Select Opposite Surfaces (Visual Mode)",
            command=self._map_action("select_opposite_surfaces"),
        )
        map_menu.add_command(
            label="Curve Linedefs...",
            accelerator="Shift+C",
            command=self._map_action("show_curve_linedefs"),
        )
        map_menu.add_command(
            label="Make Door...",
            accelerator="Shift+D",
            command=self._map_action("show_make_door"),
        )
        map_menu.add_command(
            label="Select Similar",
            command=self._map_action("select_similar"),
        )
        map_menu.add_command(
            label="Thing Filters...",
            command=self._map_action("show_thing_filters"),
        )
        map_menu.add_command(
            label="Change Map Element Index...",
            command=self._map_action("change_map_element_index"),
        )
        self.map_menu = map_menu

        wad_menu = tk.Menu(menu_bar, tearoff=0)
        self.wad_convert_menu, self.wad_textures_menu = self._populate_wad_menu(
            wad_menu
        )
        self.wad_menu = wad_menu
        menu_bar.add_cascade(label="Wad", menu=wad_menu)

        help_menu = tk.Menu(menu_bar, tearoff=0)
        help_menu.add_command(label="About fcDoomWadTools", command=self.show_about)
        menu_bar.add_cascade(label="Help", menu=help_menu)
        self.root.configure(menu=menu_bar)
        self._update_map_menu_visibility()

    def _populate_wad_menu(self, menu: tk.Menu) -> tuple[tk.Menu, tk.Menu]:
        """Fill a menu with the shared Wad commands.

        Returns the Convert and Textures cascade menus so they stay alive.
        """
        menu.add_command(label="Browse Textures...", command=self.open_browser)
        menu.add_command(label="New Map...", command=self.new_map)
        menu.add_command(label="Run Wad", command=self.run_wad)
        menu.add_separator()
        menu.add_command(label="Add Lump...", command=self.add_lump)
        menu.add_command(label="Import Files...", command=self.import_files)
        menu.add_command(label="Import Directory...", command=self.import_directory)
        menu.add_command(
            label="Import Lumps From Wad...", command=self.import_from_wad
        )
        menu.add_command(label="Import Graphic...", command=self.import_graphic)
        menu.add_command(label="Import Entry Data...", command=self.import_entry_data)
        convert_menu = tk.Menu(menu, tearoff=0)
        convert_menu.add_command(
            label="Convert Selected Graphics...",
            command=self.convert_graphics,
        )
        convert_menu.add_command(
            label="Convert WAV to Doom Sound",
            command=self.convert_wav_to_doom_sound,
        )
        convert_menu.add_command(
            label="Convert Doom Sound to WAV",
            command=self.convert_doom_sound_to_wav,
        )
        menu.add_cascade(label="Convert", menu=convert_menu)
        textures_menu = tk.Menu(menu, tearoff=0)
        textures_menu.add_command(
            label="Create Wall Texture from Selected Patches",
            command=self.create_wall_textures,
        )
        textures_menu.add_command(
            label="Add Selected Patches to PNAMES",
            command=self.add_patches_to_pnames,
        )
        menu.add_cascade(label="Textures", menu=textures_menu)
        menu.add_command(label="Export Selected...", command=self.export_selected)
        menu.add_separator()
        menu.add_command(label="Validate Wad", command=self.validate_wad)
        menu.add_command(
            label="Reload Base Resources", command=self.reload_resources
        )
        return convert_menu, textures_menu

    def _update_map_menu_visibility(self) -> None:
        tab = self.active_tab()
        show = isinstance(tab, (MapTab, Map3DTab))
        if show and not self._map_menu_visible:
            self.menu_bar.insert_cascade(
                2, label="Map", menu=self.map_menu
            )
            self._map_menu_visible = True
        elif not show and self._map_menu_visible:
            self.menu_bar.delete(2)
            self._map_menu_visible = False

    def _bind_shortcuts(self) -> None:
        self.root.bind_class("TNotebook", "<Control-Tab>", lambda _event: None)
        self.root.bind_class(
            "TNotebook", "<Control-Shift-Tab>", lambda _event: None
        )
        self.root.bind_all("<KeyPress>", self._dispatch_global_key, add="+")

    def _safe_focus(self):
        """Return the focused widget, or None if Tk cannot map it.

        Native file dialogs report focus as ``__tk_filedialog``, which is not
        a child of the Python widget tree. ``focus_get()`` then raises KeyError.
        """
        try:
            return self.root.focus_get()
        except (KeyError, tk.TclError):
            return None

    def _focus_outside_editor(self) -> bool:
        try:
            focus = self.root.focus_get()
        except (KeyError, tk.TclError):
            return True
        if focus is None:
            return False
        try:
            return focus.winfo_toplevel() is not self.root
        except tk.TclError:
            return False

    def _dispatch_global_key(self, event) -> Optional[str]:
        if self._focus_outside_editor():
            return None
        action = self.keybindings.action_for_event(event, "global")
        if action is None:
            return None
        if self._text_focused():
            key = str(getattr(event, "keysym", "")).lower()
            printable_keysyms = {
                "space", "comma", "period", "slash", "backslash", "semicolon",
                "apostrophe", "grave", "minus", "equal", "bracketleft",
                "bracketright", "backslash", "quoteleft",
            }
            if len(key) == 1 or key in printable_keysyms:
                return None
            if action.action_id in {
                "app.undo",
                "app.copy",
                "app.cut",
                "app.paste",
                "app.select_all",
            }:
                return None
        self.invoke_key_action(action)
        return "break"

    def invoke_key_action(self, action: KeyAction, target=None) -> None:
        if action.context == "global":
            handler = getattr(self, action.handler or "", None)
            if handler is not None:
                handler(*action.args)
            return
        tab = target if target is not None else self.active_tab()
        valid = (
            action.context == "map2d" and isinstance(tab, MapTab)
        ) or (
            action.context == "visual3d" and isinstance(tab, Map3DTab)
        )
        if not valid:
            return
        handler = getattr(tab, action.handler or "", None)
        if handler is not None:
            handler(*action.args)

    def next_tab(self, _event=None) -> Optional[str]:
        tabs = list(self.notebook.tabs())
        if len(tabs) > 1:
            current = self.notebook.index(self.notebook.select())
            self.notebook.select(tabs[(current + 1) % len(tabs)])
        return "break"

    def _setup_file_drop(self) -> None:
        if TkinterDnD is None or not hasattr(self.root, "drop_target_register"):
            return
        try:
            self.root.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
            self.root.dnd_bind("<<Drop>>", self._on_external_drop)  # type: ignore[attr-defined]
        except Exception:
            return

    # ------------------------------------------------------------------ tabs

    def add_tab(self, widget: tk.Widget, title: Optional[str] = None) -> str:
        tab_id = str(widget)
        if tab_id in self.tabs_by_id:
            self.notebook.tab(tab_id, text=title or widget.tab_title())  # type: ignore[attr-defined]
            self.notebook.select(tab_id)
            return tab_id
        self.tabs_by_id[tab_id] = widget
        self.notebook.add(widget, text=title or widget.tab_title())  # type: ignore[attr-defined]
        if isinstance(widget, WadTab):
            self.wad_tabs.append(widget)
        self.notebook.select(tab_id)
        self.refresh_tab_title(widget)
        self._update_map_menu_visibility()
        return tab_id

    def _tab_widget(self, tab_id: str) -> Optional[tk.Widget]:
        try:
            return self.tabs_by_id.get(tab_id)
        except Exception:
            return None

    def active_tab(self) -> Optional[tk.Widget]:
        selected = self.notebook.select()
        if not selected:
            return None
        return self.tabs_by_id.get(selected)

    def _map_action(self, method: str):
        def action() -> None:
            tab = self.active_tab()
            handler = (
                getattr(tab, method, None)
                if isinstance(tab, (MapTab, Map3DTab))
                else None
            )
            if handler is not None:
                handler()
            else:
                self.set_status("Open a map to use this command")

        return action

    def _map_flip_action(self, horizontal: bool):
        def action() -> None:
            tab = self.active_tab()
            if isinstance(tab, MapTab):
                tab.flip_edit_selection(horizontal)
            else:
                self.set_status("Open a map to use this command")

        return action

    def active_wad_tab(self) -> Optional[WadTab]:
        tab = self.active_tab()
        if isinstance(tab, WadTab):
            return tab
        wad_tab = getattr(tab, "wad_tab", None)
        if isinstance(wad_tab, WadTab):
            return wad_tab
        return None

    def direct_wad_tab(self) -> Optional[WadTab]:
        tab = self.active_tab()
        return tab if isinstance(tab, WadTab) else None

    def refresh_tab_title(self, widget: tk.Widget) -> None:
        tab_id = str(widget)
        if tab_id not in self.tabs_by_id:
            return
        try:
            title = widget.tab_title()  # type: ignore[attr-defined]
        except Exception:
            title = "Tab"
        if getattr(widget, "is_modified", False):
            title = "* " + title
        self.notebook.tab(tab_id, text=title)
        active = self.active_tab()
        if active is widget:
            self.root.title(f"{title} - fcDoomWadTools")

    def update_tab_title(self, tab_id: str) -> None:
        widget = self.tabs_by_id.get(tab_id)
        if widget is not None:
            self.refresh_tab_title(widget)

    def close_tab(self, tab_id: str) -> bool:
        widget = self.tabs_by_id.get(tab_id)
        if widget is None:
            return True
        children = [
            child
            for child in self.tabs_by_id.values()
            if getattr(child, "wad_tab", None) is widget and child is not widget
        ]
        for child in children:
            if hasattr(child, "request_close") and not child.request_close():  # type: ignore[attr-defined]
                return False
        if hasattr(widget, "request_close") and not widget.request_close():  # type: ignore[attr-defined]
            return False
        for child in children:
            self._destroy_tab(str(child))
        self._destroy_tab(tab_id)
        return True

    def _destroy_tab(self, tab_id: str) -> None:
        widget = self.tabs_by_id.pop(tab_id, None)
        if widget is None:
            return
        if isinstance(widget, WadTab):
            if widget in self.wad_tabs:
                self.wad_tabs.remove(widget)
            self.resources.invalidate(widget.wad)
        try:
            self.notebook.forget(tab_id)
        except tk.TclError:
            pass
        try:
            widget.destroy()
        except tk.TclError:
            pass
        active = self.active_tab()
        if active is not None:
            self.refresh_tab_title(active)
        else:
            self.root.title("fcDoomWadTools - Doom WAD Editor")
        self._update_map_menu_visibility()

    def close_active_tab(self, _event=None) -> str:
        selected = self.notebook.select()
        if selected:
            self.close_tab(selected)
        return "break"

    def close_other_tabs(self) -> None:
        active = self.notebook.select()
        for tab_id in list(self.tabs_by_id):
            if tab_id != active:
                if not self.close_tab(tab_id):
                    break

    def _on_tab_changed(self, _event=None) -> None:
        active = self.active_tab()
        if active is not None:
            self.refresh_tab_title(active)
        self._update_edit_state()
        self._update_map_menu_visibility()
        if isinstance(active, Map3DTab):
            active.auto_capture_mouse()

    def _update_edit_state(self) -> None:
        tab = self.active_tab()
        can_edit = isinstance(tab, WadTab)
        state = tk.NORMAL if can_edit else tk.DISABLED
        try:
            self.edit_menu.entryconfigure("Cut", state=state)
            self.edit_menu.entryconfigure("Copy", state=state)
            self.edit_menu.entryconfigure("Paste", state=state)
            self.edit_menu.entryconfigure("Delete", state=state)
            self.edit_menu.entryconfigure("Rename...", state=state)
            self.edit_menu.entryconfigure("Select All", state=state)
        except tk.TclError:
            pass

    def _tab_at_coordinates(self, x: int, y: int) -> Optional[str]:
        try:
            result = self.notebook.tk.call(
                self.notebook._w, "identify", "tab", x, y
            )
            if result == "":
                return None
            index = int(result)
            return self.notebook.tabs()[index]
        except (tk.TclError, ValueError, IndexError):
            return None

    def _on_tab_middle_click(self, event) -> None:
        tab_id = self._tab_at_coordinates(event.x, event.y)
        if tab_id:
            self.close_tab(tab_id)

    def _on_tab_right_click(self, event) -> None:
        tab_id = self._tab_at_coordinates(event.x, event.y)
        if not tab_id:
            return
        self.notebook.select(tab_id)
        self._tab_menu.tk_popup(event.x_root, event.y_root)

    # ------------------------------------------------------------------- files

    def open_wad_dialog(self, _event=None) -> str:
        paths = filedialog.askopenfilenames(
            parent=self.root,
            title="Open Doom WAD",
            initialdir=str(self.prefs.last_folder_path()),
            filetypes=[("Doom WAD files", "*.wad"), ("All files", "*.*")],
        )
        if paths:
            for path in paths:
                self.open_wad(path)
            self.prefs.update_last_folder(paths[0])
            self.prefs.save()
        return "break"

    def open_wad(self, path: str | Path) -> Optional[WadTab]:
        target = Path(path)
        resolved = target.resolve()
        for wad_tab in self.wad_tabs:
            if wad_tab.wad.path is not None and wad_tab.wad.path.resolve() == resolved:
                self.notebook.select(str(wad_tab))
                return wad_tab
        try:
            wad = WadFile.load(target, undo_limit=int(self.prefs.get("undo_limit", 500)))
        except (WadError, OSError) as exc:
            messagebox.showerror("Open WAD", str(exc), parent=self.root)
            return None
        wad_tab = WadTab(self.notebook, self, wad)
        self.add_tab(wad_tab)
        self.prefs.add_recent_file(target)
        self.prefs.update_last_folder(target)
        self.prefs.save()
        self.refresh_recent_menu()
        self.resources.invalidate(wad)
        self.set_status(
            f"Opened {target.name}: {len(wad)} lumps"
        )
        return wad_tab

    def new_wad(self, _event=None) -> str:
        wad = WadFile(kind="PWAD")
        wad_tab = WadTab(self.notebook, self, wad)
        self.add_tab(wad_tab, "Untitled.wad")
        self.set_status("New empty WAD. Add lumps or save it with Ctrl+S.")
        return "break"

    def refresh_recent_menu(self) -> None:
        self.recent_menu.delete(0, tk.END)
        recent = self.prefs.get("recent_files", [])
        if not recent:
            self.recent_menu.add_command(label="(no recent files)", state=tk.DISABLED)
            return
        for path in recent:
            self.recent_menu.add_command(
                label=path,
                command=lambda value=path: self.open_wad(value),
            )

    def save_active(self, _event=None) -> str:
        tab = self.active_tab()
        if tab is not None and hasattr(tab, "save"):
            tab.save()  # type: ignore[attr-defined]
        return "break"

    def save_active_as(self, _event=None) -> str:
        tab = self.active_tab()
        if tab is not None and hasattr(tab, "save_as"):
            tab.save_as()  # type: ignore[attr-defined]
        elif tab is not None and hasattr(tab, "save"):
            tab.save()  # type: ignore[attr-defined]
        return "break"

    def save_all(self, _event=None) -> str:
        saved = 0
        failed = 0
        seen: set[int] = set()
        for tab_id in list(self.tabs_by_id):
            tab = self.tabs_by_id.get(tab_id)
            wad_tab = tab if isinstance(tab, WadTab) else getattr(tab, "wad_tab", None)
            if not isinstance(wad_tab, WadTab):
                continue
            identity = id(wad_tab)
            if identity in seen:
                continue
            seen.add(identity)
            if wad_tab.wad.is_modified:
                if wad_tab.save():
                    saved += 1
                else:
                    failed += 1
        self.set_status(
            f"Save All: {saved} saved"
            + (f", {failed} failed/cancelled" if failed else "")
        )
        return "break"

    def close_all(self, _event=None) -> str:
        for tab_id in list(self.tabs_by_id):
            if not self.close_tab(tab_id):
                self.set_status("Close All cancelled")
                return "break"
        self.set_status("Closed all tabs")
        return "break"

    def show_undo_history(self, _event=None) -> str:
        wad_tab = self.active_wad_tab()
        if not isinstance(wad_tab, WadTab):
            messagebox.showinfo(
                "Undo History",
                "Open a WAD to view its undo history.",
                parent=self.root,
            )
            return "break"
        commands = wad_tab.wad.undo.commands
        pointer = wad_tab.wad.undo.pointer
        lines: List[str] = []
        for index, command in enumerate(commands):
            marker = ">"
            if index >= pointer:
                marker = " "
            description = getattr(command, "description", "Edit")
            lines.append(f"{marker} {index + 1}. {description}")
        messagebox.showinfo(
            "Undo History",
            "\n".join(lines) if lines else "No edits in the undo history.",
            parent=self.root,
        )
        return "break"

    # ------------------------------------------------------------------ lumps

    def open_lump(
        self,
        wad_tab: WadTab,
        index: int,
        force_view: Optional[str] = None,
    ) -> None:
        if index < 0 or index >= len(wad_tab.wad.lumps):
            return
        lump = wad_tab.wad.lumps[index]
        groups = wad_tab.wad.map_groups()
        group = group_for_lump(groups, index)
        if group is not None and force_view is None:
            if index == group.marker_index:
                self._open_map_tab(wad_tab, group)
                return
            self._open_map_tab(wad_tab, group)
            return
        detection = detect_lump(lump, wad_tab.namespaces[index] if index < len(wad_tab.namespaces) else None)
        viewer = force_view or detection.viewer
        title = lump.name
        try:
            if viewer == "text":
                self._open_text_tab(wad_tab, index, lump, title)
            elif viewer == "palette":
                self._open_palette_tab(wad_tab, index, lump, title)
            elif viewer == "image":
                self._open_image_tab(wad_tab, index, lump, detection, title)
            else:
                self._open_hex_tab(wad_tab, lump, detection, title)
        except (FCError, OSError, ValueError) as exc:
            messagebox.showerror("Open Lump", str(exc), parent=self.root)

    def _open_text_tab(self, wad_tab: WadTab, index: int, lump: Lump, title: str) -> None:
        original_name = lump.name

        def save_text(data: bytes) -> bool:
            current = wad_tab.resolve_lump_index(lump, original_name)
            if current is None:
                messagebox.showerror(
                    "Save Text",
                    "The lump was moved, renamed or deleted. Reopen it and try again.",
                    parent=self.root,
                )
                return False
            wad_tab.wad.replace_lump_data(
                current, data, description=f"Edit {original_name}"
            )
            wad_tab.refresh()
            wad_tab._after_edit(f"Edited {original_name}")
            self.resources.invalidate(wad_tab.wad)
            return True

        tab = TextViewerTab(
            self.notebook, self, wad_tab, f"{title} (text)", lump, index, save_text
        )
        self.add_tab(tab)

    def _open_palette_tab(
        self, wad_tab: WadTab, index: int, lump: Lump, title: str
    ) -> None:
        original_name = lump.name

        def save_palette(data: bytes) -> bool:
            current = wad_tab.resolve_lump_index(lump, original_name)
            if current is None:
                messagebox.showerror(
                    "Save Palette",
                    "The palette lump was moved or deleted. Reopen it and try again.",
                    parent=self.root,
                )
                return False
            wad_tab.wad.replace_lump_data(
                current, data, description=f"Edit {original_name}"
            )
            wad_tab.refresh()
            wad_tab._after_edit(f"Edited palette {original_name}")
            self.resources.invalidate(wad_tab.wad)
            return True

        tab = PaletteViewerTab(
            self.notebook,
            self,
            wad_tab,
            f"{title} (palette)",
            lump.data,
            save_palette,
            lump_index=index,
        )
        self.add_tab(tab)

    def _open_image_tab(
        self,
        wad_tab: WadTab,
        index: int,
        lump: Lump,
        detection,
        title: str,
    ) -> None:
        palettes = self.resources.palette_set(wad_tab.wad)
        lump_type = detection.lump_type.id
        if lump_type in ("patch", "sprite"):
            patch = self.resources.patch_image(wad_tab.wad, lump.name)
            if patch is None:
                raise GfxError(f"Could not decode patch {lump.name}")
            provider = lambda palette_index: patch_to_image(patch, palettes, palette_index)
            metadata = f"{patch.width}x{patch.height} patch, offsets {patch.left_offset},{patch.top_offset}"
        elif lump_type == "flat":
            flat = self.resources.flat_image(wad_tab.wad, lump.name)
            if flat is None:
                raise GfxError(f"Could not decode flat {lump.name}")
            provider = lambda palette_index: flat_to_image(flat, palettes, palette_index)
            metadata = f"{flat.width}x{flat.height} flat"
        elif lump_type == "image_file":
            image = load_image(lump.data)
            provider = lambda _palette_index: image
            metadata = f"{image.width}x{image.height} {detection.details}"
        else:
            raise GfxError(f"Unsupported image type for {lump.name}")
        tab = ImageViewerTab(
            self.notebook,
            self,
            wad_tab,
            f"{title} (image)",
            provider,
            palettes,
            metadata,
        )
        self.add_tab(tab)

    def _open_hex_tab(self, wad_tab: WadTab, lump: Lump, detection, title: str) -> None:
        tab = HexViewerTab(
            self.notebook,
            self,
            wad_tab,
            f"{title} (data)",
            lump.data,
            detection.details,
        )
        self.add_tab(tab)

    def open_map_3d(self, map_tab: MapTab) -> None:
        if not MAP3D_AVAILABLE:
            messagebox.showinfo(
                "3D View",
                "Neither OpenGL (PyOpenGL) nor pygame is available. Install "
                "requirements-3d.txt to use the 3D preview.",
                parent=self.root,
            )
            return
        for widget in self.tabs_by_id.values():
            if isinstance(widget, Map3DTab) and widget.map_tab is map_tab:
                widget._capture_desired = True
                self.notebook.select(str(widget))
                widget.after(50, widget._try_capture)
                return
        tab = Map3DTab(self.notebook, self, map_tab.wad_tab, map_tab)
        self.add_tab(tab)

    def open_browser(self, _event=None) -> Optional[str]:
        wad_tab = self.active_wad_tab()
        if not isinstance(wad_tab, WadTab):
            self.set_status("Open a WAD before browsing textures")
            return None
        for widget in self.tabs_by_id.values():
            if isinstance(widget, BrowserTab) and widget.wad_tab is wad_tab:
                self.notebook.select(str(widget))
                return "break"
        tab = BrowserTab(self.notebook, self, wad_tab)
        self.add_tab(tab)
        return "break"

    def open_resource(self, wad_tab: WadTab, name: str, category: str) -> None:
        palettes = self.resources.palette_set(wad_tab.wad)
        try:
            if category == "Textures":
                patch = self.resources.composite_texture(wad_tab.wad, name)
                if patch is None:
                    raise GfxError(f"Texture {name} is not defined")
                provider = lambda palette_index: patch_to_image(patch, palettes, palette_index)
                metadata = f"{patch.width}x{patch.height} composite texture"
                suffix = "texture"
            elif category == "Flats":
                flat = self.resources.flat_image(wad_tab.wad, name)
                if flat is None:
                    raise GfxError(f"Flat {name} could not be decoded")
                provider = lambda palette_index: flat_to_image(flat, palettes, palette_index)
                metadata = f"{flat.width}x{flat.height} flat"
                suffix = "flat"
            else:
                patch = self.resources.patch_image(wad_tab.wad, name)
                if patch is None:
                    raise GfxError(f"Patch {name} could not be decoded")
                provider = lambda palette_index: patch_to_image(patch, palettes, palette_index)
                metadata = (
                    f"{patch.width}x{patch.height} patch, offsets "
                    f"{patch.left_offset},{patch.top_offset}"
                )
                suffix = "sprite" if category == "Sprites" else "patch"
        except GfxError as exc:
            messagebox.showerror("Open Resource", str(exc), parent=self.root)
            return
        tab = ImageViewerTab(
            self.notebook,
            self,
            wad_tab,
            f"{name} ({suffix})",
            provider,
            palettes,
            metadata,
        )
        self.add_tab(tab)

    def _open_map_tab(self, wad_tab: WadTab, group) -> None:
        if group.format != "doom":
            messagebox.showinfo(
                "Open Map",
                f"Map {group.marker_name} is in {group.format.upper()} format. "
                "Only Doom binary maps are editable in this build.",
                parent=self.root,
            )
            return
        for widget in self.tabs_by_id.values():
            if (
                isinstance(widget, MapTab)
                and widget.wad_tab is wad_tab
                and widget.marker_name.upper() == group.marker_name.upper()
            ):
                self.notebook.select(str(widget))
                return
        try:
            tab = MapTab(self.notebook, self, wad_tab, group, wad_tab.wad)
        except (MapError, MapFormatError) as exc:
            messagebox.showerror("Open Map", str(exc), parent=self.root)
            return
        self.add_tab(tab)

    # ----------------------------------------------------------------- edit ops

    def _text_focused(self) -> bool:
        focus = self._safe_focus()
        return isinstance(focus, (tk.Text, ttk.Entry, ttk.Combobox, tk.Entry))

    def undo(self, _event=None) -> Optional[str]:
        tab = self.active_tab()
        if isinstance(tab, MapTab):
            tab.undo()
            return None
        if isinstance(tab, TextViewerTab):
            try:
                tab.text.edit_undo()
            except tk.TclError:
                pass
            return None
        if isinstance(tab, PaletteViewerTab):
            return None
        if not isinstance(tab, WadTab):
            return None
        if tab.wad.undo.undo():
            tab.refresh()
            tab._after_edit("Undo")
            self.resources.invalidate(tab.wad)
        return None

    def redo(self, _event=None) -> Optional[str]:
        tab = self.active_tab()
        if isinstance(tab, MapTab):
            tab.redo()
            return None
        if isinstance(tab, TextViewerTab):
            try:
                tab.text.edit_redo()
            except tk.TclError:
                pass
            return None
        if not isinstance(tab, WadTab):
            return None
        if tab.wad.undo.redo():
            tab.refresh()
            tab._after_edit("Redo")
            self.resources.invalidate(tab.wad)
        return None

    def copy(self, _event=None) -> Optional[str]:
        if self._text_focused():
            return None
        tab = self.active_tab()
        if isinstance(tab, MapTab):
            tab.copy_selection()
            return "break"
        wad_tab = self.direct_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.copy_selection()
        return "break"

    def cut(self, _event=None) -> Optional[str]:
        if self._text_focused():
            return None
        tab = self.active_tab()
        if isinstance(tab, MapTab):
            tab.cut_selection()
            return "break"
        wad_tab = self.direct_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.cut_selection()
        return "break"

    def paste(self, _event=None) -> Optional[str]:
        if self._text_focused():
            return None
        tab = self.active_tab()
        if isinstance(tab, MapTab):
            tab.paste_selection()
            return "break"
        wad_tab = self.direct_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.paste_clipboard()
        return "break"

    def delete(self, _event=None) -> Optional[str]:
        if self._text_focused():
            return None
        tab = self.active_tab()
        if isinstance(tab, MapTab):
            tab.delete_selected()
            return "break"
        wad_tab = self.direct_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.delete_selection()
        return "break"

    def rename(self, _event=None) -> Optional[str]:
        if self._text_focused():
            return None
        tab = self.active_tab()
        if isinstance(tab, MapTab):
            return "break"
        wad_tab = self.direct_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.rename_selected()
        return "break"

    def select_all(self, _event=None) -> Optional[str]:
        if self._text_focused():
            return None
        tab = self.active_tab()
        if isinstance(tab, MapTab):
            tab.select_all()
            return "break"
        wad_tab = self.direct_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab._set_selection(set(wad_tab.visible_indices))
        return "break"

    def focus_find(self, _event=None) -> Optional[str]:
        tab = self.active_tab()
        if isinstance(tab, TextViewerTab):
            tab._open_find()
            return "break"
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.focus_filter()
            return "break"
        return None

    def grid_smaller(self, _event=None) -> Optional[str]:
        if self._text_focused():
            return None
        tab = self.active_tab()
        if isinstance(tab, MapTab):
            tab.shrink_grid()
            return "break"
        return None

    def grid_larger(self, _event=None) -> Optional[str]:
        if self._text_focused():
            return None
        tab = self.active_tab()
        if isinstance(tab, MapTab):
            tab.grow_grid()
            return "break"
        return None

    def new_map(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.new_map()

    def add_lump(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.add_lump()

    def import_files(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.import_files()

    def import_directory(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.import_directory()

    def import_from_wad(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.import_from_wad()

    def import_graphic(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.import_graphic()

    def import_entry_data(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.import_entry_data()

    def convert_graphics(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.convert_graphics()

    def create_wall_textures(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.create_wall_textures()

    def add_patches_to_pnames(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.add_patches_to_pnames()

    def convert_wav_to_doom_sound(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.convert_wav_to_doom_sound()

    def convert_doom_sound_to_wav(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.convert_doom_sound_to_wav()

    def export_selected(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.export_selected()

    def run_wad(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.run_wad()
        else:
            self.set_status("Open a WAD before running it")

    def validate_wad(self) -> None:
        wad_tab = self.active_wad_tab()
        if isinstance(wad_tab, WadTab):
            wad_tab.validate_wad()

    def reload_resources(self) -> None:
        self.resources.reload_base()
        self.resources.invalidate_all()
        self.set_status("Reloaded base resources")
        if self.resources.base_errors:
            messagebox.showwarning(
                "Resources",
                "\n".join(self.resources.base_errors),
                parent=self.root,
            )

    def show_preferences(self, _event=None) -> Optional[str]:
        dialog = PreferencesDialog(self.root, self)
        self.root.wait_window(dialog)
        if dialog.result:
            self.resources.reload_base()
            self.resources.invalidate_all()
            for widget in self.tabs_by_id.values():
                if isinstance(widget, MapTab):
                    widget.reload_preferences()
                elif isinstance(widget, Map3DTab):
                    widget.reload_preferences()
            self.set_status("Preferences saved")
        return "break"

    # -------------------------------------------------------------------- misc

    def set_status(self, message: str) -> None:
        self._last_status = message
        self.status_label.configure(text=message)

    def show_about(self) -> None:
        messagebox.showinfo(
            "About fcDoomWadTools",
            "fcDoomWadTools 0.1.0\n\n"
            "A Tkinter Doom WAD editor inspired by SLADE, Ultimate Doom Builder "
            "and fcQuakeWadTools.\n\n"
            "Core features: WAD browsing/editing, lump viewers, texture and "
            "palette tools. Map editing is in development.",
            parent=self.root,
        )

    def _restore_geometry(self) -> None:
        geometry = self.prefs.get("window_geometry", "")
        if geometry:
            try:
                self.root.geometry(geometry)
            except tk.TclError:
                pass

    def _save_geometry(self) -> None:
        try:
            self.prefs.set("window_geometry", self.root.geometry())
        except tk.TclError:
            pass

    def on_closing(self) -> None:
        for tab_id in list(self.tabs_by_id):
            if not self.close_tab(tab_id):
                return
        self._save_geometry()
        self.prefs.save()
        self.root.destroy()

    # --------------------------------------------------------------------- DnD

    def _parse_dropped_paths(self, data: str) -> List[Path]:
        paths: List[Path] = []
        try:
            candidates = self.root.tk.splitlist(data)
        except tk.TclError:
            candidates = [part for part in data.replace("\n", " ").split() if part]
        for candidate in candidates:
            candidate = candidate.strip()
            if candidate.startswith("{") and candidate.endswith("}"):
                candidate = candidate[1:-1]
            if candidate.startswith("file://"):
                parsed = urlparse(candidate)
                candidate = unquote(parsed.path)
                if candidate.startswith("/") and len(candidate) > 3 and candidate[2] == ":":
                    candidate = candidate[1:]
            if candidate:
                path = Path(candidate)
                if path.exists():
                    paths.append(path)
        return paths

    def _on_external_drop(self, event) -> None:
        try:
            paths = self._parse_dropped_paths(event.data)  # type: ignore[attr-defined]
        except AttributeError:
            return
        if not paths:
            return
        wad_tab = self.active_wad_tab()
        wad_paths = [path for path in paths if path.suffix.lower() == ".wad"]
        other_paths = [path for path in paths if path.suffix.lower() != ".wad"]
        if wad_paths:
            for path in wad_paths:
                self.open_wad(path)
        if other_paths:
            if isinstance(wad_tab, WadTab):
                wad_tab.import_paths([str(path) for path in other_paths])
            else:
                self.set_status("Open or select a WAD tab before dropping files")


def run() -> None:
    if TkinterDnD is not None:
        root = TkinterDnD.Tk()
    else:
        root = tk.Tk()
    app = FCWadEditor(root)
    root._fcdoomwad_app = app  # type: ignore[attr-defined]
    root.mainloop()
