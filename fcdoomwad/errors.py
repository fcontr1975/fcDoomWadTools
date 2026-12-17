"""Domain error types with user-facing messages."""

from __future__ import annotations


class FCError(Exception):
    """Base class for expected, user-facing errors."""


class WadError(FCError):
    """A WAD file could not be read, written or validated."""


class WadFormatError(WadError):
    """The WAD structure is invalid."""


class WadBoundsError(WadFormatError):
    """A lump or directory reference points outside the file."""


class GfxError(FCError):
    """A graphic lump could not be decoded or encoded."""


class MapError(FCError):
    """A map could not be decoded or encoded."""


class MapFormatError(MapError):
    """The map lump structure is invalid."""


class ConfigError(FCError):
    """A game configuration could not be loaded or applied."""


class ResourceError(FCError):
    """A required resource (palette, texture, etc.) is unavailable."""
