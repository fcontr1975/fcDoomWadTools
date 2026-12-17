"""Textured Doom software renderer for the 3D map preview.

Geometry, texture mapping, sky handling and lighting follow the Doom/UZDoom
software renderer conventions as closely as practical in Python. A BSP tree is
used to find visible subsectors, while a per-pixel depth buffer replaces Doom's
solid-segment and visplane clipping for this first pass.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw

from ..core.gfx.flat import Flat
from ..core.gfx.patch import Patch
from ..core.maps.bsp import BspMap, BspSeg, BspSubsector, read_bsp_map
from ..core.maps.mapgroup import MapGroup
from ..core.config.things import thing_info
from ..core.maps.model import MapSector, MapSet, texture_name
from ..core.palette import PaletteSet
from ..core.wad import WadFile
from ..resources import ResourceManager

NEAR_CLIP = 0.75
VIEW_DISTANCE = 4096.0
VIS_DISTANCE = 1600.0
SKY_DEPTH = 1.0e9

SKY_FLATS = {"F_SKY1", "F_SKY2", "F_SKY3"}
SKY_TEXTURES = ("SKY1", "SKY2", "SKY3")


@dataclass
class TextureImage:
    width: int
    height: int
    indices: np.ndarray
    mask: Optional[np.ndarray] = None


class DoomRenderer:
    """Render a Doom map as a textured first-person view."""

    def __init__(
        self,
        wad: WadFile,
        group: MapGroup,
        mapset: MapSet,
        resources: ResourceManager,
        palettes: PaletteSet,
    ) -> None:
        self.wad = wad
        self.group = group
        self.map = mapset
        self.resources = resources
        self.palettes = palettes
        self.bsp: Optional[BspMap] = read_bsp_map(wad, group, mapset)
        self._wall_cache: Dict[str, Optional[TextureImage]] = {}
        self._flat_cache: Dict[str, Optional[TextureImage]] = {}
        self._sprite_cache: Dict[str, Optional[TextureImage]] = {}
        self._line_lengths: Dict[int, float] = {}
        self._light_lut = self._build_light_lut(palettes)
        self._sky = self._load_sky()
        self._things = self._collect_things()

    @property
    def valid(self) -> bool:
        return self.bsp is not None

    def close(self) -> None:
        self._wall_cache.clear()
        self._flat_cache.clear()
        self._sprite_cache.clear()
        self.bsp = None
        self._sky = None
        self._things.clear()

    # ------------------------------------------------------------ resources

    def _build_light_lut(self, palettes: PaletteSet) -> np.ndarray:
        palette = np.asarray(palettes.palette(0), dtype=np.uint8)
        colormap = self.resources.colormap(self.wad)
        if colormap is not None and len(colormap.maps) >= 32:
            maps = np.frombuffer(
                b"".join(colormap.maps[:32]), dtype=np.uint8
            ).reshape(32, 256)
        else:
            maps = np.tile(np.arange(256, dtype=np.uint8), (32, 1))
        return palette[maps]

    def _wall_texture(self, name: str) -> Optional[TextureImage]:
        key = texture_name(name).upper()
        if not key or key == "-":
            return None
        if key in self._wall_cache:
            return self._wall_cache[key]
        patch: Optional[Patch] = self.resources.composite_texture(self.wad, key)
        if patch is None or patch.width <= 0 or patch.height <= 0:
            self._wall_cache[key] = None
            return None
        indices = np.frombuffer(
            patch.pixels, dtype=np.uint8
        ).reshape(patch.height, patch.width)
        mask = np.frombuffer(
            patch.mask, dtype=np.uint8
        ).reshape(patch.height, patch.width).astype(bool)
        texture = TextureImage(patch.width, patch.height, indices, mask)
        self._wall_cache[key] = texture
        return texture

    def _flat_texture(self, name: str) -> Optional[TextureImage]:
        key = texture_name(name).upper()
        if not key or key == "-":
            return None
        if key in self._flat_cache:
            return self._flat_cache[key]
        flat: Optional[Flat] = self.resources.flat_image(self.wad, key)
        if flat is None or flat.width <= 0 or flat.height <= 0:
            self._flat_cache[key] = None
            return None
        indices = np.frombuffer(
            flat.pixels, dtype=np.uint8
        ).reshape(flat.height, flat.width)
        texture = TextureImage(flat.width, flat.height, indices)
        self._flat_cache[key] = texture
        return texture

    def _load_sky(self) -> Optional[TextureImage]:
        for name in SKY_TEXTURES:
            texture = self._wall_texture(name)
            if texture is not None:
                return texture
        return None

    @staticmethod
    def _is_sky(texture: str) -> bool:
        return texture_name(texture).upper() in SKY_FLATS

    def _collect_things(self):
        result = []
        for thing in self.map.things:
            info = thing_info(thing.type)
            if info.group == "Player Starts" or not info.sprite:
                continue
            sector = self.sector_at(thing.x, thing.y)
            if sector is None:
                continue
            result.append((thing, info, sector))
        return result

    def _sprite_texture(self, sprite: str) -> Optional[TextureImage]:
        key = sprite.upper()
        if key in self._sprite_cache:
            return self._sprite_cache[key]
        patch = self.resources.sprite_image(self.wad, sprite)
        if patch is None or patch.width <= 0 or patch.height <= 0:
            self._sprite_cache[key] = None
            return None
        indices = np.frombuffer(
            patch.pixels, dtype=np.uint8
        ).reshape(patch.height, patch.width)
        mask = np.frombuffer(
            patch.mask, dtype=np.uint8
        ).reshape(patch.height, patch.width).astype(bool)
        texture = TextureImage(patch.width, patch.height, indices, mask)
        self._sprite_cache[key] = texture
        return texture

    # ------------------------------------------------------------ rendering

    def render(
        self,
        width: int,
        height: int,
        camera_x: float,
        camera_y: float,
        camera_z: float,
        yaw: float,
        pitch: float,
    ) -> Image.Image:
        self.width = max(1, int(width))
        self.height = max(1, int(height))
        self.camera_x = float(camera_x)
        self.camera_y = float(camera_y)
        self.camera_z = float(camera_z)
        self.yaw = float(yaw)
        self.pitch = float(pitch)
        self.cy = math.cos(self.yaw)
        self.sy = math.sin(self.yaw)
        self.cp = math.cos(self.pitch)
        self.sp = math.sin(self.pitch)
        self.focal = self.width / 2.0
        self.center_x = self.width / 2.0
        self.center_y = self.height / 2.0 + self.focal * math.tan(self.pitch)
        self.framebuffer = np.zeros((self.height, self.width, 3), dtype=np.uint8)
        self.depth = np.full(
            (self.height, self.width), np.inf, dtype=np.float32
        )
        self.stats = {
            "subsectors": 0,
            "walls": 0,
            "flats": 0,
            "sky": 0,
            "things": 0,
        }
        if self.bsp is not None:
            self._render_bsp()
            self._render_things()
        return Image.fromarray(self.framebuffer, "RGB")

    def _render_bsp(self) -> None:
        assert self.bsp is not None
        if self.bsp.nodes:
            self._walk_node(len(self.bsp.nodes) - 1)
        elif self.bsp.subsectors:
            self._render_subsector(self.bsp.subsectors[0])

    def _walk_node(self, index: int) -> None:
        assert self.bsp is not None
        if index < 0 or index >= len(self.bsp.nodes):
            return
        node = self.bsp.nodes[index]
        for child, bbox in (
            (node.front, node.bbox_front),
            (node.back, node.bbox_back),
        ):
            if not self._bbox_visible(bbox):
                continue
            if child & 0x8000:
                sub_index = child & 0x7FFF
                if sub_index < len(self.bsp.subsectors):
                    self._render_subsector(self.bsp.subsectors[sub_index])
            else:
                self._walk_node(child)

    def _bbox_visible(self, bbox: Tuple[int, int, int, int]) -> bool:
        left, bottom, right, top = bbox
        if left > right:
            left, right = right, left
        if bottom > top:
            bottom, top = top, bottom
        if left <= self.camera_x <= right and bottom <= self.camera_y <= top:
            return True
        corners = (
            (left, bottom),
            (left, top),
            (right, bottom),
            (right, top),
        )
        forward = []
        lateral = []
        for x, y in corners:
            dx = x - self.camera_x
            dy = y - self.camera_y
            forward.append(dx * self.cy + dy * self.sy)
            lateral.append(dx * self.sy - dy * self.cy)
        if all(value < NEAR_CLIP for value in forward):
            return False
        if any(value < NEAR_CLIP for value in forward):
            return True
        screen_x = [
            self.center_x + (lateral[i] / forward[i]) * self.focal
            for i in range(4)
        ]
        return max(screen_x) >= 0 and min(screen_x) <= self.width

    def _render_subsector(self, subsector: BspSubsector) -> None:
        sector = subsector.sector
        self.stats["subsectors"] += 1
        if sector.floor_height < sector.ceiling_height:
            if self.camera_z > sector.floor_height + 0.01:
                self._render_flat(
                    subsector,
                    sector.floor_height,
                    sector.floor_texture,
                    sector.light,
                    False,
                )
            if self.camera_z < sector.ceiling_height - 0.01:
                if self._is_sky(sector.ceiling_texture):
                    self._render_sky(subsector)
                else:
                    self._render_flat(
                        subsector,
                        sector.ceiling_height,
                        sector.ceiling_texture,
                        sector.light,
                        True,
                    )
        for seg in subsector.segs:
            self._render_seg(seg)

    def sector_at(self, x: float, y: float) -> Optional[MapSector]:
        if self.bsp is None:
            return None
        if not self.bsp.nodes:
            if self.bsp.subsectors:
                return self.bsp.subsectors[0].sector
            return None
        index = len(self.bsp.nodes) - 1
        for _ in range(len(self.bsp.nodes) + 1):
            if index < 0 or index >= len(self.bsp.nodes):
                return None
            node = self.bsp.nodes[index]
            side = node.point_side(x, y)
            child = node.front if side == 0 else node.back
            if child & 0x8000:
                sub_index = child & 0x7FFF
                if sub_index < len(self.bsp.subsectors):
                    return self.bsp.subsectors[sub_index].sector
                return None
            index = child
        return None

    # ---------------------------------------------------------------- walls

    def _line_length(self, seg: BspSeg) -> float:
        key = id(seg.line)
        length = self._line_lengths.get(key)
        if length is None:
            length = math.hypot(
                seg.line.v2.x - seg.line.v1.x,
                seg.line.v2.y - seg.line.v1.y,
            )
            self._line_lengths[key] = length
        return length

    def _render_seg(self, seg: BspSeg) -> None:
        front = seg.sector
        if front is None:
            return
        x1, y1 = seg.v1.x, seg.v1.y
        x2, y2 = seg.v2.x, seg.v2.y
        cross = (x1 - self.camera_x) * (y2 - self.camera_y) - (
            y1 - self.camera_y
        ) * (x2 - self.camera_x)
        if cross >= 0:
            return
        pieces = self._wall_pieces(seg)
        for part, name, top_z, bottom_z in pieces:
            texture = self._wall_texture(name)
            if top_z <= bottom_z:
                continue
            texture_mid = (
                self._wall_texture_mid(seg, part, texture)
                if texture is not None
                else 0.0
            )
            self._raster_wall(
                seg,
                texture,
                top_z,
                bottom_z,
                texture_mid,
                front.light,
                part,
            )

    def _wall_pieces(
        self, seg: BspSeg
    ) -> List[Tuple[str, str, float, float]]:
        side = seg.side
        front = seg.sector
        if front is None:
            return []
        back = seg.back_sector
        front_floor = front.floor_height
        front_ceiling = front.ceiling_height
        pieces: List[Tuple[str, str, float, float]] = []
        if back is None:
            pieces.append(("middle", side.middle, front_ceiling, front_floor))
            return pieces
        back_floor = back.floor_height
        back_ceiling = back.ceiling_height
        if front_ceiling > back_ceiling:
            pieces.append(("top", side.upper, front_ceiling, back_ceiling))
        if front_floor < back_floor:
            pieces.append(("bottom", side.lower, back_floor, front_floor))
        if texture_name(side.middle) not in ("", "-"):
            pieces.append(("middle", side.middle, front_ceiling, front_floor))
        return pieces

    def _wall_texture_mid(
        self, seg: BspSeg, part: str, texture: TextureImage
    ) -> float:
        side = seg.side
        line = seg.line
        front = seg.sector
        back = seg.back_sector
        if front is None:
            return 0.0
        flags = line.flags
        camera_z = self.camera_z
        if part == "top":
            if flags & 8:  # ML_DONTPEGTOP
                mid = front.ceiling_height - camera_z
            else:
                base = (
                    back.ceiling_height
                    if back is not None
                    else front.ceiling_height
                )
                mid = base - camera_z + texture.height
        elif part == "bottom":
            if flags & 16:  # ML_DONTPEGBOTTOM
                mid = front.ceiling_height - camera_z
            else:
                base = (
                    back.floor_height
                    if back is not None
                    else front.floor_height
                )
                mid = base - camera_z
        else:
            if flags & 16:
                mid = front.floor_height - camera_z + texture.height
            else:
                mid = front.ceiling_height - camera_z
        return mid + side.offset_y

    def _raster_wall(
        self,
        seg: BspSeg,
        texture: Optional[TextureImage],
        top_z: float,
        bottom_z: float,
        texture_mid: float,
        light: int,
        part: str,
    ) -> None:
        x1, y1 = seg.v1.x, seg.v1.y
        x2, y2 = seg.v2.x, seg.v2.y
        dx1 = x1 - self.camera_x
        dy1 = y1 - self.camera_y
        dx2 = x2 - self.camera_x
        dy2 = y2 - self.camera_y
        forward1 = dx1 * self.cy + dy1 * self.sy
        forward2 = dx2 * self.cy + dy2 * self.sy
        lateral1 = dx1 * self.sy - dy1 * self.cy
        lateral2 = dx2 * self.sy - dy2 * self.cy
        if forward1 < NEAR_CLIP and forward2 < NEAR_CLIP:
            return
        if forward1 < NEAR_CLIP:
            t = (NEAR_CLIP - forward1) / (forward2 - forward1)
            forward1 = NEAR_CLIP
            lateral1 = lateral1 + (lateral2 - lateral1) * t
        elif forward2 < NEAR_CLIP:
            t = (NEAR_CLIP - forward2) / (forward1 - forward2)
            forward2 = NEAR_CLIP
            lateral2 = lateral2 + (lateral1 - lateral2) * t
        screen1 = self.center_x + lateral1 / forward1 * self.focal
        screen2 = self.center_x + lateral2 / forward2 * self.focal
        if screen1 == screen2:
            return
        x_start = max(0, int(math.ceil(min(screen1, screen2))))
        x_end = min(self.width - 1, int(math.floor(max(screen1, screen2))))
        if x_start > x_end:
            return
        columns = np.arange(x_start, x_end + 1, dtype=np.float64)
        ray = (columns + 0.5 - self.center_x) / self.focal
        ray_dir_x = self.cy + self.sy * ray
        ray_dir_y = self.sy - self.cy * ray
        line_x = x2 - x1
        line_y = y2 - y1
        denominator = ray_dir_x * line_y - ray_dir_y * line_x
        with np.errstate(divide="ignore", invalid="ignore"):
            depth = (
                (x1 - self.camera_x) * line_y
                - (y1 - self.camera_y) * line_x
            ) / denominator
            along = (
                (x1 - self.camera_x) * ray_dir_y
                - (y1 - self.camera_y) * ray_dir_x
            ) / denominator
        valid = (
            np.isfinite(depth)
            & np.isfinite(along)
            & (np.abs(denominator) > 1e-9)
            & (depth > NEAR_CLIP)
            & (along >= -0.01)
            & (along <= 1.01)
        )
        if not valid.any():
            return
        along = np.clip(along, 0.0, 1.0)
        depth = np.maximum(depth, 1.0)
        line_length = self._line_length(seg)
        if line_length <= 0.0:
            return
        if texture is not None:
            distance = along * line_length
            if not seg.front:
                distance = line_length - distance
            u = (distance + seg.side.offset_x) % texture.width
        top_screen = self.center_y - (top_z - self.camera_z) * self.focal / depth
        bottom_screen = (
            self.center_y - (bottom_z - self.camera_z) * self.focal / depth
        )
        column_visible = (
            valid & (bottom_screen > 0) & (top_screen < self.height)
        )
        if not column_visible.any():
            return
        y_start = max(
            0, int(math.floor(np.min(top_screen[column_visible])))
        )
        y_end = min(
            self.height,
            int(math.ceil(np.max(bottom_screen[column_visible]))),
        )
        if y_start >= y_end:
            return
        rows = np.arange(y_start, y_end, dtype=np.float64)[:, None]
        screen_y = rows
        region_depth = self.depth[y_start:y_end, x_start : x_end + 1]
        candidate = (
            column_visible[None, :]
            & (screen_y >= top_screen[None, :])
            & (screen_y < bottom_screen[None, :])
            & (depth[None, :] < region_depth)
        )
        if not candidate.any():
            return
        if texture is None:
            mask = np.ones(candidate.shape, dtype=bool)
            colors = np.empty((*candidate.shape, 3), dtype=np.uint8)
            colors[:] = (255, 0, 255)
        else:
            z_relative = (
                (self.center_y - screen_y) * depth[None, :] / self.focal
            )
            texture_v = np.floor(
                texture_mid - z_relative
            ).astype(np.int64) % texture.height
            texture_u = np.floor(u).astype(np.int64)[None, :] % texture.width
            indices = texture.indices[texture_v, texture_u]
            if texture.mask is not None:
                mask = texture.mask[texture_v, texture_u]
            else:
                mask = np.ones(indices.shape, dtype=bool)
            safe_depth = np.where(column_visible, depth, VIS_DISTANCE)
            levels = self._light_level(light, safe_depth)[None, :]
            colors = self._light_lut[levels, indices]
        region_color = self.framebuffer[
            y_start:y_end, x_start : x_end + 1
        ]
        write = candidate & mask
        if write.any():
            region_color[write] = colors[write]
            if texture is None:
                top_edge = np.ceil(top_screen).astype(np.int64)[None, :]
                bottom_edge = (
                    np.ceil(bottom_screen).astype(np.int64) - 1
                )[None, :]
                column_edge = (
                    (columns == x_start) | (columns == x_end)
                )[None, :]
                outline = write & (
                    (screen_y == top_edge)
                    | (screen_y == bottom_edge)
                    | column_edge
                )
                region_color[outline] = (0, 0, 0)
            region_depth[write] = np.broadcast_to(
                depth[None, :], write.shape
            )[write]
            self.stats["walls"] += 1

    def _light_level(self, light: int, depth: np.ndarray) -> np.ndarray:
        shade = 64.0 - (max(0, min(255, int(light))) + 12) * 0.25
        depth = np.maximum(depth, 1.0)
        visibility = np.minimum(24.0, VIS_DISTANCE / depth)
        return np.clip(np.rint(shade - visibility), 0, 31).astype(np.intp)

    # ---------------------------------------------------------------- flats

    def _project_polygon(
        self, polygon: List[Tuple[int, int]], z: float
    ) -> Optional[List[Tuple[float, float]]]:
        camera_points = []
        for x, y in polygon:
            dx = x - self.camera_x
            dy = y - self.camera_y
            camera_points.append(
                (dx * self.cy + dy * self.sy, dx * self.sy - dy * self.cy)
            )
        clipped = self._clip_near_polygon(camera_points)
        if len(clipped) < 3:
            return None
        projected = []
        for forward, lateral in clipped:
            if forward < NEAR_CLIP:
                continue
            screen_x = self.center_x + lateral / forward * self.focal
            screen_y = (
                self.center_y
                - (z - self.camera_z) * self.focal / forward
            )
            projected.append((screen_x, screen_y))
        if len(projected) < 3:
            return None
        return projected

    @staticmethod
    def _clip_near_polygon(
        points: List[Tuple[float, float]],
    ) -> List[Tuple[float, float]]:
        if not points:
            return []
        result: List[Tuple[float, float]] = []
        count = len(points)
        for index in range(count):
            current = points[index]
            following = points[(index + 1) % count]
            current_inside = current[0] >= NEAR_CLIP
            following_inside = following[0] >= NEAR_CLIP
            if current_inside:
                result.append(current)
            if current_inside != following_inside:
                t = (NEAR_CLIP - current[0]) / (following[0] - current[0])
                result.append(
                    (
                        NEAR_CLIP,
                        current[1] + (following[1] - current[1]) * t,
                    )
                )
        return result

    def _polygon_mask(
        self, projected: List[Tuple[float, float]]
    ) -> Optional[Tuple[np.ndarray, int, int]]:
        min_x = min(point[0] for point in projected)
        max_x = max(point[0] for point in projected)
        min_y = min(point[1] for point in projected)
        max_y = max(point[1] for point in projected)
        if max_x < 0 or min_x >= self.width or max_y < 0 or min_y >= self.height:
            return None
        left = max(0, int(math.floor(min_x)))
        top = max(0, int(math.floor(min_y)))
        right = min(self.width, int(math.ceil(max_x)) + 1)
        bottom = min(self.height, int(math.ceil(max_y)) + 1)
        if right <= left or bottom <= top:
            return None
        mask_image = Image.new("1", (right - left, bottom - top), 0)
        draw = ImageDraw.Draw(mask_image)
        draw.polygon(
            [(x - left, y - top) for x, y in projected],
            fill=1,
        )
        mask = np.asarray(mask_image, dtype=bool)
        return mask, left, top

    def _render_flat(
        self,
        subsector: BspSubsector,
        z: float,
        texture_name_value: str,
        light: int,
        ceiling: bool,
    ) -> None:
        texture = self._flat_texture(texture_name_value)
        if texture is None:
            return
        projected = self._project_polygon(subsector.polygon, z)
        if projected is None:
            return
        mask_result = self._polygon_mask(projected)
        if mask_result is None:
            return
        mask, left, top = mask_result
        local_y, local_x = np.nonzero(mask)
        if len(local_x) == 0:
            return
        pixel_x = local_x + left + 0.5
        pixel_y = local_y + top + 0.5
        screen_x = (pixel_x - self.center_x) / self.focal
        vertical = (self.center_y - pixel_y) / self.focal
        denominator = self.sp + vertical * self.cp
        with np.errstate(divide="ignore", invalid="ignore"):
            depth = (z - self.camera_z) / denominator
        keep = (
            np.isfinite(depth)
            & (depth > NEAR_CLIP)
            & (depth < VIEW_DISTANCE)
            & (np.abs(denominator) > 1e-7)
        )
        if not keep.any():
            return
        pixel_x = pixel_x[keep]
        pixel_y = pixel_y[keep]
        depth = depth[keep]
        screen_x = screen_x[keep]
        vertical = vertical[keep]
        global_x = local_x[keep] + left
        global_y = local_y[keep] + top
        keep = depth < self.depth[global_y, global_x]
        if not keep.any():
            return
        pixel_x = pixel_x[keep]
        pixel_y = pixel_y[keep]
        depth = depth[keep]
        screen_x = screen_x[keep]
        vertical = vertical[keep]
        global_x = global_x[keep]
        global_y = global_y[keep]
        forward = self.cp - vertical * self.sp
        direction_x = forward * self.cy + screen_x * self.sy
        direction_y = forward * self.sy - screen_x * self.cy
        world_x = self.camera_x + depth * direction_x
        world_y = self.camera_y + depth * direction_y
        tex_u = (
            np.floor(world_x).astype(np.int64) % texture.width
        )
        tex_v = (
            np.floor(-world_y).astype(np.int64) % texture.height
        )
        indices = texture.indices[tex_v, tex_u]
        levels = self._light_level(light, depth)
        colors = self._light_lut[levels, indices]
        self.framebuffer[global_y, global_x] = colors
        self.depth[global_y, global_x] = depth
        self.stats["flats"] += 1

    def _render_things(self) -> None:
        for thing, info, sector in self._things:
            texture = self._sprite_texture(info.sprite)
            if texture is None:
                continue
            self._raster_sprite(thing, sector, texture)

    def _raster_sprite(self, thing, sector: MapSector, texture: TextureImage) -> None:
        dx = thing.x - self.camera_x
        dy = thing.y - self.camera_y
        forward = dx * self.cy + dy * self.sy
        lateral = dx * self.sy - dy * self.cy
        if forward <= NEAR_CLIP or forward > VIEW_DISTANCE:
            return
        screen_x = self.center_x + lateral / forward * self.focal
        bottom_z = sector.floor_height
        top_z = bottom_z + texture.height
        screen_top = self.center_y - (top_z - self.camera_z) * self.focal / forward
        screen_bottom = (
            self.center_y - (bottom_z - self.camera_z) * self.focal / forward
        )
        if screen_bottom <= screen_top:
            return
        width = texture.width * self.focal / forward
        if width < 0.5:
            return
        left = screen_x - width / 2.0
        right = screen_x + width / 2.0
        if right < 0 or left >= self.width:
            return
        x_start = max(0, int(math.ceil(left)))
        x_end = min(self.width - 1, int(math.floor(right)))
        y_start = max(0, int(math.ceil(screen_top)))
        y_end = min(self.height - 1, int(math.floor(screen_bottom)))
        if x_start > x_end or y_start > y_end:
            return
        pixel_x = np.arange(x_start, x_end + 1, dtype=np.float64) + 0.5
        pixel_y = np.arange(y_start, y_end + 1, dtype=np.float64)[:, None] + 0.5
        tex_u = np.clip(
            (pixel_x - left) / max(width, 1e-9) * texture.width,
            0,
            texture.width - 1,
        ).astype(np.int64)[None, :]
        tex_v = np.clip(
            (pixel_y - screen_top)
            / max(screen_bottom - screen_top, 1e-9)
            * texture.height,
            0,
            texture.height - 1,
        ).astype(np.int64)
        indices = texture.indices[tex_v, tex_u]
        mask = (
            texture.mask[tex_v, tex_u]
            if texture.mask is not None
            else np.ones(indices.shape, dtype=bool)
        )
        levels = self._light_level(sector.light, np.asarray([forward]))[0]
        colors = self._light_lut[levels, indices]
        region_depth = self.depth[y_start : y_end + 1, x_start : x_end + 1]
        region_color = self.framebuffer[
            y_start : y_end + 1, x_start : x_end + 1
        ]
        write = mask & (forward < region_depth)
        if write.any():
            region_color[write] = colors[write]
            region_depth[write] = forward
            self.stats["things"] += 1

    def _render_sky(self, subsector: BspSubsector) -> None:
        sector = subsector.sector
        projected = self._project_polygon(
            subsector.polygon, sector.ceiling_height
        )
        if projected is None:
            return
        mask_result = self._polygon_mask(projected)
        if mask_result is None:
            return
        mask, left, top = mask_result
        local_y, local_x = np.nonzero(mask)
        if len(local_x) == 0:
            return
        pixel_x = local_x + left + 0.5
        pixel_y = local_y + top + 0.5
        global_x = local_x + left
        global_y = local_y + top
        sky = self._sky
        if sky is None:
            write = SKY_DEPTH < self.depth[global_y, global_x]
            if write.any():
                self.framebuffer[global_y[write], global_x[write]] = (
                    32,
                    48,
                    78,
                )
                self.depth[global_y[write], global_x[write]] = SKY_DEPTH
                self.stats["sky"] += 1
            return
        angle = self.yaw - np.arctan(
            (pixel_x - self.center_x) / self.focal
        )
        tex_u = (
            np.floor(angle * (4.0 * sky.width / (2.0 * math.pi)))
            .astype(np.int64)
            % sky.width
        )
        tex_v = (
            np.floor(pixel_y - self.center_y + sky.height / 2.0)
            .astype(np.int64)
            % sky.height
        )
        indices = sky.indices[tex_v, tex_u]
        colors = self._light_lut[0, indices]
        write = SKY_DEPTH < self.depth[global_y, global_x]
        if write.any():
            self.framebuffer[global_y[write], global_x[write]] = colors[write]
            self.depth[global_y[write], global_x[write]] = SKY_DEPTH
            self.stats["sky"] += 1
