"""Clean-room, read-only pure-Python reader for Maptek Vulcan ``.isis`` databases.

Supports both raw and ``vulZ``-compressed ``ISIS_DSN:01.05`` and ``ISIS_DSN:01.06``
self-describing databases across all Vulcan database roles:

- Drillhole / geology / coal databases (``.dhd.isis``, ``.dhd2.isis``, ``.dhs.isis``,
  ``.geo.isis``, ``.clg.isis``)
- Composite databases (``.cmp.isis``)
- Design databases (``.dgd.isis``) with helper :func:`extract_dgd_polylines` to
  reconstruct named layers, polyline entities, and 3D XYZ vertex strings.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ._tracker import UnseenTracker
from .vulz import VulzHeader, decompress_vulz


@dataclass(frozen=True)
class VulcanIsisField:
    """Single field column definition inside an ISIS table."""

    name: str
    fmt: str  # Fortran display format, e.g. 'A16', 'F11.3', 'I5'
    field_type: str  # 'CNN' (char), 'DNN' (float64), 'RNN' (float32), 'NNN' (ASCII int)
    offset: int  # 0-based byte offset within record payload (after 2B record header)
    size: int  # byte width
    width: int
    decimals: int
    description: str = ""
    default: str = ""


@dataclass(frozen=True)
class VulcanIsisTable:
    """Table schema inside an ISIS database."""

    table_id: int  # 1-based record type byte
    name: str
    record_length: int
    fields: list[VulcanIsisField]
    description: str = ""

    @property
    def field_names(self) -> list[str]:
        return [f.name for f in self.fields]


@dataclass
class VulcanDesignPolyline:
    """3D polyline/polygon extracted from a Vulcan ``.dgd.isis`` design database."""

    layer: str
    name: str
    group: str
    colour: int | None
    value: float | None
    points: list[tuple[int, float, float, float, float]]  # (crdtyp, x, y, z, w)


class VulcanIsisDatabase:
    """Decoded Maptek Vulcan ``.isis`` self-describing database."""

    def __init__(
        self,
        *,
        version: str,
        db_type: str,
        description: str,
        key_length: int,
        tables: list[VulcanIsisTable],
        record_size: int,
        data_start: int,
        n_records: int,
        compressed: bool = False,
        vulz_header: VulzHeader | None = None,
        eof_remainder_bytes: int = 0,
        _dec: bytes = b"",
        _tracker: UnseenTracker | None = None,
    ) -> None:
        self.version = version
        self.db_type = db_type
        self.description = description
        self.key_length = key_length
        self.tables = tables
        self.table_by_id: dict[int, VulcanIsisTable] = {t.table_id: t for t in tables}
        self.table_by_name: dict[str, VulcanIsisTable] = {t.name: t for t in tables}
        self.record_size = record_size
        self.data_start = data_start
        self.n_records = n_records
        self.compressed = compressed
        self.vulz_header = vulz_header
        self.eof_remainder_bytes = eof_remainder_bytes
        self._dec = _dec
        self._tracker = _tracker

    @property
    def table_names(self) -> list[str]:
        return [t.name for t in self.tables]

    @property
    def is_design_db(self) -> bool:
        names = set(self.table_names)
        return {"SEGHED", "POLHED", "CRDDAT"}.issubset(names)

    def _decode_field(self, rec: memoryview, f: VulcanIsisField) -> Any:
        start = 2 + f.offset
        end = start + f.size
        if end > len(rec):
            return None
        chunk = rec[start:end]
        ft = f.field_type
        if ft.startswith("C"):
            return bytes(chunk).rstrip(b"\x00 ").decode("latin1", errors="replace")
        if ft.startswith("D"):
            return struct.unpack_from(">d", chunk, 0)[0]
        if ft.startswith("R") or ft.startswith("F"):
            return struct.unpack_from(">f", chunk, 0)[0]
        if ft.startswith("N"):
            s = bytes(chunk).rstrip(b"\x00 ").decode("latin1", errors="replace").strip()
            if not s:
                return None
            try:
                return int(s)
            except ValueError:
                return s
        if ft.startswith("I"):
            if f.size == 4:
                return struct.unpack_from(">i", chunk, 0)[0]
            if f.size == 2:
                return struct.unpack_from(">h", chunk, 0)[0]
        if ft.startswith("S") and f.size == 2:
            return struct.unpack_from(">h", chunk, 0)[0]
        if self._tracker is not None:
            self._tracker.record("isis_field_type", f"type={ft},sz={f.size}")
        return bytes(chunk).hex()

    def iter_records(
        self,
        table_name: str | None = None,
        limit: int | None = None,
    ) -> Iterator[tuple[str, str, dict[str, Any]]]:
        """Stream active records as ``(table_name, primary_key, row_dict)``.

        Primary key (e.g. ``BHID`` for drillholes or ``SEGNAM`` for design DBs)
        is inherited from the most recent ``table_id == 1`` record.
        """
        if self.data_start < 0 or self.n_records <= 0:
            return

        target_id = self.table_by_name[table_name].table_id if table_name is not None else None
        primary_table = self.table_by_id.get(1)
        primary_key_field = primary_table.fields[0] if primary_table and primary_table.fields else None

        mv = memoryview(self._dec)
        rs = self.record_size
        base = self.data_start
        cur_key = ""
        emitted = 0

        for ri in range(self.n_records):
            off = base + ri * rs
            tid = mv[off]
            flag = mv[off + 1]
            if flag != 0x20 or tid not in self.table_by_id:
                continue

            rec = mv[off : off + rs]
            if tid == 1 and primary_key_field is not None:
                cur_key = str(self._decode_field(rec, primary_key_field) or "")

            if target_id is not None and tid != target_id:
                continue

            tbl = self.table_by_id[tid]
            row = {f.name: self._decode_field(rec, f) for f in tbl.fields}
            yield (tbl.name, cur_key, row)
            emitted += 1
            if limit is not None and emitted >= limit:
                break

    def read_table(self, table_name: str, include_key: bool = True, limit: int | None = None) -> list[dict[str, Any]]:
        """Read all rows of a single table into a list of dicts."""
        if table_name not in self.table_by_name:
            raise KeyError(f"Unknown table {table_name!r}; available: {self.table_names}")
        tbl = self.table_by_name[table_name]
        rows: list[dict[str, Any]] = []
        primary_col = self.tables[0].fields[0].name if self.tables and self.tables[0].fields else "_KEY"
        for _tname, key, row in self.iter_records(table_name=table_name, limit=limit):
            if include_key and tbl.table_id != 1 and primary_col not in row:
                row = {primary_col: key, **row}
            rows.append(row)
        return rows

    def table_row_counts(self) -> dict[str, int]:
        """Count active rows per table in a single fast pass over record headers."""
        counts: dict[str, int] = {t.name: 0 for t in self.tables}
        if self.data_start < 0 or self.n_records <= 0:
            return counts
        mv = memoryview(self._dec)
        rs = self.record_size
        base = self.data_start
        id_to_name = {t.table_id: t.name for t in self.tables}
        for ri in range(self.n_records):
            off = base + ri * rs
            if mv[off + 1] == 0x20:
                tname = id_to_name.get(mv[off])
                if tname is not None:
                    counts[tname] += 1
        return counts


def extract_dgd_polylines(
    db: VulcanIsisDatabase,
    *,
    layer_filter: str | None = None,
    limit: int | None = None,
) -> list[VulcanDesignPolyline]:
    """Reconstruct 3D polylines/polygons from a Vulcan ``.dgd.isis`` design database."""
    if not db.is_design_db:
        raise ValueError(f"Database does not have design tables (SEGHED/POLHED/CRDDAT): {db.table_names}")

    polylines: list[VulcanDesignPolyline] = []
    cur_layer = ""
    cur_poly: VulcanDesignPolyline | None = None

    for tname, key, row in db.iter_records():
        if tname == "SEGHED":
            cur_layer = str(row.get("SEGNAM", key) or "")
            cur_poly = None
        elif tname == "POLHED":
            if layer_filter is not None and cur_layer != layer_filter:
                cur_poly = None
                continue
            cur_poly = VulcanDesignPolyline(
                layer=cur_layer,
                name=str(row.get("ENTNAM", "") or ""),
                group=str(row.get("ENTGRP", "") or ""),
                colour=row.get("ENTCOL") if isinstance(row.get("ENTCOL"), int) else None,
                value=float(row["ENTVAL"]) if isinstance(row.get("ENTVAL"), (int, float)) else None,
                points=[],
            )
            polylines.append(cur_poly)
            if limit is not None and len(polylines) >= limit:
                break
        elif tname == "CRDDAT" and cur_poly is not None:
            ct = row.get("CRDTYP")
            crdtyp = ct if isinstance(ct, int) else 0
            x = float(row.get("CRDXPT") or 0.0)
            y = float(row.get("CRDYPT") or 0.0)
            z = float(row.get("CRDZPT") or 0.0)
            w = float(row.get("CRDWPT") or 0.0)
            cur_poly.points.append((crdtyp, x, y, z, w))
        elif tname in ("ENTEND", "SEGEND"):
            cur_poly = None

    return [p for p in polylines if p.points]


def read_isis(path: str | Path, tracker: UnseenTracker | None = None) -> VulcanIsisDatabase:
    """Read a Maptek Vulcan ``.isis`` database (raw or ``vulZ``-compressed)."""
    raw = Path(path).read_bytes()
    dec, vulz_hdr = decompress_vulz(raw, tracker=tracker)
    if len(dec) < 20 or dec[0] != 0x01 or dec[1:10] != b"ISIS_DSN:":
        raise ValueError(f"Unrecognized ISIS database header: {dec[:16]!r}")

    ver = dec[10:15].decode("ascii")
    if ver not in ("01.05", "01.06") and tracker is not None:
        tracker.record("isis_version", f"v{ver}")

    pos = 15
    n_dec = len(dec)

    def read_str() -> str:
        nonlocal pos
        if pos + 5 > n_dec or dec[pos] != 0x32:
            raise ValueError(f"Expected ISIS string tag 0x32 at {pos:#x}, got {dec[pos]:#x}")
        sl = struct.unpack_from(">I", dec, pos + 1)[0]
        pos += 5
        if sl <= 1:
            return ""
        s = dec[pos : pos + sl].rstrip(b"\x00").decode("latin1", errors="replace")
        pos += sl
        return s

    def read_int() -> int:
        nonlocal pos
        if pos + 8 > n_dec or dec[pos] not in (0x30, 0x31):
            raise ValueError(f"Expected ISIS int tag 0x30/0x31 at {pos:#x}, got {dec[pos]:#x}")
        val = struct.unpack_from("<i", dec, pos + 4)[0]
        pos += 8
        return val

    def read_propblob() -> bytes:
        nonlocal pos
        n = read_int()
        if n <= 0:
            return b""
        blob = dec[pos : pos + n]
        pos += n
        return blob

    # 4 audit triples (user, date, time)
    for _ in range(4):
        read_str()
        read_str()
        read_str()

    _extra_str = read_str()
    db_desc = read_str()
    db_type = read_str()
    if ver >= "01.06":
        _unk_i = read_int()
        _blob1 = read_propblob()
        _blob2 = read_propblob()

    _s_a = read_str()
    _s_u = read_str()
    _i_u = read_int()
    if pos + 5 > n_dec or dec[pos] != 0x32:
        raise ValueError(f"Expected key_len tag 0x32 at {pos:#x}")
    key_len = struct.unpack_from(">I", dec, pos + 1)[0]
    pos += 5
    _k_flag = read_int()
    _k_str = read_str()
    for _ in range(4):
        read_int()
    _n_table_slots = read_int()
    n_tables = read_int()

    tables: list[VulcanIsisTable] = []
    for ti in range(n_tables):
        tname = read_str()
        _talias = read_str()
        if ver >= "01.06":
            _tb1 = read_propblob()
            _tb2 = read_propblob()
        else:
            _ts_extra = read_str()
        t_rec_len = read_int()
        tdesc = read_str()
        _td2 = read_str()
        n_fields = read_int()

        fields: list[VulcanIsisField] = []
        for _fi in range(n_fields):
            fname = read_str()
            _falias = read_str()
            ffmt = read_str()
            if ver >= "01.06":
                _fb1 = read_propblob()
                _fb2 = read_propblob()
            else:
                _fs_extra = read_str()
            _fi1 = read_int()
            _fi2 = read_int()
            ftype = read_str()
            f_start = read_int()
            f_bytes = read_int()
            f_width = read_int()
            f_dec = read_int()
            _f_col1 = read_int()
            _f_col2 = read_int()
            fdesc = read_str()
            if ver >= "01.06":
                extras = [read_str() for _ in range(9)]
                _fprop = read_propblob()
            else:
                extras = [read_str() for _ in range(16)]
            fields.append(
                VulcanIsisField(
                    name=fname,
                    fmt=ffmt,
                    field_type=ftype,
                    offset=f_start - 1,
                    size=f_bytes,
                    width=f_width,
                    decimals=f_dec,
                    description=fdesc,
                    default=extras[8],
                )
            )
        tables.append(
            VulcanIsisTable(
                table_id=ti + 1,
                name=tname,
                record_length=t_rec_len,
                fields=fields,
                description=tdesc,
            )
        )

    rec_size = (max(t.record_length for t in tables) + 2) if tables else 0

    # Locate first active primary record (0x01 0x20) aligned exactly to EOF by rec_size
    data_start = -1
    eof_rem = 0
    n_records = 0
    if rec_size > 2:
        search_limit = min(n_dec, pos + 16384)
        cur = pos
        while cur < search_limit:
            hit = dec.find(b"\x01\x20", cur, search_limit)
            if hit == -1:
                break
            if (n_dec - hit) % rec_size == 0:
                data_start = hit
                n_records = (n_dec - hit) // rec_size
                eof_rem = 0
                break
            cur = hit + 1
        # If not aligned to EOF (e.g. truncated/padded tail), fall back to first 0x01 0x20
        if data_start == -1:
            hit = dec.find(b"\x01\x20", pos, search_limit)
            if hit != -1:
                data_start = hit
                n_records = (n_dec - hit) // rec_size
                eof_rem = (n_dec - hit) % rec_size

    if tracker is not None:
        fmt_tag = "isis_vulz" if vulz_hdr is not None else "isis_raw"
        tracker.count_file(fmt_tag, remainder_bytes=eof_rem)

    return VulcanIsisDatabase(
        version=ver,
        db_type=db_type,
        description=db_desc,
        key_length=key_len,
        tables=tables,
        record_size=rec_size,
        data_start=data_start,
        n_records=n_records,
        compressed=vulz_hdr is not None,
        vulz_header=vulz_hdr,
        eof_remainder_bytes=eof_rem,
        _dec=dec,
        _tracker=tracker,
    )
