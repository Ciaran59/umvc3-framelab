"""Move ID and character name lookup loaded from data/moves.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


# Universal UMvC3 atkinfo.ati indices (AtiID at FighterData+0x18A0).
# Verified against r/mahvelmods documentation and live Dante 5S trace (ati=4).
UNIVERSAL_ATI_NAMES: dict[int, str] = {
    0x00: "Crossover Attack",
    0x01: "TAC Tag-In",
    0x03: "Snap Back",
    0x04: "5S (Launcher)",
    0x05: "TAC Counter",
    0x06: "TAC (Up)",
    0x07: "TAC (Side)",
    0x08: "TAC (Down)",
    0x1E: "5L",
    0x1F: "5M",
    0x20: "5H",
    0x21: "2L",
    0x22: "2M",
    0x23: "2H",
    0x24: "j.L",
    0x25: "j.M",
    0x26: "j.H",
    0x27: "j.S",
}


def describe_ati_id(ati_id: int) -> str:
    """Return universal attack label from UMvC3 AtiID (+0x18A0), or '' if none."""
    if ati_id < 0 or ati_id == 0xFFFFFFFF:
        return ""
    if ati_id in UNIVERSAL_ATI_NAMES:
        return UNIVERSAL_ATI_NAMES[ati_id]
    if 0x28 <= ati_id <= 0x31:
        return f"Command Normal (ATI 0x{ati_id:02X})"
    if 0x32 <= ati_id <= 0x4F:
        return f"Special (ATI 0x{ati_id:02X})"
    if 0x50 <= ati_id <= 0x63:
        return f"Hyper (ATI 0x{ati_id:02X})"
    if ati_id >= 0x64:
        return f"Assist (ATI 0x{ati_id:02X})"
    return ""


class MoveDatabase:
    """Maps (character_id, move_id) pairs to human-readable UMvC3 move names."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        raw = data or {}
        self.meta: dict[str, Any] = raw.get("meta", {})
        self.characters: dict[int, str] = {}
        for k, v in (raw.get("characters") or {}).items():
            try:
                self.characters[int(k, 0)] = str(v)
            except ValueError:
                pass
        self.moves: dict[int, dict[int, str]] = {}
        for char_key, move_map in (raw.get("moves") or {}).items():
            try:
                cid = int(char_key, 0)
            except ValueError:
                continue
            parsed: dict[int, str] = {}
            for mkey, mname in (move_map or {}).items():
                try:
                    parsed[int(mkey, 0)] = str(mname)
                except ValueError:
                    pass
            self.moves[cid] = parsed

    @classmethod
    def load(cls, path: str | Path) -> "MoveDatabase":
        p = Path(path)
        if not p.exists():
            return cls({})
        return cls(json.loads(p.read_text(encoding="utf-8")))

    def character_name(self, character_id: int, fallback: str = "") -> str:
        if fallback:
            return fallback
        return self.characters.get(character_id, f"Char #{character_id}" if character_id else "Unknown")

    def move_name(self, character_id: int, move_id: int, ati_id: int = -1) -> str:
        if move_id == 0:
            return "Idle"
        char_moves = self.moves.get(character_id)
        if char_moves and move_id in char_moves:
            return char_moves[move_id]
        common = self.moves.get(-1)
        if common and move_id in common:
            return common[move_id]
        ati_label = describe_ati_id(ati_id)
        if ati_label:
            return ati_label
        return f"Move 0x{move_id:04X}"

    def set_move_name(self, character_id: int, move_id: int, name: str) -> None:
        clean = name.strip()
        if not clean:
            if character_id in self.moves and move_id in self.moves[character_id]:
                del self.moves[character_id][move_id]
            return
        self.moves.setdefault(character_id, {})[move_id] = clean

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "meta": self.meta,
            "characters": {str(cid): name for cid, name in sorted(self.characters.items())},
            "moves": {
                str(cid): {f"0x{mid:04X}": mname for mid, mname in sorted(mmap.items())}
                for cid, mmap in sorted(self.moves.items())
            },
        }

    def save(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_json_dict(), indent=2) + "\n", encoding="utf-8")
