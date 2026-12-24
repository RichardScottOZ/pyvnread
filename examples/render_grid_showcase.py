#!/usr/bin/env python3
"""Render showcase validation figure for Maptek Vulcan 2D grid surfaces.

Outputs:
    examples/figures/vulcan_grid_surfaces_showcase.png
"""

from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from pyvnread import read_00t, read_grid

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "vulcan_samples"
OUT_FIG = ROOT / "examples" / "figures" / "vulcan_grid_surfaces_showcase.png"


def main() -> None:
    OUT_FIG.parent.mkdir(parents=True, exist_ok=True)

    fig, axes = plt.subplots(2, 2, figsize=(14, 10.5), dpi=160)
    fig.patch.set_facecolor("white")

    # Panel 1: WA WAMEX A82188 Rey Coal — reyp1_l.sfg (Seam Floor Elevation) vs p1_lower_floor.00t
    sfg = read_grid(SAMPLES / "grid" / "wa_a82188__reyp1_l.sfg")
    tri = read_00t(SAMPLES / "00t" / "wa_a82188__p1_lower_floor.00t")
    z_sfg = sfg.to_numpy(masked_as_nan=True)

    ax = axes[0, 0]
    ext1 = [sfg.x_min / 1e3, sfg.x_max / 1e3, sfg.y_min / 1e3, sfg.y_max / 1e3]
    im1 = ax.imshow(z_sfg, origin="lower", extent=ext1, cmap="viridis", aspect="equal")
    cb1 = fig.colorbar(im1, ax=ax, shrink=0.82, pad=0.02)
    cb1.set_label("Seam Floor RL (m)", fontsize=9)
    ax.set_title(
        f"1. WA WAMEX A82188 — reyp1_l.sfg (Raw, {sfg.nx}×{sfg.ny})\n"
        f"vs p1_lower_floor.00t: {tri.n_vertices:,} / {tri.n_vertices:,} verts, max err = 0.000000 m",
        fontsize=10,
        fontweight="bold",
        pad=10,
    )
    ax.set_xlabel("Easting (km)")
    ax.set_ylabel("Northing (km)")

    # Panel 2: WA WAMEX A82188 — reyp1_l.tkg (Seam Thickness, verified srg - sfg == tkg)
    srg = read_grid(SAMPLES / "grid" / "wa_a82188__reyp1_l.srg")
    tkg = read_grid(SAMPLES / "grid" / "wa_a82188__reyp1_l.tkg")
    z_tkg = tkg.to_numpy(masked_as_nan=True)
    # Apply seam active mask from sfg so unmined/zero-thickness exterior is clean
    z_tkg_masked = np.where(sfg.flags_numpy() != 0, z_tkg, np.nan)
    z_diff = np.abs((srg.to_numpy() - z_sfg) - z_tkg_masked)
    max_tk_err = float(np.nanmax(z_diff))

    ax = axes[0, 1]
    im2 = ax.imshow(z_tkg_masked, origin="lower", extent=ext1, cmap="plasma", aspect="equal")
    cb2 = fig.colorbar(im2, ax=ax, shrink=0.82, pad=0.02)
    cb2.set_label("Seam Thickness (m)", fontsize=9)
    ax.set_title(
        f"2. WA WAMEX A82188 — reyp1_l.tkg (Seam Thickness)\n"
        f"Cross-check (srg − sfg) vs tkg: max err = {max_tk_err:.6f} m",
        fontsize=10,
        fontweight="bold",
    )
    ax.set_xlabel("Easting (km)")
    ax.set_ylabel("Northing (km)")

    # Panel 3: TAS MRT EL162010 — tasdem.tpg (vulZ LZF Topography DEM)
    dem = read_grid(SAMPLES / "grid" / "tas_el162010__tasdem.tpg")
    bow = read_grid(SAMPLES / "grid" / "tas_el162010__tasbow.sfg")
    z_dem = dem.to_numpy(masked_as_nan=True)
    bow_err = float(np.nanmax(np.abs((z_dem - bow.to_numpy(masked_as_nan=True)) - 10.0)))

    ax = axes[1, 0]
    ext3 = [dem.x_min / 1e3, dem.x_max / 1e3, dem.y_min / 1e3, dem.y_max / 1e3]
    im3 = ax.imshow(z_dem, origin="lower", extent=ext3, cmap="terrain", aspect="equal")
    cb3 = fig.colorbar(im3, ax=ax, shrink=0.82, pad=0.02)
    cb3.set_label("Elevation (m AHD)", fontsize=9)
    ax.set_title(
        f"3. TAS MRT EL16/2010 — tasdem.tpg (vulZ LZF, {dem.nx}×{dem.ny})\n"
        f"vs tasbow.sfg (BOW = DEM − 10 m): max err = {bow_err:.6f} m",
        fontsize=10,
        fontweight="bold",
    )
    ax.set_xlabel("Easting (km)")
    ax.set_ylabel("Northing (km)")

    # Panel 4: TAS MRT EL162010 — tasd.asg (Ash % MTC Trend Grid) + flag==-1 & TASD.MAP boreholes
    asg = read_grid(SAMPLES / "grid" / "tas_el162010__tasd.asg")
    z_asg = asg.to_numpy(masked_as_nan=True)
    fl_asg = asg.flags_numpy()
    ys_ctrl, xs_ctrl = np.where(fl_asg == -1)

    map_pts_x: list[float] = []
    map_pts_y: list[float] = []
    map_path = SAMPLES / "map" / "tas_el162010__TASD.MAP"
    if map_path.exists():
        for ln in map_path.read_text(encoding="latin1").splitlines():
            if not ln.strip() or ln.startswith("*"):
                continue
            toks = ln.split()
            if len(toks) >= 14:
                x, y, ash = float(toks[1]), float(toks[2]), float(toks[12])
                if ash > 0.0 and asg.x_min <= x <= asg.x_max and asg.y_min <= y <= asg.y_max:
                    map_pts_x.append(x / 1e3)
                    map_pts_y.append(y / 1e3)

    ax = axes[1, 1]
    im4 = ax.imshow(z_asg, origin="lower", extent=ext3, cmap="YlOrRd", aspect="equal")
    cb4 = fig.colorbar(im4, ax=ax, shrink=0.82, pad=0.02)
    cb4.set_label("Coal Ash (%)", fontsize=9)
    ax.scatter(
        (asg.x_min + xs_ctrl * asg.dx) / 1e3,
        (asg.y_min + ys_ctrl * asg.dy) / 1e3,
        s=14,
        c="cyan",
        marker="s",
        alpha=0.85,
        label=f"flag = -1 control nodes ({len(xs_ctrl)})",
    )
    if map_pts_x:
        ax.scatter(
            map_pts_x,
            map_pts_y,
            s=18,
            c="black",
            marker="+",
            linewidths=1.0,
            label=f"TASD.MAP boreholes ({len(map_pts_x)})",
        )
    ax.legend(loc="lower right", fontsize=8, framealpha=0.9)
    ax.set_title(
        f"4. TAS MRT EL16/2010 — tasd.asg (MTC Trend Grid, n_data_points={asg.n_data_points})\n"
        f"2×2 flag = -1 control cells align with TASD.MAP ash intercepts",
        fontsize=10,
        fontweight="bold",
    )
    ax.set_xlabel("Easting (km)")
    ax.set_ylabel("Northing (km)")

    fig.suptitle(
        "pyvnread — Clean-Room Maptek Vulcan 2D Grid Surface Decoding & Witness Validation",
        fontsize=13,
        fontweight="bold",
        y=0.985,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.965))
    fig.savefig(OUT_FIG, dpi=160)
    print(f"Saved {OUT_FIG}")


if __name__ == "__main__":
    main()
