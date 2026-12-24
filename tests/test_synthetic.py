"""CI-safe synthetic unit tests for pyvnread (no external files required)."""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

import pytest

from pyvnread import (
    VULZ_MAGIC,
    UnseenTracker,
    decompress_vulz,
    extract_dgd_polylines,
    is_vulcan_grid,
    is_vulz,
    lzf_decompress,
    read_00t,
    read_arch_d,
    read_bmf,
    read_dg1,
    read_grid,
    read_isis,
)
from pyvnread.unseen import scan_path


def _lzf_compress_literals_and_rle(data: bytes) -> bytes:
    """Minimal LZF encoder (literals + 1-byte RLE back-refs) for test fixtures."""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        # Check for repeated byte run >= 4
        if i > 0 and data[i] == data[i - 1]:
            run = 1
            while i + run < n and data[i + run] == data[i - 1] and run < 260:
                run += 1
            if run >= 3:
                rem = run - 2
                if rem < 7:
                    out.append((rem << 5) | 0)
                    out.append(0)  # distance = 0 + 1 = 1
                else:
                    out.append((7 << 5) | 0)
                    out.append(rem - 7)
                    out.append(0)
                i += run
                continue
        # Emit literal run (up to 32 bytes)
        lit_start = i
        i += 1
        while i < n and (i - lit_start) < 32:
            if i + 3 <= n and data[i] == data[i - 1] == data[i + 1] == data[i + 2]:
                break
            i += 1
        chunk = data[lit_start:i]
        out.append(len(chunk) - 1)
        out.extend(chunk)
    return bytes(out)


def _wrap_vulz(payload: bytes, codec: int = 4, version: int = 2, page_size: int = 4096) -> bytes:
    """Wrap arbitrary payload bytes into a valid 4-level radix-tree vulZ container."""
    root_off = 0x3C if version == 2 else 0x28
    # Build 4 internal 2048-byte pointer tables linearly: L4 -> L3 -> L2 -> L1 -> leaf chunks
    t4 = root_off
    t3 = t4 + 2048
    t2 = t3 + 2048
    t1 = t2 + 2048
    leaf_start = t1 + 2048

    pages = [payload[i : i + page_size] for i in range(0, max(1, len(payload)), page_size)]
    if len(pages[-1]) < page_size:
        pages[-1] = pages[-1] + bytes(page_size - len(pages[-1]))

    leaf_blobs = bytearray()
    leaf_offsets: list[int] = []
    for pg in pages:
        comp = _lzf_compress_literals_and_rle(pg) if codec == 4 else zlib.compress(pg)
        leaf_offsets.append(leaf_start + len(leaf_blobs))
        leaf_blobs.extend(struct.pack("<2I", len(comp), len(comp)))
        leaf_blobs.extend(comp)

    buf = bytearray(leaf_start)
    buf[0:8] = VULZ_MAGIC
    struct.pack_into("<4I", buf, 8, version, codec, 1, page_size)
    struct.pack_into("<2Q", buf, 0x18, root_off, len(payload))
    if version == 2:
        struct.pack_into("<I", buf, 0x28, 2)
    struct.pack_into("<Q", buf, t4, t3)
    struct.pack_into("<Q", buf, t3, t2)
    struct.pack_into("<Q", buf, t2, t1)
    for idx, loff in enumerate(leaf_offsets):
        struct.pack_into("<Q", buf, t1 + idx * 8, loff)
    buf.extend(leaf_blobs)
    return bytes(buf)


def _build_propdict(items: dict[str, str | int | float | None]) -> bytes:
    body = bytearray()
    for k, v in items.items():
        kb = k.encode("latin1")
        body.extend(struct.pack("<I", 4 + len(kb)))
        body.extend(kb)
        if v is None:
            body.append(0x00)
            body.extend(struct.pack("<I", 5))
        elif isinstance(v, str):
            vb = v.encode("latin1")
            body.append(0x02)
            body.extend(struct.pack("<I", 5 + len(vb)))
            body.extend(vb)
        elif isinstance(v, int):
            body.append(0x03)
            body.extend(struct.pack("<I", 9))
            body.extend(struct.pack("<i", v))
        elif isinstance(v, float):
            body.append(0x04)
            body.extend(struct.pack("<I", 13))
            body.extend(struct.pack("<d", v))
    total_len = 5 + len(body)
    return bytes([0x05]) + struct.pack("<I", total_len) + bytes(body)


def _build_synthetic_00t(with_props: bool = True) -> bytes:
    verts = [(100.0, 200.0, 10.0), (110.0, 200.0, 10.0), (105.0, 210.0, 15.0), (105.0, 203.0, 25.0)]
    tris = [(1, 2, 3), (1, 2, 4), (2, 3, 4), (3, 1, 4)]
    hdr = bytearray(0x78)
    hdr[0:10] = b"TEST_SOLID"
    hdr[48:64] = b"Created External"
    struct.pack_into(">I", hdr, 0x48, len(verts))
    struct.pack_into(">I", hdr, 0x60, len(tris))
    body = bytearray(hdr)
    for x, y, z in verts:
        body.extend(struct.pack(">3d", x, y, z))
    for a, b, c in tris:
        body.extend(struct.pack(">3i3I", a, b, c, 0, 0, 0))
    if with_props:
        pdict = _build_propdict({"NAME": "test.00t", "SHADED": 1, "SMOOTH": 60, "separator_line": None})
        body.extend(struct.pack("<2I", 1, len(pdict)))
        body.extend(pdict)
        pad = (-len(body)) % 24
        body.extend(b"\x00" * pad)
    return bytes(body)


def test_vulz_lzf_and_zlib_roundtrip() -> None:
    payload = b"Created External\x00" + b"\x00" * 50 + b"ABCD" * 200 + b"XYZ123"
    assert lzf_decompress(_lzf_compress_literals_and_rle(payload)) == payload

    for ver, codec in [(2, 4), (1, 2)]:
        wrapped = _wrap_vulz(payload, codec=codec, version=ver, page_size=256)
        assert is_vulz(wrapped)
        dec, hdr = decompress_vulz(wrapped)
        assert hdr is not None
        assert hdr.version == ver
        assert hdr.codec == codec
        assert dec == payload


def test_read_00t_raw_and_vulz(tmp_path: Path) -> None:
    raw = _build_synthetic_00t(with_props=True)
    p_raw = tmp_path / "mesh_raw.00t"
    p_raw.write_bytes(raw)
    p_vz = tmp_path / "mesh_vz.00t"
    p_vz.write_bytes(_wrap_vulz(raw, codec=4, version=2))

    trk = UnseenTracker()
    t1 = read_00t(p_raw, tracker=trk)
    t2 = read_00t(p_vz, tracker=trk)

    for t, comp in [(t1, False), (t2, True)]:
        assert t.compressed is comp
        assert t.n_vertices == 4
        assert t.n_triangles == 4
        assert t.triangles[0] == (0, 1, 2)
        assert t.properties["NAME"] == "test.00t"
        assert t.properties["SHADED"] == 1
        assert t.eof_remainder_bytes == 0
    assert trk.total_events == 0


def test_read_tbms2_bmf_synthetic(tmp_path: Path) -> None:
    """Build a minimal valid 2-block TBMS2.0 .bmf with sparse default + namedshort."""
    page_size = 2056
    # Page layout:
    # 0: superblock (0x0000)
    # 1..6: __lower_x, __upper_x, __lower_y, __upper_y, __lower_z, __upper_z
    # 7: var_0 (grade float)
    # 8: var_1 (rock namedshort)
    # 9: metadata leaf
    # 10: metadata root (level 1)
    n_pages = 11
    buf = bytearray(n_pages * page_size)

    def put_leaf_data(page_idx: int, dtype_code: int, payload: bytes) -> int:
        off = page_idx * page_size
        struct.pack_into("<BBHI", buf, off, 0, dtype_code, 0, 0)
        buf[off + 8 : off + 8 + len(payload)] = payload
        return off

    loc_lx = put_leaf_data(1, 4, struct.pack("<2f", 0.0, 10.0))
    loc_ux = put_leaf_data(2, 4, struct.pack("<2f", 10.0, 20.0))
    loc_ly = put_leaf_data(3, 4, struct.pack("<2f", 0.0, 0.0))
    loc_uy = put_leaf_data(4, 4, struct.pack("<2f", 5.0, 5.0))
    loc_lz = put_leaf_data(5, 4, struct.pack("<2f", 0.0, 0.0))
    loc_uz = put_leaf_data(6, 4, struct.pack("<2f", 4.0, 4.0))
    loc_au = put_leaf_data(7, 4, struct.pack("<2f", 1.25, 3.5))
    loc_rk = put_leaf_data(8, 10, struct.pack("<2h", 0, 1))

    meta_text = f"""{{
 "created" = "Synthetic",
 "description" = "unit test",
 "is_indexed" = 0,
 "is_irregular" = 1,
 "lower_x" = 0.0, "lower_y" = 0.0, "lower_z" = 0.0,
 "upper_x" = 20.0, "upper_y" = 5.0, "upper_z" = 4.0,
 "n_blocks" = 2, "n_schemas" = 1,
 "orientation_1" = 0.0, "orientation_2" = 0.0, "orientation_3" = 90.0,
 "origin_x" = 500000.0, "origin_y" = 7000000.0, "origin_z" = 100.0,
 "schema_0" = {{ "description" = "parent", "dim_x" = 2, "dim_y" = 1, "dim_z" = 1,
   "lower_x" = 0.0, "lower_y" = 0.0, "lower_z" = 0.0, "upper_x" = 20.0, "upper_y" = 5.0, "upper_z" = 4.0,
   "min_size_x" = 10.0, "min_size_y" = 5.0, "min_size_z" = 4.0,
   "max_size_x" = 10.0, "max_size_y" = 5.0, "max_size_z" = 4.0 }},
 "special_0" = {{ "name" = "__lower_x", "type" = "float", "default" = "0", "location" = {loc_lx} }},
 "special_1" = {{ "name" = "__upper_x", "type" = "float", "default" = "0", "location" = {loc_ux} }},
 "special_2" = {{ "name" = "__lower_y", "type" = "float", "default" = "0", "location" = {loc_ly} }},
 "special_3" = {{ "name" = "__upper_y", "type" = "float", "default" = "0", "location" = {loc_uy} }},
 "special_4" = {{ "name" = "__lower_z", "type" = "float", "default" = "0", "location" = {loc_lz} }},
 "special_5" = {{ "name" = "__upper_z", "type" = "float", "default" = "0", "location" = {loc_uz} }},
 "var_0" = {{ "name" = "au", "type" = "float", "default" = "0", "global" = "0", "location" = {loc_au} }},
 "var_1" = {{ "name" = "rock", "type" = "namedshort", "default" = "waste", "global" = "waste",
   "location" = {loc_rk}, "string_0" = "waste", "string_1" = "ore" }},
 "var_2" = {{ "name" = "const_den", "type" = "float", "default" = "2.8", "global" = "2.8", "location" = 0 }}
}}""".encode("latin1")

    meta_leaf_off = 9 * page_size
    struct.pack_into("<BBHI", buf, meta_leaf_off, 0, 2, len(meta_text), 0)
    buf[meta_leaf_off + 8 : meta_leaf_off + 8 + len(meta_text)] = meta_text

    meta_root_off = 10 * page_size
    struct.pack_into("<BBHI", buf, meta_root_off, 1, 1, 1, 0)
    struct.pack_into("<Q", buf, meta_root_off + 8, meta_leaf_off)

    buf[0:8] = b"TBMS2.0\x00"
    struct.pack_into("<I", buf, 12, 1)
    struct.pack_into("<5Q", buf, 0x10, page_size, meta_root_off, 0, 0, len(buf))

    p = tmp_path / "synth.bmf"
    p.write_bytes(bytes(buf))
    trk = UnseenTracker()
    bm = read_bmf(p, tracker=trk)
    assert bm.format_kind == "TBMS2.0"
    assert bm.n_blocks == 2
    assert bm.eof_remainder_bytes == 0
    assert math.isclose(bm.total_volume(), 400.0)
    cx, cy, cz, dx, dy, dz = bm.read_geometry()
    assert list(cx) == [500005.0, 500015.0]
    assert list(cy) == [7000002.5, 7000002.5]
    assert list(cz) == [102.0, 102.0]
    assert list(bm.read_variable("au")) == [1.25, 3.5]
    assert bm.read_variable("rock") == ["waste", "ore"]
    assert pytest.approx(list(bm.read_variable("const_den"))) == [2.8, 2.8]
    assert trk.total_events == 0


def _isis_str(s: str) -> bytes:
    if not s:
        return b"\x32" + struct.pack(">I", 1)
    enc = s.encode("latin1") + b"\x00"
    return b"\x32" + struct.pack(">I", len(enc)) + enc


def _isis_int(v: int) -> bytes:
    return b"0000" + struct.pack("<i", v)


def _isis_empty_blob() -> bytes:
    return _isis_int(5) + b"\x00\x05\x00\x00\x00"


def test_read_isis_dgd_and_polylines(tmp_path: Path) -> None:
    """Synthesize a minimal ISIS_DSN:01.06 .dgd.isis (wrapped in vulZ zlib) and verify polyline extraction."""
    hdr = bytearray(b"\x01ISIS_DSN:01.06")
    for _ in range(4):
        hdr.extend(_isis_str("user"))
        hdr.extend(_isis_str("01-Jan-2026"))
        hdr.extend(_isis_str("00:00:00"))
    hdr.extend(_isis_str("DGD1"))
    hdr.extend(_isis_str("Design DB"))
    hdr.extend(_isis_str("Design"))
    hdr.extend(_isis_int(0))
    hdr.extend(_isis_empty_blob())
    hdr.extend(_isis_empty_blob())
    hdr.extend(_isis_str(""))
    hdr.extend(_isis_str("U"))
    hdr.extend(_isis_int(0))
    hdr.extend(b"\x32" + struct.pack(">I", 16))  # key_len
    hdr.extend(_isis_int(1))
    hdr.extend(_isis_str(""))
    for _ in range(4):
        hdr.extend(_isis_int(1))
    hdr.extend(_isis_int(3))  # n_table_slots
    hdr.extend(_isis_int(3))  # n_tables

    def add_table(tname: str, fields: list[tuple[str, str, str, int, int]]) -> None:
        rlen = max(off + sz for _, _, _, off, sz in fields)
        hdr.extend(_isis_str(tname))
        hdr.extend(_isis_str(""))
        hdr.extend(_isis_empty_blob())
        hdr.extend(_isis_empty_blob())
        hdr.extend(_isis_int(rlen))
        hdr.extend(_isis_str(tname))
        hdr.extend(_isis_str(""))
        hdr.extend(_isis_int(len(fields)))
        for fname, ffmt, ftype, foff, fsz in fields:
            hdr.extend(_isis_str(fname))
            hdr.extend(_isis_str(""))
            hdr.extend(_isis_str(ffmt))
            hdr.extend(_isis_empty_blob())
            hdr.extend(_isis_empty_blob())
            hdr.extend(_isis_int(0))
            hdr.extend(_isis_int(0))
            hdr.extend(_isis_str(ftype))
            hdr.extend(_isis_int(foff + 1))  # 1-based start
            hdr.extend(_isis_int(fsz))
            hdr.extend(_isis_int(fsz))
            hdr.extend(_isis_int(0))
            hdr.extend(_isis_int(foff + 1))
            hdr.extend(_isis_int(foff + fsz))
            hdr.extend(_isis_str(fname))
            for _ in range(9):
                hdr.extend(_isis_str(""))
            hdr.extend(_isis_empty_blob())

    add_table("SEGHED", [("SEGNAM", "A16", "CNN", 0, 16)])
    add_table("POLHED", [("ENTNAM", "A16", "CNN", 0, 16), ("ENTCOL", "I2", "NNN", 16, 2)])
    add_table(
        "CRDDAT",
        [
            ("CRDTYP", "I3", "NNN", 0, 3),
            ("CRDXPT", "F12.3", "DNN", 3, 8),
            ("CRDYPT", "F12.3", "DNN", 11, 8),
            ("CRDZPT", "F12.3", "DNN", 19, 8),
            ("CRDWPT", "F12.3", "DNN", 27, 8),
        ],
    )
    # Record size = max(16, 18, 35) + 2 = 37 B
    rs = 37
    rec1 = bytearray(rs)
    rec1[0:2] = b"\x01\x20"
    rec1[2:18] = b"ORE_LAYER       "

    rec2 = bytearray(rs)
    rec2[0:2] = b"\x02\x20"
    rec2[2:18] = b"LINE_1          "
    rec2[18:20] = b" 4"

    rec3 = bytearray(rs)
    rec3[0:2] = b"\x03\x20"
    rec3[2:5] = b"  0"
    struct.pack_into(">4d", rec3, 5, 100.0, 200.0, 50.0, 0.0)

    rec4 = bytearray(rs)
    rec4[0:2] = b"\x03\x20"
    rec4[2:5] = b"  1"
    struct.pack_into(">4d", rec4, 5, 110.0, 205.0, 52.0, 0.0)

    full = bytes(hdr) + bytes(rec1) + bytes(rec2) + bytes(rec3) + bytes(rec4)
    p = tmp_path / "design.dgd.isis"
    p.write_bytes(_wrap_vulz(full, codec=2, version=1))

    trk = UnseenTracker()
    db = read_isis(p, tracker=trk)
    assert db.compressed is True
    assert db.is_design_db is True
    assert db.eof_remainder_bytes == 0
    polys = extract_dgd_polylines(db)
    assert len(polys) == 1
    assert polys[0].layer == "ORE_LAYER"
    assert polys[0].name == "LINE_1"
    assert polys[0].colour == 4
    assert polys[0].points == [(0, 100.0, 200.0, 50.0, 0.0), (1, 110.0, 205.0, 52.0, 0.0)]
    assert trk.total_events == 0


def test_read_arch_d_and_dg1_and_privacy_scanner(tmp_path: Path) -> None:
    arch = tmp_path / "SECRET_PROJECT_MINE.arch_d"
    arch.write_text(
        "FMT_2\n"
        "Layer:  PIT_MAP   secret mine pit\n"
        "POLHED: LINE_1    LINE digitising 16-May-2004 200.000\n"
        "Graphic: 4 0 01TXT_NEW\n"
        "Named:  SECRET_OREZONE\n"
        "Point:    0      744919.523     5913853.354         200.496           0.000GATE      \n"
        "Point:    1      744925.000     5913860.000         201.000           0.000\n"
        "End:    LINE_1\n"
        "End:    PIT_MAP\n",
        encoding="utf-8",
    )
    dg1 = tmp_path / "SECRET_MINE.dg1"
    dg1.write_text(
        "BEGIN$DEF project\n name='SECRET'\nEND$DEF project\n"
        "BEGIN$DEF startup\n design='secret.dgd.isis'\nEND$DEF startup\nEND$FILE\n",
        encoding="utf-8",
    )

    af = read_arch_d(arch)
    assert af.format_version == "FMT_2"
    assert len(af.objects) == 1
    assert af.objects[0].point_names == ["GATE", ""]
    assert af.objects[0].points[0] == (0, 744919.523, 5913853.354, 200.496, 0.0)

    dg = read_dg1(dg1)
    assert dg.project_name == "SECRET"
    assert dg.design_database == "secret.dgd.isis"

    # Privacy guarantee: unseen report must NEVER echo filenames, coordinates, or user strings
    trk = scan_path(tmp_path)
    report = trk.format_report()
    for forbidden in ("SECRET", "PIT_MAP", "GATE", "744919", "5913853", "OREZONE"):
        assert forbidden not in report
    assert "CLEAN" in report


def _build_synthetic_grid(
    nx: int = 4,
    ny: int = 3,
    x_min: float = 500000.0,
    y_min: float = 7000000.0,
    dx: float = 25.0,
    dy: float = 50.0,
    n_data_points: int = 1,
) -> bytes:
    x_max = x_min + (nx - 1) * dx
    y_max = y_min + (ny - 1) * dy
    hdr = bytearray(0x58)
    hdr[0x00:0x10] = b"SYNTH_SEAM.SFG  "
    hdr[0x10:0x1D] = b"14Sep20210705"
    hdr[0x1D:0x20] = b"MTC"
    struct.pack_into(">4d", hdr, 0x20, x_min, x_max, y_min, y_max)
    struct.pack_into(">2I", hdr, 0x40, nx * ny, n_data_points)
    struct.pack_into(">2f", hdr, 0x48, dx, dy)
    struct.pack_into(">2I", hdr, 0x50, nx, ny)
    body = bytearray(hdr)
    for iy in range(ny):
        for ix in range(nx):
            z = 100.0 + 2.0 * ix + 10.0 * iy
            if ix == 3 and iy == 2:
                flag = 0  # masked
                z = -10.0
            elif ix in (0, 1) and iy in (0, 1):
                flag = -1  # data-constrained control node (still active!)
            else:
                flag = 1
            body.extend(struct.pack(">fi", z, flag))
    return bytes(body)


def test_read_grid_raw_vulz_sampling_and_ascii_export(tmp_path: Path) -> None:
    raw = _build_synthetic_grid()
    p_raw = tmp_path / "seam_floor.sfg"
    p_raw.write_bytes(raw)
    p_vz = tmp_path / "topo.tpg"
    p_vz.write_bytes(_wrap_vulz(raw, codec=4, version=2))

    assert is_vulcan_grid(p_raw) is True
    assert is_vulcan_grid(p_vz) is True
    assert is_vulcan_grid(b"not a grid") is False

    trk = UnseenTracker()
    g_raw = read_grid(p_raw, tracker=trk)
    g_vz = read_grid(p_vz, tracker=trk)

    for g, comp in [(g_raw, False), (g_vz, True)]:
        assert g.compressed is comp
        assert g.name == "SYNTH_SEAM.SFG"
        assert g.timestamp == "14Sep20210705"
        assert g.method_tag == "MTC"
        assert g.nx == 4 and g.ny == 3
        assert g.n_nodes == 12
        assert g.n_data_points == 1
        assert g.n_valid == 11  # includes both flag==1 (7) and flag==-1 (4)
        assert g.n_masked == 1
        assert g.n_control_nodes == 4
        assert g.eof_remainder_bytes == 0
        # Active control node (flag == -1) is NOT treated as NaN
        assert math.isclose(g.value_at(0, 0), 100.0, rel_tol=1e-6)
        assert g.flag_at(0, 0) == -1
        # Masked node (flag == 0) returns NaN by default, raw value if masked_as_nan=False
        assert math.isnan(g.value_at(3, 2))
        assert math.isclose(g.value_at(3, 2, masked_as_nan=False), -10.0, rel_tol=1e-6)
        # Bilinear sampling on linear plane z = 100 + 2*ix + 10*iy is exact
        s_mid = g.sample(500000.0 + 12.5, 7000000.0 + 25.0)
        assert s_mid is not None and math.isclose(s_mid, 106.0, rel_tol=1e-6)
        # Sampling in a cell touching the masked corner returns None
        assert g.sample(500000.0 + 62.5, 7000000.0 + 75.0) is None
        # Bounds exclude masked sentinel (-10.0)
        assert g.bounds == ((500000.0, 500075.0), (7000000.0, 7000100.0), (100.0, 124.0))

    assert trk.total_events == 0
    assert trk.total_remainder_bytes == 0

    # Esri ASCII Grid export (North-to-South row order)
    asc = g_raw.to_ascii_grid(tmp_path / "seam_floor.asc", nodata=-9999.0)
    lines = asc.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("ncols") and lines[0].endswith("4")
    assert lines[1].startswith("nrows") and lines[1].endswith("3")
    # First data row is iy=2 (North edge), ending with masked -9999
    assert lines[7].split() == ["120", "122", "124", "-9999"]
    # Last data row is iy=0 (South edge)
    assert lines[9].split() == ["100", "102", "104", "106"]
