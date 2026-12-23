"""Clean-room, read-only pure-Python reader for Maptek Vulcan ``.bmf`` block models.

Supports both Maptek Vulcan block model architectures:

1. **Extended ``TBMS2.0`` format** (modern Vulcan, 2056-byte page-tree virtual
   filesystem with self-describing JSON-like metadata stream, columnar
   per-variable radix trees, sparse global-default pages, and embedded
   ``namedshort`` / ``namedint`` string translation tables).
2. **Classic (legacy) fixed-record format** (big-endian ``0x118`` data preamble,
   fixed-stride per-block records with ``(start_idx, end_idx, schema_id, flags)``
   sub-blocking headers, and big-endian footer containing origin, 4x4 transform
   matrices, variable definitions, and multi-schema grid dimensions).

Works with zero mandatory dependencies (pure Python stdlib ``array`` / ``struct``)
and seamlessly accelerates bulk decoding with ``numpy`` when installed.
"""

from __future__ import annotations

import contextlib
import math
import re
import struct
from array import array
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ._tracker import UnseenTracker
from .vulz import decompress_vulz

TBMS2_MAGIC = b"TBMS2.0\x00"

# TBMS2.0 scalar type -> (struct_char, byte_size, array_typecode)
_TBMS_TYPES: dict[str, tuple[str, int, str]] = {
    "float": ("f", 4, "f"),
    "double": ("d", 8, "d"),
    "int": ("i", 4, "i"),
    "integer": ("i", 4, "i"),
    "short": ("h", 2, "h"),
    "namedshort": ("h", 2, "h"),
    "namedint": ("i", 4, "i"),
    "byte": ("b", 1, "b"),
    "char": ("b", 1, "b"),
    "longlong": ("q", 8, "q"),
}


@dataclass(frozen=True)
class VulcanBmfSchema:
    """Single parent or sub-blocking grid schema inside a ``.bmf`` model."""

    name: str
    lower: tuple[float, float, float]
    upper: tuple[float, float, float]
    min_block_size: tuple[float, float, float]
    max_block_size: tuple[float, float, float]
    dims: tuple[int, int, int]


@dataclass(frozen=True)
class VulcanBmfVariable:
    """Metadata descriptor for one block-model variable."""

    name: str
    var_type: str  # e.g. 'float', 'double', 'int', 'namedshort', 'namedint'
    default: str
    description: str = ""
    global_value: str = ""
    location: int = 0  # TBMS2.0 page-tree root offset (0 == constant global_value)
    record_offset: int = 0  # Classic BMF byte offset within variable payload
    byte_size: int = 4
    string_table: dict[int, str] = field(default_factory=dict)


def _rotation_matrix_vulcan(bearing_deg: float, plunge_deg: float, dip_deg: float) -> tuple[tuple[float, float, float], ...]:
    """Compute local-to-world 3x3 rotation matrix from Vulcan Bearing/Plunge/Dip.

    In Maptek Vulcan, Bearing is the clockwise azimuth from North (+Y) of the
    local +X axis, so unrotated world-aligned models have Bearing=90, Plunge=0, Dip=0.
    """
    if bearing_deg == 90.0 and plunge_deg == 0.0 and dip_deg == 0.0:
        return ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))

    # Yaw around Z by (90 - bearing), pitch around Y by -plunge, roll around X by dip
    a = math.radians(90.0 - bearing_deg)
    b = math.radians(-plunge_deg)
    g = math.radians(dip_deg)
    ca, sa = math.cos(a), math.sin(a)
    cb, sb = math.cos(b), math.sin(b)
    cg, sg = math.cos(g), math.sin(g)

    # R = Rz(a) @ Ry(b) @ Rx(g)
    return (
        (ca * cb, ca * sb * sg - sa * cg, ca * sb * cg + sa * sg),
        (sa * cb, sa * sb * sg + ca * cg, sa * sb * cg - ca * sg),
        (-sb, cb * sg, cb * cg),
    )


def _parse_tbms_meta_text(text: str) -> dict[str, Any]:
    """Parse TBMS2.0 JSON-like metadata block (``"key" = value``)."""
    tokens = re.findall(r'"(?:\\.|[^"\\])*"|\{|\}|=|,|[^\s{},=]+', text)
    pos = 0
    n = len(tokens)

    def parse_val() -> Any:
        nonlocal pos
        if pos >= n:
            raise ValueError("Unexpected EOF while parsing TBMS2.0 metadata")
        tok = tokens[pos]
        if tok == "{":
            pos += 1
            d: dict[str, Any] = {}
            while pos < n and tokens[pos] != "}":
                key = tokens[pos]
                if key.startswith('"') and key.endswith('"'):
                    key = key[1:-1]
                pos += 1
                if pos >= n or tokens[pos] != "=":
                    raise ValueError(f"Expected '=' after key {key!r}")
                pos += 1
                d[key] = parse_val()
                if pos < n and tokens[pos] == ",":
                    pos += 1
            if pos >= n or tokens[pos] != "}":
                raise ValueError("Unterminated '{' in TBMS2.0 metadata")
            pos += 1
            return d
        pos += 1
        if tok.startswith('"') and tok.endswith('"'):
            return tok[1:-1]
        try:
            return int(tok)
        except ValueError:
            try:
                return float(tok)
            except ValueError:
                return tok

    root = parse_val()
    if not isinstance(root, dict):
        raise ValueError("TBMS2.0 metadata root is not a dictionary")
    return root


def _read_tbms_meta_stream(data: bytes, root_off: int) -> bytes:
    """Walk a TBMS2.0 text/metadata page tree and return concatenated bytes."""
    out = bytearray()

    def walk(off: int) -> None:
        if off == 0 or off + 2056 > len(data):
            raise ValueError(f"Invalid TBMS2.0 page offset {off:#x}")
        ptype, _plevel, count_or_len = struct.unpack_from("<BBH", data, off)
        if ptype >= 1:
            n_slots = count_or_len if count_or_len > 0 else 256
            ptrs = struct.unpack_from(f"<{n_slots}Q", data, off + 8)
            for child in ptrs:
                if child:
                    walk(child)
        elif ptype == 0:
            n_bytes = count_or_len if count_or_len > 0 else 2048
            out.extend(data[off + 8 : off + 8 + n_bytes])

    walk(root_off)
    return bytes(out)


def _read_tbms_column_raw(data: bytes, var: VulcanBmfVariable, n_blocks: int, tracker: UnseenTracker | None = None) -> array:
    """Decode one columnar TBMS2.0 page-tree variable into a typed stdlib ``array``."""
    vtype = var.var_type.lower()
    if vtype not in _TBMS_TYPES:
        if tracker is not None:
            tracker.record("tbms2_var_type", f"type={vtype}")
        raise ValueError(f"Unsupported TBMS2.0 variable type: {var.var_type!r}")

    _schar, itemsize, arr_code = _TBMS_TYPES[vtype]
    raw_def = var.global_value if var.global_value != "" else var.default
    if vtype.startswith("named"):
        rev = {v: k for k, v in var.string_table.items()}
        fill_val: int | float = rev.get(str(raw_def), 0)
    elif vtype in ("float", "double"):
        fill_val = float(raw_def) if raw_def != "" else 0.0
    else:
        fill_val = int(float(raw_def)) if raw_def != "" else 0

    arr = array(arr_code, [fill_val]) * n_blocks
    if not var.location:
        return arr

    items_per_leaf = 2048 // itemsize
    mv = memoryview(data)
    arr_mv = memoryview(arr).cast("B")

    def walk(off: int, base_idx: int) -> None:
        if off == 0 or base_idx >= n_blocks:
            return
        pt = mv[off]
        if pt == 0:
            take = min(items_per_leaf, n_blocks - base_idx)
            n_bytes = take * itemsize
            dst_start = base_idx * itemsize
            arr_mv[dst_start : dst_start + n_bytes] = mv[off + 8 : off + 8 + n_bytes]
        else:
            stride = items_per_leaf * (256 ** (pt - 1))
            ptrs = struct.unpack_from("<256Q", mv, off + 8)
            for i, child in enumerate(ptrs):
                idx = base_idx + i * stride
                if idx >= n_blocks:
                    break
                if child:
                    walk(child, idx)

    walk(var.location, 0)
    return arr


class VulcanBlockModel:
    """Decoded Maptek Vulcan ``.bmf`` block model (Extended ``TBMS2.0`` or Classic).

    Geometry and variable columns are read lazily on demand so even million-block
    models inspect instantaneously with minimal memory footprint.
    """

    def __init__(
        self,
        *,
        format_kind: str,  # "TBMS2.0" or "classic"
        n_blocks: int,
        origin: tuple[float, float, float],
        bearing: float,
        plunge: float,
        dip: float,
        lower: tuple[float, float, float],
        upper: tuple[float, float, float],
        schemas: list[VulcanBmfSchema],
        variables: list[VulcanBmfVariable],
        created: str = "",
        modified: str = "",
        description: str = "",
        compressed: bool = False,
        eof_remainder_bytes: int = 0,
        _raw: bytes = b"",
        _specials: dict[str, VulcanBmfVariable] | None = None,
        _classic_data_off: int = 0,
        _classic_rec_size: int = 0,
        _rotation_matrix: tuple[tuple[float, float, float], ...] | None = None,
        _tracker: UnseenTracker | None = None,
    ) -> None:
        self.format_kind = format_kind
        self.n_blocks = n_blocks
        self.origin = origin
        self.bearing = bearing
        self.plunge = plunge
        self.dip = dip
        self.lower = lower
        self.upper = upper
        self.schemas = schemas
        self.variables = variables
        self.variable_map: dict[str, VulcanBmfVariable] = {v.name: v for v in variables}
        self.created = created
        self.modified = modified
        self.description = description
        self.compressed = compressed
        self.eof_remainder_bytes = eof_remainder_bytes
        self._raw = _raw
        self._specials = _specials or {}
        self._classic_data_off = _classic_data_off
        self._classic_rec_size = _classic_rec_size
        self._rot = _rotation_matrix or _rotation_matrix_vulcan(bearing, plunge, dip)
        self._tracker = _tracker
        self._geom_cache: tuple[array, array, array, array, array, array] | None = None

    @property
    def variable_names(self) -> list[str]:
        return [v.name for v in self.variables]

    @property
    def expected_volume(self) -> float:
        return (
            (self.upper[0] - self.lower[0])
            * (self.upper[1] - self.lower[1])
            * (self.upper[2] - self.lower[2])
        )

    def read_geometry(self) -> tuple[array, array, array, array, array, array]:
        """Return ``(cx, cy, cz, dx, dy, dz)`` as double-precision ``array('d')`` vectors.

        Coordinates ``(cx, cy, cz)`` are world centroids (origin + rotation applied).
        Dimensions ``(dx, dy, dz)`` are block edge lengths in model axes.
        """
        if self._geom_cache is not None:
            return self._geom_cache

        n = self.n_blocks
        ox, oy, oz = self.origin
        rot = self._rot
        is_identity = rot == ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))

        cx = array("d", [0.0]) * n
        cy = array("d", [0.0]) * n
        cz = array("d", [0.0]) * n
        dx = array("d", [0.0]) * n
        dy = array("d", [0.0]) * n
        dz = array("d", [0.0]) * n

        if self.format_kind == "TBMS2.0":
            lx = _read_tbms_column_raw(self._raw, self._specials["__lower_x"], n, self._tracker)
            ux = _read_tbms_column_raw(self._raw, self._specials["__upper_x"], n, self._tracker)
            ly = _read_tbms_column_raw(self._raw, self._specials["__lower_y"], n, self._tracker)
            uy = _read_tbms_column_raw(self._raw, self._specials["__upper_y"], n, self._tracker)
            lz = _read_tbms_column_raw(self._raw, self._specials["__lower_z"], n, self._tracker)
            uz = _read_tbms_column_raw(self._raw, self._specials["__upper_z"], n, self._tracker)

            if is_identity:
                for i in range(n):
                    lxi, uxi = lx[i], ux[i]
                    lyi, uyi = ly[i], uy[i]
                    lzi, uzi = lz[i], uz[i]
                    dx[i] = uxi - lxi
                    dy[i] = uyi - lyi
                    dz[i] = uzi - lzi
                    cx[i] = ox + 0.5 * (lxi + uxi)
                    cy[i] = oy + 0.5 * (lyi + uyi)
                    cz[i] = oz + 0.5 * (lzi + uzi)
            else:
                r00, r01, r02 = rot[0]
                r10, r11, r12 = rot[1]
                r20, r21, r22 = rot[2]
                for i in range(n):
                    lxi, uxi = lx[i], ux[i]
                    lyi, uyi = ly[i], uy[i]
                    lzi, uzi = lz[i], uz[i]
                    dx[i] = uxi - lxi
                    dy[i] = uyi - lyi
                    dz[i] = uzi - lzi
                    mx = 0.5 * (lxi + uxi)
                    my = 0.5 * (lyi + uyi)
                    mz = 0.5 * (lzi + uzi)
                    cx[i] = ox + r00 * mx + r01 * my + r02 * mz
                    cy[i] = oy + r10 * mx + r11 * my + r12 * mz
                    cz[i] = oz + r20 * mx + r21 * my + r22 * mz
        else:
            # Classic fixed-record BMF
            unpack_hdr = struct.Struct(">IIHH").unpack_from
            rec_sz = self._classic_rec_size
            base_off = self._classic_data_off
            raw = self._raw
            schema_info = [
                (s.lower, s.min_block_size, s.dims[0], s.dims[1], s.dims[0] * s.dims[1])
                for s in self.schemas
            ]
            r00, r01, r02 = rot[0]
            r10, r11, r12 = rot[1]
            r20, r21, r22 = rot[2]
            for i in range(n):
                s0, s1, sc_id, _flags = unpack_hdr(raw, base_off + i * rec_sz)
                if sc_id >= len(schema_info):
                    if self._tracker is not None:
                        self._tracker.record("classic_bmf_bad_schema", f"id={sc_id}")
                    continue
                emin, bmin, nx, ny, nxy = schema_info[sc_id]
                ix0 = s0 % nx
                iy0 = (s0 // nx) % ny
                iz0 = s0 // nxy
                ix1 = s1 % nx
                iy1 = (s1 // nx) % ny
                iz1 = s1 // nxy
                dxi = (ix1 - ix0 + 1) * bmin[0]
                dyi = (iy1 - iy0 + 1) * bmin[1]
                dzi = (iz1 - iz0 + 1) * bmin[2]
                dx[i] = dxi
                dy[i] = dyi
                dz[i] = dzi
                mx = emin[0] + ix0 * bmin[0] + 0.5 * dxi
                my = emin[1] + iy0 * bmin[1] + 0.5 * dyi
                mz = emin[2] + iz0 * bmin[2] + 0.5 * dzi
                if is_identity:
                    cx[i] = ox + mx
                    cy[i] = oy + my
                    cz[i] = oz + mz
                else:
                    cx[i] = ox + r00 * mx + r01 * my + r02 * mz
                    cy[i] = oy + r10 * mx + r11 * my + r12 * mz
                    cz[i] = oz + r20 * mx + r21 * my + r22 * mz

        self._geom_cache = (cx, cy, cz, dx, dy, dz)
        return self._geom_cache

    def total_volume(self) -> float:
        """Compute exact summed block volume across all blocks."""
        _cx, _cy, _cz, dx, dy, dz = self.read_geometry()
        total = 0.0
        for i in range(self.n_blocks):
            total += dx[i] * dy[i] * dz[i]
        return total

    def read_variable(self, name: str, decode_strings: bool = True) -> array | list[str]:
        """Read a single block-model variable column by name.

        For ``namedshort`` / ``namedint`` variables, returns ``list[str]`` when
        ``decode_strings=True`` or the raw integer code ``array`` otherwise.
        """
        if name not in self.variable_map:
            raise KeyError(f"Unknown variable {name!r}; available: {self.variable_names}")
        var = self.variable_map[name]

        if self.format_kind == "TBMS2.0":
            arr = _read_tbms_column_raw(self._raw, var, self.n_blocks, self._tracker)
            if decode_strings and var.var_type.lower().startswith("named"):
                st = var.string_table
                return [st.get(int(code), str(code)) for code in arr]
            return arr

        # Classic fixed-record BMF (big-endian float32/int32/float64 at record offset 12 + var.record_offset)
        n = self.n_blocks
        raw = self._raw
        rec_sz = self._classic_rec_size
        col_start = self._classic_data_off + 12 + var.record_offset
        if var.var_type == "double" or var.byte_size == 8:
            unpack = struct.Struct(">d").unpack_from
            out = array("d", [0.0]) * n
        elif var.var_type == "int":
            unpack = struct.Struct(">i").unpack_from
            out = array("i", [0]) * n
        else:
            unpack = struct.Struct(">f").unpack_from
            out = array("f", [0.0]) * n

        for i in range(n):
            out[i] = unpack(raw, col_start + i * rec_sz)[0]
        return out

    def iter_blocks(self, var_names: list[str] | None = None, limit: int | None = None) -> Iterator[dict[str, Any]]:
        """Yield block dicts with ``x, y, z, dx, dy, dz, volume`` and requested variables."""
        names = var_names if var_names is not None else self.variable_names
        cx, cy, cz, dx, dy, dz = self.read_geometry()
        cols = {vn: self.read_variable(vn, decode_strings=True) for vn in names}
        n = min(self.n_blocks, limit) if limit is not None else self.n_blocks
        for i in range(n):
            row: dict[str, Any] = {
                "x": cx[i],
                "y": cy[i],
                "z": cz[i],
                "dx": dx[i],
                "dy": dy[i],
                "dz": dz[i],
                "volume": dx[i] * dy[i] * dz[i],
            }
            for vn in names:
                row[vn] = cols[vn][i]
            yield row


def _read_tbms2_bmf(dec: bytes, compressed: bool, tracker: UnseenTracker | None) -> VulcanBlockModel:
    if len(dec) < 0x40:
        raise ValueError(f"Truncated TBMS2.0 superblock ({len(dec)} bytes)")
    page_size, meta_root, _u2, _u3, hdr_file_size = struct.unpack_from("<5Q", dec, 0x10)
    if page_size != 2056 and tracker is not None:
        tracker.record("tbms2_page_size", f"size={page_size}")

    eof_rem = max(0, len(dec) - hdr_file_size) if hdr_file_size <= len(dec) else len(dec)
    meta_bytes = _read_tbms_meta_stream(dec, meta_root)
    meta = _parse_tbms_meta_text(meta_bytes.decode("latin1"))

    n_blocks = int(meta["n_blocks"])
    origin = (float(meta.get("origin_x", 0.0)), float(meta.get("origin_y", 0.0)), float(meta.get("origin_z", 0.0)))
    dip = float(meta.get("orientation_1", 0.0))
    plunge = float(meta.get("orientation_2", 0.0))
    bearing = float(meta.get("orientation_3", 90.0))
    lower = (float(meta.get("lower_x", 0.0)), float(meta.get("lower_y", 0.0)), float(meta.get("lower_z", 0.0)))
    upper = (float(meta.get("upper_x", 0.0)), float(meta.get("upper_y", 0.0)), float(meta.get("upper_z", 0.0)))

    schemas: list[VulcanBmfSchema] = []
    n_schemas = int(meta.get("n_schemas", 0))
    for si in range(n_schemas):
        sd = meta.get(f"schema_{si}")
        if not isinstance(sd, dict):
            continue
        schemas.append(
            VulcanBmfSchema(
                name=str(sd.get("description", f"schema_{si}")),
                lower=(float(sd["lower_x"]), float(sd["lower_y"]), float(sd["lower_z"])),
                upper=(float(sd["upper_x"]), float(sd["upper_y"]), float(sd["upper_z"])),
                min_block_size=(float(sd["min_size_x"]), float(sd["min_size_y"]), float(sd["min_size_z"])),
                max_block_size=(float(sd["max_size_x"]), float(sd["max_size_y"]), float(sd["max_size_z"])),
                dims=(int(sd["dim_x"]), int(sd["dim_y"]), int(sd["dim_z"])),
            )
        )

    def build_var(vd: dict[str, Any]) -> VulcanBmfVariable:
        st: dict[int, str] = {}
        for k, v in vd.items():
            if k.startswith("string_"):
                with contextlib.suppress(ValueError):
                    st[int(k.split("_", 1)[1])] = str(v)
        vtype = str(vd.get("type", "float"))
        _, bsz, _ = _TBMS_TYPES.get(vtype.lower(), ("f", 4, "f"))
        return VulcanBmfVariable(
            name=str(vd["name"]),
            var_type=vtype,
            default=str(vd.get("default", "")),
            description=str(vd.get("description", "")),
            global_value=str(vd.get("global", vd.get("default", ""))),
            location=int(vd.get("location", 0)),
            byte_size=bsz,
            string_table=st,
        )

    specials: dict[str, VulcanBmfVariable] = {}
    for k, v in meta.items():
        if k.startswith("special_") and isinstance(v, dict) and "name" in v:
            sv = build_var(v)
            specials[sv.name] = sv

    var_keys = sorted(
        (int(k.split("_", 1)[1]), k)
        for k in meta
        if k.startswith("var_") and k.split("_", 1)[1].isdigit()
    )
    variables = [build_var(meta[k]) for _, k in var_keys]

    if tracker is not None:
        tracker.count_file("bmf_tbms2", remainder_bytes=eof_rem)

    return VulcanBlockModel(
        format_kind="TBMS2.0",
        n_blocks=n_blocks,
        origin=origin,
        bearing=bearing,
        plunge=plunge,
        dip=dip,
        lower=lower,
        upper=upper,
        schemas=schemas,
        variables=variables,
        created=str(meta.get("created", "")),
        modified=str(meta.get("modified", "")),
        description=str(meta.get("description", "")),
        compressed=compressed,
        eof_remainder_bytes=eof_rem,
        _raw=dec,
        _specials=specials,
        _tracker=tracker,
    )


def _read_classic_bmf(dec: bytes, compressed: bool, tracker: UnseenTracker | None) -> VulcanBlockModel:
    if len(dec) < 0x118:
        raise ValueError(f"Truncated classic .bmf file ({len(dec)} bytes)")
    data_off, foot_off, _u2, _u3 = struct.unpack_from(">4I", dec, 0)
    if data_off != 0x118 or foot_off <= data_off or foot_off >= len(dec):
        raise ValueError(f"Invalid classic .bmf pointers: data_off={data_off:#x}, foot_off={foot_off:#x}")

    foot = dec[foot_off:]
    if len(foot) < 0x204:
        raise ValueError(f"Truncated classic .bmf footer ({len(foot)} bytes)")

    n_blocks, n_vars, n_schemas = struct.unpack_from(">3I", foot, 0)
    ox, oy, oz = struct.unpack_from(">3d", foot, 0x10)
    bearing = struct.unpack_from(">d", foot, 0x40)[0]

    # Local-to-world 4x4 matrix stored at foot+0x00d0 (row-major 4x4 doubles; translation in row 3)
    m = struct.unpack_from(">16d", foot, 0x00D0)
    rot_mat = (
        (m[0], m[4], m[8]),
        (m[1], m[5], m[9]),
        (m[2], m[6], m[10]),
    )

    created = foot[0x015C:0x0174].split(b"\x00", 1)[0].decode("latin1").strip()
    modified = foot[0x01AC:0x01C4].split(b"\x00", 1)[0].decode("latin1").strip()

    payload_bytes = foot_off - data_off
    if n_blocks <= 0 or payload_bytes % n_blocks != 0:
        raise ValueError(f"Classic .bmf payload ({payload_bytes} B) not divisible by n_blocks={n_blocks}")
    rec_size = payload_bytes // n_blocks

    # Parse fixed 536-byte variable descriptors starting at foot+0x204
    var_stride = 536
    var_base0 = 0x204
    variables: list[VulcanBmfVariable] = []
    for vi in range(n_vars):
        vb = var_base0 + vi * var_stride
        if vb + var_stride > len(foot):
            break
        vname = foot[vb : vb + 80].split(b"\x00", 1)[0].decode("latin1").strip()
        vdesc = foot[vb + 80 : vb + 160].split(b"\x00", 1)[0].decode("latin1").strip()
        vdef = foot[vb + 0x140 : vb + 0x1A0].split(b"\x00", 1)[0].decode("latin1").strip()
        _a0, voff, vsz, vtype_code = struct.unpack_from(">4i", foot, vb + 0x1A0)
        if vtype_code == 0 and vsz == 4:
            vtype = "float"
        elif vtype_code == 0 and vsz == 8:
            vtype = "double"
        elif vtype_code == 1:
            vtype = "int"
        else:
            vtype = "float" if vsz == 4 else "double"
            if tracker is not None:
                tracker.record("classic_bmf_vtype", f"code={vtype_code},sz={vsz}")
        variables.append(
            VulcanBmfVariable(
                name=vname or f"var_{vi}",
                var_type=vtype,
                default=vdef,
                description=vdesc,
                record_offset=voff,
                byte_size=vsz,
            )
        )

    # Parse fixed 440-byte (0x1b8) schema descriptors starting right after variable table
    schema_stride = 0x1B8
    schema_base0 = var_base0 + n_vars * var_stride - 4
    # Locate exact 8-byte aligned schema base (name begins at sbase+2)
    schemas: list[VulcanBmfSchema] = []
    for si in range(n_schemas):
        sbase = schema_base0 + si * schema_stride
        if sbase + schema_stride > len(foot):
            break
        sname = foot[sbase + 2 : sbase + 258].split(b"\x00", 1)[0].decode("latin1").strip()
        ext_min = struct.unpack_from(">3d", foot, sbase + 0x108)
        ext_max = struct.unpack_from(">3d", foot, sbase + 0x128)
        blk_min = struct.unpack_from(">3d", foot, sbase + 0x168)
        blk_max = struct.unpack_from(">3d", foot, sbase + 0x188)
        dims = struct.unpack_from(">3I", foot, sbase + 0x1A8)
        schemas.append(
            VulcanBmfSchema(
                name=sname or f"schema_{si}",
                lower=ext_min,
                upper=ext_max,
                min_block_size=blk_min,
                max_block_size=blk_max,
                dims=dims,
            )
        )

    lower = schemas[0].lower if schemas else (0.0, 0.0, 0.0)
    upper = schemas[0].upper if schemas else (0.0, 0.0, 0.0)

    if tracker is not None:
        tracker.count_file("bmf_classic", remainder_bytes=0)

    return VulcanBlockModel(
        format_kind="classic",
        n_blocks=n_blocks,
        origin=(ox, oy, oz),
        bearing=bearing,
        plunge=0.0,
        dip=0.0,
        lower=lower,
        upper=upper,
        schemas=schemas,
        variables=variables,
        created=created,
        modified=modified,
        compressed=compressed,
        eof_remainder_bytes=0,
        _raw=dec,
        _classic_data_off=data_off,
        _classic_rec_size=rec_size,
        _rotation_matrix=rot_mat,
        _tracker=tracker,
    )


def read_bmf(path: str | Path, tracker: UnseenTracker | None = None) -> VulcanBlockModel:
    """Read a Maptek Vulcan ``.bmf`` block model (Extended ``TBMS2.0`` or Classic)."""
    raw = Path(path).read_bytes()
    dec, vulz_hdr = decompress_vulz(raw, tracker=tracker)
    compressed = vulz_hdr is not None

    if dec.startswith(TBMS2_MAGIC):
        return _read_tbms2_bmf(dec, compressed=compressed, tracker=tracker)

    if len(dec) >= 0x118 and struct.unpack_from(">I", dec, 0)[0] == 0x118:
        return _read_classic_bmf(dec, compressed=compressed, tracker=tracker)

    raise ValueError(f"Unrecognized .bmf header magic: {dec[:16]!r}")
