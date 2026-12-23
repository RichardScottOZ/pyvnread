#!/usr/bin/env python3
"""
vulcan_probe.py — All-in-one reverse-engineering toolkit for Maptek Vulcan data formats.
Pairs with geo_export.py for extension-dispatched exports (.geoh5, .vtp, .ply, .obj, .parquet, .csv).

Subcommands:
  triage        Magic bytes, compression/container detection, entropy, header preview
  batch-triage  Unpack .zip archives, locate Vulcan files, and write a Markdown report
  parse-dsf     Inspect an ASCII .dsf (ISIS Data Structure File) schema
  parse-bdf     Inspect an ASCII .bdf (Block Definition File) origin, dims & variables
  parse-arch    Inspect a Vulcan .arch_d ASCII archive and optionally export points/strings
  strings       Extract ASCII and UTF-16LE strings
  diff          Byte-level diff of two witness files
  carve-zlib    Carve and decompress embedded zlib/gzip streams (key for v8+ .00t and .bmf)
  hunt          Search a single file for a known float64/float32 coordinate
  hunt-dir      Batch-scan a directory of carved blocks for a coordinate
  raw-to-ply    Dump packed float64/float32 XYZ triplets from a byte offset to .ply
  index-hunt    Scan for triangle index buffers (int32/uint32) -> .geoh5, .vtp, .ply, or .obj
"""

import argparse
import gzip
import math
import re
import struct
import zipfile
import zlib
from collections import Counter
from pathlib import Path

TARGET_EXTS = {
    ".00t", ".bmf", ".bdf", ".isis", ".dsf",
    ".srg", ".arch_d", ".maptekobj",
}

MAGIC_SIGNATURES = {
    b"\x1f\x8b\x08": "GZIP compressed stream",
    b"PK\x03\x04": "ZIP archive",
    b"SQLite format 3\x00": "SQLite 3 database",
    b"\x89HDF\r\n\x1a\n": "HDF5 container",
    b"BZh": "BZIP2 stream",
}

ZLIB_HEADERS = (b"\x78\x01", b"\x78\x5e", b"\x78\x9c", b"\x78\xda")


# ---------------------------------------------------------------------------
# 1. Triage, Batch Triage, Strings & Diff
# ---------------------------------------------------------------------------

def shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = Counter(data)
    length = len(data)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def detect_vulcan_magic(raw: bytes, path: Path) -> str:
    ext = path.suffix.lower()
    hits = [desc for sig, desc in MAGIC_SIGNATURES.items() if raw.startswith(sig)]

    if raw[:2] in ZLIB_HEADERS:
        hits.append("Raw zlib stream (likely Vulcan v8+ compressed .00t / block)")
    if ext in (".dsf", ".bdf", ".arch_d"):
        printable = sum(1 for b in raw[:256] if 32 <= b < 127 or b in (9, 10, 13))
        if raw and printable / min(len(raw), 256) > 0.9:
            hits.append(f"ASCII Vulcan {ext.upper()} text file")
    if ext == ".00t" and not hits:
        ent = shannon_entropy(raw[:4096])
        hits.append("Vulcan .00t (likely v8+ compressed)" if ent >= 7.5 else "Vulcan .00t (likely pre-v8 uncompressed)")
    if path.name.lower().endswith(".dgd.isis"):
        hits.append("Vulcan Design Database (.dgd.isis)")
    elif ext == ".isis":
        hits.append("Maptek ISIS binary database")

    return ", ".join(hits) if hits else f"Unknown (first 16B: {raw[:16].hex(' ')})"


def triage_text(path: Path, block_size: int = 4096) -> str:
    raw = path.read_bytes()
    size = len(raw)
    lines = [f"=== TRIAGE: {path.name} ({size:,} bytes) ==="]
    lines.append("Magic: " + detect_vulcan_magic(raw, path))

    for sig, desc in [
        (b"\x1f\x8b\x08", "GZIP"),
        (b"PK\x03\x04", "ZIP"),
        (b"\x78\x9c", "zlib-default"),
        (b"\x78\xda", "zlib-best"),
        (b"<?xml", "XML"),
    ]:
        offsets = [m.start() for m in re.finditer(re.escape(sig), raw)]
        if offsets:
            lines.append(f"  Embedded {desc}: {len(offsets)} hit(s), first 5 offsets = {offsets[:5]}")

    entropies = [shannon_entropy(raw[i : i + block_size]) for i in range(0, size, block_size)] or [0.0]
    high = sum(1 for e in entropies if e >= 7.5)
    mid = sum(1 for e in entropies if 3.5 <= e < 7.5)
    low = sum(1 for e in entropies if e < 3.5)
    lines.append(
        f"Entropy ({block_size}B blocks): min={min(entropies):.2f}, max={max(entropies):.2f} "
        f"| high(>7.5)={high}, mid={mid}, low(<3.5)={low}"
    )

    lines.append("\nFirst 256 bytes (printable preview):")
    preview = "".join(chr(b) if 32 <= b < 127 or b in (9, 10, 13) else "." for b in raw[:256])
    lines.append(preview)
    return "\n".join(lines)


def triage(path: Path, block_size: int = 4096) -> None:
    print(triage_text(path, block_size))


def _safe_extract(zip_path: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_root = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            target = (dest_dir / member.filename).resolve()
            if not str(target).startswith(str(dest_root)):
                print(f"  [WARN] Skipping unsafe path in {zip_path.name}: {member.filename}")
                continue
            zf.extract(member, dest_dir)


def batch_triage(input_dir: Path, report_path: Path) -> None:
    extract_root = input_dir / "_unpacked"
    for zp in sorted(input_dir.rglob("*.zip")):
        if extract_root.resolve() in zp.resolve().parents:
            continue
        out_dir = extract_root / zp.stem
        if not (out_dir.exists() and any(out_dir.iterdir())):
            try:
                print(f"  [UNZIP] {zp.name} -> {out_dir}")
                _safe_extract(zp, out_dir)
            except zipfile.BadZipFile:
                print(f"  [ERR] Corrupt zip: {zp.name}")

    files = sorted(p for p in input_dir.rglob("*") if p.is_file() and p.suffix.lower() in TARGET_EXTS)
    print(f"\nFound {len(files)} Vulcan file(s) to triage.")

    rows, details = [], []
    for f in files:
        rel = f.relative_to(input_dir)
        size_kb = f.stat().st_size / 1024
        try:
            out, ok = triage_text(f), True
        except Exception as e:
            out, ok = f"ERROR: {e}", False

        magic = next((ln.split(":", 1)[1].strip() for ln in out.splitlines() if ln.startswith("Magic:")), "—") if ok else "ERROR"
        entropy = next((ln.split(":", 1)[1].strip() for ln in out.splitlines() if ln.startswith("Entropy")), "—") if ok else "—"
        rows.append((str(rel), f.suffix.lower(), f"{size_kb:,.1f} KB", magic, entropy))
        details.append((str(rel), out))
        print(f"  [{'OK' if ok else 'ERR'}] {rel} ({size_kb:,.1f} KB)")

    with report_path.open("w", encoding="utf-8") as md:
        md.write("# Maptek Vulcan Sample Triage Report\n\n")
        md.write(f"Scanned `{input_dir}` — **{len(files)}** target file(s) found.\n\n")
        md.write("## Summary\n\n| File | Ext | Size | Magic | Entropy |\n| :--- | :--- | ---: | :--- | :--- |\n")
        for rel, ext, size_str, magic, entropy in rows:
            md.write(f"| `{rel}` | `{ext}` | {size_str} | {magic} | {entropy} |\n")
        md.write("\n---\n\n## Detailed `vulcan_probe.py` Output\n\n")
        for rel, out in details:
            md.write(f"### `{rel}`\n\n```text\n{out}\n```\n\n")
    print(f"\nReport written to {report_path}")


def dump_strings(path: Path, min_len: int = 5, limit: int = 60) -> None:
    raw = path.read_bytes()
    ascii_hits = re.findall(rb"[ -~]{" + str(min_len).encode() + rb",}", raw)
    utf16_hits = re.findall(rb"(?:[ -~]\x00){" + str(min_len).encode() + rb",}", raw)
    print(f"=== STRINGS ({len(ascii_hits)} ASCII, {len(utf16_hits)} UTF-16LE) ===")
    for s in ascii_hits[:limit]:
        print("  [A]", s.decode("ascii", errors="ignore"))
    for s in utf16_hits[: max(0, limit // 2)]:
        print("  [U]", s.decode("utf-16le", errors="ignore"))


def diff_files(path_a: Path, path_b: Path, max_diffs: int = 40) -> None:
    a, b = path_a.read_bytes(), path_b.read_bytes()
    print(f"=== DIFF: {path_a.name} ({len(a)}B) vs {path_b.name} ({len(b)}B) ===")
    shown = 0
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            print(f"  0x{i:08X}: {a[i]:02X} -> {b[i]:02X}")
            shown += 1
            if shown >= max_diffs:
                print("  ... (truncated)")
                break


# ---------------------------------------------------------------------------
# 2. Vulcan Companion Schema & Archive Parsers (.DSF, .BDF, .ARCH_D)
# ---------------------------------------------------------------------------

def parse_dsf(path: Path) -> None:
    """Inspect an ASCII .dsf (ISIS Data Structure File) to map .isis table/field layouts."""
    text = path.read_text(encoding="utf-8", errors="replace")
    print(f"=== PARSE DSF: {path.name} ({len(text):,} chars) ===")
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("!"):
            continue
        print(f"  {i:04d}: {s}")


def parse_bdf(path: Path) -> None:
    """Inspect an ASCII .bdf (Block Definition File) for origin, orientation, and variables."""
    text = path.read_text(encoding="utf-8", errors="replace")
    print(f"=== PARSE BDF: {path.name} ===")
    keywords = ("ORIGIN", "BEARING", "PLUNGE", "DIP", "SCHEMA", "VARIABLE", "EXTENT", "BLOCK", "SUBBLOCK")
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        marker = " *" if any(k in s.upper() for k in keywords) else "  "
        print(f"{marker} {i:04d}: {s}")


def parse_arch(path: Path, out_path: Path | None = None) -> None:
    """
    Inspect a Vulcan .arch_d ASCII archive. Extracts 3D coordinate triplets grouped by
    object/layer markers and optionally exports them via geo_export.py (.geoh5, .vtp, .csv).
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    print(f"=== PARSE ARCH_D: {path.name} ({len(lines):,} lines) ===")

    # Heuristic extraction of numeric XYZ coordinate rows grouped by non-numeric headers
    num_re = re.compile(r"^\s*([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)")
    rows = []
    group_id = 0
    in_run = False

    for line in lines:
        m = num_re.match(line)
        if m:
            if not in_run:
                group_id += 1
                in_run = True
            rows.append((float(m.group(1)), float(m.group(2)), float(m.group(3)), group_id))
        else:
            in_run = False

    print(f"  Extracted {len(rows):,} XYZ coordinate line(s) across {group_id:,} contiguous group(s).")
    if rows:
        xs, ys, zs, _ = zip(*rows, strict=True)
        print(f"  X range: [{min(xs):.3f}, {max(xs):.3f}] | Y: [{min(ys):.3f}, {max(ys):.3f}] | Z: [{min(zs):.3f}, {max(zs):.3f}]")

    if out_path is not None and rows:
        import pandas as pd
        from geo_export import export_strings, export_table_or_points

        df = pd.DataFrame(rows, columns=["EAST", "NORTH", "RL", "JOIN"])
        ext = out_path.suffix.lower()
        if ext in (".geoh5", ".vtp", ".vtk"):
            export_strings(df, out_path, xyz_cols=("EAST", "NORTH", "RL"), join_col="JOIN", name=path.stem)
        else:
            export_table_or_points(df, out_path, xyz_cols=("EAST", "NORTH", "RL"), name=path.stem)
        print(f"  Exported -> {out_path}")


# ---------------------------------------------------------------------------
# 3. Zlib/Gzip Carving, Coordinate Hunting & Mesh Extraction
# ---------------------------------------------------------------------------

def carve_zlib(path: Path, out_dir: Path, min_size: int = 32) -> None:
    """Carve and decompress embedded GZIP or zlib streams (useful for v8+ .00t and .bmf)."""
    raw = path.read_bytes()
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"=== CARVE ZLIB/GZIP: {path.name} -> {out_dir} ===")

    if raw.startswith(b"\x1f\x8b\x08"):
        try:
            decomp = gzip.decompress(raw)
            out_file = out_dir / f"{path.stem}_gunzipped.bin"
            out_file.write_bytes(decomp)
            print(f"  [GZIP] Whole file decompressed: {len(raw):,}B -> {len(decomp):,}B ({out_file})")
            return
        except Exception as e:
            print(f"  [WARN] Whole-file gunzip failed ({e}); scanning for embedded zlib streams...")

    pos, carved = 0, 0
    while pos < len(raw) - 2:
        next_hits = [h for h in (raw.find(h, pos) for h in ZLIB_HEADERS) if h != -1]
        if not next_hits:
            break
        off = min(next_hits)
        try:
            dobj = zlib.decompressobj()
            decomp = dobj.decompress(raw[off:]) + dobj.flush()
            consumed = (len(raw) - off) - len(dobj.unused_data)
            if len(decomp) >= min_size and consumed > 2:
                carved += 1
                (out_dir / f"zlib_0x{off:08X}.bin").write_bytes(decomp)
                preview = "".join(chr(b) if 32 <= b < 127 else "." for b in decomp[:60])
                print(f"  [#{carved:03d}] 0x{off:08X} | {consumed:,}B -> {len(decomp):,}B | {preview}")
                pos = off + consumed
                continue
        except zlib.error:
            pass
        pos = off + 1
    print(f"Done. Carved {carved} valid zlib stream(s).")


def _scan_buffer_for_float(raw: bytes, target: float, tol: float, aligned: bool = True):
    hits = []
    try:
        import numpy as np
        use_np = True
    except ImportError:
        use_np = False

    for dtype, fmt, np_dt, step in [("float64", "<d", "<f8", 8), ("float32", "<f", "<f4", 4)]:
        if len(raw) < step:
            continue
        if use_np:
            for phase in ([0] if aligned else range(step)):
                trimmed_len = ((len(raw) - phase) // step) * step
                if trimmed_len <= 0:
                    continue
                arr = np.frombuffer(raw, dtype=np_dt, count=trimmed_len // step, offset=phase)
                mask = np.isfinite(arr) & (np.abs(arr - target) <= tol)
                for idx in np.flatnonzero(mask)[:5]:
                    off = phase + int(idx) * step
                    neighbors = tuple(float(x) for x in arr[int(idx) : min(len(arr), int(idx) + 3)])
                    hits.append((dtype, off, float(arr[int(idx)]), neighbors))
        else:
            stride = step if aligned else 1
            for off in range(0, len(raw) - step + 1, stride):
                val = struct.unpack_from(fmt, raw, off)[0]
                if math.isfinite(val) and abs(val - target) <= tol:
                    neighbors = [struct.unpack_from(fmt, raw, off + k * step)[0] for k in range(3) if off + (k + 1) * step <= len(raw)]
                    hits.append((dtype, off, val, tuple(neighbors)))
                    if len(hits) >= 10:
                        break
    return hits


def hunt_coords(path: Path, target: float, tol: float = 0.05) -> None:
    hits = _scan_buffer_for_float(path.read_bytes(), target, tol, aligned=False)
    print(f"=== COORD HUNT: {path.name} | target={target} (tol={tol}) ===")
    for dtype, off, _, nb in hits[:20]:
        print(f"  {dtype:7s} @ 0x{off:08X} ({off}) -> [{', '.join(f'{x:.4f}' for x in nb)}]")
    if not hits:
        print("  No matches found.")


def hunt_dir(dir_path: Path, target: float, tol: float = 0.05, unaligned: bool = False) -> None:
    files = sorted(p for p in dir_path.rglob("*") if p.is_file())
    print(f"=== BATCH COORD HUNT: {dir_path} ({len(files)} files) | target={target} tol={tol} ===")
    matched = 0
    for f in files:
        hits = _scan_buffer_for_float(f.read_bytes(), target, tol, aligned=not unaligned)
        if not hits:
            continue
        matched += 1
        print(f"\n[MATCH] {f.relative_to(dir_path)} — {len(hits)} hit(s)")
        for dtype, off, _, nb in hits[:6]:
            print(f"  {dtype:7s} @ 0x{off:08X} -> [{', '.join(f'{x:.4f}' for x in nb)}]")
    print(f"\nDone. Matched {matched} / {len(files)} file(s).")


def _read_xyz_points(raw: bytes, offset: int, dtype: str = "float64", count: int | None = None, stride: int | None = None, big_endian: bool = False):
    itemsize = 8 if dtype == "float64" else 4
    fmt_char = "d" if dtype == "float64" else "f"
    triplet_size = 3 * itemsize
    step = stride if stride is not None else triplet_size
    unpack = struct.Struct(f"{'>' if big_endian else '<'}3{fmt_char}").unpack_from
    pts, skipped, pos = [], 0, offset
    while pos + triplet_size <= len(raw):
        x, y, z = unpack(raw, pos)
        if math.isfinite(x) and math.isfinite(y) and math.isfinite(z):
            pts.append((x, y, z))
        else:
            skipped += 1
        pos += step
        if count is not None and (len(pts) + skipped) >= count:
            break
    return pts, skipped


def raw_to_ply(path: Path, out_ply: Path, offset: int = 0, dtype: str = "float64", count: int | None = None, stride: int | None = None, big_endian: bool = False) -> None:
    pts, skipped = _read_xyz_points(path.read_bytes(), offset, dtype, count, stride, big_endian)
    if not pts:
        print("No finite XYZ points found.")
        return
    xs, ys, zs = zip(*pts, strict=True)
    ply_type = "double" if dtype == "float64" else "float"
    with out_ply.open("w", encoding="utf-8") as f:
        f.write(f"ply\nformat ascii 1.0\nelement vertex {len(pts)}\nproperty {ply_type} x\nproperty {ply_type} y\nproperty {ply_type} z\nend_header\n")
        for x, y, z in pts:
            f.write(f"{x} {y} {z}\n")
    print(f"Wrote {len(pts):,} pts to {out_ply} (skipped {skipped:,}) | X[{min(xs):.2f},{max(xs):.2f}] Y[{min(ys):.2f},{max(ys):.2f}] Z[{min(zs):.2f},{max(zs):.2f}]")


def index_hunt(
    path: Path,
    num_verts: int,
    min_tris: int = 50,
    dtype: str = "uint32",
    big_endian: bool = False,
    out_mesh: Path | None = None,
    vert_file: Path | None = None,
    vert_offset: int | None = None,
    vert_dtype: str = "float64",
    vert_stride: int | None = None,
) -> None:
    raw = path.read_bytes()
    unpack = struct.Struct(f"{'>' if big_endian else '<'}3{'I' if dtype == 'uint32' else 'i'}").unpack_from
    candidates = []
    for phase in (0, 4, 8):
        run_start, run_count, min_idx, max_idx = None, 0, num_verts, -1
        for pos in range(phase, len(raw) - 11, 12):
            a, b, c = unpack(raw, pos)
            if 0 <= a < num_verts and 0 <= b < num_verts and 0 <= c < num_verts and a != b and b != c and a != c:
                if run_start is None:
                    run_start, run_count, min_idx, max_idx = pos, 0, num_verts, -1
                run_count += 1
                min_idx, max_idx = min(min_idx, a, b, c), max(max_idx, a, b, c)
            else:
                if run_start is not None and run_count >= min_tris:
                    candidates.append((run_start, run_count, min_idx, max_idx))
                run_start = None
        if run_start is not None and run_count >= min_tris:
            candidates.append((run_start, run_count, min_idx, max_idx))

    candidates.sort(key=lambda x: x[1], reverse=True)
    for i, (off, n_tris, lo, hi) in enumerate(candidates[:15], 1):
        print(f"  [#{i:02d}] 0x{off:08X} | {n_tris:,} tris | idx [{lo:,}..{hi:,}] ({((hi - lo + 1) / num_verts) * 100:.1f}%)")

    if out_mesh is not None and candidates and vert_offset is not None:
        v_path = vert_file or path
        verts, _ = _read_xyz_points(v_path.read_bytes(), vert_offset, vert_dtype, num_verts, vert_stride, big_endian)
        best_off, best_tris, _, _ = candidates[0]
        tris = [unpack(raw, best_off + t * 12) for t in range(best_tris)]

        if out_mesh.suffix.lower() == ".obj":
            with out_mesh.open("w", encoding="utf-8") as f:
                for x, y, z in verts:
                    f.write(f"v {x} {y} {z}\n")
                for a, b, c in tris:
                    f.write(f"f {a + 1} {b + 1} {c + 1}\n")
        else:
            from geo_export import export_mesh
            export_mesh(verts, tris, out_mesh, name=path.stem)
        print(f"Exported {out_mesh} ({len(verts):,} verts, {best_tris:,} tris)")


# ---------------------------------------------------------------------------
# 4. CLI Entrypoint
# ---------------------------------------------------------------------------

def main() -> None:
    p = argparse.ArgumentParser(description="Maptek Vulcan binary format reverse-engineering toolkit")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("triage").add_argument("file", type=Path)

    p_bt = sub.add_parser("batch-triage")
    p_bt.add_argument("--input", type=Path, default=Path("vulcan_samples"))
    p_bt.add_argument("--report", type=Path, default=Path("vulcan_triage_report.md"))

    sub.add_parser("parse-dsf").add_argument("file", type=Path)
    sub.add_parser("parse-bdf").add_argument("file", type=Path)

    p_arch = sub.add_parser("parse-arch")
    p_arch.add_argument("file", type=Path)
    p_arch.add_argument("--out", type=Path, default=None, help="Optional export (.geoh5, .vtp, .parquet, .csv)")

    p_str = sub.add_parser("strings")
    p_str.add_argument("file", type=Path)
    p_str.add_argument("--min", type=int, default=5)

    p_diff = sub.add_parser("diff")
    p_diff.add_argument("file_a", type=Path)
    p_diff.add_argument("file_b", type=Path)

    p_z = sub.add_parser("carve-zlib")
    p_z.add_argument("file", type=Path)
    p_z.add_argument("--out", type=Path, default=Path("carved_zlib"))
    p_z.add_argument("--min-size", type=int, default=32)

    p_h = sub.add_parser("hunt")
    p_h.add_argument("file", type=Path)
    p_h.add_argument("value", type=float)
    p_h.add_argument("--tol", type=float, default=0.05)

    p_hd = sub.add_parser("hunt-dir")
    p_hd.add_argument("dir", type=Path)
    p_hd.add_argument("value", type=float)
    p_hd.add_argument("--tol", type=float, default=0.05)
    p_hd.add_argument("--unaligned", action="store_true")

    p_ply = sub.add_parser("raw-to-ply")
    p_ply.add_argument("file", type=Path)
    p_ply.add_argument("out", type=Path)
    p_ply.add_argument("--offset", type=lambda x: int(x, 0), default=0)
    p_ply.add_argument("--dtype", choices=["float64", "float32"], default="float64")
    p_ply.add_argument("--count", type=int, default=None)
    p_ply.add_argument("--stride", type=int, default=None)
    p_ply.add_argument("--big-endian", action="store_true")

    p_idx = sub.add_parser("index-hunt")
    p_idx.add_argument("file", type=Path)
    p_idx.add_argument("num_verts", type=int)
    p_idx.add_argument("--min-tris", type=int, default=50)
    p_idx.add_argument("--dtype", choices=["uint32", "int32"], default="uint32")
    p_idx.add_argument("--big-endian", action="store_true")
    p_idx.add_argument("--out", type=Path, default=None)
    p_idx.add_argument("--vert-file", type=Path, default=None)
    p_idx.add_argument("--vert-offset", type=lambda x: int(x, 0), default=None)
    p_idx.add_argument("--vert-dtype", choices=["float64", "float32"], default="float64")
    p_idx.add_argument("--vert-stride", type=int, default=None)

    a = p.parse_args()
    if a.cmd == "triage":
        triage(a.file)
    elif a.cmd == "batch-triage":
        batch_triage(a.input, a.report)
    elif a.cmd == "parse-dsf":
        parse_dsf(a.file)
    elif a.cmd == "parse-bdf":
        parse_bdf(a.file)
    elif a.cmd == "parse-arch":
        parse_arch(a.file, a.out)
    elif a.cmd == "strings":
        dump_strings(a.file, a.min)
    elif a.cmd == "diff":
        diff_files(a.file_a, a.file_b)
    elif a.cmd == "carve-zlib":
        carve_zlib(a.file, a.out, a.min_size)
    elif a.cmd == "hunt":
        hunt_coords(a.file, a.value, a.tol)
    elif a.cmd == "hunt-dir":
        hunt_dir(a.dir, a.value, a.tol, a.unaligned)
    elif a.cmd == "raw-to-ply":
        raw_to_ply(a.file, a.out, a.offset, a.dtype, a.count, a.stride, a.big_endian)
    elif a.cmd == "index-hunt":
        index_hunt(
            a.file, a.num_verts, a.min_tris, a.dtype, a.big_endian,
            a.out, a.vert_file, a.vert_offset, a.vert_dtype, a.vert_stride,
        )


if __name__ == "__main__":
    main()
