# pyvnread — Clean-Room Maptek Vulcan Format Readers

> [!IMPORTANT]
> **Clean-Room & Non-Affiliation Notice**
>
> `pyvnread` is an independent, **clean-room**, **read-only** open-source Python project for reading legacy and modern **Maptek Vulcan** geological & mine-planning data files (`.00t`, `.bmf`, `.isis`, `.dgd.isis`, `.srg`/`.sfg`/`.tkg`/`.tpg`/`.00g` & quality `.*g` 2D grid surfaces, `.arch_d`, `.dg1`, and `vulZ` containers) archived in public government mineral-exploration repositories.
>
> - **Not affiliated with or endorsed by Maptek.** "Maptek" and "Vulcan" are trademarks of Maptek Pty Ltd or its subsidiaries.
> - **Zero proprietary software or code used.** All format documentation and parsing logic were derived strictly by inspecting publicly archived statutory government exploration filings (Western Australia DMIRS WAMEX, Geological Survey of Victoria GSV, Geological Survey of Queensland GSQ, Mineral Resources Tasmania MRT) — with no Maptek Vulcan installation, SDK, binaries, or decompilation.
> - **Strictly read-only.** This repository reads public geological data and exports it to open scientific formats (`.obj`, `.asc`, `.csv`, `.parquet`, `.vtp`, `.vtu`, `.vti`, `.vts`, `.geoh5`); it does not write, create, or modify proprietary Vulcan files.
> - **No warranties / archival & interoperability use only.** Provided under the MIT License as-is for data preservation, geoscientific research, and open-data interoperability.

---

## Visual Showcase (Rendered Directly From Public Government Archives — Zero Vulcan Software)

### 1. Extended `TBMS2.0` Block Model ↔ Exact CSV & DXF Witness (WA WAMEX Munda 2019)
Decoded directly from `munda_260919.bmf` (Extended `TBMS2.0`, **430,364** sub-blocked voxels, 22 variables including `float`, `int`, and `namedshort` string tables) overlaid with `ore_shoot.dxf`. Verified block-by-block against the companion 101 MB `munda_260919.csv` export: **430,364 / 430,364 rows matched, 0 mismatches, `0.0 m` geometry error, `100.0000%` exact volume conservation (`189,475,000.0 m³`)**.

![Munda 2019 TBMS2.0 block model and cross-section witness](examples/figures/munda_tbms2_bmf_showcase.png)

### 2. Multi-Format Co-Registration: Classic `.bmf` + `vulZ` LZF `.00t` + `.dhd2.isis` (WA WAMEX Rocklea 2012)
Three distinct Maptek Vulcan binary formats from the same deposit co-registered directly in 3D:
- **Classic fixed-record `.bmf`**: `RN_0512_ok.bmf` (60,856 blocks, 55 variables, 3 sub-blocking schemas, 0 overlapping voxels).
- **`vulZ` v2 LZF-compressed `.00t` wireframes**: `RN_Shell.00t`, `RN_CLAY_02.00t`, `RN_CLAY_03.00t` (`domain == 500` block extent aligns to `RN_Shell.00t` within `< 5 m` across a 1,040 m deposit).
- **`ISIS_DSN:01.06` drillhole database**: `30122012.dhd2.isis` — **7 / 7 tables (`35,306` rows: `COLLAR`, `SURVEY`, `ASSAY`, `REC`, `MAGSUS`, `WTAB`, `LITH`) match all 7 companion CSV witnesses 100% row-for-row with `0 B` EOF remainder**.

![Rocklea Classic BMF, vulZ 00t wireframes, and ISIS drillholes](examples/figures/rocklea_classic_bmf_vulz_00t_isis.png)

### 3. Uncompressed `.00t` Solids, `vulZ` `.dgd.isis` 3D Design Database & 2.58M-Block Volume Validation
- **Left:** VIC GSV EL4020 Dunolly uncompressed `.00t` solids (`MUR_A.00t`, `MUR_B.00t`, `MUR_C.00t`).
- **Center:** WA WAMEX A087055 `rtpdmh.dgd.isis` (`vulZ` v1 zlib-compressed Design Database) — **20 layers, 1,578 3D strings** reconstructed directly from `SEGHED` / `POLHED` / `CRDDAT`.
- **Right:** Volume conservation across **all 6 public `.bmf` models (`2,583,157` blocks total)** with **`0 B` EOF remainder** across the entire **53-file** multi-state test corpus.

![Vulcan validation summary across 00t, dgd.isis, and 2.58M BMF blocks](examples/figures/vulcan_validation_summary.png)

### 4. 2D Stratigraphic, Topographic & Coal-Quality Grid Surfaces (`.srg`, `.sfg`, `.tkg`, `.tpg`, `.00g`, `.*g`)
Decoded across **28 real public grid files** (25 raw + 3 `vulZ` LZF across WA WAMEX A82188, WA WAMEX A85581, and TAS MRT EL16/2010 — **0 B remainder on 28/28**):
- **WA WAMEX A82188 `reyp1_l.sfg` ↔ `p1_lower_floor.00t`:** **`247,075 / 247,075`** active grid nodes match the paired `.00t` triangulation vertices with **`0.000000 m`** max error; **`reyp1_l.srg − reyp1_l.sfg == reyp1_l.tkg`** to `0.000000 m`.
- **TAS MRT EL16/2010 (`vulZ` LZF + MTC trend grids):** `tasdem.tpg − tasbow.sfg == 10.000000 m` across all 172,073 active nodes; `tasd.asg` `n_data_points = 38` and 2×2 `flag = -1` data-constrained cells align directly with `TASD.MAP` borehole ash intercepts.

![Vulcan 2D grid surfaces validation showcase](examples/figures/vulcan_grid_surfaces_showcase.png)

---

## Supported Formats & Verification Status

| Extension / Container | Format Description | Status | Verified Public Corpus | Open Export Targets |
| :--- | :--- | :--- | :--- | :--- |
| **`vulZ` (v1 & v2)** | Transparent 4-level 256-way radix-tree compressed container (`codec=2` zlib, `codec=4` pure-Python LZF) | **Supported** | 11 files (6 `.00t` LZF + 3 grid LZF + 2 `.dgd.isis` zlib) | Transparently unwrapped |
| **`.00t` (raw & `vulZ`)** | Vulcan 3D triangulation (big-endian `>3d` vertices, 1-based triangles, little-endian typed property dictionary footer) | **Supported (0 B tail)** | 29 files (23 raw + 6 `vulZ` LZF, VIC + WA) | `.obj`, `.vtp`, `.geoh5` |
| **`.srg` / `.sfg` / `.tkg` / `.tpg` / `.00g` (and `.*g`, raw & `vulZ`)** | Vulcan 2D regular grid surfaces (88 B big-endian header, South-to-North row-major `>fi` float32 values + active/control/masked flags `1 / -1 / 0`) | **Supported (0 B tail)** | 28 files (25 raw + 3 `vulZ` LZF, WA + TAS; 247,075-vert `.00t` witness `0.000000 m` err) | `.asc`, `.csv`, `.parquet`, `.obj`, `.vti`, `.vts`, `.geoh5` |
| **`.bmf` (`TBMS2.0`)** | Extended Vulcan block model (2056 B page-tree VFS, JSON-like metadata, sparse columnar radix trees, `namedshort`/`namedint` translation tables, 3D orientation) | **Supported (0 B tail)** | 4 models (**2,256,463 blocks**; Munda 430,364 rows 100% CSV-verified) | `.csv`, `.parquet`, `.vtu`, `.geoh5` |
| **`.bmf` (Classic)** | Legacy fixed-record Vulcan block model (`0x118` header, multi-schema voxel sub-blocking, 4×4 transform matrix, big-endian variables) | **Supported (0 B tail)** | 2 models (**326,694 blocks**, 55 vars, Rocklea `.00t` witness) | `.csv`, `.parquet`, `.vtu`, `.geoh5` |
| **`.isis` (raw & `vulZ`)** | Self-describing `ISIS_DSN:01.05` & `01.06` databases (`.dhd`/`.dhd2`/`.dhs`/`.geo`/`.clg`/`.cmp` drilling & composites, plus `.dgd.isis` 3D design DBs) | **Supported (0 B tail)** | 7 databases (**2,064,561 records**, QLD + WA; Rocklea 7/7 tables 100% CSV-verified) | `.csv`, `.parquet`, `.vtp`, `.geoh5` |
| **`.arch_d`** | Vulcan `FMT_2` ASCII design archive (layers, `POLHED`, `Graphic`, `Named`, fixed-width `Point:` records with optional labels) | **Supported** | 11 files (5,390 vertices, VIC GSV EL4020) | `.csv`, `.parquet`, `.vtp`, `.geoh5` |
| **`.dg1`** | Vulcan ASCII project configuration (`BEGIN$DEF ... END$DEF`) | **Supported** | 2 files (TAS MRT + WA WAMEX) | Python `dict` API |

Full byte-level format specifications live in [`FORMATS.md`](FORMATS.md) and public archive provenance in [`docs/provenance.md`](docs/provenance.md).

---

## Installation

Pure Python (`>=3.10`) with **zero mandatory dependencies** for core reading (`pyvnread`):

```bash
git clone https://github.com/RichardScottOZ/pyvnread.git
cd pyvnread
pip install -e .
```

For open-format exports (`.parquet`, `.vtp`, `.vtu`, `.geoh5`) and development/tests:

```bash
pip install -e ".[export,dev]"
```

---

## Python API Quick Start

```python
from pyvnread import extract_dgd_polylines, read_00t, read_arch_d, read_bmf, read_dg1, read_grid, read_isis

# 1. Vulcan .00t triangulation (uncompressed or vulZ-compressed)
tri = read_00t("vulcan_samples/00t/wa_rocklea12__fe48_03.00t")
print(tri.compressed, tri.n_vertices, "verts,", tri.n_triangles, "tris, props:", len(tri.properties))

# 1b. Vulcan 2D grid surface (.srg/.sfg/.tkg/.tpg/.00g/etc., raw or vulZ-compressed)
grid = read_grid("vulcan_samples/grid/tas_el162010__tasdem.tpg")
print(grid.nx, "x", grid.ny, "valid:", grid.n_valid, "bounds:", grid.bounds)
z_at_pt = grid.sample(585000.0, 5380000.0)
grid.to_ascii_grid("out/tasdem.asc")  # zero-dependency Esri ASCII Grid export

# 2. Vulcan .bmf block model (Extended TBMS2.0 or Classic)
bm = read_bmf("vulcan_samples/bmf/wa_munda19__munda_260919.bmf")
print(bm.format_kind, bm.n_blocks, "blocks,", bm.variable_names[:6])
cx, cy, cz, dx, dy, dz = bm.read_geometry()
ni = bm.read_variable("ni")
lith = bm.read_variable("lith", decode_strings=True)

# 3. Vulcan .isis database (drillholes, composites, or vulZ-compressed .dgd.isis design DB)
db = read_isis("vulcan_samples/isis/wa_rocklea12__30122012.dhd2.isis")
print("Tables:", db.table_row_counts())
assays = db.read_table("ASSAY")

# 3b. Extract 3D polylines from a .dgd.isis design database
dgd = read_isis("vulcan_samples/isis/wa_a087055__rtpdmh.dgd.isis")
polylines = extract_dgd_polylines(dgd)
print(len(polylines), "3D design strings across layers")

# 4. Vulcan .arch_d ASCII archive & .dg1 project file
af = read_arch_d("vulcan_samples/arch_d/vic_el4020__geol.qrc.arch_d")
dg = read_dg1("vulcan_samples/dg1/wa_a087632__newmpd.dg1")
```

---

## CLI Runbook

### 1. Fetch Public Government Samples (Gitignored under `vulcan_samples/`)
Uses HTTP Range requests to surgically extract only the target Vulcan files & witnesses without downloading multi-GB archives:
```bash
python fetch_vulcan_samples.py
```

### 2. Triage Any Folder of Vulcan Files
```bash
python vn_triage.py vulcan_samples/
```

### 3. Convert to Open Formats (`.obj`, `.csv`, `.parquet`, `.vtp`, `.vtu`, `.geoh5`)
```bash
# .00t triangulation -> Wavefront OBJ, VTK PolyData (.vtp), or Geoscience ANALYST (.geoh5)
python vn_convert.py vulcan_samples/00t/wa_rocklea12__fe48_03.00t -o out/fe48_03.obj
python vn_convert.py vulcan_samples/00t/wa_rocklea12__fe48_03.00t -o out/fe48_03.vtp
python vn_convert.py vulcan_samples/00t/wa_rocklea12__fe48_03.00t -o out/fe48_03.geoh5

# .bmf block model (TBMS2.0 or Classic) -> Parquet, CSV, 3D Hexahedral VTK (.vtu), or GeoH5
python vn_convert.py vulcan_samples/bmf/wa_munda19__munda_260919.bmf -o out/munda.parquet --vars ni fe den lith weath
python vn_convert.py vulcan_samples/bmf/wa_rocklea12__RN_0512_ok.bmf -o out/rn.vtu --vars domain fe sio2

# .isis drillhole table -> Parquet or CSV
python vn_convert.py vulcan_samples/isis/wa_rocklea12__30122012.dhd2.isis --table ASSAY -o out/rocklea_assay.parquet

# .dgd.isis design database -> 3D VTK PolyData (.vtp) or GeoH5 Curve
python vn_convert.py vulcan_samples/isis/wa_a087055__rtpdmh.dgd.isis -o out/rtpdmh.vtp

# .arch_d ASCII design archive -> VTP, GeoH5, Parquet, or CSV
python vn_convert.py vulcan_samples/arch_d/vic_el4020__geol.qrc.arch_d -o out/geol_qrc.vtp

# 2D grid surfaces (.srg/.sfg/.tkg/.tpg/.00g/etc.) -> Esri ASCII Grid (.asc), Parquet, CSV, OBJ, VTI/VTS, or GeoH5 Grid2D
python vn_convert.py vulcan_samples/grid/tas_el162010__tasdem.tpg -o out/tasdem.asc
python vn_convert.py vulcan_samples/grid/wa_a82188__reyp1_l.sfg -o out/reyp1_l.vts
python vn_convert.py vulcan_samples/grid/wa_a82188__reyp1_l.sfg -o out/reyp1_l.geoh5
```

### 4. Privacy-Safe Structural Scanner (`pyvnread.unseen`)
Encountered a new `vulZ` codec, unknown `.bmf` variable type, or non-zero EOF remainder on a private dataset? Run the privacy-safe scanner — it **never prints filenames, paths, model names, variable names, table names, coordinates, grades, or string contents**, making its output safe to paste directly into a GitHub issue:

```bash
python -m pyvnread.unseen path/to/your/vulcan_files/
```

---

## Development & Testing

```bash
ruff check .
pytest -v
```

`tests/test_synthetic.py` runs completely offline with zero external files (used in GitHub Actions CI). `tests/test_integration_samples.py` automatically runs full witness validation when `vulcan_samples/` has been fetched via `fetch_vulcan_samples.py`.

---

## Related Open-Source Geological Format Readers

- [`pylfread`](https://github.com/RichardScottOZ/pylfread) — Clean-room reader for Leapfrog `.lfview` / `.lfm` / `.msh` files
- [`pymmread`](https://github.com/RichardScottOZ/pymmread) — Clean-room reader for Micromine `.dat`, `.str`, `.tridb`, `.mmbm`, `.mmbdf`, `.svy`, `.mmgrd` files
- [`pysrread`](https://github.com/RichardScottOZ/pysrread) — Clean-room reader for GEOVIA Surpac `.str`, `.dtm`, and `.mdl` (v3.0 & v4.0) files
- [`pygocad`](https://github.com/RichardScottOZ/pygocad) — Clean-room reader for GOCAD / SKUA ASCII & binary 3D geological formats
- [`gmchicot/ryan-tools`](https://github.com/gmchicot/ryan-tools) — Community format notes & tools for binary Surpac `.dtm` and `.str` files
- Datamine `.dm` readers: [`matthew-nimmo/mining-ds-toolkit`](https://github.com/matthew-nimmo/mining-ds-toolkit) ([Python fork](https://github.com/RichardScottOZ/mining-ds-toolkit)) and [`ObjectivitySRC/PVGPlugins`](https://github.com/ObjectivitySRC/PVGPlugins)
- Geosoft `.gdb` reader: [`jcapriot/pygdb`](https://github.com/jcapriot/pygdb) ([fork](https://github.com/RichardScottOZ/pygdb))
