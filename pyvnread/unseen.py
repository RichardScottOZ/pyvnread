"""Privacy-safe structural scanner CLI for Maptek Vulcan files.

Usage:
    python -m pyvnread.unseen <file_or_directory>

Never prints filenames, paths, model names, variable names, table names,
coordinates, grades, or string contents. Output is safe to paste into issues.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ._tracker import UnseenTracker
from .ascii_formats import read_arch_d, read_dg1
from .block_model import read_bmf
from .grid import VULCAN_GRID_EXTS, is_vulcan_grid, read_grid
from .isis import read_isis
from .triangulation import read_00t

SUPPORTED_EXTS = {".00t", ".bmf", ".isis", ".arch_d", ".dg1"} | set(VULCAN_GRID_EXTS)


def scan_path(target: str | Path, tracker: UnseenTracker | None = None) -> UnseenTracker:
    """Scan a file or recursively scan a directory of Vulcan files."""
    trk = tracker if tracker is not None else UnseenTracker()
    p = Path(target)
    files = [p] if p.is_file() else sorted(f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in SUPPORTED_EXTS)

    for fp in files:
        ext = fp.suffix.lower()
        try:
            if ext == ".00t":
                read_00t(fp, tracker=trk)
            elif ext == ".bmf":
                bm = read_bmf(fp, tracker=trk)
                # Touch geometry & variable metadata without retaining full arrays
                _ = bm.read_geometry()
            elif ext == ".isis":
                db = read_isis(fp, tracker=trk)
                _ = db.table_row_counts()
            elif ext == ".arch_d":
                read_arch_d(fp, tracker=trk)
            elif ext == ".dg1":
                read_dg1(fp, tracker=trk)
            elif ext in VULCAN_GRID_EXTS and is_vulcan_grid(fp):
                read_grid(fp, tracker=trk)
        except Exception as exc:
            trk.record("parse_error", f"{ext}:{type(exc).__name__}")

    return trk


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m pyvnread.unseen",
        description="Privacy-safe structural anomaly scanner for Maptek Vulcan files.",
    )
    parser.add_argument("target", type=Path, help="Vulcan file or directory to scan")
    args = parser.parse_args(argv)

    if not args.target.exists():
        print("Error: target path does not exist.", file=sys.stderr)
        return 2

    trk = scan_path(args.target)
    print(trk.format_report())
    return 0 if (trk.total_events == 0 and trk.total_remainder_bytes == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
