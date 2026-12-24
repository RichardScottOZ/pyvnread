#!/usr/bin/env python3
"""Fast directory triage summary for Maptek Vulcan files (.00t, .bmf, .isis, grids, .arch_d, .dg1)."""

from __future__ import annotations

import argparse
from pathlib import Path

from pyvnread import VULCAN_GRID_EXTS, is_vulcan_grid, read_00t, read_arch_d, read_bmf, read_dg1, read_grid, read_isis

TARGET_EXTS = {".00t", ".bmf", ".isis", ".arch_d", ".dg1"} | set(VULCAN_GRID_EXTS)


def triage_directory(target: Path) -> None:
    files = [target] if target.is_file() else sorted(f for f in target.rglob("*") if f.is_file() and f.suffix.lower() in TARGET_EXTS)
    print(f"Found {len(files)} Maptek Vulcan file(s) in {target}:\n")
    for fp in files:
        rel = fp.name if target.is_file() else str(fp.relative_to(target))
        ext = fp.suffix.lower()
        sz_kb = fp.stat().st_size / 1024.0
        try:
            if ext == ".00t":
                t = read_00t(fp)
                tag = "vulZ" if t.compressed else "raw"
                print(f"  [00t/{tag:4s}] {rel:52s} {sz_kb:9.1f} KB | V={t.n_vertices:5,d} T={t.n_triangles:5,d} props={len(t.properties):2d} rem={t.eof_remainder_bytes}B")
            elif ext == ".bmf":
                bm = read_bmf(fp)
                print(
                    f"  [bmf/{bm.format_kind:7s}] {rel:49s} {sz_kb:9.1f} KB | "
                    f"blocks={bm.n_blocks:9,d} vars={len(bm.variables):2d} schemas={len(bm.schemas)} rem={bm.eof_remainder_bytes}B"
                )
            elif ext == ".isis":
                db = read_isis(fp)
                tag = "vulZ" if db.compressed else "raw"
                role = "dgd" if db.is_design_db else db.db_type[:6]
                print(
                    f"  [isis/{tag:4s}] {rel:51s} {sz_kb:9.1f} KB | "
                    f"v{db.version} ({role}) tbls={len(db.tables):2d} rs={db.record_size:3d} recs={db.n_records:9,d} rem={db.eof_remainder_bytes}B"
                )
            elif ext == ".arch_d":
                af = read_arch_d(fp)
                print(f"  [arch_d  ] {rel:53s} {sz_kb:9.1f} KB | {af.format_version} layers={len(af.layers)} objs={len(af.objects):3d} pts={af.total_points:6,d}")
            elif ext == ".dg1":
                dg = read_dg1(fp)
                print(f"  [dg1     ] {rel:53s} {sz_kb:9.1f} KB | project={dg.project_name!r} design={dg.design_database!r}")
            elif ext in VULCAN_GRID_EXTS and is_vulcan_grid(fp):
                g = read_grid(fp)
                tag = "vulZ" if g.compressed else "raw"
                print(
                    f"  [grid/{tag:4s}] {rel:51s} {sz_kb:9.1f} KB | "
                    f"{g.nx}x{g.ny} ({g.dx:g}x{g.dy:g}) valid={g.n_valid:,d}/{g.n_nodes:,d} ctrl={g.n_control_nodes:4d} rem={g.eof_remainder_bytes}B"
                )
        except Exception as exc:
            print(f"  [ERROR   ] {rel:53s} {sz_kb:9.1f} KB | {type(exc).__name__}: {exc}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Triage Maptek Vulcan files in a directory.")
    parser.add_argument("target", type=Path, nargs="?", default=Path("vulcan_samples"))
    args = parser.parse_args()
    triage_directory(args.target)


if __name__ == "__main__":
    main()
