from __future__ import annotations

import shutil
import time
import tkinter as tk
import wave
from types import SimpleNamespace

import pytest

from fcdoomwad.prefs import Preferences
from fcdoomwad.ui.app import FCWadEditor
from fcdoomwad.ui.browser_tab import BrowserTab
from fcdoomwad.ui.map_tab import MapTab
from fcdoomwad.ui.viewers import (
    HexViewerTab,
    ImageViewerTab,
    PaletteViewerTab,
    TextViewerTab,
)
from fcdoomwad.ui.wad_tab import WadTab
from fcdoomwad.errors import GfxError


@pytest.fixture(scope="module")
def root():
    try:
        window = tk.Tk()
    except tk.TclError:
        pytest.skip("No Tk display available")
    window.withdraw()
    yield window
    window.destroy()


def make_editor(root, tmp_path):
    return FCWadEditor(root, Preferences(tmp_path / "options.cfg"))


def collect(editor, cls):
    return [tab for tab in editor.tabs_by_id.values() if isinstance(tab, cls)]


@pytest.mark.ui
def test_open_wad_and_viewers(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "test.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    assert isinstance(tab, WadTab)
    assert tab.wad.find_lump("MAP01") >= 0
    assert len(tab.wad) == 27
    editor.open_lump(tab, tab.wad.find_lump("PLAYPAL"))
    editor.open_lump(tab, tab.wad.find_lump("DEHACKED"))
    editor.open_lump(tab, tab.wad.find_lump("PATCH1"))
    editor.open_lump(tab, tab.wad.find_lump("FLOOR1"))
    editor.open_lump(tab, tab.wad.find_lump("BINARY"))
    editor.open_browser()
    root.update_idletasks()
    assert len(collect(editor, PaletteViewerTab)) == 1
    assert len(collect(editor, TextViewerTab)) == 1
    assert len(collect(editor, ImageViewerTab)) >= 2
    assert len(collect(editor, HexViewerTab)) >= 1
    assert len(collect(editor, BrowserTab)) == 1
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_wad_editing_roundtrip(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    first = tmp_path / "first.wad"
    second = tmp_path / "second.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", first)
    shutil.copy(fixture_dir / "minimal_pwad.wad", second)
    tab_a = editor.open_wad(first)
    tab_b = editor.open_wad(second)
    index = tab_a.wad.find_lump("PNAMES")
    tab_a._set_selection({index})
    tab_a.copy_selection()
    assert [lump.name for lump in editor.clipboard_lumps] == ["PNAMES"]
    editor.notebook.select(str(tab_b))
    tab_b.paste_clipboard()
    assert len(tab_b.wad) == 28
    assert tab_b.wad.is_modified
    editor.undo()
    assert len(tab_b.wad) == 27
    assert not tab_b.wad.is_modified
    tab_a._set_selection({tab_a.wad.find_lump("README")})
    editor.notebook.select(str(tab_a))
    tab_a._move_selection(0)
    assert tab_a.wad.lumps[0].name == "README"
    editor.undo()
    assert tab_a.wad.lumps[0].name == "PLAYPAL"
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_text_and_palette_saves(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "edit.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("DEHACKED"))
    text_tab = collect(editor, TextViewerTab)[0]
    text_tab.text.insert(tk.END, "\nedited\n")
    text_tab._on_modified()
    assert text_tab.save()
    assert tab.wad.lumps[tab.wad.find_lump("DEHACKED")].data.endswith(b"edited\n")
    editor.open_lump(tab, tab.wad.find_lump("PLAYPAL"))
    palette_tab = collect(editor, PaletteViewerTab)[0]
    palette_tab.palette_set.palettes[0][3] = (1, 2, 3)
    palette_tab._modified = True
    assert palette_tab.save()
    assert tab.wad.lumps[tab.wad.find_lump("PLAYPAL")].data[9:12] == b"\x01\x02\x03"
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_text_save_rejects_unrepresentable_encoding(
    root, tmp_path, fixture_dir, monkeypatch
) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "text-encoding.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    lump_index = tab.wad.find_lump("DEHACKED")
    original = tab.wad.lumps[lump_index].data
    editor.open_lump(tab, lump_index)
    text_tab = collect(editor, TextViewerTab)[0]
    text_tab._encoding = "ascii"
    text_tab.text.insert(tk.END, "\u00e9")
    text_tab._on_modified()

    errors = []
    monkeypatch.setattr(
        "fcdoomwad.ui.viewers.messagebox.showerror",
        lambda _title, message, parent=None: errors.append(message),
    )
    assert not text_tab.save()
    assert errors
    assert tab.wad.lumps[lump_index].data == original
    text_tab._modified = False
    text_tab.revert()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_external_text_edit_reimports_through_undo(
    root, tmp_path, fixture_dir, monkeypatch
) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "external-edit.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    lump_index = tab.wad.find_lump("DEHACKED")
    editor.open_lump(tab, lump_index)
    text_tab = collect(editor, TextViewerTab)[0]
    editor.prefs.set("external_editor", "editor {file}")
    monkeypatch.setattr(
        "fcdoomwad.external_edit.ExternalEditSession.launch",
        lambda _session, _command: SimpleNamespace(),
    )

    text_tab.open_external()
    assert text_tab._external_session is not None
    text_tab._external_session.path.write_bytes(b"externally edited\n")
    text_tab._poll_external()
    assert tab.wad.lumps[lump_index].data == b"externally edited\n"
    assert tab.wad.undo.undo()
    assert tab.wad.lumps[lump_index].data != b"externally edited\n"
    text_tab.stop_external_watch()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_p1_5_hex_navigation_and_numeric_inspection(
    root, tmp_path, fixture_dir
) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "lump-operations.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    viewer = HexViewerTab(
        root,
        editor,
        tab,
        "HEX",
        b"\x01\x02\x03\x04\x05\x06\x07\x08" * 25000,
        "large binary",
    )
    viewer.offset_var.set("65536")
    viewer._jump_to_offset()
    assert viewer.page_offset == 65536
    assert viewer.text.get("1.0", "5.0")
    viewer._next_page()
    assert viewer.page_offset == 131072
    viewer._previous_page()
    assert viewer.page_offset == 65536
    viewer.offset_var.set("0")
    viewer._jump_to_offset()
    assert "u16=" in viewer.inspector_label.cget("text")
    viewer.destroy()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_p1_7_save_all_close_all_and_undo_history(
    root, tmp_path, fixture_dir, monkeypatch
) -> None:
    editor = make_editor(root, tmp_path)
    first = tmp_path / "first-save-all.wad"
    second = tmp_path / "second-save-all.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", first)
    shutil.copy(fixture_dir / "minimal_pwad.wad", second)
    tab_a = editor.open_wad(first)
    tab_b = editor.open_wad(second)
    tab_a.wad.insert_lumps(len(tab_a.wad), [tab_a.wad.lumps[0].clone()], "Test edit")
    tab_b.wad.insert_lumps(len(tab_b.wad), [tab_b.wad.lumps[0].clone()], "Test edit")

    monkeypatch.setattr(
        "fcdoomwad.ui.wad_tab.messagebox.showerror",
        lambda _title, _message, parent=None: None,
    )
    assert editor.save_all() == "break"
    assert not tab_a.wad.is_modified
    assert not tab_b.wad.is_modified

    tab_a.wad.insert_lumps(len(tab_a.wad), [tab_a.wad.lumps[0].clone()], "History edit")
    editor.notebook.select(str(tab_a))
    monkeypatch.setattr(
        "fcdoomwad.ui.app.messagebox.showinfo",
        lambda _title, _message, parent=None: None,
    )
    editor.show_undo_history()

    monkeypatch.setattr(
        "fcdoomwad.ui.app.messagebox.askyesnocancel",
        lambda _title, _message, parent=None: False,
    )
    assert editor.close_all() == "break"
    assert not editor.tabs_by_id


@pytest.mark.ui
def test_p1_4_lump_operations(root, tmp_path, fixture_dir, monkeypatch) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "lump-operations.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    readme = tab.wad.find_lump("README")
    dehacked = tab.wad.find_lump("DEHACKED")
    tab._set_selection({readme, dehacked})
    tab.move_selected_down()
    assert tab.wad.is_modified

    tab._set_selection({readme, dehacked})
    tab.move_selected_up()

    tab._set_selection({readme, dehacked})
    tab.sort_selected()
    assert tab.wad.find_lump("README") >= 0
    assert tab.wad.find_lump("DEHACKED") >= 0
    readme = tab.wad.find_lump("README")
    dehacked = tab.wad.find_lump("DEHACKED")

    tab._set_selection({readme})
    tab.toggle_bookmark()
    bookmarks = editor.prefs.get("lump_bookmarks", [])
    assert any(entry.get("name") == "README" for entry in bookmarks)
    tab.toggle_bookmark()
    assert not any(
        entry.get("name") == "README"
        for entry in editor.prefs.get("lump_bookmarks", [])
    )

    tab._set_selection({dehacked})
    original = tab.wad.lumps[dehacked].data
    tab.wad.replace_lump_data(dehacked, b"changed", name="DEHACKED")
    monkeypatch.setattr(
        "fcdoomwad.ui.wad_tab.messagebox.askyesno",
        lambda _title, _message, parent=None: True,
    )
    tab.revert_selected()
    assert tab.wad.lumps[dehacked].data == original

    tab.open_selected()
    root.update_idletasks()
    assert collect(editor, TextViewerTab)

    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_invalid_palette_viewer_fails_closed(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "invalid-palette.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)

    with pytest.raises(GfxError):
        PaletteViewerTab(
            root,
            editor,
            tab,
            "invalid (palette)",
            b"not-a-palette",
            lambda _data: True,
            lump_index=0,
        )
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_map_texture_and_thing_previews(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.ui.widgets.texture_picker import TexturePickerWidget

    editor = make_editor(root, tmp_path)
    source = tmp_path / "preview.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    line = next(
        line for line in map_tab.map.linedefs if line.front is not None
    )
    map_tab.selected = {line}
    map_tab._populate_properties()
    root.update()
    pickers = [
        widget
        for widget in map_tab.props_frame.winfo_children()
        if isinstance(widget, TexturePickerWidget)
    ]
    assert pickers
    assert any(picker._photo is not None for picker in pickers)
    thing = map_tab.map.things[0]
    map_tab.mode = "things"
    map_tab.selected = {thing}
    map_tab._populate_properties()
    root.update()
    assert map_tab._thing_preview_photo is not None
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_texture_chooser_populates_without_grab(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.ui.dialogs.texture_chooser import TextureChooserDialog

    editor = make_editor(root, tmp_path)
    source = tmp_path / "chooser.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    dialog = TextureChooserDialog(root, editor, tab, "wall", current="-")
    root.update()
    assert dialog._tiles
    dialog.destroy()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_texture_chooser_uses_cached_thumbnails(
    root, tmp_path, fixture_dir, monkeypatch
) -> None:
    from fcdoomwad.ui.dialogs.texture_chooser import TextureChooserDialog

    editor = make_editor(root, tmp_path)
    source = tmp_path / "chooser_cache.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    calls = []
    original = TextureChooserDialog._make_thumbnail

    def counting(self, name):
        calls.append(name.upper())
        return original(self, name)

    monkeypatch.setattr(TextureChooserDialog, "_make_thumbnail", counting)
    first = TextureChooserDialog(root, editor, tab, "wall", current="-")
    first._cancel_pending()
    photo = first._thumbnail("TESTWALL")
    assert photo is not None
    first.destroy()

    second = TextureChooserDialog(root, editor, tab, "wall", current="-")
    second._cancel_pending()
    assert second._thumbnail("TESTWALL") is photo
    assert calls.count("TESTWALL") == 1
    second.destroy()

    editor.resources.invalidate(tab.wad)
    third = TextureChooserDialog(root, editor, tab, "wall", current="-")
    third._cancel_pending()
    assert third._thumbnail("TESTWALL") is not photo
    assert calls.count("TESTWALL") == 2
    third.destroy()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_texture_chooser_places_used_textures_first(
    root, tmp_path, fixture_dir, monkeypatch
) -> None:
    from fcdoomwad.ui.dialogs.texture_chooser import TextureChooserDialog

    editor = make_editor(root, tmp_path)
    source = tmp_path / "chooser_used.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    assert map_tab.used_texture_names("wall") == {"TESTWALL"}
    assert map_tab.used_texture_names("flat") == {"FLOOR1"}
    monkeypatch.setattr(
        editor.resources,
        "texture_names",
        lambda _wad: ["ALPHA", "TESTWALL", "ZETA"],
    )
    dialog = TextureChooserDialog(
        root,
        editor,
        tab,
        "wall",
        current="-",
        used_texture_provider=map_tab.used_texture_names,
    )
    assert not dialog.used_first_var.get()
    dialog._cancel_pending()
    assert [name for name, _frame, _image, _text in dialog._tiles] == [
        "-",
        "ALPHA",
        "TESTWALL",
        "ZETA",
    ]
    dialog.used_first_var.set(True)
    dialog._used_first_changed()
    dialog._cancel_pending()
    assert [name for name, _frame, _image, _text in dialog._tiles] == [
        "-",
        "TESTWALL",
        "ALPHA",
        "ZETA",
    ]
    dialog.destroy()
    reopened = TextureChooserDialog(
        root,
        editor,
        tab,
        "wall",
        current="-",
        used_texture_provider=map_tab.used_texture_names,
    )
    assert reopened.used_first_var.get()
    reopened._cancel_pending()
    reopened.destroy()
    assert Preferences(editor.prefs.path).get("texture_chooser_used_first")
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_keybind_dialog_saves_custom_chord(root, tmp_path) -> None:
    from types import SimpleNamespace

    from fcdoomwad.ui.actions import KEY_ACTIONS, KeyBindingManager
    from fcdoomwad.ui.dialogs.keybinds import KeybindsDialog

    editor = make_editor(root, tmp_path)
    dialog = KeybindsDialog(root, editor)
    dialog.tree.selection_set("map2d.vertices")
    dialog._start_capture()
    dialog._capture_key(SimpleNamespace(keysym="i", state=0))
    action_def = next(
        action for action in KEY_ACTIONS if action.action_id == "map2d.vertices"
    )
    assert dialog._binding_for(action_def) == "i"
    dialog._save()
    assert Preferences(editor.prefs.path).get("keybinds")["map2d.vertices"] == "i"
    action, translated = KeyBindingManager(editor.prefs).translate_event(
        SimpleNamespace(keysym="i", state=0), "map2d"
    )
    assert action is not None and action.action_id == "map2d.vertices"
    assert translated.keysym == "v"


@pytest.mark.ui
def test_custom_global_keybind_dispatches_action(root, tmp_path) -> None:
    from types import SimpleNamespace

    editor = make_editor(root, tmp_path)
    editor.prefs.set("keybinds", {"app.about": "Ctrl+Alt+F12"})
    called = []
    editor.show_about = lambda: called.append("about")
    result = editor._dispatch_global_key(
        SimpleNamespace(keysym="F12", state=0x000C)
    )
    assert result == "break"
    assert called == ["about"]


@pytest.mark.ui
def test_file_dialog_focus_does_not_crash_global_keys(root, tmp_path) -> None:
    editor = make_editor(root, tmp_path)
    editor.prefs.set("keybinds", {"app.about": "Ctrl+Alt+F12"})
    called = []
    editor.show_about = lambda: called.append("about")

    def missing_file_dialog():
        raise KeyError("__tk_filedialog")

    editor.root.focus_get = missing_file_dialog
    result = editor._dispatch_global_key(
        SimpleNamespace(keysym="F12", state=0x000C)
    )
    assert result is None
    assert called == []
    assert editor._text_focused() is False


@pytest.mark.ui
def test_preferences_saves_visual_overlay_color_and_alpha(root, tmp_path) -> None:
    from fcdoomwad.ui.dialogs.preferences import PreferencesDialog

    editor = make_editor(root, tmp_path)
    dialog = PreferencesDialog(root, editor)
    dialog.visual_highlight_color_var.set("#112233")
    dialog.visual_highlight_alpha_var.set(25)
    dialog.visual_selection_color_var.set("#aabbcc")
    dialog.visual_selection_alpha_var.set(75)
    dialog._save()
    assert editor.prefs.get("visual_highlight_color") == "#112233"
    assert editor.prefs.get("visual_highlight_alpha") == 0.25
    assert editor.prefs.get("visual_selection_color") == "#aabbcc"
    assert editor.prefs.get("visual_selection_alpha") == 0.75


@pytest.mark.ui
def test_preferences_saves_visual_overlay_color_and_alpha(root, tmp_path) -> None:
    from fcdoomwad.ui.dialogs.preferences import PreferencesDialog

    editor = make_editor(root, tmp_path)
    dialog = PreferencesDialog(root, editor)
    dialog.visual_highlight_color_var.set("#112233")
    dialog.visual_highlight_alpha_var.set(25)
    dialog.visual_selection_color_var.set("#aabbcc")
    dialog.visual_selection_alpha_var.set(75)
    dialog._save()
    assert editor.prefs.get("visual_highlight_color") == "#112233"
    assert editor.prefs.get("visual_highlight_alpha") == 0.25
    assert editor.prefs.get("visual_selection_color") == "#aabbcc"
    assert editor.prefs.get("visual_selection_alpha") == 0.75


@pytest.mark.ui
def test_map_properties_auto_apply(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.ui.widgets.texture_picker import TexturePickerWidget

    editor = make_editor(root, tmp_path)
    source = tmp_path / "auto_apply.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    line = next(line for line in map_tab.map.linedefs if line.front is not None)
    map_tab.selected = {line}
    map_tab._populate_properties()
    root.update()

    def walk(widget):
        result = []
        for child in widget.winfo_children():
            result.append(child)
            result.extend(walk(child))
        return result

    buttons = [
        str(widget.cget("text"))
        for widget in walk(map_tab.props_frame)
        if widget.winfo_class() == "TButton"
    ]
    assert "Apply Changes" not in buttons
    map_tab._prop_vars["tag"].set("5")
    map_tab._commit_properties()
    assert line.tag == 5
    picker = next(
        widget
        for widget in walk(map_tab.props_frame)
        if isinstance(widget, TexturePickerWidget)
        and widget.variable is map_tab._prop_vars["front_middle"]
    )
    picker.variable.set("-")
    picker.on_change()
    root.update()
    assert line.front.middle == "-"
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_thing_type_and_flag_properties(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "thing_props.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    thing = map_tab.map.things[0]
    thing.type = 1
    thing.flags = 7
    map_tab.selected = {thing}
    map_tab._populate_properties()
    root.update()
    checks = {
        bit: variable for bit, variable in map_tab._flag_checks["flags"]
    }
    assert set(checks) == {1, 2, 4, 8, 16}
    assert checks[1].get() and checks[2].get() and checks[4].get()
    checks[4].set(False)
    map_tab._toggle_flag("flags", 4, checks[4])
    assert map_tab._prop_vars["flags"].get() == "3"
    assert thing.flags == 3

    def walk(widget):
        result = []
        for child in widget.winfo_children():
            result.append(child)
            result.extend(walk(child))
        return result

    combos = [
        widget
        for widget in walk(map_tab.props_frame)
        if widget.winfo_class() == "TCombobox"
    ]
    assert len(combos) == 1
    combo = combos[0]
    values = combo.cget("values")
    if isinstance(values, str):
        values = combo.tk.splitlist(values)
    assert "1 - Player 1 Start" in values
    assert "3004 - Former Human" in values
    combo.set("3004 - Former Human")
    combo.event_generate("<<ComboboxSelected>>", when="now")
    root.update()
    assert thing.type == 3004
    labels = [
        str(widget.cget("text"))
        for widget in walk(map_tab.props_frame)
        if widget.winfo_class() == "TLabel"
    ]
    assert "Former Human" in labels
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_linedef_flag_and_special_properties(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "linedef_props.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    line = next(line for line in map_tab.map.linedefs if line.front is not None)
    line.flags = 5
    line.special = 1
    line.tag = 1
    map_tab.selected = {line}
    map_tab._populate_properties()
    root.update()
    checks = {
        bit: variable for bit, variable in map_tab._flag_checks["flags"]
    }
    assert set(checks) == {1, 2, 8, 16, 32, 64, 128, 256}
    assert checks[1].get() and not checks[2].get()
    checks[2].set(True)
    map_tab._toggle_flag("flags", 2, checks[2])
    assert map_tab._prop_vars["flags"].get() == "3"
    assert line.flags == 3
    map_tab._prop_vars["flags"].set("9")
    root.update()
    assert checks[1].get() and checks[8].get()
    map_tab._prop_vars["special"].set("11")
    map_tab._prop_vars["tag"].set("2")
    map_tab._apply_properties()
    assert line.flags == 9
    assert line.special == 11
    assert line.tag == 2
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_sector_selection_highlights_fill_and_lines(
    root, tmp_path, fixture_dir
) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "sector_select.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    map_tab.mode = "sectors"
    sector = map_tab.map.sectors[0]
    map_tab.selected = {sector}

    def render_all() -> None:
        map_tab.canvas.delete("all")
        map_tab._render_sector_fills(-1e9, -1e9, 1e9, 1e9)
        map_tab._render_linedefs(-1e9, -1e9, 1e9, 1e9)

    def fills_and_wide_lines():
        items = map_tab.canvas.find_all()
        fills = [
            map_tab.canvas.itemcget(item, "fill")
            for item in items
            if map_tab.canvas.type(item) == "polygon"
        ]
        wide = [
            item
            for item in items
            if map_tab.canvas.type(item) == "line"
            and float(map_tab.canvas.itemcget(item, "width") or 1) >= 3
        ]
        return fills, wide

    render_all()
    fills, wide = fills_and_wide_lines()
    assert "#ff4000" in fills
    assert len(wide) >= len(sector.lines)
    map_tab.selected.clear()
    render_all()
    fills, wide = fills_and_wide_lines()
    assert "#ff4000" not in fills
    assert not wide
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_create_new_map(root, tmp_path, fixture_dir, monkeypatch) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "newmap.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    monkeypatch.setattr(
        "fcdoomwad.ui.wad_tab.simpledialog.askstring",
        lambda *args, **kwargs: "MAP05",
    )
    tab.new_map()
    root.update()
    groups = tab.wad.map_groups()
    assert any(group.marker_name == "MAP05" for group in groups)
    group = next(group for group in groups if group.marker_name == "MAP05")
    assert group.is_complete()
    assert len(collect(editor, MapTab)) == 1
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_lump_preview_zoom_and_grid_keys(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "preview_zoom.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    tab._set_selection({tab.wad.find_lump("PATCH1")})
    root.update()
    assert tab._preview_image is not None
    assert tab.preview_handle.winfo_manager() == "pack"
    assert tab._preview_zoom == 1.0
    tab._preview_wheel(SimpleNamespace(num=4, delta=0))
    assert tab._preview_zoom > 1.0
    tab._preview_wheel(SimpleNamespace(num=5, delta=0))
    assert tab._preview_zoom == pytest.approx(1.0)
    tab._set_selection({tab.wad.find_lump("README")})
    root.update()
    assert not tab.preview_handle.winfo_manager()
    tab._set_selection({tab.wad.find_lump("PATCH1")})
    root.update()
    assert tab.preview_handle.winfo_manager() == "pack"
    tab._set_selection({tab.wad.find_lump("PLAYPAL")})
    root.update()
    assert tab._preview_image is not None

    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    map_tab._set_grid_size(16)

    # UDB: [ increases grid size, ] decreases it.
    map_tab._on_key(SimpleNamespace(keysym="bracketleft"))
    assert map_tab.grid_size == 32
    map_tab._on_key(SimpleNamespace(keysym="bracketleft"))
    assert map_tab.grid_size == 64
    map_tab._on_key(SimpleNamespace(keysym="bracketright"))
    assert map_tab.grid_size == 32
    map_tab._on_key(SimpleNamespace(keysym="bracketright"))
    assert map_tab.grid_size == 16
    editor.grid_larger()
    assert map_tab.grid_size == 32
    editor.grid_smaller()
    assert map_tab.grid_size == 16
    map_tab._set_grid_size(1)
    map_tab.shrink_grid()
    assert map_tab.grid_size == 1
    map_tab._set_grid_size(1024)
    map_tab.grow_grid()
    assert map_tab.grid_size == 1024
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_run_wad_launches_configured_game(
    root, tmp_path, fixture_dir, monkeypatch
) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "run.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.prefs.set("game_executable", "/games/gzdoom")
    launched = []

    class FakeProcess:
        def poll(self):
            return 0

    def fake_launch(prefs, wad):
        launched.append(wad.path)
        return FakeProcess()

    monkeypatch.setattr("fcdoomwad.ui.wad_tab.launch_game", fake_launch)
    tab.run_wad()
    root.update()
    assert launched == [tab.wad.path]
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_3d_bsp_renderer_tab(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.ui.map3d_tab import PYGAME_AVAILABLE, Map3DTab

    if not PYGAME_AVAILABLE:
        pytest.skip("pygame is not installed")
    editor = make_editor(root, tmp_path)
    source = tmp_path / "render3d.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]
    view._render_frame()
    view._present()
    assert view._renderer is not None
    assert view._render_image is not None
    assert "textured BSP" in view.status_label.cget("text")
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_opengl_3d_renderer(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.ui.map3d_tab import OPENGL_AVAILABLE, Map3DTab

    if not OPENGL_AVAILABLE:
        pytest.skip("PyOpenGL is not installed")

    root.deiconify()
    root.geometry("900x650+0+0")
    root.update()
    editor = make_editor(root, tmp_path)
    source = tmp_path / "render_gl.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    editor.open_map_3d(map_tab)
    view = None
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        root.update()
        views = collect(editor, Map3DTab)
        if views:
            view = views[0]
            if view._gl_renderer is not None or view._gl_attempted:
                break
        time.sleep(0.02)
    assert view is not None
    if view._gl_renderer is None:
        for tab_id in list(editor.tabs_by_id):
            editor.close_tab(tab_id)
        root.withdraw()
        pytest.skip("OpenGL/GLX context is unavailable")
    assert view._gl_context is not None
    view._render_gl()
    root.update()
    assert "OpenGL" in view.status_label.cget("text")
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)
    root.withdraw()


@pytest.mark.ui
def test_3d_view_syncs_with_map_edits(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.ui.map3d_tab import Map3DTab

    editor = make_editor(root, tmp_path)
    source = tmp_path / "map_sync.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]

    sector = map_tab.map.sectors[0]
    before = map_tab.map.to_state()
    sector.light = 200
    map_tab._after_edit("sync light", before)
    assert view.map.sectors[0].light == 200

    vertex = map_tab.map.vertices[0]
    before = map_tab.map.to_state()
    vertex.x += 16
    map_tab.node_data_stale = True
    map_tab._after_edit("sync vertex", before)
    assert view.map.vertices[0].x == vertex.x

    map_tab.undo()
    assert view.map.vertices[0].x == before["vertices"][0][1]

    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_map_tab_open_edit_undo(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "map.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.notebook.select(str(tab))
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    assert map_tab.marker_name == "MAP01"
    assert len(map_tab.map.vertices) == 4
    assert len(map_tab.map.linedefs) == 4
    map_tab._warned_nodes = True
    before = map_tab.map.to_state()
    map_tab.map.sectors[0].ceiling_height = 200
    map_tab._after_edit("test edit", before)
    assert map_tab.is_modified
    map_tab.undo()
    assert not map_tab.is_modified
    map_tab.draw_mode = True
    for x, y in ((400, 0), (600, 0), (600, 200), (400, 200)):
        map_tab._handle_draw_click(x, y)
    map_tab._finish_draw(closed=True)
    assert len(map_tab.map.sectors) == 2
    assert map_tab.save_map()
    assert tab.wad.is_modified
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_gfx_import_dialog_converts_and_previews(root, tmp_path, fixture_dir) -> None:
    from io import BytesIO

    from PIL import Image

    from fcdoomwad.core.gfx.importing import (
        PNG,
        TARGET_LABELS,
        TRANSPARENCY_ALPHA,
        TRANSPARENCY_LABELS,
        load_source_image,
    )
    from fcdoomwad.core.palette import PaletteSet
    from fcdoomwad.ui.dialogs.gfx_import import GfxImportDialog, GfxImportItem

    palettes = PaletteSet.from_playpal((fixture_dir / "playpal.lmp").read_bytes())
    image = Image.new("RGBA", (8, 8), palettes.palette(0)[20] + (255,))
    image.putpixel((0, 0), palettes.palette(0)[21] + (0,))
    output = BytesIO()
    image.save(output, format="PNG")
    source = load_source_image(output.getvalue(), palettes)
    prefs = Preferences(tmp_path / "options.cfg")
    dialog = GfxImportDialog(
        root,
        prefs,
        [GfxImportItem("IMPTEST", source, "IMPTEST.png")],
        palettes,
    )
    root.update()
    dialog._update_preview()
    assert dialog._source_photo is not None
    assert dialog._target_photo is not None
    dialog.target_var.set(TARGET_LABELS[PNG])
    dialog.transparency_var.set(
        TRANSPARENCY_LABELS[TRANSPARENCY_ALPHA]
    )
    dialog._accept()
    assert dialog.result
    assert dialog.result[0].name == "IMPTEST"
    assert dialog.result[0].data.startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.ui
def test_wad_import_naming_and_sound_conversion(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.core.audio import is_doom_sound, is_wav

    editor = make_editor(root, tmp_path)
    source = tmp_path / "assets.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)

    long_name = tmp_path / "averylongname.txt"
    long_name.write_bytes(b"hello")
    tab.import_paths([str(long_name)])
    imported = tab.wad.lumps[-1]
    assert imported.name == "AVERYLON"

    wav_path = tmp_path / "SOUND.wav"
    with wave.open(str(wav_path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(1)
        handle.setframerate(11025)
        handle.writeframes(bytes(range(64)))
    tab.import_paths([str(wav_path)])
    sound_index = len(tab.wad.lumps) - 1
    assert is_wav(tab.wad.lumps[sound_index].data)
    tab._set_selection({sound_index})
    import tkinter.messagebox as _messagebox

    original_ask = _messagebox.askyesno
    _messagebox.askyesno = lambda *args, **kwargs: True
    try:
        tab.convert_wav_to_doom_sound()
    finally:
        _messagebox.askyesno = original_ask
    assert is_doom_sound(tab.wad.lumps[sound_index].data)
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


def _menu_labels(menu: tk.Menu) -> list[str]:
    labels = []
    end = menu.index("end")
    if end is None:
        return labels
    for index in range(int(end) + 1):
        kind = menu.type(index)
        if kind in ("separator", "tearoff"):
            labels.append(kind)
        else:
            try:
                labels.append(str(menu.entrycget(index, "label")))
            except tk.TclError:
                labels.append(kind)
    return labels


@pytest.mark.ui
def test_map_menu_only_appears_for_map_tabs(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "menus.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    labels = _menu_labels(editor.menu_bar)
    assert "Map" not in labels
    assert "Wad" in labels
    assert "WAD" not in labels
    tab = editor.open_wad(source)
    root.update()
    assert "Map" not in _menu_labels(editor.menu_bar)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    assert _menu_labels(editor.menu_bar) == ["File", "Edit", "Map", "Wad", "Help"]
    editor.notebook.select(str(tab))
    root.update()
    assert _menu_labels(editor.menu_bar) == ["File", "Edit", "Wad", "Help"]
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)
    root.update()
    assert "Map" not in _menu_labels(editor.menu_bar)


@pytest.mark.ui
def test_lump_context_wad_section_matches_menubar_wad_menu(root, tmp_path, fixture_dir) -> None:
    from tkinter import ttk

    editor = make_editor(root, tmp_path)
    source = tmp_path / "context.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    root.update()
    buttons = [
        child
        for child in tab.toolbar.winfo_children()
        if isinstance(child, ttk.Button)
    ]
    assert [str(button.cget("text")) for button in buttons] == ["Run Wad"]
    context_labels = _menu_labels(tab._context_menu)
    assert "Browse Textures..." in context_labels
    start = context_labels.index("Browse Textures...")
    assert context_labels[start:] == _menu_labels(editor.wad_menu)
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_lump_context_popup_keeps_grab_until_dismissed(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    source = tmp_path / "grab.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    root.update()
    if root.tk.call("tk", "windowingsystem") != "x11":
        pytest.skip("menu grabs are X11-specific")
    tab._show_context(
        SimpleNamespace(x=20, y=20, x_root=200, y_root=200)
    )
    root.update()
    assert root.grab_current() is tab._context_menu
    tab._context_menu.unpost()
    tab._context_menu.grab_release()
    root.update()
    assert root.grab_current() is None
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_3d_property_dialog_restores_previous_fly_state(root, tmp_path, fixture_dir) -> None:
    from types import SimpleNamespace

    from fcdoomwad.ui.map3d_tab import PYGAME_AVAILABLE, OPENGL_AVAILABLE, Map3DTab

    if not (PYGAME_AVAILABLE or OPENGL_AVAILABLE):
        pytest.skip("3D view is unavailable")
    editor = make_editor(root, tmp_path)
    source = tmp_path / "flystate.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]
    line = map_tab.map.linedefs[0]
    surface = SimpleNamespace(
        line=line, sector=None, thing=None, kind="wall", side=None, part="middle"
    )
    released = []
    captures = []
    view._release_mouse = lambda: released.append(True)
    view._try_capture = lambda: captures.append(True)

    view._capture_active = True
    view._capture_desired = True
    view._surface_targets = lambda: [surface]
    view._open_properties()
    assert map_tab._props_dialog is not None
    assert map_tab.on_property_dialog_closed is not None
    view._open_properties()
    assert map_tab._props_dialog is not None
    assert map_tab.on_property_dialog_closed is not None
    map_tab.close_property_dialog()
    deadline = time.monotonic() + 2.0
    while not captures and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    assert view._capture_desired is True
    assert captures

    captures.clear()
    view._capture_active = False
    view._capture_desired = False
    view._open_properties()
    assert map_tab._props_dialog is not None
    assert map_tab.on_property_dialog_closed is None
    map_tab.close_property_dialog()
    root.update()
    assert view._capture_desired is False
    assert captures == []
    assert released

    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_3d_tab_switch_recaptures_mouse(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.ui.map3d_tab import PYGAME_AVAILABLE, OPENGL_AVAILABLE, Map3DTab

    if not (PYGAME_AVAILABLE or OPENGL_AVAILABLE):
        pytest.skip("3D view is unavailable")
    editor = make_editor(root, tmp_path)
    source = tmp_path / "recapture.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    map_tab = collect(editor, MapTab)[0]
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]
    for _ in range(10):
        root.update()
        time.sleep(0.01)
    captures = []
    view._try_capture = lambda: captures.append(True)
    view._capture_active = False
    view._capture_desired = False
    editor.notebook.select(str(map_tab))
    root.update()
    assert view._capture_desired is False
    editor.notebook.select(str(view))
    root.update()
    deadline = time.monotonic() + 2.0
    while not captures and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    assert view._capture_desired is True
    assert captures
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_imported_patch_created_as_wall_texture_appears_in_map_editor(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.core.gfx.patch import decode_patch, encode_patch
    from fcdoomwad.core.wad import Lump
    from fcdoomwad.ui.dialogs.texture_chooser import TextureChooserDialog

    editor = make_editor(root, tmp_path)
    source = tmp_path / "walltexture.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    patch = decode_patch((fixture_dir / "gfx_patch.lmp").read_bytes())
    tab.wad.insert_lumps(
        len(tab.wad.lumps), [Lump.create("WT-01", encode_patch(patch))]
    )
    tab.refresh()
    index = tab.wad.find_lump("WT-01")
    assert index >= 0
    assert "WT-01" not in [
        name.upper() for name in editor.resources.texture_names(tab.wad)
    ]
    tab._set_selection({index})
    tab.create_wall_textures()
    assert "WT-01" in [
        name.upper() for name in editor.resources.texture_names(tab.wad)
    ]
    composite = editor.resources.composite_texture(tab.wad, "WT-01")
    assert composite is not None
    assert (composite.width, composite.height) == (16, 16)
    dialog = TextureChooserDialog(tab, editor, tab, "wall")
    try:
        assert "WT-01" in [name.upper() for name in dialog._names()]
    finally:
        dialog.destroy()
    tab.wad.undo.mark_saved()
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


@pytest.mark.ui
def test_keybind_dialog_shares_clear_selection_between_map_modes(
    root, tmp_path
) -> None:
    from types import SimpleNamespace

    from fcdoomwad.ui.actions import KEY_ACTIONS
    from fcdoomwad.ui.dialogs.keybinds import KeybindsDialog

    editor = make_editor(root, tmp_path)
    dialog = KeybindsDialog(root, editor)
    assert dialog.tree.exists("map2d.clear_selection")
    assert not dialog.tree.exists("visual.clear_selection")
    values = dialog.tree.item("map2d.clear_selection", "values")
    assert values[0] == "2D Map / 3D Visual Mode"
    dialog.tree.selection_set("map2d.clear_selection")
    dialog._start_capture()
    dialog._capture_key(SimpleNamespace(keysym="q", state=0))
    map_action = next(
        action for action in KEY_ACTIONS if action.action_id == "map2d.clear_selection"
    )
    visual_action = next(
        action for action in KEY_ACTIONS if action.action_id == "visual.clear_selection"
    )
    assert dialog._binding_for(map_action) == "q"
    assert dialog._binding_for(visual_action) == "q"
    dialog._save()
    stored = Preferences(editor.prefs.path).get("keybinds")
    assert stored.get("map2d.clear_selection") == "q"
    assert "visual.clear_selection" not in stored
