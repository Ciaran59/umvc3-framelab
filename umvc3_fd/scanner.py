"""Cross-platform Cheat-Engine-style memory value scanner for calibration."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Any, Optional

from .memory import MemoryReader
from .offsets import VALID_VALUE_TYPES

_FMT = {
    "u8": "<B",
    "i8": "<b",
    "u16": "<H",
    "i16": "<h",
    "u32": "<I",
    "i32": "<i",
    "u64": "<Q",
    "i64": "<q",
    "f32": "<f",
    "f64": "<d",
}


@dataclass
class ScanCandidate:
    address: int
    value: Any
    previous: Any

    def to_dict(self, module_base: int = 0) -> dict[str, Any]:
        rel = self.address - module_base if module_base and self.address >= module_base else None
        return {
            "address": f"0x{self.address:X}",
            "module_offset": f"0x{rel:X}" if rel is not None else None,
            "value": self.value,
            "previous": self.previous,
        }


class MemoryScanner:
    """Iterative memory scanner supporting exact, unknown, and delta filters."""

    def __init__(self, reader: MemoryReader, value_type: str = "u32", alignment: int = 4) -> None:
        if value_type not in _FMT:
            raise ValueError(f"Unsupported scan value_type: {value_type!r}")
        self.reader = reader
        self.value_type = value_type
        self.size = VALID_VALUE_TYPES[value_type]
        self.alignment = max(1, min(alignment, self.size))
        self.fmt = _FMT[value_type]
        self.candidates: list[ScanCandidate] = []
        self.scan_count = 0

    def reset(self) -> None:
        self.candidates.clear()
        self.scan_count = 0

    def _matches_exact(self, current: Any, target: Any, epsilon: float = 0.01) -> bool:
        if self.value_type in ("f32", "f64"):
            if math.isnan(current) or math.isinf(current):
                return False
            return abs(float(current) - float(target)) <= epsilon
        return current == target

    def first_scan(
        self,
        mode: str = "exact",
        value: Any = None,
        writable_only: bool = True,
        max_candidates: int = 250_000,
    ) -> int:
        """Run initial scan across readable process memory regions."""
        self.reset()
        regions = self.reader.list_readable_regions(writable_only=writable_only)
        unpack = struct.Struct(self.fmt).unpack_from
        size = self.size
        step = self.alignment
        chunk_size = 1024 * 1024
        found: list[ScanCandidate] = []

        target_val = None
        if mode == "exact":
            if value is None:
                raise ValueError("Exact scan requires a target value.")
            target_val = float(value) if self.value_type in ("f32", "f64") else int(value)

        for region in regions:
            addr = region.start
            while addr < region.end:
                to_read = min(chunk_size, region.end - addr)
                data = self.reader.read_bytes(addr, to_read)
                if not data or len(data) < size:
                    addr += to_read
                    continue
                limit = len(data) - size + 1
                for off in range(0, limit, step):
                    val = unpack(data, off)[0]
                    keep = mode == "unknown" or (
                        mode == "exact" and self._matches_exact(val, target_val)
                    )
                    if keep:
                        found.append(ScanCandidate(address=addr + off, value=val, previous=val))
                        if len(found) >= max_candidates:
                            self.candidates = found
                            self.scan_count = 1
                            return len(self.candidates)
                addr += to_read

        self.candidates = found
        self.scan_count = 1
        return len(self.candidates)

    def next_scan(self, mode: str, value: Any = None, epsilon: float = 0.01) -> int:
        """Narrow existing candidates using exact/changed/unchanged/increased/decreased."""
        if not self.candidates:
            return 0
        valid_modes = {"exact", "changed", "unchanged", "increased", "decreased"}
        if mode not in valid_modes:
            raise ValueError(f"Unsupported next_scan mode: {mode!r}")

        target_val = None
        if mode == "exact":
            if value is None:
                raise ValueError("Exact next_scan requires a target value.")
            target_val = float(value) if self.value_type in ("f32", "f64") else int(value)

        kept: list[ScanCandidate] = []
        for cand in self.candidates:
            cur = self.reader.read_value(cand.address, self.value_type)
            if cur is None:
                continue
            prev = cand.value
            match = False
            if mode == "exact":
                match = self._matches_exact(cur, target_val, epsilon=epsilon)
            elif mode == "changed":
                match = cur != prev
            elif mode == "unchanged":
                match = cur == prev
            elif mode == "increased":
                match = cur > prev
            elif mode == "decreased":
                match = cur < prev
            if match:
                kept.append(ScanCandidate(address=cand.address, value=cur, previous=prev))

        self.candidates = kept
        self.scan_count += 1
        return len(self.candidates)

    def top_results(self, limit: int = 50) -> list[dict[str, Any]]:
        base = self.reader.module_base
        return [c.to_dict(module_base=base) for c in self.candidates[:limit]]
