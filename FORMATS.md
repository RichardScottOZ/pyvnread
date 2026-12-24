# Maptek Vulcan Format Specifications (Clean-Room Notes)

All structural specifications documented here were derived strictly by inspecting publicly archived statutory government mineral-exploration files (WA WAMEX, VIC GSV, QLD GSQ, TAS MRT) and cross-validating against companion open-format CSV/DXF/PDF witnesses.

---

## 1. `vulZ` Compressed Container Wrapper (v1 & v2)

Used transparently by Maptek Vulcan v8+ across `.00t`, `.isis`, `.dgd.isis`, and other binary formats.

### Superblock Header (Little-Endian)
| Offset | Type | Field | Observed Values |
| :--- | :--- | :--- | :--- |
| `0x00` | `8s` | `magic` | `\xea\xfb\xa7\x8avulZ` |
| `0x08` | `<I` | `version` | `1` (`.dgd.isis`), `2` (`.00t`) |
| `0x0C` | `<I` | `codec` | `2` = RFC 1950 `zlib`; `4` = `LZF` (LZ77 literal + back-ref) |
| `0x10` | `<I` | `flags` | `1` |
| `0x14` | `<I` | `page_size` | `25600` (`.00t`), `40960` (`.dgd.isis`) |
| `0x18` | `<Q` | `root_offset` | `0x28` (v1), `0x3C` (v2) |
| `0x20` | `<Q` | `uncompressed_size` | Exact logical payload byte length |

### 4-Level Radix Tree
- Starting at `root_offset`, internal nodes are 2,048-byte tables of `256` `<Q` child file offsets across **4 tree levels**.
- A zero offset (`0`) indicates a sparse all-zero subtree.
- Level 0 (leaf) offsets point to compressed page chunks:
  - `0x00 (<I)`: `compressed_len`
  - `0x04 (<I)`: `allocated_len`
  - `0x08 .. 0x08 + compressed_len`: compressed payload (`zlib` for `codec=2`, `LZF` for `codec=4`) decompressing to `page_size` bytes.
- Concatenated pages truncated to `uncompressed_size` yield the exact logical uncompressed Vulcan file.

---

## 2. Triangulations (`.00t`)

May be raw or wrapped in `vulZ`. After transparent `vulZ` unwrapping:

### Fixed 120-Byte Header (`0x00..0x77`, Big-Endian Counts)
| Offset | Type | Field |
| :--- | :--- | :--- |
| `0x00..0x17` | `24s` | Name / source path (NUL/space-padded ASCII) |
| `0x18..0x2F` | `24s` | Variant / display attribute prefix (e.g. `Variant/C:...`) |
| `0x30..0x47` | `24s` | Timestamp / creator stamp (e.g. `Created External`) |
| `0x48..0x4B` | `>I` | `n_vertices` |
| `0x60..0x63` | `>I` | `n_triangles` |

### Geometry Buffers (24-Byte Records, Big-Endian)
- **Vertices** (`0x78`, `n_vertices * 24` B): packed `>3d` `(X, Y, Z)` IEEE-754 float64.
- **Triangles** (`0x78 + n_vertices * 24`, `n_triangles * 24` B): `>3i` **1-based** vertex indices `(v1, v2, v3)` followed by 12 trailing record-slot bytes.

### Optional Typed Property Dictionary Footer (Little-Endian)
Appended immediately after the triangle buffer on Vulcan v6+ `.00t` files:
- `<I version` (`1`), `<I body_len`
- Nested `0x05` dictionary: `0x05` + `<I total_len` followed by key-value entries:
  - Key: `<I krec_len` (includes the 4-byte length itself) + ASCII key bytes
  - Value: `uint8 vtype` + `<I vrec_len` (includes 5-byte header) + value bytes:
    - `0x00`: null/separator
    - `0x01` / `0x04`: `<d` float64
    - `0x02`: Latin-1 string
    - `0x03`: `<i` int32
    - `0x05`: nested dictionary
- Followed by `0..23` bytes of alignment padding so the total logical file size is an exact multiple of 24 bytes.

---

## 3. Block Models (`.bmf`)

### 3A. Extended `TBMS2.0` Format (Little-Endian, 2056-Byte Page-Tree VFS)
- **Superblock (`0x0000..0x0807`, 2056 B):**
  - `0x00`: `"TBMS2.0\x00"`
  - `0x0C (<I)`: version (`1`)
  - `0x10 (<Q)`: `page_size = 2056` (`0x808` = 8-byte page header + 2048-byte data)
  - `0x18 (<Q)`: `metadata_root_offset`
  - `0x30 (<Q)`: exact `file_size`
- **Page Header (8 bytes at start of every page):** `<BBHI` (`level`, `dtype_tag`, `count_or_bytes`, `reserved`).
  - `level >= 1`: internal pointer node containing up to `256` `<Q` child page offsets (`0` = sparse subtree filled with variable's `global` / `default` value).
  - `level == 0`: leaf page containing 2,048 bytes of tightly packed little-endian scalar values (`float`, `double`, `int`, `short`, `namedshort`, `namedint`, `byte`, `longlong`), or `count_or_bytes` bytes of text for the metadata stream.
- **Metadata Stream (`metadata_root_offset`):** Self-describing JSON-like key/value tree (`"key" = value`) declaring:
  - `origin_x/y/z`, `orientation_1` (dip), `orientation_2` (plunge), `orientation_3` (bearing; `90.0` = unrotated East-North-Up), `lower_x/y/z`, `upper_x/y/z`, `n_blocks`, `n_schemas`
  - `schema_0..k`: parent and sub-block grid bounds, min/max sizes, and dimensions
  - `special_0..5`: columnar page-tree roots for `__lower_x`, `__upper_x`, `__lower_y`, `__upper_y`, `__lower_z`, `__upper_z`
  - `var_0..m`: columnar page-tree root `"location"` (`0` = constant `"global"` column), `"type"`, `"default"`, `"global"`, and `"string_0"`, `"string_1"`, ... translation tables for `namedshort` / `namedint`.

### 3B. Classic Fixed-Record Format (Big-Endian)
- **Preamble (`0x0000..0x0117`):** `>I data_offset` (`0x118`), `>I footer_offset`.
- **Block Records (`data_offset .. footer_offset`):** `n_blocks` fixed-size records of `12 + sum(var_sizes)` bytes:
  - `0x00 (>I)`: `start_voxel_idx` (0-based flat index `ix + nx * (iy + ny * iz)` in the block's schema)
  - `0x04 (>I)`: `end_voxel_idx` (inclusive)
  - `0x08 (>H)`: `schema_id` (`0..n_schemas-1`)
  - `0x0A (>H)`: flags
  - `0x0C ..`: packed big-endian variable values (`>f`, `>d`, `>i`).
- **Footer (`footer_offset .. EOF`):**
  - `+0x00 (>3I)`: `n_blocks`, `n_vars`, `n_schemas`
  - `+0x10 (>3d)`: `origin_x`, `origin_y`, `origin_z`; `+0x40 (>d)`: `bearing`
  - `+0xD0 (>16d)`: 4×4 local-to-world transformation matrix
  - `+0x204`: `n_vars` × 536-byte variable descriptors (name, description, default string, and `>4i` at `+0x1A0` giving `(flag, byte_offset, byte_size, type_code)`)
  - Immediately following: `n_schemas` × 440-byte (`0x1B8`) schema descriptors (name, min/max extents, min/max block sizes, `>3I` `(nx, ny, nz)`).

---

## 4. ISIS Self-Describing Databases (`.isis`, `.dgd.isis`)

May be raw or wrapped in `vulZ` (v1 zlib or v2 LZF).

### Self-Describing Header (`ISIS_DSN:01.05` / `01.06`)
- Byte `0`: `0x01`; bytes `1..14`: `ISIS_DSN:01.05` or `ISIS_DSN:01.06`.
- Tagged token stream:
  - **String (`0x32`):** `0x32` + `>I slen`; if `slen <= 1`, empty string (0 payload bytes); else `slen` bytes (NUL-terminated Latin-1).
  - **Integer (`0x30` / `0x31`):** 4-byte tag (`30 00 00 00`, `30 30 30 30`, or `31 00 00 00`) + `<i` 4-byte little-endian int32 (8 bytes total).
  - **Property blob (`01.06`):** `int(n)` followed by `n` bytes (embedded `0x05` property dict).
- Declares 4 audit triples, database description/type, primary key length, `n_tables`, and for each table: table name, record byte length, `n_fields`, and per-field name, Fortran format, type code (`CNN` = space-padded ASCII string, `NNN` = space-padded ASCII integer, `DNN` = big-endian `>d` float64, `RNN` = big-endian `>f` float32), 1-based byte start offset, and byte width.

### Fixed-Size Data Records
- `record_size = max(table.record_length) + 2`.
- Records run continuously to EOF (`(file_len - data_start) % record_size == 0`):
  - Byte `0`: `table_id` (`1..n_tables`)
  - Byte `1`: `0x20` for active records
  - Bytes `2 .. record_size`: packed field payload at each field's `offset`.
- Secondary tables (`table_id > 1`) inherit their primary key (e.g. `BHID` or `SEGNAM`) from the preceding `table_id == 1` record.
- Design databases (`.dgd.isis`) use standard tables `SEGHED` (layers), `POLHED` (polyline headers), and `CRDDAT` (3D coordinates `CRDTYP, CRDXPT, CRDYPT, CRDZPT, CRDWPT`).

---

## 5. ASCII Formats (`.arch_d`, `.dg1`)

- **`.arch_d` (`FMT_2`):** Structured ASCII design archive with keywords `FMT_2`, `Layer:`, `POLHED:`, `Graphic:`, `Named:`, `Point:`, and `End:`. `Point:` lines encode `(pen_flag, X, Y, Z, W)` with an optional fixed-width point label that may immediately abut the `W` field without whitespace (e.g. `0.000GATE`).
- **`.dg1`:** Key-value project configuration grouped into `BEGIN$DEF <section> ... END$DEF <section>` blocks terminated by `END$FILE`.

---

## 6. 2D Grid Surfaces (`.srg`, `.sfg`, `.tkg`, `.tpg`, `.00g`, and Quality `.*g`)

All Maptek Vulcan stratigraphic, topographic, coal-quality, and generic grid files (`.srg` seam roof, `.sfg` seam floor, `.tkg` thickness, `.tpg` topography, `.00g`/`.g`, `.stg`, `.asg`, `.drg`, `.dfg`, `.img`, `.mag`, `.rdg`, `.sug`, `.mdg`, `.cog`, `.deg`, `.oyg`, `.tmg`, `.tsg`, `.vmg`) share the exact same 88-byte big-endian binary format. Modern Vulcan versions may wrap the file in a `vulZ` container (transparently unwrapped first).

### Fixed 88-Byte Header (`0x00..0x57`, Big-Endian)
| Offset | Type | Field | Verified Semantics |
| :--- | :--- | :--- | :--- |
| `0x00..0x0F` | `16s` | `name` | Space/NUL-padded ASCII grid name (e.g. `TASBOW.SFG`; blank in some trend-interpolated grids) |
| `0x10..0x1C` | `13s` | `timestamp` | Creation timestamp `DDMonYYYYHHMM` (e.g. `14Sep20210705`) |
| `0x1D..0x1F` | `3s` | `method_tag` | 3-byte creation/gridding method tag (`An`, `AF`, `A`, `T`, `MTC`, `MTF`) |
| `0x20..0x27` | `>d` | `x_min` | Minimum Easting (West edge node centre) |
| `0x28..0x2F` | `>d` | `x_max` | Maximum Easting (`x_min + (nx - 1) * dx`) |
| `0x30..0x37` | `>d` | `y_min` | Minimum Northing (South edge node centre) |
| `0x38..0x3F` | `>d` | `y_max` | Maximum Northing (`y_min + (ny - 1) * dy`) |
| `0x40..0x43` | `>I` | `n_nodes` | Total grid nodes (`nx * ny`) |
| `0x44..0x47` | `>I` | `n_data_points` | Input control/borehole data-point count used during gridding (`0` for arithmetic/triangulation grids) |
| `0x48..0x4B` | `>f` | `dx` | Column spacing along X (East-West) |
| `0x4C..0x4F` | `>f` | `dy` | Row spacing along Y (South-North) |
| `0x50..0x53` | `>I` | `nx` | Number of columns along X |
| `0x54..0x57` | `>I` | `ny` | Number of rows along Y |

### Node Buffer (`0x58 .. 0x58 + nx * ny * 8`, Exact `0 B` Remainder)
- `nx * ny` interleaved 8-byte records `>fi` (`float32 value`, `int32 flag`) stored in **row-major, South-to-North (`iy = 0 .. ny - 1`), West-to-East (`ix = 0 .. nx - 1`)** order (`flat_idx = iy * nx + ix`):
  - World coordinates: `x = x_min + ix * dx`, `y = y_min + iy * dy`.
  - **`flag == 1`**: active / valid interpolated grid node.
  - **`flag == -1`**: active / valid **data-constrained / control-point** node (the 2×2 nodes bracketing an input borehole intercept or fault control line in `MTC`/`MTF` grids). Active mask is therefore `flag != 0`.
  - **`flag == 0`**: masked / inactive / blanked node (the underlying `value` slot still preserves the raw float32 value if present).
- Cross-validated across **29 real public files** (TAS MRT EL162010 + WA WAMEX A82188 & A85581, raw and `vulZ` LZF, `0 B` remainder on 29/29):
  - `reyp1_l.sfg` vs paired `p1_lower_floor.00t`: **`247,075 / 247,075` vertices match with `0.000000 m` error** (`flag == 1`).
  - `reyp1_l.srg - reyp1_l.sfg == reyp1_l.tkg`: **`0.000000 m` error** across all `247,075` active nodes.
  - `tasdem.tpg - tasbow.sfg == 10.000000 m`: **`0.000000 m` error** across all `172,073` active nodes.
  - `tasd.{asg,img,tkg,srg}` `n_data_points` & `flag == -1` 2×2 cells match `TASD.MAP` borehole control points (`38/38` ash, `28/28` moisture, `74/75` thickness with `0.0064 m` median bilinear error).
