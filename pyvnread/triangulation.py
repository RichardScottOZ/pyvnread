"""Clean-room, read-only reader for Maptek Vulcan ``.00t`` triangulations.

Supports both uncompressed legacy ``.00t`` files and ``vulZ``-compressed
(v8+) ``.00t`` files, including the optional little-endian typed property
dictionary footer appended after the triangle buffer.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ._tracker import UnseenTracker
from .vulz import VulzHeader, decompress_vulz


@dataclass
class VulcanTriangulation:
    """Decoded Maptek Vulcan ``.00t`` 3D triangulated surface or solid."""

    name: str
    creator_stamp: str
    vertices: list[tuple[float, float, float]]
    triangles: list[tuple[int, int, int]]  # 0-based vertex indices
    properties: dict[str, Any] = field(default_factory=dict)
    property_version: int | None = None
    compressed: bool = False
    vulz_header: VulzHeader | None = None
    alignment_pad_bytes: int = 0
    eof_remainder_bytes: int = 0

    @property
    def n_vertices(self) -> int:
        return len(self.vertices)

    @property
    def n_triangles(self) -> int:
        return len(self.triangles)

    @property
    def bounds(self) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
        if not self.vertices:
            return ((0.0, 0.0), (0.0, 0.0), (0.0, 0.0))
        xs = [v[0] for v in self.vertices]
        ys = [v[1] for v in self.vertices]
        zs = [v[2] for v in self.vertices]
        return ((min(xs), max(xs)), (min(ys), max(ys)), (min(zs), max(zs)))


def parse_property_dict(
    buf: bytes | memoryview,
    offset: int = 0,
    tracker: UnseenTracker | None = None,
) -> tuple[dict[str, Any], int]:
    """Parse a Maptek Vulcan little-endian typed property dictionary (tag ``0x05``).

    Returns ``(dict_values, end_offset)``.
    """
    mv = memoryview(buf)
    if offset + 5 > len(mv):
        raise ValueError(f"Truncated property dict header at {offset:#x}")
    tag = mv[offset]
    if tag != 0x05:
        raise ValueError(f"Expected 0x05 property dict tag at {offset:#x}, got {tag:#x}")
    total_len = struct.unpack_from("<I", mv, offset + 1)[0]
    end = offset + total_len
    if end > len(mv):
        raise ValueError(f"Property dict length {total_len} exceeds buffer at {offset:#x}")

    pos = offset + 5
    result: dict[str, Any] = {}
    while pos < end:
        if pos + 4 > end:
            raise ValueError(f"Truncated property key length at {pos:#x}")
        krec_len = struct.unpack_from("<I", mv, pos)[0]
        if krec_len < 4 or pos + krec_len > end:
            raise ValueError(f"Invalid property key record length {krec_len} at {pos:#x}")
        key = bytes(mv[pos + 4 : pos + krec_len]).decode("latin1")
        pos += krec_len

        if pos + 5 > end:
            raise ValueError(f"Truncated property value header at {pos:#x}")
        vtype = mv[pos]
        vrec_len = struct.unpack_from("<I", mv, pos + 1)[0]
        if vrec_len < 5 or pos + vrec_len > end:
            raise ValueError(f"Invalid property value record length {vrec_len} at {pos:#x}")
        vbody = mv[pos + 5 : pos + vrec_len]

        if vtype == 0x00:
            val: Any = None
        elif vtype == 0x01:
            val = struct.unpack_from("<d", vbody, 0)[0] if len(vbody) >= 8 else None
        elif vtype == 0x02:
            val = bytes(vbody).decode("latin1")
        elif vtype == 0x03:
            val = struct.unpack_from("<i", vbody, 0)[0] if len(vbody) >= 4 else 0
        elif vtype == 0x04:
            val = struct.unpack_from("<d", vbody, 0)[0] if len(vbody) >= 8 else 0.0
        elif vtype == 0x05:
            val, _ = parse_property_dict(mv, pos, tracker=tracker)
        else:
            if tracker is not None:
                tracker.record("propdict_vtype", f"type={vtype:#04x}")
            val = bytes(vbody)
        result[key] = val
        pos += vrec_len

    return result, end


def read_00t(path: str | Path, tracker: UnseenTracker | None = None) -> VulcanTriangulation:
    """Read a Maptek Vulcan ``.00t`` triangulation file (raw or ``vulZ``-compressed)."""
    raw = Path(path).read_bytes()
    dec, vulz_hdr = decompress_vulz(raw, tracker=tracker)
    if len(dec) < 0x78:
        raise ValueError(f"File too small to be a Vulcan .00t ({len(dec)} bytes)")

    name = dec[0:24].split(b"\x00", 1)[0].decode("latin1").strip()
    creator_stamp = dec[48:72].split(b"\x00", 1)[0].decode("latin1").strip()
    n_verts = struct.unpack_from(">I", dec, 0x48)[0]
    n_tris = struct.unpack_from(">I", dec, 0x60)[0]

    v_start = 0x78
    t_start = v_start + n_verts * 24
    t_end = t_start + n_tris * 24
    if t_end > len(dec):
        raise ValueError(
            f"Truncated .00t geometry: need {t_end:,} B for {n_verts:,} verts & {n_tris:,} tris, have {len(dec):,} B"
        )

    v_unpack = struct.Struct(">3d").unpack_from
    vertices = [v_unpack(dec, v_start + i * 24) for i in range(n_verts)]

    t_unpack = struct.Struct(">3i").unpack_from
    triangles: list[tuple[int, int, int]] = []
    oob_count = 0
    for i in range(n_tris):
        a, b, c = t_unpack(dec, t_start + i * 24)
        a0, b0, c0 = a - 1, b - 1, c - 1
        if not (0 <= a0 < n_verts and 0 <= b0 < n_verts and 0 <= c0 < n_verts):
            oob_count += 1
        triangles.append((a0, b0, c0))

    if oob_count and tracker is not None:
        tracker.record("00t_oob_vertex", f"count={oob_count}")

    props: dict[str, Any] = {}
    prop_ver: int | None = None
    pad_bytes = 0
    eof_rem = 0

    tail_len = len(dec) - t_end
    if tail_len > 0:
        if tail_len >= 13 and dec[t_end + 8] == 0x05:
            prop_ver, body_len = struct.unpack_from("<2I", dec, t_end)
            props, dict_end = parse_property_dict(dec, t_end + 8, tracker=tracker)
            expected_end = t_end + 8 + body_len
            if dict_end != expected_end and tracker is not None:
                tracker.record("00t_propdict_len_mismatch", f"diff={expected_end - dict_end}")
            rem = len(dec) - dict_end
            # Vulcan stores .00t files in 24-byte fixed records, so 0..23 B alignment padding is expected.
            if 0 <= rem < 24 and (len(dec) % 24 == 0):
                pad_bytes = rem
                eof_rem = 0
            else:
                eof_rem = rem
        else:
            eof_rem = tail_len
            if tracker is not None:
                tracker.record("00t_unknown_tail", f"len={tail_len}")

    if tracker is not None:
        tracker.count_file("00t_vulz" if vulz_hdr is not None else "00t_raw", remainder_bytes=eof_rem)

    return VulcanTriangulation(
        name=name,
        creator_stamp=creator_stamp,
        vertices=vertices,
        triangles=triangles,
        properties=props,
        property_version=prop_ver,
        compressed=vulz_hdr is not None,
        vulz_header=vulz_hdr,
        alignment_pad_bytes=pad_bytes,
        eof_remainder_bytes=eof_rem,
    )
