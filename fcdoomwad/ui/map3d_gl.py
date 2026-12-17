"""OpenGL renderer and GLX host for the 3D map preview."""

from __future__ import annotations

import ctypes
import ctypes.util
import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

try:
    from OpenGL import GL
except Exception:  # pragma: no cover - optional dependency
    GL = None  # type: ignore

from ..core.config.things import thing_info
from ..core.maps.bsp import BspMap, BspSeg, BspSubsector, read_bsp_map
from ..core.maps.mapgroup import MapGroup
from ..core.maps.model import MapSector, MapSet, point_in_polygon, texture_name
from ..core.maps.triangulate import classify_polygon_loops, triangulate_with_holes
from ..core.palette import PaletteSet
from ..core.wad import WadFile
from ..resources import ResourceManager

OPENGL_AVAILABLE = bool(
    GL is not None
    and ctypes.util.find_library("X11")
    and ctypes.util.find_library("GL")
)

SKY_FLATS = {"F_SKY1", "F_SKY2", "F_SKY3"}
SKY_TEXTURES = ("SKY1", "SKY2", "SKY3")
PLAYER_START_TYPES = (1, 2, 3, 4)

MAIN_VERTEX_SHADER = """
#version 330 core
layout(location = 0) in vec3 a_pos;
layout(location = 1) in vec2 a_uv;
layout(location = 2) in float a_light;
layout(location = 3) in vec3 a_normal;

uniform mat4 u_mvp;
uniform vec3 u_camera;
uniform vec3 u_forward;

out vec2 v_uv;
out float v_light;
out float v_depth;
out vec3 v_normal;
out vec3 v_world_pos;

void main()
{
    gl_Position = u_mvp * vec4(a_pos, 1.0);
    v_uv = a_uv;
    v_light = a_light;
    v_depth = dot(a_pos - u_camera, u_forward);
    v_normal = a_normal;
    v_world_pos = a_pos;
}
"""

MAIN_FRAGMENT_SHADER = """
#version 330 core
in vec2 v_uv;
in float v_light;
in float v_depth;
in vec3 v_normal;
in vec3 v_world_pos;

uniform sampler2D u_texture;
uniform sampler2D u_colormap;
uniform bool u_fullbright;
uniform bool u_face_cull;
uniform bool u_solid;
uniform vec3 u_solid_color;
uniform vec3 u_camera_pos;

out vec4 fragColor;

void main()
{
    if (u_face_cull && dot(v_normal, u_camera_pos - v_world_pos) <= 0.0)
        discard;
    if (u_solid)
    {
        fragColor = vec4(u_solid_color, 1.0);
        return;
    }
    vec4 texel = texture(u_texture, v_uv);
    if (texel.a < 0.5)
        discard;

    float index = texel.r;
    float shade = 64.0 - (v_light + 12.0) * 0.25;
    float visibility = min(24.0, 1600.0 / max(v_depth, 1.0));
    float level = u_fullbright ? 0.0 : floor(shade - visibility + 0.5);
    level = clamp(level, 0.0, 31.0);
    float u = (index * 255.0 + 0.5) / 256.0;
    float v = (level + 0.5) / 32.0;
    vec3 color = texture(u_colormap, vec2(u, v)).rgb;
    fragColor = vec4(color, 1.0);
}
"""

SKY_VERTEX_SHADER = """
#version 330 core
layout(location = 0) in vec2 a_pos;
out vec2 v_uv;

void main()
{
    v_uv = a_pos * 0.5 + 0.5;
    gl_Position = vec4(a_pos, 0.0, 1.0);
}
"""

SKY_FRAGMENT_SHADER = """
#version 330 core
in vec2 v_uv;

uniform sampler2D u_texture;
uniform sampler2D u_colormap;
uniform float u_yaw;
uniform float u_pitch;
uniform float u_span;

out vec4 fragColor;

void main()
{
    float sky_height = float(textureSize(u_texture, 0).y);
    float u = fract(u_yaw * 0.6366197723675814 + (0.5 - v_uv.x) * u_span);
    float v = fract(v_uv.y * (200.0 / sky_height) + u_pitch * 0.5 + 0.5);
    vec4 texel = texture(u_texture, vec2(u, v));
    float index = (texel.r * 255.0 + 0.5) / 256.0;
    vec3 color = texture(u_colormap, vec2(index, 0.5 / 32.0)).rgb;
    fragColor = vec4(color, 1.0);
}
"""

OVERLAY_VERTEX_SHADER = """
#version 330 core
layout(location = 0) in vec3 a_pos;
uniform mat4 u_mvp;
void main()
{
    gl_Position = u_mvp * vec4(a_pos, 1.0);
}
"""

OVERLAY_FRAGMENT_SHADER = """
#version 330 core
uniform vec4 u_color;
out vec4 fragColor;
void main()
{
    fragColor = u_color;
}
"""


class GLXContext:
    """Create a GLX context for an existing Tk widget window."""

    def __init__(self, widget) -> None:
        if GL is None:
            raise RuntimeError("PyOpenGL is not installed")
        self.display = None
        self.context = None
        self.xid = widget.winfo_id()
        self.widget = widget
        self._create()

    def _create(self) -> None:
        x11 = ctypes.CDLL(ctypes.util.find_library("X11"))
        gl = ctypes.CDLL(ctypes.util.find_library("GL"))
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XGetWindowAttributes.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(_XWindowAttributes),
        ]
        x11.XGetWindowAttributes.restype = ctypes.c_int
        x11.XVisualIDFromVisual.argtypes = [ctypes.c_void_p]
        x11.XVisualIDFromVisual.restype = ctypes.c_ulong
        gl.glXCreateContext.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_XVisualInfo),
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        gl.glXCreateContext.restype = ctypes.c_void_p
        gl.glXMakeCurrent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_void_p,
        ]
        gl.glXMakeCurrent.restype = ctypes.c_int
        gl.glXSwapBuffers.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        gl.glXDestroyContext.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self._x11 = x11
        self._gl = gl
        display = x11.XOpenDisplay(None)
        if not display:
            raise RuntimeError("Could not open X display")
        self.display = display
        attributes = _XWindowAttributes()
        if not x11.XGetWindowAttributes(display, self.xid, ctypes.byref(attributes)):
            self.close()
            raise RuntimeError("Could not query Tk window attributes")
        visual = _XVisualInfo()
        visual.visual = attributes.visual
        visual.visualid = x11.XVisualIDFromVisual(attributes.visual)
        visual.screen = 0
        visual.depth = attributes.depth
        visual.c_class = attributes.c_class
        visual.red_mask = 0xFF0000
        visual.green_mask = 0x00FF00
        visual.blue_mask = 0x0000FF
        visual.colormap_size = 256
        visual.bits_per_rgb = 8
        context = gl.glXCreateContext(
            display, ctypes.byref(visual), None, True
        )
        if not context:
            self.close()
            raise RuntimeError("Could not create a GLX context")
        self.context = context
        if not gl.glXMakeCurrent(display, self.xid, context):
            self.close()
            raise RuntimeError("Could not make the GLX context current")

    def make_current(self) -> None:
        if self.display and self.context:
            self._gl.glXMakeCurrent(self.display, self.xid, self.context)

    def swap(self) -> None:
        if self.display:
            self._gl.glXSwapBuffers(self.display, self.xid)

    def close(self) -> None:
        if getattr(self, "display", None):
            try:
                if getattr(self, "context", None):
                    self._gl.glXMakeCurrent(self.display, 0, None)
                    self._gl.glXDestroyContext(self.display, self.context)
            except Exception:
                pass
            try:
                self._x11.XCloseDisplay(self.display)
            except Exception:
                pass
        self.context = None
        self.display = None


class _XWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("border_width", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("visual", ctypes.c_void_p),
        ("root", ctypes.c_ulong),
        ("c_class", ctypes.c_int),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("map_installed", ctypes.c_int),
        ("map_state", ctypes.c_int),
        ("all_event_masks", ctypes.c_long),
        ("your_event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("screen", ctypes.c_void_p),
    ]


class _XVisualInfo(ctypes.Structure):
    _fields_ = [
        ("visual", ctypes.c_void_p),
        ("visualid", ctypes.c_ulong),
        ("screen", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("c_class", ctypes.c_int),
        ("red_mask", ctypes.c_ulong),
        ("green_mask", ctypes.c_ulong),
        ("blue_mask", ctypes.c_ulong),
        ("colormap_size", ctypes.c_int),
        ("bits_per_rgb", ctypes.c_int),
    ]


@dataclass
class GLTexture:
    texture: int
    width: int
    height: int


@dataclass
class GLBatch:
    texture: Optional[GLTexture]
    vao: int
    vbo: int
    count: int
    facing: bool = False
    solid_color: Optional[Tuple[float, float, float]] = None


def _normalize(vector: np.ndarray) -> np.ndarray:
    length = float(np.linalg.norm(vector))
    if length <= 1e-9:
        return np.array([1.0, 0.0, 0.0])
    return vector / length


def _projection(
    width: int, height: int, near: float, far: float
) -> np.ndarray:
    # 4:3 Doom view: 90-degree horizontal FOV and 64-degree vertical FOV.
    # Wider windows extend the horizontal FOV while keeping the vertical view.
    focal_x = max(1.0, height * (2.0 / 3.0))
    focal_y = max(1.0, height * 0.8)
    matrix = np.zeros((4, 4), dtype=np.float64)
    matrix[0, 0] = 2.0 * focal_x / max(width, 1)
    matrix[1, 1] = 2.0 * focal_y / max(height, 1)
    matrix[2, 2] = (far + near) / (near - far)
    matrix[2, 3] = (2.0 * far * near) / (near - far)
    matrix[3, 2] = -1.0
    return matrix


def _view_matrix(eye: np.ndarray, yaw: float, pitch: float) -> Tuple[np.ndarray, np.ndarray]:
    cp = math.cos(pitch)
    sp = math.sin(pitch)
    cy = math.cos(yaw)
    sy = math.sin(yaw)
    forward = _normalize(np.array([cy * cp, sy * cp, sp], dtype=np.float64))
    # Doom map space is right-handed with X east, Y north, Z up. Facing +X,
    # the camera's right side is -Y (south); using +Y here mirrored the map.
    right = np.array([sy, -cy, 0.0], dtype=np.float64)
    up = np.cross(right, forward)
    view = np.array(
        [
            [right[0], right[1], right[2], -right.dot(eye)],
            [up[0], up[1], up[2], -up.dot(eye)],
            [-forward[0], -forward[1], -forward[2], forward.dot(eye)],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    return view, forward


class GLMapRenderer:
    """Static OpenGL geometry and texture cache for one Doom map."""

    def __init__(
        self,
        wad: WadFile,
        group: MapGroup,
        mapset: MapSet,
        resources: ResourceManager,
        palettes: PaletteSet,
        use_bsp: bool = True,
        texture_cache: Optional[Dict[Tuple[str, str], GLTexture]] = None,
    ) -> None:
        if GL is None:
            raise RuntimeError("PyOpenGL is not installed")
        self.wad = wad
        self.group = group
        self.map = mapset
        self.resources = resources
        self.palettes = palettes
        self.bsp: Optional[BspMap] = (
            read_bsp_map(wad, group, mapset) if use_bsp else None
        )
        self._textures: Dict[Tuple[str, str], GLTexture] = (
            texture_cache if texture_cache is not None else {}
        )
        self._shared_textures = texture_cache is not None
        self._sector_polygons: Dict[MapSector, List[List[Tuple[float, float]]]] = {}
        self._vertex_batches: Dict[Tuple[str, str], List[float]] = {}
        self._batches: List[GLBatch] = []
        self._untextured_wall_edges: List[float] = []
        self._sprite_entries: List[Tuple[float, float, float, float, GLTexture, float]] = []
        self._dynamic_vao = 0
        self._dynamic_vbo = 0
        self._sky_texture: Optional[GLTexture] = None
        self._light_texture = 0
        self._main_program = 0
        self._sky_program = 0
        self._overlay_program = 0
        self._overlay_mvp = 0
        self._overlay_color = 0
        self._overlay_vao = 0
        self._overlay_vbo = 0
        self._sky_vao = 0
        self._sky_vbo = 0
        self._uniforms: Dict[str, int] = {}
        self._build_shaders()
        self._build_light_lut()
        self._load_planets_and_geometry()

    # ------------------------------------------------------------------ setup

    def _compile_shader(self, kind: int, source: str) -> int:
        shader = GL.glCreateShader(kind)
        GL.glShaderSource(shader, source)
        GL.glCompileShader(shader)
        if not GL.glGetShaderiv(shader, GL.GL_COMPILE_STATUS):
            raise RuntimeError(GL.glGetShaderInfoLog(shader).decode("utf-8", "replace"))
        return shader

    def _link_program(self, vertex_source: str, fragment_source: str) -> int:
        vertex = self._compile_shader(GL.GL_VERTEX_SHADER, vertex_source)
        fragment = self._compile_shader(GL.GL_FRAGMENT_SHADER, fragment_source)
        program = GL.glCreateProgram()
        GL.glAttachShader(program, vertex)
        GL.glAttachShader(program, fragment)
        GL.glLinkProgram(program)
        GL.glDeleteShader(vertex)
        GL.glDeleteShader(fragment)
        if not GL.glGetProgramiv(program, GL.GL_LINK_STATUS):
            raise RuntimeError(GL.glGetProgramInfoLog(program).decode("utf-8", "replace"))
        return program

    def _build_shaders(self) -> None:
        self._main_program = self._link_program(
            MAIN_VERTEX_SHADER, MAIN_FRAGMENT_SHADER
        )
        self._sky_program = self._link_program(
            SKY_VERTEX_SHADER, SKY_FRAGMENT_SHADER
        )
        self._overlay_program = self._link_program(
            OVERLAY_VERTEX_SHADER, OVERLAY_FRAGMENT_SHADER
        )
        self._overlay_mvp = GL.glGetUniformLocation(self._overlay_program, "u_mvp")
        self._overlay_color = GL.glGetUniformLocation(self._overlay_program, "u_color")
        self._uniforms = {
            "u_mvp": GL.glGetUniformLocation(self._main_program, "u_mvp"),
            "u_camera": GL.glGetUniformLocation(self._main_program, "u_camera"),
            "u_forward": GL.glGetUniformLocation(self._main_program, "u_forward"),
            "u_texture": GL.glGetUniformLocation(self._main_program, "u_texture"),
            "u_colormap": GL.glGetUniformLocation(self._main_program, "u_colormap"),
            "u_fullbright": GL.glGetUniformLocation(self._main_program, "u_fullbright"),
            "u_face_cull": GL.glGetUniformLocation(self._main_program, "u_face_cull"),
            "u_camera_pos": GL.glGetUniformLocation(self._main_program, "u_camera_pos"),
            "u_solid": GL.glGetUniformLocation(self._main_program, "u_solid"),
            "u_solid_color": GL.glGetUniformLocation(self._main_program, "u_solid_color"),
            "sky_texture": GL.glGetUniformLocation(self._sky_program, "u_texture"),
            "sky_colormap": GL.glGetUniformLocation(self._sky_program, "u_colormap"),
            "sky_yaw": GL.glGetUniformLocation(self._sky_program, "u_yaw"),
            "sky_pitch": GL.glGetUniformLocation(self._sky_program, "u_pitch"),
            "sky_span": GL.glGetUniformLocation(self._sky_program, "u_span"),
        }

    def _build_light_lut(self) -> None:
        palette = np.asarray(self.palettes.palette(0), dtype=np.uint8)
        colormap = self.resources.colormap(self.wad)
        if colormap is not None and len(colormap.maps) >= 32:
            maps = np.frombuffer(
                b"".join(colormap.maps[:32]), dtype=np.uint8
            ).reshape(32, 256)
        else:
            maps = np.tile(np.arange(256, dtype=np.uint8), (32, 1))
        lut = palette[maps]
        texture = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
        GL.glTexImage2D(
            GL.GL_TEXTURE_2D,
            0,
            GL.GL_RGB8,
            256,
            32,
            0,
            GL.GL_RGB,
            GL.GL_UNSIGNED_BYTE,
            lut.tobytes(),
        )
        self._light_texture = texture

    def _upload_texture(
        self, kind: str, name: str, indices: np.ndarray, mask: Optional[np.ndarray]
    ) -> Optional[GLTexture]:
        key = (kind, name.upper())
        cached = self._textures.get(key)
        if cached is not None:
            return cached
        height, width = indices.shape
        if height <= 0 or width <= 0:
            return None
        data = np.empty((height, width, 4), dtype=np.uint8)
        data[..., 0] = indices
        data[..., 1] = 0
        data[..., 2] = 0
        data[..., 3] = 255 if mask is None else (mask.astype(np.uint8) * 255)
        texture = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_REPEAT)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_REPEAT)
        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
        GL.glTexImage2D(
            GL.GL_TEXTURE_2D,
            0,
            GL.GL_RGBA8,
            width,
            height,
            0,
            GL.GL_RGBA,
            GL.GL_UNSIGNED_BYTE,
            data.tobytes(),
        )
        result = GLTexture(texture, width, height)
        self._textures[key] = result
        return result

    def _wall_texture(self, name: str) -> Optional[GLTexture]:
        key_name = texture_name(name).upper()
        if not key_name or key_name == "-":
            return None
        cached = self._textures.get(("wall", key_name))
        if cached is not None:
            return cached
        patch = self.resources.composite_texture(self.wad, key_name)
        if patch is None or patch.width <= 0 or patch.height <= 0:
            return None
        indices = np.frombuffer(patch.pixels, dtype=np.uint8).reshape(
            patch.height, patch.width
        )
        mask = np.frombuffer(patch.mask, dtype=np.uint8).reshape(
            patch.height, patch.width
        ).astype(bool)
        return self._upload_texture("wall", key_name, indices, mask)

    def _flat_texture(self, name: str) -> Optional[GLTexture]:
        key_name = texture_name(name).upper()
        if not key_name or key_name == "-":
            return None
        cached = self._textures.get(("flat", key_name))
        if cached is not None:
            return cached
        flat = self.resources.flat_image(self.wad, key_name)
        if flat is None or flat.width <= 0 or flat.height <= 0:
            return None
        indices = np.frombuffer(flat.pixels, dtype=np.uint8).reshape(
            flat.height, flat.width
        )
        return self._upload_texture("flat", key_name, indices, None)

    def _sprite_texture(self, sprite: str) -> Optional[GLTexture]:
        key_name = sprite.upper()
        cached = self._textures.get(("sprite", key_name))
        if cached is not None:
            return cached
        patch = self.resources.sprite_image(self.wad, sprite)
        if patch is None or patch.width <= 0 or patch.height <= 0:
            return None
        indices = np.frombuffer(patch.pixels, dtype=np.uint8).reshape(
            patch.height, patch.width
        )
        mask = np.frombuffer(patch.mask, dtype=np.uint8).reshape(
            patch.height, patch.width
        ).astype(bool)
        return self._upload_texture("sprite", key_name, indices, mask)

    @staticmethod
    def _is_sky(name: str) -> bool:
        return texture_name(name).upper() in SKY_FLATS

    # --------------------------------------------------------------- geometry

    def _batch_append(self, kind: str, name: str, values: List[float]) -> None:
        key = (kind, name.upper())
        self._vertex_batches.setdefault(key, []).extend(values)

    def _add_triangle(
        self,
        kind: str,
        texture: GLTexture,
        name: str,
        p1,
        p2,
        p3,
        uv1,
        uv2,
        uv3,
        light: float,
        normal=(0.0, 0.0, 0.0),
    ) -> None:
        for point, uv in ((p1, uv1), (p2, uv2), (p3, uv3)):
            self._batch_append(
                kind,
                name,
                [
                    float(point[0]),
                    float(point[1]),
                    float(point[2]),
                    uv[0],
                    uv[1],
                    light,
                    normal[0],
                    normal[1],
                    normal[2],
                ],
            )

    def _add_quad(
        self,
        kind: str,
        texture: GLTexture,
        name: str,
        p1,
        p2,
        p3,
        p4,
        uv1,
        uv2,
        uv3,
        uv4,
        light: float,
        normal=(0.0, 0.0, 0.0),
    ) -> None:
        self._add_triangle(
            kind, texture, name, p1, p2, p3, uv1, uv2, uv3, light, normal
        )
        self._add_triangle(
            kind, texture, name, p1, p3, p4, uv1, uv3, uv4, light, normal
        )

    def _wall_pieces_for(self, side, front, back):
        if front is None:
            return []
        ff, fc = front.floor_height, front.ceiling_height
        pieces = []
        if back is None:
            pieces.append(("middle", side.middle, fc, ff))
            return pieces
        bf, bc = back.floor_height, back.ceiling_height
        if fc > bc:
            pieces.append(("top", side.upper, fc, bc))
        if ff < bf:
            pieces.append(("bottom", side.lower, bf, ff))
        if texture_name(side.middle) not in ("", "-"):
            pieces.append(("middle", side.middle, fc, ff))
        return pieces

    def _wall_alignment_for(
        self, line, side, front, back, part: str, texture: GLTexture
    ) -> float:
        if front is None:
            return 0.0
        flags = line.flags
        if part == "top":
            if flags & 8:
                alignment = front.ceiling_height
            else:
                base = back.ceiling_height if back is not None else front.ceiling_height
                alignment = base + texture.height
        elif part == "bottom":
            if flags & 16:
                alignment = front.ceiling_height
            else:
                base = back.floor_height if back is not None else front.floor_height
                alignment = base
        else:
            if flags & 16:
                alignment = front.floor_height + texture.height
            else:
                alignment = front.ceiling_height
        return alignment + side.offset_y

    def _build_wall_side(
        self,
        line,
        side,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        front,
        back,
        side_is_front: bool,
    ) -> None:
        if front is None:
            return
        lx = line.v2.x - line.v1.x
        ly = line.v2.y - line.v1.y
        line_length = math.hypot(lx, ly)
        if line_length <= 1e-9:
            return
        ux, uy = lx / line_length, ly / line_length
        d1 = (x1 - line.v1.x) * ux + (y1 - line.v1.y) * uy
        d2 = (x2 - line.v1.x) * ux + (y2 - line.v1.y) * uy
        if d2 < d1:
            x1, x2 = x2, x1
            y1, y2 = y2, y1
            d1, d2 = d2, d1
        for part, name, top_z, bottom_z in self._wall_pieces_for(side, front, back):
            texture = self._wall_texture(name)
            if top_z <= bottom_z:
                continue
            if side_is_front:
                normal = (ly / line_length, -lx / line_length, 0.0)
            else:
                normal = (-ly / line_length, lx / line_length, 0.0)
            top1 = (x1, y1, top_z)
            bottom1 = (x1, y1, bottom_z)
            top2 = (x2, y2, top_z)
            bottom2 = (x2, y2, bottom_z)
            if texture is None:
                solid = GLTexture(0, 1, 1)
                self._add_quad(
                    "wall_solid", solid, "FF00FF",
                    top1, top2, bottom2, bottom1,
                    (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0),
                    float(front.light), normal,
                )
                self._untextured_wall_edges.extend(
                    coordinate
                    for first, second in (
                        (top1, top2),
                        (top2, bottom2),
                        (bottom2, bottom1),
                        (bottom1, top1),
                    )
                    for point in (first, second)
                    for coordinate in point
                )
                continue
            alignment = self._wall_alignment_for(
                line, side, front, back, part, texture
            )
            if side_is_front:
                u1 = (d1 + side.offset_x) / texture.width
                u2 = (d2 + side.offset_x) / texture.width
            else:
                u1 = (line_length - d1 + side.offset_x) / texture.width
                u2 = (line_length - d2 + side.offset_x) / texture.width
            v1 = (alignment - top_z) / texture.height
            v2 = (alignment - bottom_z) / texture.height
            self._add_quad(
                "wall",
                texture,
                name,
                top1,
                top2,
                bottom2,
                bottom1,
                (u1, v1),
                (u2, v1),
                (u2, v2),
                (u1, v2),
                float(front.light),
                normal,
            )

    def _build_wall(self, seg: BspSeg) -> None:
        self._build_wall_side(
            seg.line,
            seg.side,
            seg.v1.x,
            seg.v1.y,
            seg.v2.x,
            seg.v2.y,
            seg.sector,
            seg.back_sector,
            seg.front,
        )

    def _add_flat_polygon(
        self,
        polygon,
        z: float,
        texture_name_value: str,
        light: float,
    ) -> None:
        texture = self._flat_texture(texture_name_value)
        if texture is None or len(polygon) < 3:
            return
        for a, b, c in self._polygon_triangles(polygon):
            self._add_triangle(
                "flat",
                texture,
                texture_name_value,
                (a[0], a[1], z),
                (b[0], b[1], z),
                (c[0], c[1], z),
                (a[0] / texture.width, -a[1] / texture.height),
                (b[0] / texture.width, -b[1] / texture.height),
                (c[0] / texture.width, -c[1] / texture.height),
                light,
            )

    def _add_flat_fan(
        self,
        polygon,
        z: float,
        texture_name_value: str,
        light: float,
    ) -> None:
        texture = self._flat_texture(texture_name_value)
        if texture is None or len(polygon) < 3:
            return
        first = polygon[0]
        for index in range(1, len(polygon) - 1):
            p2 = polygon[index]
            p3 = polygon[index + 1]
            self._add_triangle(
                "flat",
                texture,
                texture_name_value,
                (first[0], first[1], z),
                (p2[0], p2[1], z),
                (p3[0], p3[1], z),
                (first[0] / texture.width, -first[1] / texture.height),
                (p2[0] / texture.width, -p2[1] / texture.height),
                (p3[0] / texture.width, -p3[1] / texture.height),
                light,
            )

    @staticmethod
    def _polygon_triangles(polygon):
        count = len(polygon)
        if count < 3:
            return []
        indices = list(range(count))
        area = 0.0
        for index in range(count):
            x1, y1 = polygon[index]
            x2, y2 = polygon[(index + 1) % count]
            area += x1 * y2 - x2 * y1
        if area < 0:
            indices.reverse()

        def cross(a, b, c):
            return (b[0] - a[0]) * (c[1] - a[1]) - (
                b[1] - a[1]
            ) * (c[0] - a[0])

        result = []
        guard = 0
        while len(indices) > 3 and guard < count * count:
            guard += 1
            found = False
            for position in range(len(indices)):
                prev = indices[position - 1]
                current = indices[position]
                following = indices[(position + 1) % len(indices)]
                a = polygon[prev]
                b = polygon[current]
                c = polygon[following]
                if cross(a, b, c) <= 0:
                    continue
                contains = False
                for point_index in indices:
                    if point_index in (prev, current, following):
                        continue
                    point = polygon[point_index]
                    if (
                        cross(a, b, point) >= 0
                        and cross(b, c, point) >= 0
                        and cross(c, a, point) >= 0
                    ):
                        contains = True
                        break
                if contains:
                    continue
                result.append((a, b, c))
                indices.pop(position)
                found = True
                break
            if not found:
                break
        if len(indices) == 3:
            result.append(
                (polygon[indices[0]], polygon[indices[1]], polygon[indices[2]])
            )
        elif not result:
            first = polygon[0]
            for index in range(1, count - 1):
                result.append((first, polygon[index], polygon[index + 1]))
        return result

    def _build_flat(
        self,
        subsector: BspSubsector,
        z: float,
        texture_name_value: str,
        light: float,
    ) -> None:
        self._add_flat_fan(
            subsector.polygon, z, texture_name_value, light
        )

    def _sector_at(self, x: float, y: float) -> Optional[MapSector]:
        if self.bsp is not None:
            if not self.bsp.nodes:
                return (
                    self.bsp.subsectors[0].sector
                    if self.bsp.subsectors
                    else None
                )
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
        for sector, polygons in self._sector_polygons.items():
            for polygon in polygons:
                if point_in_polygon(x, y, polygon):
                    return sector
        return None

    def _build_bsp_geometry(self) -> None:
        assert self.bsp is not None
        for subsector in self.bsp.subsectors:
            sector = subsector.sector
            if sector.floor_height < sector.ceiling_height:
                self._build_flat(
                    subsector,
                    sector.floor_height,
                    sector.floor_texture,
                    float(sector.light),
                )
                if not self._is_sky(sector.ceiling_texture):
                    self._build_flat(
                        subsector,
                        sector.ceiling_height,
                        sector.ceiling_texture,
                        float(sector.light),
                    )
            for seg in subsector.segs:
                self._build_wall(seg)

    def _build_mapset_geometry(self) -> None:
        for sector in self.map.sectors:
            polygons = self.map.sector_polygons(sector)
            if polygons:
                self._sector_polygons[sector] = polygons
            if sector.floor_height >= sector.ceiling_height:
                continue
            for outer, holes in classify_polygon_loops(polygons):
                for triangle in triangulate_with_holes(outer, holes):
                    self._add_flat_polygon(
                        triangle,
                        sector.floor_height,
                        sector.floor_texture,
                        float(sector.light),
                    )
                    if not self._is_sky(sector.ceiling_texture):
                        self._add_flat_polygon(
                            triangle,
                            sector.ceiling_height,
                            sector.ceiling_texture,
                            float(sector.light),
                        )
        for line in self.map.linedefs:
            if line.front is not None and line.front.sector is not None:
                back = line.back.sector if line.back is not None else None
                self._build_wall_side(
                    line,
                    line.front,
                    line.v1.x,
                    line.v1.y,
                    line.v2.x,
                    line.v2.y,
                    line.front.sector,
                    back,
                    True,
                )
            if line.back is not None and line.back.sector is not None:
                front = line.front.sector if line.front is not None else None
                self._build_wall_side(
                    line,
                    line.back,
                    line.v1.x,
                    line.v1.y,
                    line.v2.x,
                    line.v2.y,
                    line.back.sector,
                    front,
                    False,
                )

    def _load_planets_and_geometry(self) -> None:
        for name in SKY_TEXTURES:
            texture = self._wall_texture(name)
            if texture is not None:
                self._sky_texture = texture
                break
        if self.bsp is not None:
            self._build_bsp_geometry()
        else:
            self._build_mapset_geometry()
        for thing in self.map.things:
            info = thing_info(thing.type)
            if info.group == "Player Starts" or not info.sprite:
                continue
            sector = self._sector_at(thing.x, thing.y)
            if sector is None:
                continue
            texture = self._sprite_texture(info.sprite)
            if texture is None:
                continue
            self._sprite_entries.append(
                (
                    thing.x,
                    thing.y,
                    float(sector.floor_height),
                    float(sector.light),
                    texture,
                    float(texture.height),
                )
            )
        self._create_batches()

    def _create_batches(self) -> None:
        for (kind, name), values in self._vertex_batches.items():
            texture = self._textures.get((kind, name))
            solid_color = (1.0, 0.0, 1.0) if kind == "wall_solid" else None
            if (texture is None and solid_color is None) or not values:
                continue
            data = np.asarray(values, dtype=np.float32)
            vbo = GL.glGenBuffers(1)
            vao = GL.glGenVertexArrays(1)
            GL.glBindVertexArray(vao)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, vbo)
            GL.glBufferData(
                GL.GL_ARRAY_BUFFER, data.nbytes, data, GL.GL_STATIC_DRAW
            )
            stride = 9 * 4
            GL.glEnableVertexAttribArray(0)
            GL.glVertexAttribPointer(
                0, 3, GL.GL_FLOAT, False, stride, ctypes.c_void_p(0)
            )
            GL.glEnableVertexAttribArray(1)
            GL.glVertexAttribPointer(
                1, 2, GL.GL_FLOAT, False, stride, ctypes.c_void_p(12)
            )
            GL.glEnableVertexAttribArray(2)
            GL.glVertexAttribPointer(
                2, 1, GL.GL_FLOAT, False, stride, ctypes.c_void_p(20)
            )
            GL.glEnableVertexAttribArray(3)
            GL.glVertexAttribPointer(
                3, 3, GL.GL_FLOAT, False, stride, ctypes.c_void_p(24)
            )
            GL.glBindVertexArray(0)
            self._batches.append(
                GLBatch(
                    texture,
                    vao,
                    vbo,
                    data.size // 9,
                    facing=kind in ("wall", "wall_solid"),
                    solid_color=solid_color,
                )
            )
        self._vertex_batches.clear()
        self._dynamic_vao = GL.glGenVertexArrays(1)
        self._dynamic_vbo = GL.glGenBuffers(1)
        GL.glBindVertexArray(self._dynamic_vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._dynamic_vbo)
        stride = 6 * 4
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(
            0, 3, GL.GL_FLOAT, False, stride, ctypes.c_void_p(0)
        )
        GL.glEnableVertexAttribArray(1)
        GL.glVertexAttribPointer(1, 2, GL.GL_FLOAT, False, stride, ctypes.c_void_p(12))
        GL.glEnableVertexAttribArray(2)
        GL.glVertexAttribPointer(2, 1, GL.GL_FLOAT, False, stride, ctypes.c_void_p(20))
        GL.glDisableVertexAttribArray(3)
        GL.glBindVertexArray(0)
        self._overlay_vao = GL.glGenVertexArrays(1)
        self._overlay_vbo = GL.glGenBuffers(1)
        GL.glBindVertexArray(self._overlay_vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._overlay_vbo)
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 3, GL.GL_FLOAT, False, 12, ctypes.c_void_p(0))
        GL.glBindVertexArray(0)
        self._sky_vao = GL.glGenVertexArrays(1)
        self._sky_vbo = GL.glGenBuffers(1)
        vertices = np.array(
            [-1, -1, 1, -1, 1, 1, -1, 1], dtype=np.float32
        )
        GL.glBindVertexArray(self._sky_vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._sky_vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, vertices.nbytes, vertices, GL.GL_STATIC_DRAW)
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 2, GL.GL_FLOAT, False, 8, ctypes.c_void_p(0))
        GL.glBindVertexArray(0)

    # ---------------------------------------------------------------- drawing

    def render(
        self,
        width: int,
        height: int,
        camera_x: float,
        camera_y: float,
        camera_z: float,
        yaw: float,
        pitch: float,
        fullbright: bool = False,
    ) -> None:
        width = max(1, int(width))
        height = max(1, int(height))
        eye = np.array([camera_x, camera_y, camera_z], dtype=np.float64)
        view, forward = _view_matrix(eye, yaw, pitch)
        projection = _projection(width, height, 1.0, 100000.0)
        mvp = projection @ view
        GL.glViewport(0, 0, width, height)
        GL.glClearColor(0.0, 0.0, 0.0, 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glDepthFunc(GL.GL_LEQUAL)
        self._draw_sky(width, height, yaw, pitch)
        GL.glUseProgram(self._main_program)
        GL.glUniformMatrix4fv(
            self._uniforms["u_mvp"], 1, GL.GL_TRUE, mvp.astype(np.float32)
        )
        GL.glUniform3f(
            self._uniforms["u_camera"], float(eye[0]), float(eye[1]), float(eye[2])
        )
        GL.glUniform3f(
            self._uniforms["u_forward"],
            float(forward[0]),
            float(forward[1]),
            float(forward[2]),
        )
        GL.glUniform1f(self._uniforms["u_fullbright"], 1.0 if fullbright else 0.0)
        GL.glUniform3f(
            self._uniforms["u_camera_pos"],
            float(eye[0]),
            float(eye[1]),
            float(eye[2]),
        )
        GL.glActiveTexture(GL.GL_TEXTURE1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self._light_texture)
        GL.glUniform1i(self._uniforms["u_colormap"], 1)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glUniform1i(self._uniforms["u_texture"], 0)
        for batch in self._batches:
            solid = batch.solid_color is not None
            GL.glUniform1f(
                self._uniforms["u_face_cull"], 1.0 if batch.facing else 0.0
            )
            GL.glUniform1i(self._uniforms["u_solid"], 1 if solid else 0)
            GL.glUniform3f(
                self._uniforms["u_solid_color"],
                *(batch.solid_color or (0.0, 0.0, 0.0)),
            )
            if batch.texture is not None:
                GL.glBindTexture(GL.GL_TEXTURE_2D, batch.texture.texture)
            GL.glBindVertexArray(batch.vao)
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, batch.count)
        GL.glBindVertexArray(0)
        GL.glUniform1f(self._uniforms["u_face_cull"], 0.0)
        GL.glUniform1i(self._uniforms["u_solid"], 0)
        self._draw_untextured_wall_outlines(mvp)
        self._draw_sprites(yaw)
        GL.glBindVertexArray(0)
        GL.glUseProgram(0)

    def _draw_untextured_wall_outlines(self, mvp: np.ndarray) -> None:
        if not self._untextured_wall_edges:
            return
        data = np.asarray(self._untextured_wall_edges, dtype=np.float32)
        GL.glUseProgram(self._overlay_program)
        GL.glUniformMatrix4fv(self._overlay_mvp, 1, GL.GL_TRUE, mvp.astype(np.float32))
        GL.glUniform4f(self._overlay_color, 0.0, 0.0, 0.0, 1.0)
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glDepthFunc(GL.GL_LEQUAL)
        GL.glDepthMask(GL.GL_FALSE)
        GL.glLineWidth(1.0)
        GL.glBindVertexArray(self._overlay_vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._overlay_vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, data.nbytes, data, GL.GL_DYNAMIC_DRAW)
        GL.glDrawArrays(GL.GL_LINES, 0, data.size // 3)
        GL.glBindVertexArray(0)
        GL.glDepthMask(GL.GL_TRUE)
        GL.glUseProgram(0)

    def draw_overlays(
        self,
        width: int,
        height: int,
        camera_x: float,
        camera_y: float,
        camera_z: float,
        yaw: float,
        pitch: float,
        layers: List[Tuple[List[Tuple[Tuple[float, float, float], ...]], Tuple[float, float, float], float]],
    ) -> None:
        """Draw translucent triangles over the scene for highlight/selection."""
        if not layers or not self._overlay_program:
            return
        width = max(1, int(width))
        height = max(1, int(height))
        eye = np.array([camera_x, camera_y, camera_z], dtype=np.float64)
        view, _forward = _view_matrix(eye, yaw, pitch)
        projection = _projection(width, height, 1.0, 100000.0)
        mvp = projection @ view
        GL.glUseProgram(self._overlay_program)
        GL.glUniformMatrix4fv(
            self._overlay_mvp, 1, GL.GL_TRUE, mvp.astype(np.float32)
        )
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        GL.glDepthMask(GL.GL_FALSE)
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glDepthFunc(GL.GL_LEQUAL)
        GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
        GL.glPolygonOffset(-1.0, -1.0)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glBindVertexArray(self._overlay_vao)
        for triangles, color, alpha in layers:
            if not triangles:
                continue
            values: List[float] = []
            for triangle in triangles:
                for point in triangle:
                    values.extend((float(point[0]), float(point[1]), float(point[2])))
            data = np.asarray(values, dtype=np.float32)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._overlay_vbo)
            GL.glBufferData(
                GL.GL_ARRAY_BUFFER, data.nbytes, data, GL.GL_DYNAMIC_DRAW
            )
            GL.glUniform4f(
                self._overlay_color,
                float(color[0]),
                float(color[1]),
                float(color[2]),
                float(alpha),
            )
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, data.size // 3)
        GL.glBindVertexArray(0)
        GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
        GL.glDisable(GL.GL_BLEND)
        GL.glDepthMask(GL.GL_TRUE)
        GL.glUseProgram(0)

    def draw_crosshair(self, width: int, height: int) -> None:
        if not self._overlay_program:
            return
        width = max(1, int(width))
        height = max(1, int(height))
        horizontal = 8.0
        thickness = 1.0
        hx = 2.0 * horizontal / width
        hy = 2.0 * horizontal / height
        tx = 2.0 * thickness / width
        ty = 2.0 * thickness / height
        values = [
            -hx, -ty, 0.0, hx, -ty, 0.0, hx, ty, 0.0,
            -hx, ty, 0.0,
            -tx, -hy, 0.0, tx, -hy, 0.0, tx, hy, 0.0,
            -tx, hy, 0.0,
        ]
        indices = [0, 1, 2, 0, 2, 3, 4, 5, 6, 4, 6, 7]
        vertices: List[float] = []
        for index in indices:
            base = index * 3
            vertices.extend(values[base:base + 3])
        data = np.asarray(vertices, dtype=np.float32)
        identity = np.identity(4, dtype=np.float32)
        GL.glUseProgram(self._overlay_program)
        GL.glUniformMatrix4fv(self._overlay_mvp, 1, GL.GL_TRUE, identity)
        GL.glUniform4f(self._overlay_color, 1.0, 1.0, 1.0, 0.9)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glBindVertexArray(self._overlay_vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._overlay_vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, data.nbytes, data, GL.GL_DYNAMIC_DRAW)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, data.size // 3)
        GL.glBindVertexArray(0)
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glDisable(GL.GL_BLEND)
        GL.glUseProgram(0)

    def _draw_sky(self, width: int, height: int, yaw: float, pitch: float) -> None:
        if self._sky_texture is None:
            return
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glDepthMask(GL.GL_FALSE)
        GL.glUseProgram(self._sky_program)
        GL.glActiveTexture(GL.GL_TEXTURE1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self._light_texture)
        GL.glUniform1i(self._uniforms["sky_colormap"], 1)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self._sky_texture.texture)
        GL.glUniform1i(self._uniforms["sky_texture"], 0)
        GL.glUniform1f(self._uniforms["sky_yaw"], float(yaw))
        GL.glUniform1f(self._uniforms["sky_pitch"], float(pitch))
        GL.glUniform1f(
            self._uniforms["sky_span"],
            width / max(1.0, (4.0 / 3.0) * height),
        )
        GL.glBindVertexArray(self._sky_vao)
        GL.glDrawArrays(GL.GL_TRIANGLE_FAN, 0, 4)
        GL.glBindVertexArray(0)
        GL.glDepthMask(GL.GL_TRUE)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_sprites(self, yaw: float) -> None:
        if not self._sprite_entries:
            return
        GL.glUseProgram(self._main_program)
        right_x = math.sin(yaw)
        right_y = -math.cos(yaw)
        vertices: List[float] = []
        spans: List[Tuple[int, int, GLTexture]] = []
        for x, y, floor_z, light, texture, height in self._sprite_entries:
            width = float(texture.width)
            half_x = right_x * width * 0.5
            half_y = right_y * width * 0.5
            left_x, left_y = x - half_x, y - half_y
            right_xp, right_yp = x + half_x, y + half_y
            top = floor_z + height
            base = len(vertices) // 6
            for px, py, u, v in (
                (left_x, left_y, 0.0, 0.0),
                (right_xp, right_yp, 1.0, 0.0),
                (right_xp, right_yp, 1.0, 1.0),
                (left_x, left_y, 0.0, 0.0),
                (right_xp, right_yp, 1.0, 1.0),
                (left_x, left_y, 0.0, 1.0),
            ):
                vertices.extend(
                    [px, py, top if v == 0.0 else floor_z, u, v, light]
                )
            spans.append((base, 6, texture))
        data = np.asarray(vertices, dtype=np.float32)
        GL.glBindVertexArray(self._dynamic_vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._dynamic_vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, data.nbytes, data, GL.GL_DYNAMIC_DRAW)
        for base, count, texture in spans:
            GL.glBindTexture(GL.GL_TEXTURE_2D, texture.texture)
            GL.glDrawArrays(GL.GL_TRIANGLES, base, count)
        GL.glBindVertexArray(0)

    # ---------------------------------------------------------------- cleanup

    def close(self) -> None:
        try:
            for batch in self._batches:
                GL.glDeleteBuffers(1, [batch.vbo])
                GL.glDeleteVertexArrays(1, [batch.vao])
            self._batches.clear()
            if self._dynamic_vbo:
                GL.glDeleteBuffers(1, [self._dynamic_vbo])
            if self._dynamic_vao:
                GL.glDeleteVertexArrays(1, [self._dynamic_vao])
            if self._overlay_vbo:
                GL.glDeleteBuffers(1, [self._overlay_vbo])
            if self._overlay_vao:
                GL.glDeleteVertexArrays(1, [self._overlay_vao])
            if self._sky_vbo:
                GL.glDeleteBuffers(1, [self._sky_vbo])
            if self._sky_vao:
                GL.glDeleteVertexArrays(1, [self._sky_vao])
            if not self._shared_textures:
                for texture in set(
                    [entry.texture.texture for entry in self._textures.values()]
                    + ([self._sky_texture.texture] if self._sky_texture else [])
                ):
                    GL.glDeleteTextures(1, [texture])
                self._textures.clear()
            else:
                self._textures = {}
            if self._light_texture:
                GL.glDeleteTextures(1, [self._light_texture])
            for program in (self._main_program, self._sky_program, self._overlay_program):
                if program:
                    GL.glDeleteProgram(program)
        except Exception:
            pass
        self._main_program = 0
        self._sky_program = 0
        self._overlay_program = 0
        self._light_texture = 0
        self._sky_texture = None


def clear_texture_cache(cache: Dict[Tuple[str, str], GLTexture]) -> None:
    if GL is not None and cache:
        ids = {texture.texture for texture in cache.values()}
        if ids:
            GL.glDeleteTextures(len(ids), list(ids))
    cache.clear()
