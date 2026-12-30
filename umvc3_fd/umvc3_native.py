"""Native UMvC3 Steam (v1.0.6) MT Framework memory reader.

All offsets below are module-relative (VA - 0x140000000) and cross-verified from:
  - EternalYoshi/UMVC3TrainingToolsInt (sBattleSetting, sAction, sCharacter, hitstun/blockstun/pushblock timers)
  - EternalYoshi/SphereTest (ATI frame timing floats, hitbox/hurtbox sphere node traversal)
  - newtonjin/UMVC3HitboxViewer (team linked-list traversal, tagState, rendered position, box counts)

Read-only: never writes to game memory and never modifies Timestone's dinput8.dll.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from .memory import MemoryReader
from .models import Box2D, GameTick, PlayerRawState

# Global singleton pointers relative to umvc3.exe module base (VA - 0x140000000)
OFF_S_CHARACTER = 0xD44A70
OFF_S_ACTION = 0xD47E68
OFF_S_BATTLE_SETTING = 0xD50E58
OFF_S_SHOTLIST = 0xD47F98

# sBattleSetting offsets
BS_GAME_MODE = 0x34C       # i32: 5 == Versus / Training Mode
BS_CHAR_ID_BASE = 0x44     # i32 per slot, stride 0x58 (P1C1..P1C3, P2C1..P2C3)
BS_CHAR_ID_STRIDE = 0x58

# sAction offsets (team meter & X-Factor are stored inline inside sAction + team offset)
SA_GAME_FRAME = 0xF0       # u32: monotonic 60Hz global match frame counter (verified live!)
SA_TEAM1_OFF = 0x350
SA_TEAM2_OFF = 0x610
TEAM_METER_OFF = 0x78      # f32 (0.0 .. 50000.0 => 0.0 .. 5.0 bars)
TEAM_XFACTOR_TIMER = 0xC0  # f32 (> 0 when X-Factor active)

# sCharacter linked-list offsets
SC_P1_TEAM_ROOT = 0x58
SC_P2_TEAM_ROOT = 0x328
NODE_CHAR_DATA = 0x08
NODE_NEXT = 0x10

# FighterData struct offsets
CH_TAG_STATE = 0x14              # u8
CH_POS_Z = 0x58                  # f32
CH_POS_X = 0xB0                  # f32 (rendered X, lower latency)
CH_POS_Y = 0xB4                  # f32 (rendered Y, lower latency)
CH_ACTION_ID = 0x1310            # i32 (AnimIDA)
CH_ACTION_ID_OLD = 0x1314        # i32 (AnimIDOld)
CH_ANIM_FRAME = 0x132C           # f32 (CurrentFrameA)
CH_ANIM_FRAME_ALT = 0x1330       # f32 (CurrentFrameB)
CH_AIR_GROUND_STATE = 0x14F4     # u32: low byte 0x02=attacking, 0x01=idle/actionable; bit 0x00400000=early actionable tail
CH_STATE_FLAGS_14FC = 0x14FC      # u32: 0x11000000=transition frame (NOT actionable yet), 0x01000000=actionable recovery tail
CH_CANCEL_TAIL_MASK_14F4 = 0x00400000
CH_CANCEL_TAIL_MASK_14FC = 0x01000000
CH_CANCEL_TRANSITION_14FC = 0x10000000
CH_MAX_HP = 0x154C               # i32
CH_CUR_HP = 0x1550               # f32
CH_RED_HP = 0x1558               # f32
CH_ATI_ID = 0x18A0               # i32 (0xFFFFFFFF when none)
CH_FRAMES_BEFORE_ACTIVE = 0x18AC # f32 (startup remaining)
CH_REMAINING_ACTIVE = 0x18B0     # f32 (active frames remaining)
CH_RECOVERY_FRAMES = 0x18B8      # f32 (recovery frames)
CH_ATI_FRAME = 0x18BC            # f32 (attack control frame timer)
CH_HITSTUN_AIR_FLAG = 0x414C     # i32: 1 during active stun/reset, 4 otherwise
CH_HITSTUN_GROUND_FLAG = 0x4150  # i32: 1 on contact frame, 4 otherwise
CH_HITSTUN_GROUND_REM = 0x4154   # f32 (remaining ground hitstun frames)
CH_BLOCKSTUN_REM = 0x4158        # f32 (remaining blockstun frames)
CH_HITSTUN_AIR_REM = 0x415C      # f32 (remaining air hitstun frames)
CH_PUSHBLOCK_TIMER = 0x41A8      # f32 (advancing guard timer)
CH_HITBOX_ARRAY = 0x4200         # ptr
CH_HURTBOX_ARRAY = 0x4E10        # ptr
CH_HITSTUN_GROUND_TIMER = 0x63EC # f32 (elapsed ground hitstun)
CH_HITSTUN_AIR_TIMER = 0x63F0    # f32 (elapsed air hitstun)
CH_ARMOR_DMG_MULT = 0x6404       # f32 (1.0 default — NOT armor timer)
CH_ARMOR_SHIELD = 0x640C         # i32 (> 0 when armor hits remain)

# Tag states (UMVC3HitboxViewer/include/game/character.h)
TAG_INACTIVE = 0x09
TAG_ACTIVE = 0x0D
TAG_ACTIVE_ALT = 0x68
TAG_IN = 0x6C
TAG_OUT = 0xB4
ACTIVE_TAG_STATES = (TAG_ACTIVE, TAG_ACTIVE_ALT, TAG_IN)

# Known UMvC3 Character ID subset (extendable in data/moves.json)
_DEFAULT_INVALID_PTR_MIN = 0x10000
_MAX_VALID_COORD = 10000.0
_MAX_VALID_RADIUS = 1500.0


def _clean_float(val: Optional[float], default: float = 0.0) -> float:
    if val is None:
        return default
    f = float(val)
    if math.isnan(f) or math.isinf(f):
        return default
    return f


def _valid_ptr(ptr: Optional[int]) -> bool:
    return ptr is not None and ptr >= _DEFAULT_INVALID_PTR_MIN and ptr < 0x7FFFFFFFFFFF


def _read_hitbox_spheres(
    reader: MemoryReader, char_ptr: int, max_boxes: int = 24
) -> list[tuple[str, float, float, float, float, float, str]]:
    """Read active attack hitbox spheres/capsules from FighterData + 0x4200.

    Returns tuples of (kind, x1, y1, radius, x2, y2, shape).
    Per EternalYoshi/SphereTest, entry+0x10 points to capsule data with
    CapsulePrimaryPos (+0x20/+0x24) and CapsuleSecondPos (+0x30/+0x34).
    """
    root = reader.read_pointer(char_ptr + CH_HITBOX_ARRAY)
    if not _valid_ptr(root):
        return []
    count = reader.read_value(root + 0x20, "u32")
    if count is None or count == 0 or count > 60:
        return []
    arr = reader.read_pointer(root + 0x30)
    if not _valid_ptr(arr):
        return []
    out: list[tuple[str, float, float, float, float, float, str]] = []
    for i in range(min(int(count), max_boxes)):
        entry = reader.read_pointer(arr + i * 8)
        if not _valid_ptr(entry):
            continue
        x = _clean_float(reader.read_value(entry + 0x20, "f32"))
        y = _clean_float(reader.read_value(entry + 0x24, "f32"))
        r = _clean_float(reader.read_value(entry + 0x38, "f32"))
        if r <= 0.0 or r > _MAX_VALID_RADIUS or abs(x) > _MAX_VALID_COORD or abs(y) > _MAX_VALID_COORD:
            continue

        # Check optional capsule endpoints from SphereTest (+0x10 -> +0x20/+0x30)
        cap_ptr = reader.read_pointer(entry + 0x10)
        if _valid_ptr(cap_ptr):
            x1 = _clean_float(reader.read_value(cap_ptr + 0x20, "f32"))
            y1 = _clean_float(reader.read_value(cap_ptr + 0x24, "f32"))
            x2 = _clean_float(reader.read_value(cap_ptr + 0x30, "f32"))
            y2 = _clean_float(reader.read_value(cap_ptr + 0x34, "f32"))
            dist = math.hypot(x2 - x1, y2 - y1)
            if (
                abs(x1) <= _MAX_VALID_COORD
                and abs(y1) <= _MAX_VALID_COORD
                and abs(x2) <= _MAX_VALID_COORD
                and abs(y2) <= _MAX_VALID_COORD
                and 1.0 <= dist <= 1200.0
                and abs(x1 - x) <= 400.0
                and abs(y1 - y) <= 400.0
            ):
                out.append(("hit", x1, y1, r, x2, y2, "capsule"))
                continue

        out.append(("hit", x, y, r, x, y, "sphere"))
    return out


def _read_hurtbox_spheres(
    reader: MemoryReader, char_ptr: int, max_boxes: int = 24
) -> list[tuple[str, float, float, float, float, float, str]]:
    """Read hurtbox spheres from FighterData + 0x4E10."""
    root = reader.read_pointer(char_ptr + CH_HURTBOX_ARRAY)
    if not _valid_ptr(root):
        return []
    curr = reader.read_pointer(root + 0x30)
    if not _valid_ptr(curr):
        return []
    out: list[tuple[str, float, float, float, float, float, str]] = []
    for _ in range(max_boxes):
        val = reader.read_pointer(curr)
        if not _valid_ptr(val):
            break
        data = reader.read_pointer(val + 0x10)
        src = data if _valid_ptr(data) else val
        x = _clean_float(reader.read_value(src + 0x20, "f32"))
        y = _clean_float(reader.read_value(src + 0x24, "f32"))
        r = _clean_float(reader.read_value(src + 0x2C, "f32"))
        if r > 0.0 and r <= _MAX_VALID_RADIUS and abs(x) <= _MAX_VALID_COORD and abs(y) <= _MAX_VALID_COORD:
            out.append(("hurt", x, y, r, x, y, "sphere"))
        curr += 8
    return out


@dataclass
class _ResolvedFighter:
    ptr: int
    slot_index: int
    char_id: int
    assist_active: bool


class _StunFilter:
    """Rejects stale hitstun/blockstun floats left behind after stun ends in UMvC3.

    Live trace confirmed:
      - +0x415C (AirRemainingHitstun) can stay stuck at a non-zero value (e.g. 11.0/21.0)
        even while idle (action_id=0) or during blockstun.
      - On real active stun frames, either +0x414C == 1 or +0x4150 == 1 (or the timer
        actively decrements). On idle/recovery frames, both flags are 4.
    """

    def __init__(self) -> None:
        self.last_action = 0
        self.last_anim_f = -1.0
        self.last_ati_f = -1.0
        self.last_g_rem = 0.0
        self.last_a_rem = 0.0
        self.last_b_rem = 0.0
        self.g_unchanged_ticks = 0
        self.a_unchanged_ticks = 0
        self.b_unchanged_ticks = 0

    def reset(self) -> None:
        self.__init__()

    def detect_hitstop(
        self,
        action_id: int,
        anim_frame_f: float,
        ati_frame_f: float,
        has_active_ati: bool,
        frame_advanced: bool,
    ) -> bool:
        """Exact float freeze detection when sAction+0xF0 advanced but timers didn't move.

        Checks BOTH anim_frame (+0x132C) and ati_frame (+0x18BC) when ATI is active
        because live trace showed anim_frame can repeat for 1 tick while ati_frame advances.
        """
        frozen = False
        if frame_advanced and action_id != 0 and action_id == self.last_action and self.last_anim_f > 0.0:
            anim_frozen = abs(anim_frame_f - self.last_anim_f) < 0.001
            if has_active_ati and self.last_ati_f >= 0.0:
                ati_frozen = abs(ati_frame_f - self.last_ati_f) < 0.001
                frozen = anim_frozen and ati_frozen
            else:
                frozen = anim_frozen
        return frozen

    def filter(
        self,
        action_id: int,
        anim_frame_f: float,
        ati_frame_f: float,
        f414c: int,
        f4150: int,
        g_rem: float,
        a_rem: float,
        b_rem: float,
        g_tmr: float,
        a_tmr: float,
        frame_advanced: bool,
        is_hitstop: bool,
    ) -> tuple[int, int]:
        if frame_advanced:
            if action_id != self.last_action:
                self.g_unchanged_ticks = 0 if g_rem != self.last_g_rem else 3
                self.a_unchanged_ticks = 0 if a_rem != self.last_a_rem else 3
                self.b_unchanged_ticks = 0 if b_rem != self.last_b_rem else 3
            elif not is_hitstop:
                self.g_unchanged_ticks = self.g_unchanged_ticks + 1 if g_rem == self.last_g_rem else 0
                self.a_unchanged_ticks = self.a_unchanged_ticks + 1 if a_rem == self.last_a_rem else 0
                self.b_unchanged_ticks = self.b_unchanged_ticks + 1 if b_rem == self.last_b_rem else 0
            self.last_action = action_id
            self.last_anim_f = anim_frame_f
            self.last_ati_f = ati_frame_f
            self.last_g_rem = g_rem
            self.last_a_rem = a_rem
            self.last_b_rem = b_rem

        # Idle fighters (action_id=0 and both stun flags == 4) are never stunned.
        if action_id == 0 and f414c == 4 and f4150 == 4 and g_tmr <= 0.0 and a_tmr <= 0.0:
            return 0, 0

        flag_active = f414c == 1 or f4150 == 1
        active_b = b_rem if (b_rem > 0.0 and (flag_active or self.b_unchanged_ticks <= 2)) else 0.0
        active_g = g_rem if (g_rem > 0.0 and (g_tmr > 0.0 or (flag_active and self.g_unchanged_ticks <= 2))) else 0.0
        active_a = a_rem if (a_rem > 0.0 and (a_tmr > 0.0 or (flag_active and self.a_unchanged_ticks <= 2))) else 0.0

        # Active blockstun takes priority over stale air-hitstun floats (verified live!).
        if active_b > 0.0 and g_tmr <= 0.0 and a_tmr <= 0.0 and self.a_unchanged_ticks > self.b_unchanged_ticks:
            active_a = 0.0
            active_g = 0.0

        blk_rem = int(math.ceil(active_b))
        hitstun_rem = int(math.ceil(max(active_g, active_a)))
        if blk_rem > 0:
            hitstun_rem = 0
        return hitstun_rem, blk_rem


class Umvc3NativeReader:
    """Reads live P1 and P2 fighter state directly using verified UMvC3 Steam offsets."""

    def __init__(self, reader: MemoryReader) -> None:
        self.reader = reader
        self._last_game_frame: Optional[int] = None
        self._p1_stun = _StunFilter()
        self._p2_stun = _StunFilter()

    def reset_tracking(self) -> None:
        self._last_game_frame = None
        self._p1_stun.reset()
        self._p2_stun.reset()

    def _resolve_team_active(
        self,
        team_root: Optional[int],
        battle_setting: Optional[int],
        slot_base: int,
    ) -> Optional[_ResolvedFighter]:
        if not _valid_ptr(team_root):
            return None
        node = team_root
        fallback: Optional[tuple[int, int]] = None
        active: Optional[tuple[int, int]] = None
        assist_active = False

        for slot_idx in range(3):
            if not _valid_ptr(node):
                break
            char_ptr = self.reader.read_pointer(node + NODE_CHAR_DATA)
            if _valid_ptr(char_ptr):
                if fallback is None:
                    fallback = (char_ptr, slot_idx)
                tag_state = self.reader.read_value(char_ptr + CH_TAG_STATE, "u8")
                if tag_state in ACTIVE_TAG_STATES and active is None:
                    active = (char_ptr, slot_idx)
                elif tag_state == TAG_INACTIVE:
                    act = self.reader.read_value(char_ptr + CH_ACTION_ID, "i32") or 0
                    px = _clean_float(self.reader.read_value(char_ptr + CH_POS_X, "f32"))
                    pz = _clean_float(self.reader.read_value(char_ptr + CH_POS_Z, "f32"))
                    # Bench characters idle off the Z=0 fighting plane (e.g., Z=-35, -50, +150, -220).
                    if act != 0 and abs(pz) < 20.0 and abs(px) <= 1500.0:
                        assist_active = True
            node = self.reader.read_pointer(node + NODE_NEXT)

        chosen = active or fallback
        if chosen is None:
            return None
        ptr, slot_idx = chosen
        char_id = 0
        if _valid_ptr(battle_setting):
            raw_cid = self.reader.read_value(
                battle_setting + BS_CHAR_ID_BASE + (slot_base + slot_idx) * BS_CHAR_ID_STRIDE,
                "i32",
            )
            if raw_cid is not None and 0 <= raw_cid < 100:
                char_id = int(raw_cid)
        return _ResolvedFighter(ptr=ptr, slot_index=slot_idx, char_id=char_id, assist_active=assist_active)

    def _read_fighter(
        self,
        resolved: _ResolvedFighter,
        s_action: Optional[int],
        team_off: int,
        stun_filter: _StunFilter,
        frame_advanced: bool,
        include_boxes: bool = True,
    ) -> tuple[PlayerRawState, list[tuple[str, float, float, float]]]:
        ptr = resolved.ptr
        action_id = int(self.reader.read_value(ptr + CH_ACTION_ID, "i32") or 0)
        anim_frame_f = max(0.0, _clean_float(self.reader.read_value(ptr + CH_ANIM_FRAME, "f32")))
        raw_ati = self.reader.read_value(ptr + CH_ATI_ID, "i32")
        ati_id = int(raw_ati) if raw_ati is not None else -1
        frames_before_active = _clean_float(self.reader.read_value(ptr + CH_FRAMES_BEFORE_ACTIVE, "f32"))
        rem_active = _clean_float(self.reader.read_value(ptr + CH_REMAINING_ACTIVE, "f32"))
        ati_frame_f = _clean_float(self.reader.read_value(ptr + CH_ATI_FRAME, "f32"))
        f14f4 = int(self.reader.read_value(ptr + CH_AIR_GROUND_STATE, "u32") or 0)
        f14fc = int(self.reader.read_value(ptr + CH_STATE_FLAGS_14FC, "u32") or 0)

        raw_414c = self.reader.read_value(ptr + CH_HITSTUN_AIR_FLAG, "i32")
        raw_4150 = self.reader.read_value(ptr + CH_HITSTUN_GROUND_FLAG, "i32")
        f414c = int(raw_414c) if raw_414c is not None else 4
        f4150 = int(raw_4150) if raw_4150 is not None else 4
        g_hitstun_rem = max(0.0, _clean_float(self.reader.read_value(ptr + CH_HITSTUN_GROUND_REM, "f32")))
        a_hitstun_rem = max(0.0, _clean_float(self.reader.read_value(ptr + CH_HITSTUN_AIR_REM, "f32")))
        blockstun_rem = max(0.0, _clean_float(self.reader.read_value(ptr + CH_BLOCKSTUN_REM, "f32")))
        pushblock_timer = max(0.0, _clean_float(self.reader.read_value(ptr + CH_PUSHBLOCK_TIMER, "f32")))
        # Blockstun timer (if active) takes priority; clear stale hitstun timer when idle
        g_hitstun_timer = max(0.0, _clean_float(self.reader.read_value(ptr + CH_HITSTUN_GROUND_TIMER, "f32")))
        a_hitstun_timer = max(0.0, _clean_float(self.reader.read_value(ptr + CH_HITSTUN_AIR_TIMER, "f32")))

        max_hp = int(self.reader.read_value(ptr + CH_MAX_HP, "i32") or 0)
        cur_hp = int(max(0.0, _clean_float(self.reader.read_value(ptr + CH_CUR_HP, "f32"))))
        pos_x = _clean_float(self.reader.read_value(ptr + CH_POS_X, "f32"))
        pos_y = _clean_float(self.reader.read_value(ptr + CH_POS_Y, "f32"))

        meter = 0.0
        xfactor_level = 0
        if _valid_ptr(s_action):
            raw_meter = _clean_float(self.reader.read_value(s_action + team_off + TEAM_METER_OFF, "f32"))
            meter = max(0.0, min(5.0, raw_meter / 10000.0))
            xf_timer = _clean_float(self.reader.read_value(s_action + team_off + TEAM_XFACTOR_TIMER, "f32"))
            if xf_timer > 0.0:
                xfactor_level = 1

        has_active_ati = ati_id != -1 and ati_id != 0xFFFFFFFF
        # Live trace proved +0x4200 hitbox structs remain allocated during startup AND recovery!
        # Only cAtkCtrl (+0x18AC <= 0 and +0x18B0 > 0) gives exact active frames.
        hit_active = bool(has_active_ati and frames_before_active <= 0.0 and rem_active > 0.0)

        is_hitstop = stun_filter.detect_hitstop(
            action_id, anim_frame_f, ati_frame_f, has_active_ati, frame_advanced
        )
        hitstun_rem, blk_rem = stun_filter.filter(
            action_id=action_id,
            anim_frame_f=anim_frame_f,
            ati_frame_f=ati_frame_f,
            f414c=f414c,
            f4150=f4150,
            g_rem=g_hitstun_rem,
            a_rem=a_hitstun_rem,
            b_rem=blockstun_rem,
            g_tmr=g_hitstun_timer,
            a_tmr=a_hitstun_timer,
            frame_advanced=frame_advanced,
            is_hitstop=is_hitstop,
        )
        combo_timer = int(round(max(g_hitstun_timer, a_hitstun_timer))) if hitstun_rem > 0 else 0
        # True actionable recovery tail (verified on Dante 5S Rep 1 & Rep 2: 9F tail -> exact -9 on block!).
        # Frame 41 sets 0x14F4=0x00400001 and 0x14FC=0x11000000 (transition bit 0x10000000 still HIGH).
        # Frame 42 clears bit 0x10000000 leaving 0x14FC=0x01000000, matching 0x14F8 low byte 2->1 and 0x1518 flip.
        cancelable = bool(
            action_id != 0
            and not hit_active
            and (f14f4 & CH_CANCEL_TAIL_MASK_14F4) != 0
            and (f14fc & CH_CANCEL_TAIL_MASK_14FC) != 0
            and (f14fc & CH_CANCEL_TRANSITION_14FC) == 0
        )

        raw_spheres: list[tuple[str, float, float, float]] = []
        if include_boxes:
            raw_spheres.extend(_read_hurtbox_spheres(self.reader, ptr))
            if hit_active:
                raw_spheres.extend(_read_hitbox_spheres(self.reader, ptr))

        state = PlayerRawState(
            character_id=resolved.char_id,
            move_id=max(0, action_id),
            ati_id=ati_id if has_active_ati else -1,
            anim_frame=int(round(anim_frame_f)),
            hit_active=hit_active,
            armor=False,  # +0x6404/+0x640C gave false positives on live idle fighters
            cancelable=cancelable,
            cancel_flags=f14fc,
            in_hitstun=hitstun_rem > 0,
            in_blockstun=blk_rem > 0,
            hitstop_frames=1 if is_hitstop else 0,
            hitstun_remaining=hitstun_rem,
            blockstun_remaining=blk_rem,
            recovery_remaining=0,  # +0x18B8 counts UP elapsed recovery, not remaining!
            combo_timer_frames=combo_timer,
            pushblock_active=pushblock_timer > 0.0,
            xfactor_level=xfactor_level,
            health=cur_hp,
            max_health=max_hp,
            meter=meter,
            pos_x=pos_x,
            pos_y=pos_y,
            assist_active=resolved.assist_active,
        )
        return state, raw_spheres

    def _normalize_boxes(
        self,
        p1: PlayerRawState,
        p2: PlayerRawState,
        p1_spheres: list[tuple[str, float, float, float, float, float, str]],
        p2_spheres: list[tuple[str, float, float, float, float, float, str]],
    ) -> None:
        """Project UMvC3 world-space spheres/capsules with UNIFORM aspect ratio (no squishing)."""
        all_spheres = p1_spheres + p2_spheres
        if all_spheres:
            xs: list[float] = [p1.pos_x, p2.pos_x]
            ys: list[float] = [0.0, p1.pos_y, p2.pos_y]
            for _, x1, y1, r, x2, y2, _ in all_spheres:
                xs.extend((x1 - r, x1 + r, x2 - r, x2 + r))
                ys.extend((y1 - r, y1 + r, y2 - r, y2 + r))
            min_x, max_x = min(xs), max(xs)
            max_y = max(240.0, max(ys))
            mid_x = (min_x + max_x) * 0.5
            span_x = max(520.0, (max_x - min_x) * 1.18)
        else:
            mid_x = (p1.pos_x + p2.pos_x) * 0.5
            span_x = max(520.0, abs(p1.pos_x - p2.pos_x) * 1.35)
            max_y = 260.0

        # Single uniform scale so world-space spheres render as true 1:1 circles!
        # Overlay stage space is ~4.4 units wide x ~2.0 units tall (canvas ratio ~2.2:1).
        scale = min(4.0 / span_x, 1.85 / max_y)
        dist_world = abs(p1.pos_x - p2.pos_x)

        p1.facing = 1 if p1.pos_x <= p2.pos_x else -1
        p2.facing = -p1.facing

        for target, spheres in ((p1, p1_spheres), (p2, p2_spheres)):
            target.pos_x = (target.pos_x - mid_x) * scale
            target.pos_y = max(0.0, target.pos_y * scale)
            boxes: list[Box2D] = []
            for kind, x1, y1, sr, x2, y2, shape in spheres:
                nx1 = (x1 - mid_x) * scale
                ny1 = y1 * scale
                nx2 = (x2 - mid_x) * scale
                ny2 = y2 * scale
                nr = max(0.025, sr * scale)
                bx = min(nx1, nx2) - nr
                by = max(0.0, min(ny1, ny2) - nr)
                bw = abs(nx2 - nx1) + nr * 2.0
                bh = abs(ny2 - ny1) + nr * 2.0
                boxes.append(
                    Box2D(
                        kind=kind,
                        x=bx,
                        y=by,
                        w=bw,
                        h=bh,
                        label=f"dX={dist_world:.0f}" if kind == "hit" else "",
                        shape=shape,
                        cx=nx1,
                        cy=ny1,
                        r=nr,
                        cx2=nx2,
                        cy2=ny2,
                    )
                )
            target.boxes = boxes

    def read_tick(self, include_boxes: bool = True) -> tuple[Optional[GameTick], str]:
        """Read one live tick from umvc3.exe. Returns (None, status_reason) if not in a match."""
        base = self.reader.module_base
        if not self.reader.attached or base == 0:
            return None, "Not attached to umvc3.exe."

        battle_setting = self.reader.read_pointer(base + OFF_S_BATTLE_SETTING)
        if not _valid_ptr(battle_setting):
            return None, "Attached to umvc3.exe — waiting for sBattleSetting (loading…)."

        game_mode = self.reader.read_value(battle_setting + BS_GAME_MODE, "i32")
        if game_mode != 5:
            return None, f"Attached to umvc3.exe (menu/lobby, mode={game_mode}) — enter Training Mode or a Match."

        s_char = self.reader.read_pointer(base + OFF_S_CHARACTER)
        if not _valid_ptr(s_char):
            return None, "Attached to umvc3.exe — waiting for match fighters to load."

        s_action = self.reader.read_pointer(base + OFF_S_ACTION)
        p1_root = self.reader.read_pointer(s_char + SC_P1_TEAM_ROOT)
        p2_root = self.reader.read_pointer(s_char + SC_P2_TEAM_ROOT)
        p1_res = self._resolve_team_active(p1_root, battle_setting, slot_base=0)
        p2_res = self._resolve_team_active(p2_root, battle_setting, slot_base=3)
        if p1_res is None or p2_res is None:
            return None, "Attached to umvc3.exe — waiting for P1/P2 active fighters."

        # Seqlock-style atomic read: ensure sAction+0xF0 did not tick mid-read (prevents torn snapshots).
        game_frame = 0
        frame_advanced = True
        p1 = None
        p2 = None
        p1_spheres: list[tuple[str, float, float, float]] = []
        p2_spheres: list[tuple[str, float, float, float]] = []

        for _attempt in range(3):
            raw_gf_before = (
                self.reader.read_value(s_action + SA_GAME_FRAME, "u32") if _valid_ptr(s_action) else None
            )
            if raw_gf_before is None:
                game_frame = (self._last_game_frame or 0) + 1
                frame_advanced = True
            else:
                game_frame = int(raw_gf_before)
                frame_advanced = self._last_game_frame is None or game_frame != self._last_game_frame

            p1, p1_spheres = self._read_fighter(
                p1_res, s_action, SA_TEAM1_OFF, self._p1_stun, frame_advanced, include_boxes=include_boxes
            )
            p2, p2_spheres = self._read_fighter(
                p2_res, s_action, SA_TEAM2_OFF, self._p2_stun, frame_advanced, include_boxes=include_boxes
            )

            if raw_gf_before is None:
                break
            raw_gf_after = self.reader.read_value(s_action + SA_GAME_FRAME, "u32")
            if raw_gf_after == raw_gf_before:
                break

        self._last_game_frame = game_frame
        assert p1 is not None and p2 is not None

        self._normalize_boxes(p1, p2, p1_spheres, p2_spheres)

        # Stale check uses exact 60Hz global match counter; allow same-frame reads to return cleanly.
        tick = GameTick(
            tick_index=game_frame,
            game_frame=game_frame,
            p1=p1,
            p2=p2,
            is_demo=False,
            source="live",
        )
        return (
            tick,
            f"Live UMvC3 Steam (Timestone-safe) · PID {self.reader.pid} @ 0x{base:X} ({self.reader.backend_name})",
        )
