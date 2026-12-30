"""Offset profile management and Cheat Engine (.CT) XML pointer importer."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional


VALID_VALUE_TYPES = {
    "u8": 1,
    "i8": 1,
    "u16": 2,
    "i16": 2,
    "u32": 4,
    "i32": 4,
    "u64": 8,
    "i64": 8,
    "f32": 4,
    "f64": 8,
    "bool": 1,
}


def parse_int_hex(value: Any) -> Optional[int]:
    """Parse an int or hex string like '0x140D1234' into an integer."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    s = str(value).strip()
    if not s:
        return None
    try:
        return int(s, 0)
    except ValueError:
        return int(s, 16)


@dataclass
class PointerField:
    """Describes a pointer chain relative to the target module base address."""

    base_offset: Optional[int] = None
    offsets: list[int] = field(default_factory=list)
    value_type: str = "u32"
    bit_mask: Optional[int] = None
    verified: bool = False
    description: str = ""

    @property
    def is_configured(self) -> bool:
        return self.base_offset is not None and self.value_type in VALID_VALUE_TYPES

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "base_offset": f"0x{self.base_offset:X}" if self.base_offset is not None else None,
            "offsets": [f"0x{off:X}" for off in self.offsets],
            "value_type": self.value_type,
            "bit_mask": f"0x{self.bit_mask:X}" if self.bit_mask is not None else None,
            "verified": self.verified,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PointerField":
        base_offset = parse_int_hex(data.get("base_offset"))
        raw_offsets = data.get("offsets") or []
        offsets = [parse_int_hex(o) for o in raw_offsets]
        if any(o is None for o in offsets):
            raise ValueError(f"Invalid pointer offset in {raw_offsets!r}")
        vtype = str(data.get("value_type", "u32")).lower()
        if vtype not in VALID_VALUE_TYPES:
            raise ValueError(f"Unsupported value_type: {vtype!r}")
        bit_mask = parse_int_hex(data.get("bit_mask"))
        return cls(
            base_offset=base_offset,
            offsets=[int(o) for o in offsets if o is not None],
            value_type=vtype,
            bit_mask=bit_mask,
            verified=bool(data.get("verified", False)),
            description=str(data.get("description", "")),
        )


@dataclass
class BoxArraySpec:
    """Optional pointer chain and stride layout for live hitbox/hurtbox structs."""

    base_offset: Optional[int] = None
    offsets: list[int] = field(default_factory=list)
    count_field: Optional[str] = None
    max_boxes: int = 16
    stride: int = 0x20
    x_off: int = 0x00
    y_off: int = 0x04
    w_off: int = 0x08
    h_off: int = 0x0C
    kind_off: int = 0x10
    verified: bool = False
    description: str = ""

    @property
    def is_configured(self) -> bool:
        return self.base_offset is not None and self.stride > 0

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "base_offset": f"0x{self.base_offset:X}" if self.base_offset is not None else None,
            "offsets": [f"0x{off:X}" for off in self.offsets],
            "count_field": self.count_field,
            "max_boxes": self.max_boxes,
            "stride": f"0x{self.stride:X}",
            "x_off": f"0x{self.x_off:X}",
            "y_off": f"0x{self.y_off:X}",
            "w_off": f"0x{self.w_off:X}",
            "h_off": f"0x{self.h_off:X}",
            "kind_off": f"0x{self.kind_off:X}",
            "verified": self.verified,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BoxArraySpec":
        raw_offsets = data.get("offsets") or []
        return cls(
            base_offset=parse_int_hex(data.get("base_offset")),
            offsets=[parse_int_hex(o) or 0 for o in raw_offsets],
            count_field=data.get("count_field"),
            max_boxes=int(data.get("max_boxes", 16)),
            stride=parse_int_hex(data.get("stride", "0x20")) or 0x20,
            x_off=parse_int_hex(data.get("x_off", "0x00")) or 0,
            y_off=parse_int_hex(data.get("y_off", "0x04")) or 4,
            w_off=parse_int_hex(data.get("w_off", "0x08")) or 8,
            h_off=parse_int_hex(data.get("h_off", "0x0C")) or 12,
            kind_off=parse_int_hex(data.get("kind_off", "0x10")) or 16,
            verified=bool(data.get("verified", False)),
            description=str(data.get("description", "")),
        )


REQUIRED_CORE_FIELDS = ("game_frame", "p1_move_id", "p1_anim_frame", "p2_move_id", "p2_anim_frame")


@dataclass
class OffsetProfile:
    """Complete game memory offset profile for a UMvC3 Steam build."""

    name: str
    module: str = "umvc3.exe"
    pointer_size: int = 8
    game_version: str = "Steam v1.0.6"
    verified: bool = False
    notes: str = ""
    fields: dict[str, PointerField] = field(default_factory=dict)
    hitbox_arrays: dict[str, BoxArraySpec] = field(default_factory=dict)

    @property
    def calibrated_count(self) -> int:
        return sum(1 for f in self.fields.values() if f.is_configured)

    @property
    def total_fields(self) -> int:
        return len(self.fields)

    @property
    def has_minimum_live_fields(self) -> bool:
        return all(
            key in self.fields and self.fields[key].is_configured
            for key in REQUIRED_CORE_FIELDS
        )

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "module": self.module,
            "pointer_size": self.pointer_size,
            "game_version": self.game_version,
            "verified": self.verified,
            "notes": self.notes,
            "fields": {k: v.to_json_dict() for k, v in self.fields.items()},
            "hitbox_arrays": {k: v.to_json_dict() for k, v in self.hitbox_arrays.items()},
        }

    def save(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_json_dict(), indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "OffsetProfile":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        fields = {k: PointerField.from_dict(v) for k, v in (data.get("fields") or {}).items()}
        hitbox_arrays = {
            k: BoxArraySpec.from_dict(v) for k, v in (data.get("hitbox_arrays") or {}).items()
        }
        return cls(
            name=str(data.get("name", "umvc3_steam")),
            module=str(data.get("module", "umvc3.exe")),
            pointer_size=int(data.get("pointer_size", 8)),
            game_version=str(data.get("game_version", "Steam")),
            verified=bool(data.get("verified", False)),
            notes=str(data.get("notes", "")),
            fields=fields,
            hitbox_arrays=hitbox_arrays,
        )

    def summary(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "module": self.module,
            "game_version": self.game_version,
            "pointer_size": self.pointer_size,
            "verified": self.verified,
            "calibrated_fields": self.calibrated_count,
            "total_fields": self.total_fields,
            "has_minimum_live_fields": self.has_minimum_live_fields,
            "notes": self.notes,
            "required_core_fields": list(REQUIRED_CORE_FIELDS),
            "fields": {k: v.to_json_dict() for k, v in self.fields.items()},
            "hitbox_arrays": {k: v.to_json_dict() for k, v in self.hitbox_arrays.items()},
        }


_CE_TYPE_MAP = {
    "Byte": "u8",
    "2 Bytes": "u16",
    "4 Bytes": "u32",
    "8 Bytes": "u64",
    "Float": "f32",
    "Double": "f64",
}


def parse_cheat_engine_xml(xml_text: str) -> list[dict[str, Any]]:
    """Parse Cheat Engine `.CT` XML entries into candidate pointer chains.

    Supports addresses written as `"umvc3.exe"+1234AB` or raw hex `0x1401234AB`.
    Note: Cheat Engine stores `<Offsets>` from deepest (last deref) to shallowest (first deref),
    so we reverse them into traversal order.
    """
    root = ET.fromstring(xml_text)
    results: list[dict[str, Any]] = []
    for entry in root.iter("CheatEntry"):
        desc_el = entry.find("Description")
        addr_el = entry.find("Address")
        vtype_el = entry.find("VariableType")
        if addr_el is None or not (addr_el.text or "").strip():
            continue
        desc = (desc_el.text or "").strip().strip('"') if desc_el is not None else ""
        addr_raw = (addr_el.text or "").strip()
        vtype_raw = (vtype_el.text or "4 Bytes").strip() if vtype_el is not None else "4 Bytes"
        vtype = _CE_TYPE_MAP.get(vtype_raw, "u32")

        base_offset: Optional[int] = None
        module_name = ""
        if "+" in addr_raw:
            left, right = addr_raw.split("+", 1)
            module_name = left.strip().strip('"')
            try:
                base_offset = int(right.strip(), 16)
            except ValueError:
                base_offset = None
        else:
            try:
                base_offset = int(addr_raw, 16)
            except ValueError:
                base_offset = None

        offsets_el = entry.find("Offsets")
        ce_offsets: list[int] = []
        if offsets_el is not None:
            for off_el in offsets_el.findall("Offset"):
                text = (off_el.text or "").strip()
                if text:
                    try:
                        ce_offsets.append(int(text, 16))
                    except ValueError:
                        pass
            ce_offsets.reverse()

        results.append(
            {
                "description": desc,
                "module": module_name,
                "base_offset": f"0x{base_offset:X}" if base_offset is not None else None,
                "offsets": [f"0x{o:X}" for o in ce_offsets],
                "value_type": vtype,
                "raw_address": addr_raw,
            }
        )
    return results
