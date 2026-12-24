"""Clean-room, read-only reader for Maptek Vulcan 2D grid surface files.

Supports the full Maptek Vulcan stratigraphic, topographic, coal-quality, and
generic binary grid surface family (both uncompressed and ``vulZ``-compressed):
- Primary structure & topography grids: ``.srg`` (seam roof), ``.sfg`` (seam
  floor), ``.tkg`` (thickness), ``.tpg`` (topography)
- Generic & stratigraphic/quality grids sharing the exact same 88-byte binary
  layout: ``.00g``, ``.g``, ``.stg``, ``.asg``, ``.drg``, ``.dfg``, ``.img``,
  ``.mag``, ``.rdg``, ``.sug``, ``.mdg``, ``.cog``, ``.deg``, ``.oyg``,
  ``.tmg``, ``.tsg``, ``.vmg`` (and any custom Vulcan ``.*g`` surface file).
"""

from __future__ import annotations

import array
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ._tracker import UnseenTracker
from .vulz import VulzHeader, decompress_vulz

GRID_HEADER_SIZE = 0x58  # 88 bytes

#: Primary Vulcan structure / topography grid extensions.
PRIMARY_GRID_EXTS: frozenset[str] = frozenset({".srg", ".sfg", ".tkg", ".tpg", ".00g"})

#: Extended Vulcan coal-quality / stratigraphic grid extensions sharing the identical format.
VULCAN_GRID_EXTS: frozenset[str] = PRIMARY_GRID_EXTS | frozenset(
    {
        ".g",
        ".stg",
        ".asg",
        ".drg",
        ".dfg",
        ".img",
        ".mag",
        ".rdg",
        ".sug",
        ".mdg",
        ".cog",
        ".deg",
        ".oyg",
        ".tmg",
        ".tsg",
        ".vmg",
    }
)

_KNOWN_FLAGS = frozenset({-1, 0, 1})


@dataclass
class VulcanGrid:
    """Decoded Maptek Vulcan 2D regular grid surface (``.srg``, ``.sfg``, ``.tkg``, ``.tpg``, etc.).

    Grid nodes are stored in row-major order, **South-to-North** (``iy = 0 .. ny - 1``)
    and **West-to-East** (``ix = 0 .. nx - 1``), so node ``(ix, iy)`` is at flat index
    ``iy * nx + ix`` with coordinates ``(x_min + ix * dx, y_min + iy * dy)``.

    Node status flags (``flags``):
    - ``1``: active / valid interpolated grid node
    - ``-1``: active / valid data-constrained (control-point / fault) node
    - ``0``: masked / inactive / blanked node (the underlying ``values`` slot
      retains the raw float32 value if present)
    """

    name: str
    timestamp: str
    method_tag: str
    x_min: float
    x_max: float
    y_min: float
    y_max: float
    dx: float
    dy: float
    nx: int
    ny: int
    n_data_points: int
    values: array.array  # float32 ('f'), length nx * ny
    flags: array.array  # int32 ('i'), length nx * ny
    compressed: bool = False
    vulz_header: VulzHeader | None = None
    eof_remainder_bytes: int = 0

    @property
    def n_nodes(self) -> int:
        return self.nx * self.ny

    @property
    def n_valid(self) -> int:
        """Count of active (unmasked) grid nodes (``flag != 0``, i.e. ``1`` or ``-1``)."""
        return sum(1 for fl in self.flags if fl != 0)

    @property
    def n_masked(self) -> int:
        """Count of masked / inactive grid nodes (``flag == 0``)."""
        return sum(1 for fl in self.flags if fl == 0)

    @property
    def n_control_nodes(self) -> int:
        """Count of data-constrained / control-point nodes (``flag == -1``)."""
        return sum(1 for fl in self.flags if fl == -1)

    @property
    def x_coords(self) -> list[float]:
        """X coordinates of grid columns (West to East, length ``nx``)."""
        return [self.x_min + ix * self.dx for ix in range(self.nx)]

    @property
    def y_coords(self) -> list[float]:
        """Y coordinates of grid rows (South to North, length ``ny``)."""
        return [self.y_min + iy * self.dy for iy in range(self.ny)]

    @property
    def bounds(self) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
        """Return ``((x_min, x_max), (y_min, y_max), (z_min, z_max))`` over active nodes."""
        z_min = math.inf
        z_max = -math.inf
        for v, fl in zip(self.values, self.flags, strict=True):
            if fl != 0 and math.isfinite(v):
                if v < z_min:
                    z_min = v
                if v > z_max:
                    z_max = v
        if not math.isfinite(z_min):
            return ((self.x_min, self.x_max), (self.y_min, self.y_max), (math.nan, math.nan))
        return ((self.x_min, self.x_max), (self.y_min, self.y_max), (float(z_min), float(z_max)))

    def value_at(self, ix: int, iy: int, *, masked_as_nan: bool = True) -> float:
        """Return the grid value at column ``ix`` (0..nx-1), row ``iy`` (0..ny-1)."""
        if not (0 <= ix < self.nx and 0 <= iy < self.ny):
            raise IndexError(f"Grid index ({ix}, {iy}) out of bounds for ({self.nx}, {self.ny})")
        idx = iy * self.nx + ix
        if masked_as_nan and self.flags[idx] == 0:
            return math.nan
        return float(self.values[idx])

    def flag_at(self, ix: int, iy: int) -> int:
        """Return the raw node status flag at column ``ix``, row ``iy``."""
        if not (0 <= ix < self.nx and 0 <= iy < self.ny):
            raise IndexError(f"Grid index ({ix}, {iy}) out of bounds for ({self.nx}, {self.ny})")
        return int(self.flags[iy * self.nx + ix])

    def sample(self, x: float, y: float) -> float | None:
        """Bilinearly interpolate the surface at world coordinates ``(x, y)``.

        Returns ``None`` if ``(x, y)`` lies outside the grid extent or if any of
        the surrounding cell corners are masked (``flag == 0``).
        """
        if not (self.x_min <= x <= self.x_max and self.y_min <= y <= self.y_max):
            return None
        if self.dx <= 0 or self.dy <= 0 or self.nx == 0 or self.ny == 0:
            return None

        fx = (x - self.x_min) / self.dx
        fy = (y - self.y_min) / self.dy
        ix0 = min(int(math.floor(fx)), self.nx - 1)
        iy0 = min(int(math.floor(fy)), self.ny - 1)
        ix1 = min(ix0 + 1, self.nx - 1)
        iy1 = min(iy0 + 1, self.ny - 1)
        tx = fx - ix0
        ty = fy - iy0

        i00 = iy0 * self.nx + ix0
        i10 = iy0 * self.nx + ix1
        i01 = iy1 * self.nx + ix0
        i11 = iy1 * self.nx + ix1
        if self.flags[i00] == 0 or self.flags[i10] == 0 or self.flags[i01] == 0 or self.flags[i11] == 0:
            return None

        z00 = self.values[i00]
        z10 = self.values[i10]
        z01 = self.values[i01]
        z11 = self.values[i11]
        return float(
            (1.0 - tx) * (1.0 - ty) * z00
            + tx * (1.0 - ty) * z10
            + (1.0 - tx) * ty * z01
            + tx * ty * z11
        )

    def to_numpy(self, *, masked_as_nan: bool = True) -> Any:
        """Return a 2D NumPy ``float32`` array of shape ``(ny, nx)`` (row 0 = South, ``y_min``)."""
        import numpy as np

        z = np.asarray(self.values, dtype=np.float32).reshape((self.ny, self.nx)).copy()
        if masked_as_nan:
            fl = np.asarray(self.flags, dtype=np.int32).reshape((self.ny, self.nx))
            z[fl == 0] = np.nan
        return z

    def flags_numpy(self) -> Any:
        """Return a 2D NumPy ``int32`` array of shape ``(ny, nx)`` containing raw node flags."""
        import numpy as np

        return np.asarray(self.flags, dtype=np.int32).reshape((self.ny, self.nx)).copy()

    def to_ascii_grid(self, path: str | Path, *, nodata: float = -9999.0) -> Path:
        """Export the grid to an Esri ASCII Grid (``.asc``) with zero third-party dependencies.

        Note that Esri ASCII Grid rows are written **North-to-South** (``y_max`` down to ``y_min``).
        Uses ``xllcenter`` / ``yllcenter`` because Vulcan grid extents are node-centred.
        """
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        nx, ny = self.nx, self.ny
        vals = self.values
        flgs = self.flags
        nodata_str = f"{nodata:g}"

        with out.open("w", encoding="utf-8", newline="\n") as f:
            f.write(f"ncols         {nx}\n")
            f.write(f"nrows         {ny}\n")
            f.write(f"xllcenter     {self.x_min:.6f}\n")
            f.write(f"yllcenter     {self.y_min:.6f}\n")
            if math.isclose(self.dx, self.dy, rel_tol=1e-6, abs_tol=1e-9):
                f.write(f"cellsize      {self.dx:.6f}\n")
            else:
                f.write(f"dx            {self.dx:.6f}\n")
                f.write(f"dy            {self.dy:.6f}\n")
            f.write(f"NODATA_value  {nodata_str}\n")
            for iy in range(ny - 1, -1, -1):
                base = iy * nx
                row_tokens = [
                    f"{vals[base + ix]:.6g}" if flgs[base + ix] != 0 and math.isfinite(vals[base + ix]) else nodata_str
                    for ix in range(nx)
                ]
                f.write(" ".join(row_tokens) + "\n")
        return out


def _validate_header_bytes(dec: bytes | memoryview) -> tuple[float, float, float, float, int, int, float, float, int, int] | None:
    """Validate and unpack the 88-byte Vulcan grid header; returns ``None`` if not a valid grid."""
    if len(dec) < GRID_HEADER_SIZE:
        return None
    x_min, x_max, y_min, y_max = struct.unpack_from(">4d", dec, 0x20)
    n_nodes, n_data_points = struct.unpack_from(">2I", dec, 0x40)
    dx, dy = struct.unpack_from(">2f", dec, 0x48)
    nx, ny = struct.unpack_from(">2I", dec, 0x50)

    if not all(math.isfinite(v) for v in (x_min, x_max, y_min, y_max, dx, dy)):
        return None
    if nx == 0 or ny == 0 or dx <= 0.0 or dy <= 0.0:
        return None
    if nx * ny != n_nodes:
        return None
    if GRID_HEADER_SIZE + n_nodes * 8 > len(dec):
        return None
    # Bounds must be consistent with (nx - 1) * dx and (ny - 1) * dy within float32 tolerance
    exp_span_x = (nx - 1) * dx
    exp_span_y = (ny - 1) * dy
    if abs((x_max - x_min) - exp_span_x) > max(1e-2, 1e-4 * abs(exp_span_x)):
        return None
    if abs((y_max - y_min) - exp_span_y) > max(1e-2, 1e-4 * abs(exp_span_y)):
        return None
    return (x_min, x_max, y_min, y_max, n_nodes, n_data_points, dx, dy, nx, ny)


def is_vulcan_grid(source: str | Path | bytes | memoryview) -> bool:
    """Return ``True`` if ``source`` (file path or raw bytes) is a valid Maptek Vulcan binary grid."""
    try:
        raw = Path(source).read_bytes() if isinstance(source, (str, Path)) else bytes(source)
        dec, _ = decompress_vulz(raw)
    except Exception:
        return False
    return _validate_header_bytes(dec) is not None


def _decode_cells(dec: bytes, n_nodes: int) -> tuple[array.array, array.array]:
    """Decode ``n_nodes`` interleaved big-endian ``(>f, >i)`` cell records starting at ``0x58``."""
    try:
        import numpy as np

        dt = np.dtype([("z", ">f4"), ("flag", ">i4")])
        arr = np.frombuffer(dec, dtype=dt, count=n_nodes, offset=GRID_HEADER_SIZE)
        vals = array.array("f")
        vals.frombytes(np.ascontiguousarray(arr["z"], dtype="<f4").tobytes())
        flgs = array.array("i")
        flgs.frombytes(np.ascontiguousarray(arr["flag"], dtype="<i4").tobytes())
        return vals, flgs
    except ImportError:
        vals = array.array("f")
        flgs = array.array("i")
        end = GRID_HEADER_SIZE + n_nodes * 8
        mv = memoryview(dec)[GRID_HEADER_SIZE:end]
        for z, fl in struct.iter_unpack(">fi", mv):
            vals.append(z)
            flgs.append(fl)
        return vals, flgs


def read_grid(path: str | Path, tracker: UnseenTracker | None = None) -> VulcanGrid:
    """Read a Maptek Vulcan 2D grid surface file (raw or ``vulZ``-compressed).

    Works across the entire Vulcan grid family (``.srg``, ``.sfg``, ``.tkg``,
    ``.tpg``, ``.00g``, ``.stg``, ``.asg``, ``.drg``, ``.dfg``, ``.img``,
    ``.mag``, ``.rdg``, ``.sug``, ``.mdg``, ``.cog``, ``.deg``, ``.oyg``,
    ``.tmg``, ``.tsg``, ``.vmg``, etc.).
    """
    raw = Path(path).read_bytes()
    dec, vulz_hdr = decompress_vulz(raw, tracker=tracker)
    if len(dec) < GRID_HEADER_SIZE:
        raise ValueError(f"File too small to be a Vulcan grid ({len(dec)} bytes)")

    name = dec[0x00:0x10].split(b"\x00", 1)[0].decode("latin1").strip()
    timestamp = dec[0x10:0x1D].split(b"\x00", 1)[0].decode("latin1").strip()
    method_tag = dec[0x1D:0x20].split(b"\x00", 1)[0].decode("latin1").strip()

    x_min, x_max, y_min, y_max = struct.unpack_from(">4d", dec, 0x20)
    n_nodes_hdr, n_data_points = struct.unpack_from(">2I", dec, 0x40)
    dx, dy = struct.unpack_from(">2f", dec, 0x48)
    nx, ny = struct.unpack_from(">2I", dec, 0x50)

    n_nodes = nx * ny
    if n_nodes == 0:
        raise ValueError(f"Invalid Vulcan grid dimensions: nx={nx}, ny={ny}")
    if n_nodes_hdr != n_nodes:
        if tracker is not None:
            tracker.record("grid_nnodes_mismatch", f"hdr={n_nodes_hdr},nx*ny={n_nodes}")
        raise ValueError(f"Vulcan grid node count mismatch: header={n_nodes_hdr}, nx*ny={n_nodes}")

    expected_end = GRID_HEADER_SIZE + n_nodes * 8
    if expected_end > len(dec):
        raise ValueError(
            f"Truncated Vulcan grid: need {expected_end:,} B for {nx}x{ny} nodes, have {len(dec):,} B"
        )

    values, flags = _decode_cells(dec, n_nodes)

    if tracker is not None:
        unique_flags = set(flags)
        for fl in sorted(unique_flags - _KNOWN_FLAGS):
            tracker.record("grid_unknown_flag", f"flag={fl}")

    eof_rem = len(dec) - expected_end
    if eof_rem > 0 and tracker is not None:
        tracker.record("grid_trailing_bytes", f"len={eof_rem}")

    if tracker is not None:
        tracker.count_file("grid_vulz" if vulz_hdr is not None else "grid_raw", remainder_bytes=eof_rem)

    return VulcanGrid(
        name=name,
        timestamp=timestamp,
        method_tag=method_tag,
        x_min=x_min,
        x_max=x_max,
        y_min=y_min,
        y_max=y_max,
        dx=dx,
        dy=dy,
        nx=nx,
        ny=ny,
        n_data_points=n_data_points,
        values=values,
        flags=flags,
        compressed=vulz_hdr is not None,
        vulz_header=vulz_hdr,
        eof_remainder_bytes=eof_rem,
    )
