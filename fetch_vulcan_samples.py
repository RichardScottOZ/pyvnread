#!/usr/bin/env python3
"""Reproducible public government sample fetcher for pyvnread (gitignored under vulcan_samples/).

Uses HTTP Range requests to surgically extract only the target Maptek Vulcan
files (and their paired open-format CSV/DXF/PDF witnesses) from large public
government statutory exploration ZIP archives without downloading multi-GB
archives in full.
"""

from __future__ import annotations

import argparse
import io
import os
import time
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

HEADERS = {"User-Agent": "Mozilla/5.0 (pyvnread public-archive research)"}


class RemoteRangeFile(io.RawIOBase):
    """Seekable read-only file backed by HTTP Range requests."""

    def __init__(self, url: str, timeout: int = 30) -> None:
        self.url = url
        self.timeout = timeout
        self.pos = 0
        req = urllib.request.Request(url, method="HEAD", headers=HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                self.size = int(resp.headers.get("Content-Length", "0"))
        except Exception:
            req2 = urllib.request.Request(url, headers={**HEADERS, "Range": "bytes=0-0"})
            with urllib.request.urlopen(req2, timeout=timeout) as resp:
                cr = resp.headers.get("Content-Range", "")
                self.size = int(cr.split("/")[-1]) if "/" in cr else int(resp.headers.get("Content-Length", "0"))
        if self.size <= 0:
            raise RuntimeError(f"Could not determine remote file size for {url}")
        self._buf_start = -1
        self._buf = b""

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            self.pos = offset
        elif whence == io.SEEK_CUR:
            self.pos += offset
        elif whence == io.SEEK_END:
            self.pos = self.size + offset
        return self.pos

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.size - self.pos
        if n <= 0 or self.pos >= self.size:
            return b""
        end = min(self.pos + n, self.size)
        if self._buf_start >= 0 and self._buf_start <= self.pos and end <= self._buf_start + len(self._buf):
            rel = self.pos - self._buf_start
            out = self._buf[rel : rel + (end - self.pos)]
            self.pos = end
            return out
        fetch_end = min(max(end, self.pos + 65536), self.size)
        req = urllib.request.Request(self.url, headers={**HEADERS, "Range": f"bytes={self.pos}-{fetch_end - 1}"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = resp.read()
        self._buf_start = self.pos
        self._buf = data
        take = end - self.pos
        self.pos = end
        return data[:take]

    def readinto(self, b: bytearray | memoryview) -> int:  # type: ignore[override]
        data = self.read(len(b))
        n = len(data)
        b[:n] = data
        return n


def extract_members(
    out_dir: Path,
    tag: str,
    url: str,
    pred: Callable[[str], bool],
    *,
    max_files: int = 12,
    max_member_mb: float = 110.0,
    delay: float = 0.2,
) -> None:
    print(f"\n=== [{tag}] ===")
    try:
        rf = RemoteRangeFile(url)
        with zipfile.ZipFile(rf, "r") as zf:
            infos = [
                i
                for i in zf.infolist()
                if not i.is_dir() and i.file_size <= max_member_mb * 1024 * 1024 and pred(i.filename)
            ]
            infos.sort(key=lambda i: i.file_size)
            for info in infos[:max_files]:
                bn = os.path.basename(info.filename)
                ext = os.path.splitext(bn)[1].lower().lstrip(".") or "other"
                if ext in ("00t", "bmf", "isis", "isix", "arch_d", "dg1", "map"):
                    sub = ext
                elif ext in (
                    "srg",
                    "sfg",
                    "tkg",
                    "tpg",
                    "00g",
                    "g",
                    "stg",
                    "asg",
                    "drg",
                    "dfg",
                    "img",
                    "mag",
                    "rdg",
                    "sug",
                    "mdg",
                    "cog",
                    "deg",
                    "oyg",
                    "tmg",
                    "tsg",
                    "vmg",
                ):
                    sub = "grid"
                elif ext in ("dxf", "csv", "tab", "pdf", "txt"):
                    sub = "witnesses"
                else:
                    sub = "other"
                dest = out_dir / sub / f"{tag}__{bn}"
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists() and dest.stat().st_size == info.file_size:
                    print(f"  [CACHED] {sub}/{dest.name} ({info.file_size:,} B)")
                    continue
                if delay:
                    time.sleep(delay)
                data = zf.read(info)
                dest.write_bytes(data)
                print(f"  [OK]     {sub}/{dest.name} ({len(data):,} B)")
    except Exception as exc:
        print(f"  [WARN]   {type(exc).__name__}: {exc}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch public government Maptek Vulcan sample files.")
    parser.add_argument("--out", type=Path, default=Path("vulcan_samples"), help="Output directory (gitignored)")
    args = parser.parse_args()
    out_dir = args.out
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. VIC GSV EL4020 Dunolly: uncompressed .00t (MUR_A/B/C) + 11 .arch_d pit-mapping archives
    extract_members(
        out_dir,
        "vic_el4020",
        "https://gsv.vic.gov.au/downloader/Downloader?ID=tenements/data_packages/Tenements_EL3747-EL4602.zip",
        lambda n: "el4020_33694" in n.lower() and any(n.lower().endswith(e) for e in (".00t", ".arch_d")),
        max_files=14,
    )

    # 2. VIC GSV EL4363 St Arnaud: uncompressed .00t with 37-key property dictionary footers
    extract_members(
        out_dir,
        "vic_el4363_sta",
        "https://gsv.vic.gov.au/downloader/Downloader?ID=tenements/data_packages/Tenements_Jul2010-Mar2012.zip",
        lambda n: "el4363_37649" in n.lower() and "sta_vulcan" in n.lower() and n.lower().endswith(".00t"),
        max_files=14,
    )

    # 3. QLD GSQ CR100102: ISIS_DSN:01.06 coal drilling database (.clg.isis)
    extract_members(
        out_dir,
        "qld_cr100102",
        "https://geoscience.data.qld.gov.au/data/dataset/feeae2f4-c4fe-4098-a1fa-354c4fadf103/resource/geo-doc508089-cr100102/download/%252FReport%25252f100102%25252fDocument%25252f508089%25252fcr_100102_9.zip",
        lambda n: n.lower().endswith((".isis", ".isix")),
        max_files=4,
    )

    # 4. WA WAMEX Munda 2019: TBMS2.0 .bmf + exact 430,364-row CSV export + DXF wireframes + PDF schema
    extract_members(
        out_dir,
        "wa_munda19",
        "https://geodocsget.dmirs.wa.gov.au/api/GeoDocsGet?filekey=00a8c3b6-85fb-4c0a-98be-64792d324cc5-v3rkpuyuu46zwfmvcj0kxdhovkoxmg9qrfhq7ri4",
        lambda n: n.lower().endswith((".bmf", ".csv", ".dxf", ".pdf")),
        max_files=6,
    )

    # 5. WA WAMEX Corona / FP / Two Boys (2011-2012): 3 TBMS2.0 .bmf models (1.83M blocks)
    extract_members(
        out_dir,
        "wa_corona12",
        "https://geodocsget.dmirs.wa.gov.au/api/GeoDocsGet?filekey=e0a4543e-4b14-4001-ac9b-8eb6d4ca9d52-lpju3blv9fxtwq6hrvyt5ilhmzkuhlmg7eh1rkwg",
        lambda n: n.lower().endswith(".bmf"),
        max_files=3,
    )

    # 6. WA WAMEX Rocklea 2012: 6 vulZ LZF .00t + 2 Classic .bmf + .dhd2.isis + all 7 paired drillhole CSVs
    extract_members(
        out_dir,
        "wa_rocklea12",
        "https://geodocsget.dmirs.wa.gov.au/api/GeoDocsGet?filekey=66c32d3c-2b19-46e4-849f-72f22c968b8a-htz4cq60wp61eu1qr7i19ax10av8wshhzm3oihty",
        lambda n: n.lower().endswith((".00t", ".bmf", ".isis", ".isix", ".csv")),
        max_files=18,
    )

    # 7. WA WAMEX A087055 Duck Creek: raw .00t + vulZ zlib .dgd.isis design DB + .dhs.isis
    extract_members(
        out_dir,
        "wa_a087055",
        "https://geodocsget.dmirs.wa.gov.au/api/GeoDocsGet?filekey=34bf49c0-ab3b-47b9-a024-42bef8ca5f88-y4wna3nyqmfkxz1qsvj6hw8uqaojtl3pbzu9h2od",
        lambda n: n.lower().endswith((".00t", ".isis", ".isix", ".csv")),
        max_files=10,
    )

    # 8. WA WAMEX A087632: .dg1 + ISIS_DSN:01.05 .geo.isis + .cmp.isis + vulZ .dgd.isis + .00t
    extract_members(
        out_dir,
        "wa_a087632",
        "https://geodocsget.dmirs.wa.gov.au/api/GeoDocsGet?filekey=a7ffc582-eabc-4ab2-9795-9b3eb82bfd47-klfn7tqab1gbkugewysgn3qw1ptzjz0r3tja91a3",
        lambda n: n.lower().endswith((".isis", ".isix", ".dg1")) or "ore_mm_grida_1.00t" in n.lower(),
        max_files=8,
    )

    # 9. WA WAMEX A82188 Rey Coal: .sfg/.srg/.tkg/.stg/.00g grids + paired p1_lower_floor.00t witness
    extract_members(
        out_dir,
        "wa_a82188",
        "https://geodocsget.dmirs.wa.gov.au/api/GeoDocsGet?filekey=4542bff4-563e-4bba-92cf-7ac0087b8399-9syl57p2d6ynm81zs5x6gant8akfvbmi3ufp34fs",
        lambda n: (
            n.lower().startswith("best grids 24-10-08/new folder/reyp1_l.")
            or n.lower() in {
                "best grids 24-10-08/p1_lower_floor.00t",
                "rey_vulcan grids_surfaces_vulcanfiles/reyp1_raw_ash.00g",
                "best grids 24-10-08/new folder/reyp1_u_c.srg",
            }
        ),
        max_files=8,
    )

    # 10. WA WAMEX A85581 Salmon Gums: .sfg/.srg/.tpg/.asg/.deg/.tsg/.cog coal structure & quality grids
    extract_members(
        out_dir,
        "wa_a85581",
        "https://geodocsget.dmirs.wa.gov.au/api/GeoDocsGet?filekey=93bf632b-7605-4595-bb0c-fb8dc143dfc7-ki0ociyaye0hma2bm1f01ol17jwiy85hkwd1juah",
        lambda n: os.path.basename(n).lower() in {
            "salgl1.sfg",
            "salgl1.srg",
            "salgl1.cog",
            "salgl2.sfg",
            "salgl2.srg",
            "salgl2.asg",
            "saltopo.tpg",
        },
        max_files=8,
    )

    # 11. TAS MRT EL162010: raw + vulZ LZF grids (.sfg, .srg, .tkg, .tpg, .asg, .drg, .img) + TASD.MAP witness
    extract_members(
        out_dir,
        "tas_el162010",
        "https://www.mrt.tas.gov.au/mrtdoc/3d_model/944706_1/EL162010_202110_42_GEOLOGICAL_MODEL.zip",
        lambda n: os.path.basename(n).lower() in {
            "tasbow.sfg",
            "tasdem.tpg",
            "tasd.srg",
            "tasd.tkg",
            "tasd.asg",
            "tasd.drg",
            "tasd.img",
            "tasd.map",
        },
        max_files=10,
        delay=1.5,
    )


if __name__ == "__main__":
    main()
