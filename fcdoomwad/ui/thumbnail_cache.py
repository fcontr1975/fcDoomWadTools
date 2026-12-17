"""Persistent per-WAD texture/browser thumbnail cache."""

from __future__ import annotations

from typing import Callable, Dict, Optional, Tuple

from PIL import ImageTk

from ..core.wad import WadFile

ThumbnailKey = Tuple[int, str, str, int]


class TextureThumbnailCache:
    """Keep generated Tk thumbnails alive until the WAD resources change.

    Keys are based on the WAD object identity, category, upper-case name and
    thumbnail size. The small amount of extra memory is deliberate: reopening
    a chooser or browser tab should not decode and composite every texture
    again.
    """

    def __init__(self) -> None:
        self._cache: Dict[ThumbnailKey, Optional[ImageTk.PhotoImage]] = {}

    def get(
        self,
        wad: Optional[WadFile],
        kind: str,
        name: str,
        size: int,
        builder: Callable[[], Optional[ImageTk.PhotoImage]],
    ) -> Optional[ImageTk.PhotoImage]:
        key = (
            id(wad) if wad is not None else 0,
            kind,
            name.upper(),
            int(size),
        )
        if key in self._cache:
            return self._cache[key]
        image = builder()
        self._cache[key] = image
        return image

    def invalidate(self, wad: Optional[WadFile] = None) -> None:
        if wad is None:
            self._cache.clear()
            return
        key = id(wad)
        for cache_key in [entry for entry in self._cache if entry[0] == key]:
            del self._cache[cache_key]
