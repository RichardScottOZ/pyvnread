"""Privacy-safe structural telemetry tracker for unseen Maptek Vulcan features.

Strictly records ONLY structural metadata (version tags, codec IDs, type codes,
unexpected record flags, non-zero remainders). Never stores filenames, paths,
variable names, table names, coordinates, grades, or user strings.
"""

from __future__ import annotations

from collections import Counter


class UnseenTracker:
    """Accumulates anonymized structural anomalies while parsing Vulcan files."""

    def __init__(self) -> None:
        self._events: Counter[tuple[str, str]] = Counter()
        self.files_scanned: int = 0
        self.files_by_format: Counter[str] = Counter()
        self.total_remainder_bytes: int = 0

    def record(self, category: str, detail: str) -> None:
        """Record a purely structural anomaly (never pass user/file strings)."""
        self._events[(category, detail)] += 1

    def count_file(self, fmt: str, remainder_bytes: int = 0) -> None:
        self.files_scanned += 1
        self.files_by_format[fmt] += 1
        if remainder_bytes > 0:
            self.total_remainder_bytes += remainder_bytes
            self.record("eof_remainder", f"{fmt}:>{0}B")

    @property
    def events(self) -> dict[tuple[str, str], int]:
        return dict(self._events)

    @property
    def total_events(self) -> int:
        return sum(self._events.values())

    def format_report(self) -> str:
        lines = [
            "=== pyvnread Privacy-Safe Structural Scan Report ===",
            f"Files scanned : {self.files_scanned}",
            f"By format     : {dict(sorted(self.files_by_format.items()))}",
            f"EOF remainder : {self.total_remainder_bytes} B",
        ]
        if self._events:
            lines.append(f"Status        : {self.total_events} unseen structural event(s)")
            for (cat, det), cnt in sorted(self._events.items()):
                lines.append(f"  - [{cat}] {det} (x{cnt})")
        else:
            lines.append("Status        : CLEAN (0 unseen events, 0 B remainder)")
        return "\n".join(lines)
