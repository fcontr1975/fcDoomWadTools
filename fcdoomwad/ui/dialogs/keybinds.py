"""Preferences screen for rebinding implemented keyboard actions."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from ..actions import (
    GROUP_CANONICAL,
    GROUP_MEMBERS,
    KEY_ACTIONS,
    KeyAction,
    chord_from_event,
    display_chord,
    normalize_chord,
    resolve_binding,
)


_CONTEXT_LABELS = {
    "global": "Application",
    "map2d": "2D Map",
    "visual3d": "3D Visual Mode",
}


class KeybindsDialog(tk.Toplevel):
    def __init__(self, parent, editor) -> None:
        super().__init__(parent)
        self.editor = editor
        self.prefs = editor.prefs
        self.title("Keyboard Shortcuts")
        self.transient(parent)
        self.geometry("760x560")
        self.minsize(620, 420)
        self._capture_action_id = None
        stored = self.prefs.get("keybinds", {})
        self._overrides = dict(stored) if isinstance(stored, dict) else {}

        frame = ttk.Frame(self, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)
        frame.rowconfigure(1, weight=1)
        frame.columnconfigure(0, weight=1)
        ttk.Label(
            frame,
            text="Select an action, choose Set Key, then press the desired chord.",
        ).grid(row=0, column=0, sticky="w", pady=(0, 6))

        listing_frame = ttk.Frame(frame)
        listing_frame.grid(row=1, column=0, sticky="nsew")
        listing_frame.rowconfigure(0, weight=1)
        listing_frame.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            listing_frame,
            columns=("context", "shortcut"),
            show="tree headings",
            selectmode="browse",
        )
        self.tree.heading("#0", text="Action")
        self.tree.heading("context", text="Context")
        self.tree.heading("shortcut", text="Shortcut")
        self.tree.column("#0", width=390, stretch=True)
        self.tree.column("context", width=150, stretch=False)
        self.tree.column("shortcut", width=150, stretch=False)
        scroll = ttk.Scrollbar(
            listing_frame, orient=tk.VERTICAL, command=self.tree.yview
        )
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<<TreeviewSelect>>", self._update_selection)
        self.tree.bind("<Double-Button-1>", self._start_capture)
        self.tree.bind("<KeyPress>", self._capture_key)

        self.hint_var = tk.StringVar(value="")
        ttk.Label(frame, textvariable=self.hint_var, foreground="#555555").grid(
            row=2, column=0, sticky="w", pady=(6, 0)
        )
        buttons = ttk.Frame(frame)
        buttons.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="Set Key...", command=self._start_capture).pack(
            side=tk.LEFT
        )
        ttk.Button(buttons, text="Clear", command=self._clear_binding).pack(
            side=tk.LEFT, padx=(5, 0)
        )
        ttk.Button(
            buttons, text="Reset to Defaults", command=self._reset_defaults
        ).pack(side=tk.LEFT, padx=(5, 0))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(
            side=tk.RIGHT
        )
        ttk.Button(buttons, text="Save", command=self._save).pack(
            side=tk.RIGHT, padx=(0, 6)
        )
        self._populate()
        self.bind("<Escape>", lambda _event: self.destroy())
        self.grab_set()

    def _binding_for(self, action: KeyAction) -> str:
        return resolve_binding(action, self._overrides)

    def _group_context_label(self, action: KeyAction) -> str:
        if not action.group:
            return _CONTEXT_LABELS[action.context]
        labels = []
        for member in GROUP_MEMBERS[action.group]:
            label = _CONTEXT_LABELS[member.context]
            if label not in labels:
                labels.append(label)
        return " / ".join(labels)

    def _populate(self) -> None:
        self.tree.delete(*self.tree.get_children())
        seen_groups = set()
        for action in KEY_ACTIONS:
            if action.group:
                if action.group in seen_groups:
                    continue
                seen_groups.add(action.group)
                canonical = GROUP_CANONICAL[action.group]
                row_id = canonical.action_id
                label = canonical.label
            else:
                row_id = action.action_id
                label = action.label
            self.tree.insert(
                "",
                tk.END,
                iid=row_id,
                text=label,
                values=(
                    self._group_context_label(action),
                    display_chord(self._binding_for(action)),
                ),
            )

    def _selected_action(self) -> KeyAction | None:
        selection = self.tree.selection()
        if not selection:
            return None
        action_id = selection[0]
        return next(
            (action for action in KEY_ACTIONS if action.action_id == action_id),
            None,
        )

    def _conflicts_for(self, action: KeyAction) -> list[KeyAction]:
        chord = self._binding_for(action)
        if not chord:
            return []
        contexts = (
            {member.context for member in GROUP_MEMBERS[action.group]}
            if action.group
            else {action.context}
        )
        conflicts = []
        for other in KEY_ACTIONS:
            if other.action_id == action.action_id:
                continue
            if action.group and other.group == action.group:
                continue
            if other.context not in contexts:
                continue
            if self._binding_for(other) == chord:
                conflicts.append(other)
        return conflicts

    def _update_selection(self, _event=None) -> None:
        action = self._selected_action()
        if action is None:
            self.hint_var.set("")
            return
        hint = f"Selected: {action.label}"
        conflicts = self._conflicts_for(action)
        if conflicts:
            other = conflicts[0]
            hint += (
                f"  |  {display_chord(self._binding_for(action))} is also "
                f"assigned to {other.label} "
                f"({_CONTEXT_LABELS[other.context]}); shared 2D/3D actions "
                "take precedence."
            )
        self.hint_var.set(hint)

    def _start_capture(self, _event=None) -> str:
        action = self._selected_action()
        if action is None:
            self.hint_var.set("Select an action first.")
            return "break"
        self._capture_action_id = action.action_id
        self.hint_var.set(f"Press a key chord for {action.label} (Escape is bindable).")
        self.tree.focus_set()
        return "break"

    def _capture_key(self, event) -> str | None:
        if self._capture_action_id is None:
            return None
        chord = chord_from_event(event)
        if not chord:
            return "break"
        action = next(
            action
            for action in KEY_ACTIONS
            if action.action_id == self._capture_action_id
        )
        contexts = (
            {member.context for member in GROUP_MEMBERS[action.group]}
            if action.group
            else {action.context}
        )
        for other in KEY_ACTIONS:
            if other.action_id == action.action_id:
                continue
            if action.group and other.group == action.group:
                continue
            if other.context not in contexts:
                continue
            if normalize_chord(self._binding_for(other)) != chord:
                continue
            messagebox.showerror(
                "Keyboard Shortcuts",
                f"{display_chord(chord)} is already assigned to {other.label} "
                f"in {_CONTEXT_LABELS[other.context]}.",
                parent=self,
            )
            return "break"
        if action.group:
            canonical = GROUP_CANONICAL[action.group]
            self._overrides[canonical.action_id] = chord
            for member in GROUP_MEMBERS[action.group]:
                if member.action_id != canonical.action_id:
                    self._overrides.pop(member.action_id, None)
            row_id = canonical.action_id
        else:
            self._overrides[action.action_id] = chord
            row_id = action.action_id
        self._capture_action_id = None
        self._populate()
        self.tree.selection_set(row_id)
        self.hint_var.set(f"{action.label}: {display_chord(chord)}")
        return "break"

    def _clear_binding(self) -> None:
        action = self._selected_action()
        if action is None:
            return
        if action.group:
            canonical = GROUP_CANONICAL[action.group]
            self._overrides[canonical.action_id] = ""
            for member in GROUP_MEMBERS[action.group]:
                if member.action_id != canonical.action_id:
                    self._overrides.pop(member.action_id, None)
            row_id = canonical.action_id
        else:
            self._overrides[action.action_id] = ""
            row_id = action.action_id
        self._populate()
        self.tree.selection_set(row_id)
        self.hint_var.set(f"{action.label} is unbound.")

    def _reset_defaults(self) -> None:
        self._overrides.clear()
        self._capture_action_id = None
        self._populate()
        self.hint_var.set("Default shortcuts restored. Save to apply them.")

    def _clean_overrides(self) -> dict:
        cleaned = dict(self._overrides)
        for group, members in GROUP_MEMBERS.items():
            canonical = GROUP_CANONICAL[group].action_id
            if canonical in cleaned:
                for member in members:
                    if member.action_id != canonical:
                        cleaned.pop(member.action_id, None)
                continue
            legacy = None
            for member in members:
                if member.action_id in cleaned:
                    legacy = cleaned[member.action_id]
                    break
            for member in members:
                cleaned.pop(member.action_id, None)
            if legacy is not None:
                cleaned[canonical] = legacy
        return cleaned

    def _save(self) -> None:
        self._overrides = self._clean_overrides()
        self.prefs.set("keybinds", self._overrides)
        self.prefs.save()
        for tab in self.editor.tabs_by_id.values():
            refresh = getattr(tab, "_refresh_key_hints", None)
            if refresh is not None:
                refresh()
        self.editor.set_status("Keyboard shortcuts saved")
        self.destroy()