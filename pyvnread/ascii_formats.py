"""Clean-room, read-only readers for Maptek Vulcan ASCII formats (``.arch_d``, ``.dg1``, ``.dsf``, ``.bdf``)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ._tracker import UnseenTracker

_POINT_RE = re.compile(
    r"^\s*([-+]?\d+)\s+"
    r"([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s+"
    r"([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s+"
    r"([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)"
    r"(?:\s+([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?))?"
    r"(.*)$"
)


@dataclass
class VulcanArchObject:
    """A single polyline/polygon object inside a Vulcan ``.arch_d`` ASCII archive."""

    name: str
    layer: str
    description: str
    feature_code: str
    value: float | None
    graphic: str
    group: str
    points: list[tuple[int, float, float, float, float]]  # (pen_flag, x, y, z, w)
    point_names: list[str] = field(default_factory=list)


@dataclass
class VulcanArchFile:
    """Decoded Maptek Vulcan ``.arch_d`` ASCII archive file."""

    format_version: str
    layers: list[tuple[str, str]]
    objects: list[VulcanArchObject]

    @property
    def total_points(self) -> int:
        return sum(len(o.points) for o in self.objects)


def read_arch_d(path: str | Path, tracker: UnseenTracker | None = None) -> VulcanArchFile:
    """Read a Maptek Vulcan ``.arch_d`` ASCII design archive."""
    text = Path(path).read_text(encoding="latin1", errors="replace")
    fmt_ver = ""
    layers: list[tuple[str, str]] = []
    objects: list[VulcanArchObject] = []

    cur_layer = ""
    cur_obj: VulcanArchObject | None = None

    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r\n")
        stripped = line.strip()
        if not stripped:
            continue

        if stripped.startswith("FMT_"):
            fmt_ver = stripped
            continue

        if line.startswith("Layer:"):
            body = line[6:]
            # Fixed-width: 2 spaces + 10-char layer name + description (or whitespace split fallback)
            lname = body[2:12].strip() if len(body) >= 12 else body.strip()
            ldesc = body[12:].strip() if len(body) > 12 else ""
            if not lname and body.strip():
                parts = body.strip().split(None, 1)
                lname = parts[0]
                ldesc = parts[1] if len(parts) > 1 else ""
            cur_layer = lname
            layers.append((lname, ldesc))
            continue

        if line.startswith("POLHED:"):
            body = line[7:]
            # Fixed-width: 1 space + 10-char name + description + trailing float value
            oname = body[1:11].strip() if len(body) >= 11 else body.strip()
            rest = body[11:].strip() if len(body) > 11 else ""
            val: float | None = None
            desc = rest
            m_val = re.search(r"([-+]?\d+(?:\.\d+)?)\s*$", rest)
            if m_val:
                try:
                    val = float(m_val.group(1))
                    desc = rest[: m_val.start()].strip()
                except ValueError:
                    pass
            cur_obj = VulcanArchObject(
                name=oname,
                layer=cur_layer,
                description=desc,
                feature_code="",
                value=val,
                graphic="",
                group="",
                points=[],
            )
            objects.append(cur_obj)
            continue

        if line.startswith("Graphic:"):
            if cur_obj is not None:
                cur_obj.graphic = line[8:].strip()
            continue

        if line.startswith("Named:"):
            if cur_obj is not None:
                cur_obj.group = line[6:].strip()
            continue

        if line.startswith("Point:"):
            m = _POINT_RE.match(line[6:])
            if m:
                pen = int(m.group(1))
                x = float(m.group(2))
                y = float(m.group(3))
                z = float(m.group(4))
                w = float(m.group(5)) if m.group(5) is not None else 0.0
                pname = m.group(6).strip()
                if cur_obj is None:
                    cur_obj = VulcanArchObject(
                        name="UNNAMED",
                        layer=cur_layer,
                        description="",
                        feature_code="",
                        value=None,
                        graphic="",
                        group="",
                        points=[],
                    )
                    objects.append(cur_obj)
                cur_obj.points.append((pen, x, y, z, w))
                cur_obj.point_names.append(pname)
            continue

        if line.startswith("End:"):
            end_name = line[4:].strip()
            if cur_obj is not None and (end_name == cur_obj.name or not end_name):
                cur_obj = None
            elif end_name == cur_layer:
                cur_layer = ""
            continue

        if tracker is not None:
            kw = stripped.split(":", 1)[0] if ":" in stripped else stripped.split()[0]
            tracker.record("arch_d_keyword", f"kw={kw[:16]}")

    if tracker is not None:
        tracker.count_file("arch_d", remainder_bytes=0)

    return VulcanArchFile(format_version=fmt_ver, layers=layers, objects=objects)


@dataclass
class VulcanDg1File:
    """Decoded Maptek Vulcan ``.dg1`` project configuration file."""

    sections: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def project_name(self) -> str:
        return str(self.sections.get("project", {}).get("name", ""))

    @property
    def design_database(self) -> str:
        return str(self.sections.get("startup", {}).get("design", ""))


def read_dg1(path: str | Path, tracker: UnseenTracker | None = None) -> VulcanDg1File:
    """Read a Maptek Vulcan ``.dg1`` ASCII project file (``BEGIN$DEF ... END$DEF``)."""
    text = Path(path).read_text(encoding="latin1", errors="replace")
    sections: dict[str, dict[str, Any]] = {}
    cur_sec: str | None = None

    for raw_line in text.splitlines():
        s = raw_line.strip()
        if not s or s.startswith("*") or s == "END$FILE":
            continue
        if s.startswith("BEGIN$DEF"):
            cur_sec = s.split(None, 1)[1].strip() if " " in s else "default"
            sections.setdefault(cur_sec, {})
            continue
        if s.startswith("END$DEF"):
            cur_sec = None
            continue
        if "=" in s and cur_sec is not None:
            k, v = s.split("=", 1)
            k = k.strip()
            v = v.strip()
            if len(v) >= 2 and v[0] == "'" and v[-1] == "'":
                parsed: Any = v[1:-1].strip()
            else:
                try:
                    parsed = float(v) if "." in v else int(v)
                except ValueError:
                    parsed = v
            sections[cur_sec][k] = parsed

    if tracker is not None:
        tracker.count_file("dg1", remainder_bytes=0)

    return VulcanDg1File(sections=sections)
