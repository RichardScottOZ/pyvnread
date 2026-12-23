"""Maptek Vulcan ``vulZ`` compressed file container reader (versions 1 and 2).

The ``vulZ`` wrapper is used transparently across modern Maptek Vulcan file
types (including ``.00t`` triangulations and ``.isis`` / ``.dgd.isis``
databases). It stores the logical uncompressed byte stream as fixed-size
compressed pages addressed by a 4-level, 256-way radix tree of 64-bit file
offsets.

Supported compression codecs observed in public archives:
- ``codec == 2``: standard zlib (RFC 1950) deflate stream
- ``codec == 4``: LZF (LZ77 literal/back-reference stream)
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

from ._tracker import UnseenTracker

VULZ_MAGIC = b"\xea\xfb\xa7\x8avulZ"


@dataclass(frozen=True)
class VulzHeader:
    """Parsed header metadata for a ``vulZ`` container."""

    version: int
    codec: int
    flags: int
    page_size: int
    root_offset: int
    uncompressed_size: int


def is_vulz(data: bytes | memoryview) -> bool:
    """Return True if ``data`` begins with the 8-byte ``vulZ`` container magic."""
    return len(data) >= 8 and bytes(data[:8]) == VULZ_MAGIC


def lzf_decompress(src: bytes | memoryview) -> bytes:
    """Pure-Python LZF decompressor (handles overlapping RLE back-references)."""
    mv = memoryview(src)
    n = len(mv)
    out = bytearray()
    i = 0
    while i < n:
        ctrl = mv[i]
        i += 1
        if ctrl < 32:
            length = ctrl + 1
            if i + length > n:
                raise ValueError(f"Truncated LZF literal run at offset {i}")
            out.extend(mv[i : i + length])
            i += length
        else:
            length = ctrl >> 5
            ref_off = (ctrl & 0x1F) << 8
            if length == 7:
                if i >= n:
                    raise ValueError(f"Truncated LZF extended length at offset {i}")
                length += mv[i]
                i += 1
            if i >= n:
                raise ValueError(f"Truncated LZF back-reference offset at offset {i}")
            ref_off += mv[i] + 1
            i += 1
            length += 2
            start = len(out) - ref_off
            if start < 0:
                raise ValueError(f"Invalid LZF back-reference -{ref_off} at output length {len(out)}")
            if ref_off >= length:
                out.extend(out[start : start + length])
            elif ref_off == 1:
                out.extend(bytes([out[start]]) * length)
            else:
                for _ in range(length):
                    out.append(out[start])
                    start += 1
    return bytes(out)


def read_vulz_header(data: bytes | memoryview) -> VulzHeader:
    """Parse the 40-byte ``vulZ`` superblock header."""
    if not is_vulz(data):
        raise ValueError("Input does not start with vulZ magic bytes")
    if len(data) < 40:
        raise ValueError(f"Truncated vulZ header ({len(data)} bytes)")
    version, codec, flags, page_size = struct.unpack_from("<4I", data, 8)
    root_offset, uncompressed_size = struct.unpack_from("<2Q", data, 0x18)
    return VulzHeader(
        version=version,
        codec=codec,
        flags=flags,
        page_size=page_size,
        root_offset=root_offset,
        uncompressed_size=uncompressed_size,
    )


def decompress_vulz(data: bytes | memoryview, tracker: UnseenTracker | None = None) -> tuple[bytes, VulzHeader | None]:
    """Transparently decompress a ``vulZ`` container, or return raw bytes unchanged.

    Returns ``(payload_bytes, header_or_none)``.
    """
    if not is_vulz(data):
        return (bytes(data), None)

    hdr = read_vulz_header(data)
    if tracker is not None:
        if hdr.version not in (1, 2):
            tracker.record("vulz_version", f"v{hdr.version}")
        if hdr.codec not in (2, 4):
            tracker.record("vulz_codec", f"codec={hdr.codec}")

    mv = memoryview(data)
    file_len = len(mv)
    chunks: list[bytes] = []
    zero_page = bytes(hdr.page_size)
    n_pages_expected = (hdr.uncompressed_size + hdr.page_size - 1) // hdr.page_size if hdr.page_size > 0 else 0
    pages_emitted = 0

    def walk(off: int, level: int) -> None:
        nonlocal pages_emitted
        if pages_emitted >= n_pages_expected:
            return
        if off == 0:
            # Sparse/zero subtree
            span = 256**level
            take = min(span, n_pages_expected - pages_emitted)
            for _ in range(take):
                chunks.append(zero_page)
            pages_emitted += take
            return
        if level == 0:
            if off + 8 > file_len:
                raise ValueError(f"vulZ leaf offset {off:#x} exceeds file size {file_len:#x}")
            comp_len, _alloc_len = struct.unpack_from("<2I", mv, off)
            if off + 8 + comp_len > file_len:
                raise ValueError(f"vulZ leaf chunk at {off:#x} ({comp_len} B) truncated")
            payload = mv[off + 8 : off + 8 + comp_len]
            if hdr.codec == 4:
                dec = lzf_decompress(payload)
            elif hdr.codec == 2:
                dec = zlib.decompress(payload)
            else:
                raise ValueError(f"Unsupported vulZ compression codec: {hdr.codec}")
            chunks.append(dec)
            pages_emitted += 1
            return

        if off + 2048 > file_len:
            raise ValueError(f"vulZ pointer table at {off:#x} exceeds file size {file_len:#x}")
        ptrs = struct.unpack_from("<256Q", mv, off)
        for child in ptrs:
            if pages_emitted >= n_pages_expected:
                break
            walk(child, level - 1)

    walk(hdr.root_offset, 4)
    out = b"".join(chunks)
    if len(out) < hdr.uncompressed_size:
        out += bytes(hdr.uncompressed_size - len(out))
    return (out[: hdr.uncompressed_size], hdr)
