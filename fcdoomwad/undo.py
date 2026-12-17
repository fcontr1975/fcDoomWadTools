"""Generic undo/redo support.

The editor uses command journals rather than whole-document snapshots. Commands
must be safe to execute repeatedly (do/undo/redo). A save point lets callers
compute a reliable "modified since last save" flag even after undoing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Protocol


class Command(Protocol):
    description: str

    def do(self) -> None: ...

    def undo(self) -> None: ...


@dataclass
class FunctionCommand:
    """Convenience command built from two callables."""

    description: str
    redo_func: object
    undo_func: object

    def do(self) -> None:
        self.redo_func()  # type: ignore[operator]

    def undo(self) -> None:
        self.undo_func()  # type: ignore[operator]


@dataclass
class ListSnapshotCommand:
    """Replace an object's list attribute using before/after snapshots.

    The snapshots share payload objects (bytes are immutable) so this is cheap
    even for WADs with many lumps. Mutating operations replace objects instead
    of mutating them in place, which keeps snapshots valid.
    """

    owner: object
    attribute: str
    before: list
    after: list
    description: str

    def do(self) -> None:
        setattr(self.owner, self.attribute, list(self.after))

    def undo(self) -> None:
        setattr(self.owner, self.attribute, list(self.before))


class CompositeCommand:
    description = "Composite edit"

    def __init__(self, description: str, commands: List[Command]) -> None:
        self.description = description
        self.commands = list(commands)

    def do(self) -> None:
        for command in self.commands:
            command.do()

    def undo(self) -> None:
        for command in reversed(self.commands):
            command.undo()


class UndoStack:
    """Linear undo journal with a save point.

    Commands are executed immediately on push. The save point refers to the
    number of applied commands, so undoing back to it clears the dirty state.
    """

    def __init__(self, limit: int = 500) -> None:
        self.limit = max(1, int(limit))
        self._commands: List[Command] = []
        self._pointer = 0
        self._save_point = 0
        self._save_lost = False

    @property
    def commands(self) -> List[Command]:
        return list(self._commands)

    @property
    def pointer(self) -> int:
        return self._pointer

    @property
    def can_undo(self) -> bool:
        return self._pointer > 0

    @property
    def can_redo(self) -> bool:
        return self._pointer < len(self._commands)

    @property
    def undo_description(self) -> Optional[str]:
        if not self.can_undo:
            return None
        return getattr(self._commands[self._pointer - 1], "description", "Edit")

    @property
    def redo_description(self) -> Optional[str]:
        if not self.can_redo:
            return None
        return getattr(self._commands[self._pointer], "description", "Edit")

    def clear(self) -> None:
        self._commands.clear()
        self._pointer = 0
        self._save_point = 0
        self._save_lost = False

    def push(self, command: Command) -> None:
        if self._pointer < len(self._commands):
            del self._commands[self._pointer :]
        command.do()
        self._commands.append(command)
        self._pointer += 1
        self._trim()

    def push_applied(self, command: Command) -> None:
        """Record a command that the caller has already applied."""
        if self._pointer < len(self._commands):
            del self._commands[self._pointer :]
        self._commands.append(command)
        self._pointer += 1
        self._trim()

    def _trim(self) -> None:
        overflow = len(self._commands) - self.limit
        if overflow <= 0:
            return
        del self._commands[:overflow]
        self._pointer = max(0, self._pointer - overflow)
        if self._save_lost:
            return
        self._save_point -= overflow
        if self._save_point < 0:
            self._save_lost = True

    def undo(self) -> bool:
        if not self.can_undo:
            return False
        self._pointer -= 1
        self._commands[self._pointer].undo()
        return True

    def redo(self) -> bool:
        if not self.can_redo:
            return False
        self._commands[self._pointer].do()
        self._pointer += 1
        return True

    def mark_saved(self) -> None:
        self._save_point = self._pointer
        self._save_lost = False

    @property
    def is_modified(self) -> bool:
        if self._save_lost:
            return True
        return self._pointer != self._save_point
