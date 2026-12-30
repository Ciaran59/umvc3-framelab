#!/usr/bin/env python3
"""Live probe to identify UMvC3 cancelable/actionable recovery bitmasks.

Usage:
    python3 tools/probe_cancel_bits.py --seconds 8

Hold/press a move (e.g. Dante 5S) on block during the capture window.
Prints every transition of fighter flag dwords (+0x14EC..+0x1520) and
cAtkCtrl floats (+0x18A0..+0x18CC) alongside P2 blockstun (+0x4158).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from umvc3_fd.memory import create_platform_reader
from umvc3_fd.umvc3_native import (
    ACTIVE_TAG_STATES,
    CH_ACTION_ID,
    CH_ANIM_FRAME,
    CH_ATI_FRAME,
    CH_ATI_ID,
    CH_BLOCKSTUN_REM,
    CH_FRAMES_BEFORE_ACTIVE,
    CH_HITSTUN_AIR_FLAG,
    CH_HITSTUN_GROUND_FLAG,
    CH_RECOVERY_FRAMES,
    CH_REMAINING_ACTIVE,
    CH_TAG_STATE,
    NODE_CHAR_DATA,
    NODE_NEXT,
    OFF_S_ACTION,
    OFF_S_CHARACTER,
    SA_GAME_FRAME,
    SC_P1_TEAM_ROOT,
    SC_P2_TEAM_ROOT,
)

FLAG_OFFSETS = (0x14EC, 0x14F0, 0x14F4, 0x14F8, 0x14FC, 0x1500, 0x1504, 0x1508, 0x150C, 0x1510, 0x1514, 0x1518)


def get_active(reader, s_char: int, root_off: int) -> int:
    node = reader.read_pointer(s_char + root_off)
    for _ in range(3):
        if not node:
            break
        ch = reader.read_pointer(node + NODE_CHAR_DATA)
        if ch and reader.read_value(ch + CH_TAG_STATE, "u8") in ACTIVE_TAG_STATES:
            return ch
        node = reader.read_pointer(node + NODE_NEXT)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=8.0)
    args = parser.parse_args()

    reader = create_platform_reader(8)
    if not reader.attach("umvc3.exe"):
        print(f"Failed to attach: {getattr(reader, 'last_error', 'not found')}")
        return 1

    s_char = reader.read_pointer(reader.module_base + OFF_S_CHARACTER)
    s_action = reader.read_pointer(reader.module_base + OFF_S_ACTION)
    if not s_char or not s_action:
        print("Enter Training Mode first (sCharacter/sAction not ready).")
        return 1

    print(f"Attached PID {reader.pid}. Watching for {args.seconds:.1f}s — perform 5S / normals on block now!")
    print("GF     | ACT  AF   ATI FBA  RA  REC  ATIF | P2 BS  4C 50 | Changed Flag Offsets")

    last_gf = None
    prev_flags: dict[int, int] = {}
    t0 = time.monotonic()
    frames_seen = 0
    while time.monotonic() - t0 < args.seconds:
        gf = reader.read_value(s_action + SA_GAME_FRAME, "u32")
        if gf is None or gf == last_gf:
            time.sleep(0.003)
            continue
        last_gf = gf
        p1 = get_active(reader, s_char, SC_P1_TEAM_ROOT)
        p2 = get_active(reader, s_char, SC_P2_TEAM_ROOT)
        if not p1 or not p2:
            continue

        act = reader.read_value(p1 + CH_ACTION_ID, "i32") or 0
        af = reader.read_value(p1 + CH_ANIM_FRAME, "f32") or 0.0
        ati = reader.read_value(p1 + CH_ATI_ID, "i32")
        fba = reader.read_value(p1 + CH_FRAMES_BEFORE_ACTIVE, "f32") or 0.0
        ra = reader.read_value(p1 + CH_REMAINING_ACTIVE, "f32") or 0.0
        rec = reader.read_value(p1 + CH_RECOVERY_FRAMES, "f32") or 0.0
        atif = reader.read_value(p1 + CH_ATI_FRAME, "f32") or 0.0
        brm = reader.read_value(p2 + CH_BLOCKSTUN_REM, "f32") or 0.0
        f4c = reader.read_value(p2 + CH_HITSTUN_AIR_FLAG, "i32") or 0
        f50 = reader.read_value(p2 + CH_HITSTUN_GROUND_FLAG, "i32") or 0

        cur_flags = {off: int(reader.read_value(p1 + off, "u32") or 0) for off in FLAG_OFFSETS}
        diffs = [
            f"0x{off:X}:{prev_flags.get(off, 0):08X}->{val:08X}"
            for off, val in cur_flags.items()
            if prev_flags and prev_flags.get(off) != val
        ]
        prev_flags = cur_flags

        if act != 0 or diffs or brm > 0:
            diff_str = " ".join(diffs)
            print(
                f"{gf:6d} | {act:04X} {af:4.1f} {ati if ati is not None else -1:3d} "
                f"{fba:4.0f} {ra:3.0f} {rec:4.0f} {atif:4.0f} | {brm:5.1f} {f4c:2d} {f50:2d} | {diff_str}"
            )
            frames_seen += 1
            if frames_seen >= 200:
                break

    print(f"Done ({frames_seen} active frames logged).")
    reader.detach()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
