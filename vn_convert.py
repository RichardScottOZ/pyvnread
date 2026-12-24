#!/usr/bin/env python3
"""Open-format CLI converter for Maptek Vulcan files (.00t, .bmf, .isis, .arch_d, grid surfaces).

Supported conversions:
  .00t   -> .obj, .vtp, .geoh5
  .bmf   -> .csv, .parquet, .vtu (true 3D hexahedral sub-block voxels), .geoh5
  .isis  -> .csv, .parquet (per table via --table), or .vtp / .geoh5 (for .dgd.isis 3D design polylines)
  .arch_d -> .csv, .parquet, .vtp, .geoh5
  .srg/.sfg/.tkg/.tpg/.00g (and quality .*g grids) -> .asc, .csv, .parquet, .obj, .vts, .vti, .geoh5
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from pyvnread import (
    VULCAN_GRID_EXTS,
    extract_dgd_polylines,
    is_vulcan_grid,
    read_00t,
    read_arch_d,
    read_bmf,
    read_grid,
    read_isis,
)


def _export_00t(src: Path, dst: Path) -> None:
    tri = read_00t(src)
    ext = dst.suffix.lower()
    dst.parent.mkdir(parents=True, exist_ok=True)

    if ext == ".obj":
        with dst.open("w", encoding="utf-8") as f:
            f.write(f"# Exported by pyvnread from {src.name}\n")
            for x, y, z in tri.vertices:
                f.write(f"v {x:.6f} {y:.6f} {z:.6f}\n")
            for a, b, c in tri.triangles:
                f.write(f"f {a + 1} {b + 1} {c + 1}\n")
        print(f"Wrote {dst} ({tri.n_vertices:,} verts, {tri.n_triangles:,} tris)")
        return

    if ext == ".vtp":
        import numpy as np
        import pyvista as pv

        pts = np.asarray(tri.vertices, dtype=np.float64)
        faces = np.empty((tri.n_triangles, 4), dtype=np.int64)
        faces[:, 0] = 3
        faces[:, 1:] = np.asarray(tri.triangles, dtype=np.int64)
        mesh = pv.PolyData(pts, faces.ravel())
        mesh.save(str(dst))
        print(f"Wrote {dst} ({tri.n_vertices:,} verts, {tri.n_triangles:,} tris)")
        return

    if ext == ".geoh5":
        import numpy as np
        from geoh5py.objects import Surface
        from geoh5py.workspace import Workspace

        with Workspace.create(str(dst)) as ws:
            Surface.create(
                ws,
                name=src.stem,
                vertices=np.asarray(tri.vertices, dtype=np.float64),
                cells=np.asarray(tri.triangles, dtype=np.uint32),
            )
        print(f"Wrote {dst} ({tri.n_vertices:,} verts, {tri.n_triangles:,} tris)")
        return

    raise ValueError(f"Unsupported .00t export extension: {ext} (use .obj, .vtp, .geoh5)")


def _export_bmf(src: Path, dst: Path, vars_filter: list[str] | None = None, max_blocks: int | None = None) -> None:
    bm = read_bmf(src)
    ext = dst.suffix.lower()
    dst.parent.mkdir(parents=True, exist_ok=True)
    names = vars_filter if vars_filter else bm.variable_names
    cx, cy, cz, dx, dy, dz = bm.read_geometry()
    n = min(bm.n_blocks, max_blocks) if max_blocks else bm.n_blocks

    if ext == ".csv":
        cols = {vn: bm.read_variable(vn, decode_strings=True) for vn in names}
        with dst.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["x", "y", "z", "dx", "dy", "dz", "volume", *names])
            for i in range(n):
                w.writerow([cx[i], cy[i], cz[i], dx[i], dy[i], dz[i], dx[i] * dy[i] * dz[i], *(cols[vn][i] for vn in names)])
        print(f"Wrote {dst} ({n:,} blocks, {len(names)} vars)")
        return

    if ext == ".parquet":
        import numpy as np
        import pyarrow as pa
        import pyarrow.parquet as pq

        data: dict[str, object] = {
            "x": np.asarray(cx[:n], dtype=np.float64),
            "y": np.asarray(cy[:n], dtype=np.float64),
            "z": np.asarray(cz[:n], dtype=np.float64),
            "dx": np.asarray(dx[:n], dtype=np.float64),
            "dy": np.asarray(dy[:n], dtype=np.float64),
            "dz": np.asarray(dz[:n], dtype=np.float64),
        }
        data["volume"] = data["dx"] * data["dy"] * data["dz"]
        for vn in names:
            col = bm.read_variable(vn, decode_strings=True)
            data[vn] = col[:n] if isinstance(col, list) else np.asarray(col[:n])
        pq.write_table(pa.table(data), str(dst))
        print(f"Wrote {dst} ({n:,} blocks, {len(names)} vars)")
        return

    if ext == ".vtu":
        import numpy as np
        import pyvista as pv

        cxa = np.asarray(cx[:n], dtype=np.float64)
        cya = np.asarray(cy[:n], dtype=np.float64)
        cza = np.asarray(cz[:n], dtype=np.float64)
        hdx = 0.5 * np.asarray(dx[:n], dtype=np.float64)
        hdy = 0.5 * np.asarray(dy[:n], dtype=np.float64)
        hdz = 0.5 * np.asarray(dz[:n], dtype=np.float64)

        # Build 8 hexahedron corners per block (VTK_HEXAHEDRON = 12)
        offsets_x = np.array([-1, 1, 1, -1, -1, 1, 1, -1], dtype=np.float64)
        offsets_y = np.array([-1, -1, 1, 1, -1, -1, 1, 1], dtype=np.float64)
        offsets_z = np.array([-1, -1, -1, -1, 1, 1, 1, 1], dtype=np.float64)
        pts = np.empty((n * 8, 3), dtype=np.float64)
        pts[:, 0] = (cxa[:, None] + hdx[:, None] * offsets_x[None, :]).ravel()
        pts[:, 1] = (cya[:, None] + hdy[:, None] * offsets_y[None, :]).ravel()
        pts[:, 2] = (cza[:, None] + hdz[:, None] * offsets_z[None, :]).ravel()

        cells = np.empty((n, 9), dtype=np.int64)
        cells[:, 0] = 8
        cells[:, 1:] = np.arange(n * 8, dtype=np.int64).reshape(n, 8)
        celltypes = np.full(n, 12, dtype=np.uint8)
        grid = pv.UnstructuredGrid(cells.ravel(), celltypes, pts)
        for vn in names:
            col = bm.read_variable(vn, decode_strings=False)
            grid.cell_data[vn] = np.asarray(col[:n])
        grid.save(str(dst))
        print(f"Wrote {dst} ({n:,} hexahedral blocks, {len(names)} vars)")
        return

    if ext == ".geoh5":
        import numpy as np
        from geoh5py.objects import Points
        from geoh5py.workspace import Workspace

        verts = np.column_stack([np.asarray(cx[:n]), np.asarray(cy[:n]), np.asarray(cz[:n])])
        with Workspace.create(str(dst)) as ws:
            obj = Points.create(ws, name=src.stem, vertices=verts)
            for vn in names:
                col = bm.read_variable(vn, decode_strings=False)
                arr = np.asarray(col[:n])
                if np.issubdtype(arr.dtype, np.number):
                    obj.add_data({vn: {"values": arr.astype(np.float32)}})
        print(f"Wrote {dst} ({n:,} block centroids, {len(names)} vars)")
        return

    raise ValueError(f"Unsupported .bmf export extension: {ext} (use .csv, .parquet, .vtu, .geoh5)")


def _export_polylines_vtp_geoh5(polylines: list[tuple[str, list[tuple[float, float, float]]]], dst: Path, stem: str) -> None:
    ext = dst.suffix.lower()
    if ext == ".vtp":
        import numpy as np
        import pyvista as pv

        all_pts: list[tuple[float, float, float]] = []
        lines: list[int] = []
        for _name, pts in polylines:
            if len(pts) < 2:
                continue
            base = len(all_pts)
            all_pts.extend(pts)
            lines.append(len(pts))
            lines.extend(range(base, base + len(pts)))
        poly = pv.PolyData(np.asarray(all_pts, dtype=np.float64), lines=np.asarray(lines, dtype=np.int64))
        poly.save(str(dst))
        print(f"Wrote {dst} ({len(polylines):,} polylines, {len(all_pts):,} vertices)")
        return

    if ext == ".geoh5":
        import numpy as np
        from geoh5py.objects import Curve
        from geoh5py.workspace import Workspace

        all_pts = []
        cells: list[tuple[int, int]] = []
        for _name, pts in polylines:
            if len(pts) < 2:
                continue
            base = len(all_pts)
            all_pts.extend(pts)
            for k in range(len(pts) - 1):
                cells.append((base + k, base + k + 1))
        with Workspace.create(str(dst)) as ws:
            Curve.create(
                ws,
                name=stem,
                vertices=np.asarray(all_pts, dtype=np.float64),
                cells=np.asarray(cells, dtype=np.uint32),
            )
        print(f"Wrote {dst} ({len(polylines):,} polylines, {len(all_pts):,} vertices)")
        return

    raise ValueError(f"Unsupported polyline export extension: {ext}")


def _export_isis(src: Path, dst: Path, table: str | None = None, layer: str | None = None, limit: int | None = None) -> None:
    db = read_isis(src)
    ext = dst.suffix.lower()
    dst.parent.mkdir(parents=True, exist_ok=True)

    if ext in (".vtp", ".geoh5") and db.is_design_db:
        polys = extract_dgd_polylines(db, layer_filter=layer, limit=limit)
        items = [(f"{p.layer}:{p.name}", [(x, y, z) for _, x, y, z, _ in p.points]) for p in polys]
        _export_polylines_vtp_geoh5(items, dst, src.stem)
        return

    tname = table if table is not None else db.table_names[0]
    rows = db.read_table(tname, include_key=True, limit=limit)
    if not rows:
        print(f"Table {tname!r} has 0 rows; nothing written.")
        return

    fieldnames = list(rows[0].keys())
    if ext == ".csv":
        with dst.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(rows)
        print(f"Wrote {dst} (table={tname!r}, {len(rows):,} rows)")
        return

    if ext == ".parquet":
        import pyarrow as pa
        import pyarrow.parquet as pq

        col_dict = {fn: [r.get(fn) for r in rows] for fn in fieldnames}
        pq.write_table(pa.table(col_dict), str(dst))
        print(f"Wrote {dst} (table={tname!r}, {len(rows):,} rows)")
        return

    raise ValueError(f"Unsupported .isis export extension: {ext} (use .csv, .parquet, or .vtp/.geoh5 for .dgd.isis)")


def _export_arch_d(src: Path, dst: Path) -> None:
    af = read_arch_d(src)
    ext = dst.suffix.lower()
    dst.parent.mkdir(parents=True, exist_ok=True)

    if ext in (".vtp", ".geoh5"):
        items = [(f"{o.layer}:{o.name}", [(x, y, z) for _, x, y, z, _ in o.points]) for o in af.objects]
        _export_polylines_vtp_geoh5(items, dst, src.stem)
        return

    rows = []
    for oid, obj in enumerate(af.objects, 1):
        for idx, (pen, x, y, z, w) in enumerate(obj.points):
            pname = obj.point_names[idx] if idx < len(obj.point_names) else ""
            rows.append(
                {
                    "object_id": oid,
                    "layer": obj.layer,
                    "name": obj.name,
                    "group": obj.group,
                    "pen": pen,
                    "x": x,
                    "y": y,
                    "z": z,
                    "w": w,
                    "point_name": pname,
                }
            )
    if ext == ".csv":
        with dst.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["x", "y", "z"])
            w.writeheader()
            w.writerows(rows)
        print(f"Wrote {dst} ({len(af.objects):,} objects, {len(rows):,} points)")
        return

    if ext == ".parquet":
        import pyarrow as pa
        import pyarrow.parquet as pq

        if rows:
            col_dict = {k: [r[k] for r in rows] for k in rows[0]}
            pq.write_table(pa.table(col_dict), str(dst))
        print(f"Wrote {dst} ({len(af.objects):,} objects, {len(rows):,} points)")
        return

    raise ValueError(f"Unsupported .arch_d export extension: {ext} (use .csv, .parquet, .vtp, .geoh5)")


def _export_grid(src: Path, dst: Path, *, include_masked: bool = False) -> None:
    g = read_grid(src)
    ext = dst.suffix.lower()
    dst.parent.mkdir(parents=True, exist_ok=True)

    if ext == ".asc":
        g.to_ascii_grid(dst)
        print(f"Wrote {dst} ({g.nx}x{g.ny}, {g.n_valid:,} valid nodes)")
        return

    if ext == ".csv":
        with dst.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["x", "y", "z", "flag"])
            nx, ny = g.nx, g.ny
            vals, flgs = g.values, g.flags
            written = 0
            for iy in range(ny):
                y = g.y_min + iy * g.dy
                base = iy * nx
                for ix in range(nx):
                    fl = flgs[base + ix]
                    if not include_masked and fl == 0:
                        continue
                    w.writerow([g.x_min + ix * g.dx, y, vals[base + ix], fl])
                    written += 1
        print(f"Wrote {dst} ({written:,} grid nodes)")
        return

    if ext == ".parquet":
        import numpy as np
        import pyarrow as pa
        import pyarrow.parquet as pq

        xs = g.x_min + np.arange(g.nx, dtype=np.float64) * g.dx
        ys = g.y_min + np.arange(g.ny, dtype=np.float64) * g.dy
        xx, yy = np.meshgrid(xs, ys)
        z = g.to_numpy(masked_as_nan=False)
        fl = g.flags_numpy()
        mask = np.ones_like(fl, dtype=bool) if include_masked else (fl != 0)
        pq.write_table(
            pa.table(
                {
                    "x": xx[mask],
                    "y": yy[mask],
                    "z": z[mask],
                    "flag": fl[mask],
                }
            ),
            str(dst),
        )
        print(f"Wrote {dst} ({int(mask.sum()):,} grid nodes)")
        return

    if ext == ".obj":
        # Emit active grid nodes and triangulate quads where all 4 corners are active
        nx, ny = g.nx, g.ny
        vals, flgs = g.values, g.flags
        vidx = [-1] * (nx * ny)
        vcount = 0
        with dst.open("w", encoding="utf-8") as f:
            f.write(f"# Exported by pyvnread from {src.name} ({nx}x{ny})\n")
            for iy in range(ny):
                y = g.y_min + iy * g.dy
                base = iy * nx
                for ix in range(nx):
                    k = base + ix
                    if flgs[k] != 0:
                        vcount += 1
                        vidx[k] = vcount
                        f.write(f"v {g.x_min + ix * g.dx:.6f} {y:.6f} {vals[k]:.6f}\n")
            tcount = 0
            for iy in range(ny - 1):
                row0 = iy * nx
                row1 = (iy + 1) * nx
                for ix in range(nx - 1):
                    v00 = vidx[row0 + ix]
                    v10 = vidx[row0 + ix + 1]
                    v01 = vidx[row1 + ix]
                    v11 = vidx[row1 + ix + 1]
                    if v00 > 0 and v10 > 0 and v01 > 0 and v11 > 0:
                        f.write(f"f {v00} {v10} {v11}\n")
                        f.write(f"f {v00} {v11} {v01}\n")
                        tcount += 2
        print(f"Wrote {dst} ({vcount:,} verts, {tcount:,} tris)")
        return

    if ext == ".vti":
        import numpy as np
        import pyvista as pv

        z = g.to_numpy(masked_as_nan=True)
        img = pv.ImageData(dimensions=(g.nx, g.ny, 1), spacing=(g.dx, g.dy, 1.0), origin=(g.x_min, g.y_min, 0.0))
        img.point_data["value"] = np.asarray(z, dtype=np.float32).ravel(order="C")
        img.point_data["flag"] = np.asarray(g.flags_numpy(), dtype=np.int32).ravel(order="C")
        img.save(str(dst))
        print(f"Wrote {dst} ({g.nx}x{g.ny} VTK ImageData)")
        return

    if ext == ".vts":
        import numpy as np
        import pyvista as pv

        xs = g.x_min + np.arange(g.nx, dtype=np.float64) * g.dx
        ys = g.y_min + np.arange(g.ny, dtype=np.float64) * g.dy
        xx, yy = np.meshgrid(xs, ys)
        zz = g.to_numpy(masked_as_nan=True).astype(np.float64)
        sgrid = pv.StructuredGrid(xx, yy, zz)
        sgrid.point_data["value"] = zz.ravel(order="F")
        sgrid.point_data["flag"] = g.flags_numpy().ravel(order="F")
        sgrid.save(str(dst))
        print(f"Wrote {dst} ({g.nx}x{g.ny} VTK StructuredGrid)")
        return

    if ext == ".geoh5":
        import numpy as np
        from geoh5py.objects import Grid2D
        from geoh5py.workspace import Workspace

        z = g.to_numpy(masked_as_nan=True)
        with Workspace.create(str(dst)) as ws:
            obj = Grid2D.create(
                ws,
                name=src.stem,
                origin=np.array([g.x_min - 0.5 * g.dx, g.y_min - 0.5 * g.dy, 0.0], dtype=np.float64),
                u_cell_size=float(g.dx),
                v_cell_size=float(g.dy),
                u_count=g.nx,
                v_count=g.ny,
            )
            obj.add_data({src.suffix.lstrip(".") or "value": {"values": np.asarray(z, dtype=np.float32).ravel(order="C")}})
        print(f"Wrote {dst} ({g.nx}x{g.ny} GeoH5 Grid2D)")
        return

    raise ValueError(f"Unsupported grid export extension: {ext} (use .asc, .csv, .parquet, .obj, .vti, .vts, .geoh5)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Convert Maptek Vulcan files to open formats (read-only).")
    parser.add_argument("input", type=Path, help="Input Vulcan file (.00t, .bmf, .isis, .arch_d, .srg/.sfg/.tkg/.tpg/...)")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output file path (.obj, .asc, .csv, .parquet, .vtp, .vtu, .vti, .vts, .geoh5)")
    parser.add_argument("--vars", nargs="+", default=None, help="Subset of .bmf variables to export")
    parser.add_argument("--table", default=None, help="Table name to export from .isis (default: first table)")
    parser.add_argument("--layer", default=None, help="Layer filter for .dgd.isis polyline export")
    parser.add_argument("--limit", type=int, default=None, help="Optional row/block/polyline limit")
    parser.add_argument("--include-masked", action="store_true", help="Include flag==0 masked nodes when exporting grids to CSV/Parquet")
    args = parser.parse_args(argv)

    ext = args.input.suffix.lower()
    if ext == ".00t":
        _export_00t(args.input, args.output)
    elif ext == ".bmf":
        _export_bmf(args.input, args.output, vars_filter=args.vars, max_blocks=args.limit)
    elif ext == ".isis":
        _export_isis(args.input, args.output, table=args.table, layer=args.layer, limit=args.limit)
    elif ext == ".arch_d":
        _export_arch_d(args.input, args.output)
    elif ext in VULCAN_GRID_EXTS or is_vulcan_grid(args.input):
        _export_grid(args.input, args.output, include_masked=args.include_masked)
    else:
        print(f"Unsupported input format: {ext}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
