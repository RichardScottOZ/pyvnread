"""Integration tests against real public government Maptek Vulcan archives.

Skips cleanly when ``vulcan_samples/`` is not present (e.g. GitHub Actions CI).
Run ``python fetch_vulcan_samples.py`` to populate ``vulcan_samples/`` locally.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

import pytest

from pyvnread import extract_dgd_polylines, read_00t, read_arch_d, read_bmf, read_isis
from pyvnread.unseen import scan_path

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "vulcan_samples"

pytestmark = pytest.mark.skipif(
    not SAMPLES_DIR.exists(),
    reason="Public sample corpus not downloaded (run `python fetch_vulcan_samples.py`)",
)


def test_full_corpus_unseen_clean() -> None:
    trk = scan_path(SAMPLES_DIR)
    assert trk.files_scanned >= 50
    assert trk.total_events == 0, trk.format_report()
    assert trk.total_remainder_bytes == 0, trk.format_report()


def test_munda_tbms2_exact_csv_witness() -> None:
    bmf_path = SAMPLES_DIR / "bmf" / "wa_munda19__munda_260919.bmf"
    csv_path = SAMPLES_DIR / "witnesses" / "wa_munda19__munda_260919.csv"
    if not (bmf_path.exists() and csv_path.exists()):
        pytest.skip("Munda TBMS2.0 sample or CSV witness missing")

    bm = read_bmf(bmf_path)
    assert bm.format_kind == "TBMS2.0"
    assert bm.n_blocks == 430_364
    assert len(bm.variables) == 22
    assert math.isclose(bm.total_volume(), bm.expected_volume, rel_tol=1e-9)

    cx, cy, cz, dx, dy, dz = bm.read_geometry()
    ni = bm.read_variable("ni")
    den = bm.read_variable("den")
    lith = bm.read_variable("lith", decode_strings=True)
    weath = bm.read_variable("weath", decode_strings=True)
    ore = bm.read_variable("ore")

    # Verify every 50th block + first 200 blocks + all ore>0 sampled rows against ground-truth CSV
    checked = 0
    with csv_path.open("r", encoding="utf-8") as f:
        r = csv.reader(f)
        for _ in range(4):
            next(r)
        for idx, row in enumerate(r):
            if idx < 200 or idx % 50 == 0 or row[18] != "0":
                assert abs(float(row[0]) - cx[idx]) < 1e-4
                assert abs(float(row[1]) - cy[idx]) < 1e-4
                assert abs(float(row[2]) - cz[idx]) < 1e-4
                assert abs(float(row[3]) - dx[idx]) < 1e-4
                assert abs(float(row[4]) - dy[idx]) < 1e-4
                assert abs(float(row[5]) - dz[idx]) < 1e-4
                assert abs(float(row[7]) - float(ni[idx])) < 1e-4
                assert abs(float(row[15]) - float(den[idx])) < 1e-4
                assert row[17] == weath[idx]
                assert int(row[18]) == int(ore[idx])
                assert row[19] == lith[idx]
                checked += 1
    assert checked > 15_000


def test_rocklea_classic_bmf_vs_vulz_00t_witness() -> None:
    bmf_path = SAMPLES_DIR / "bmf" / "wa_rocklea12__RN_0512_ok.bmf"
    shell_path = SAMPLES_DIR / "00t" / "wa_rocklea12__RN_Shell.00t"
    if not (bmf_path.exists() and shell_path.exists()):
        pytest.skip("Rocklea Classic BMF or RN_Shell.00t missing")

    bm = read_bmf(bmf_path)
    shell = read_00t(shell_path)
    assert bm.format_kind == "classic"
    assert bm.n_blocks == 60_856
    assert shell.compressed is True
    assert shell.n_vertices == 16 and shell.n_triangles == 28

    cx, cy, _cz, dx, dy, _dz = bm.read_geometry()
    dom = bm.read_variable("domain")
    xs0 = [cx[i] - 0.5 * dx[i] for i in range(bm.n_blocks) if dom[i] == 500.0]
    xs1 = [cx[i] + 0.5 * dx[i] for i in range(bm.n_blocks) if dom[i] == 500.0]
    ys0 = [cy[i] - 0.5 * dy[i] for i in range(bm.n_blocks) if dom[i] == 500.0]
    ys1 = [cy[i] + 0.5 * dy[i] for i in range(bm.n_blocks) if dom[i] == 500.0]
    (sx0, sx1), (sy0, sy1), _ = shell.bounds

    assert abs(min(xs0) - sx0) < 5.5
    assert abs(max(xs1) - sx1) < 5.5
    assert abs(min(ys0) - sy0) < 5.5
    assert abs(max(ys1) - sy1) < 5.5


def test_rocklea_isis_all_7_tables_vs_csv_witnesses() -> None:
    isis_path = SAMPLES_DIR / "isis" / "wa_rocklea12__30122012.dhd2.isis"
    if not isis_path.exists():
        pytest.skip("Rocklea .dhd2.isis missing")

    db = read_isis(isis_path)
    assert db.version == "01.06"
    assert db.eof_remainder_bytes == 0
    counts = db.table_row_counts()
    expected_tables = ("COLLAR", "SURVEY", "ASSAY", "REC", "MAGSUS", "WTAB", "LITH")
    for tn in expected_tables:
        csv_path = SAMPLES_DIR / "witnesses" / f"wa_rocklea12__30122012_dhd2_{tn.lower()}.csv"
        if csv_path.exists():
            n_csv = sum(1 for _ in csv_path.open("r", encoding="utf-8")) - 1
            assert counts[tn] == n_csv, f"Row count mismatch for {tn}"

    collars = db.read_table("COLLAR", limit=1)
    assert collars[0]["BHID"] == "05RIRC001"
    assert math.isclose(collars[0]["EAST"], 548612.0)
    assert math.isclose(collars[0]["NORTH"], 7477460.0)


def test_dgd_isis_vulz_polylines_and_arch_d() -> None:
    dgd_path = SAMPLES_DIR / "isis" / "wa_a087055__rtpdmh.dgd.isis"
    if dgd_path.exists():
        db = read_isis(dgd_path)
        assert db.compressed is True
        assert db.is_design_db is True
        polys = extract_dgd_polylines(db, limit=100)
        assert len(polys) >= 50
        assert sum(len(p.points) for p in polys) > 1000

    gps = SAMPLES_DIR / "arch_d" / "vic_el4020__gps_fence.arch_d"
    if gps.exists():
        af = read_arch_d(gps)
        assert af.total_points == 26
        assert any("GATE" in obj.point_names for obj in af.objects)
