"""Clean-room, read-only pure-Python readers for Maptek Vulcan formats.

Supported formats:
- ``.00t`` triangulations (uncompressed legacy and ``vulZ``-compressed v8+)
- ``.srg`` / ``.sfg`` / ``.tkg`` / ``.tpg`` / ``.00g`` (and quality ``.*g``) 2D grid surfaces (raw and ``vulZ``-compressed)
- ``.bmf`` block models (Extended ``TBMS2.0`` columnar page-trees and Classic fixed-record)
- ``.isis`` self-describing databases (``ISIS_DSN:01.05`` / ``01.06``, raw and ``vulZ``-compressed;
  drillholes, composites, and ``.dgd.isis`` 3D design databases)
- ``.arch_d`` ASCII design archives & ``.dg1`` project configuration files
- ``vulZ`` (versions 1 and 2, zlib and LZF) compressed container decompression
"""

from __future__ import annotations

from ._tracker import UnseenTracker
from .ascii_formats import VulcanArchFile, VulcanArchObject, VulcanDg1File, read_arch_d, read_dg1
from .block_model import VulcanBlockModel, VulcanBmfSchema, VulcanBmfVariable, read_bmf
from .grid import PRIMARY_GRID_EXTS, VULCAN_GRID_EXTS, VulcanGrid, is_vulcan_grid, read_grid
from .isis import (
    VulcanDesignPolyline,
    VulcanIsisDatabase,
    VulcanIsisField,
    VulcanIsisTable,
    extract_dgd_polylines,
    read_isis,
)
from .triangulation import VulcanTriangulation, parse_property_dict, read_00t
from .vulz import VULZ_MAGIC, VulzHeader, decompress_vulz, is_vulz, lzf_decompress, read_vulz_header

__version__ = "0.1.0"
__all__ = [
    "__version__",
    "PRIMARY_GRID_EXTS",
    "VULCAN_GRID_EXTS",
    "VULZ_MAGIC",
    "UnseenTracker",
    "VulcanArchFile",
    "VulcanArchObject",
    "VulcanBmfSchema",
    "VulcanBmfVariable",
    "VulcanBlockModel",
    "VulcanDesignPolyline",
    "VulcanDg1File",
    "VulcanGrid",
    "VulcanIsisDatabase",
    "VulcanIsisField",
    "VulcanIsisTable",
    "VulcanTriangulation",
    "VulzHeader",
    "decompress_vulz",
    "extract_dgd_polylines",
    "is_vulcan_grid",
    "is_vulz",
    "lzf_decompress",
    "parse_property_dict",
    "read_00t",
    "read_arch_d",
    "read_bmf",
    "read_dg1",
    "read_grid",
    "read_isis",
    "read_vulz_header",
]
