"""60Hz frame data analysis engine tailored for UMvC3 mechanics."""

from __future__ import annotations

import copy
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

from .models import (
    EngineSnapshot,
    FighterHudState,
    FrameKind,
    FrameSample,
    GameTick,
    MoveRecord,
    PlayerRawState,
)
from .movelist import MoveDatabase


def estimate_umvc3_hsd(combo_timer_frames: int) -> tuple[float, str]:
    """Estimate UMvC3 hitstun deterioration (HSD) factor from active combo duration.

    UMvC3 uses time-based hitstun deterioration rather than purely hit count.
    This heuristic gives an approximate indicator when exact internal HSD float
    memory offsets are not yet calibrated.
    """
    if combo_timer_frames <= 0:
        return 1.0, "Fresh"
    seconds = combo_timer_frames / 60.0
    if seconds < 2.0:
        return 1.0, "Fresh"
    if seconds < 4.0:
        return 0.85, "Light Decay"
    if seconds < 6.0:
        return 0.70, "Moderate"
    if seconds < 8.5:
        return 0.55, "Heavy"
    if seconds < 11.0:
        return 0.40, "Severe"
    return 0.25, "Max Decay"


def hsd_label_from_factor(factor: float) -> str:
    if factor >= 0.95:
        return "Fresh"
    if factor >= 0.80:
        return "Light Decay"
    if factor >= 0.65:
        return "Moderate"
    if factor >= 0.50:
        return "Heavy"
    if factor >= 0.35:
        return "Severe"
    return "Max Decay"


@dataclass
class _FighterTracker:
    side: str
    timeline: deque[FrameSample] = field(default_factory=lambda: deque(maxlen=90))
    current_move: Optional[MoveRecord] = None
    last_move: Optional[MoveRecord] = None
    prev_raw: Optional[PlayerRawState] = None
    prev_kind: FrameKind = FrameKind.IDLE
    move_phase: str = "idle"  # "idle" | "startup" | "active" | "recovery"
    actionable_tick: Optional[int] = None
    last_stun_end_tick: Optional[int] = None
    stun_duration_counter: int = 0
    current_hitstun_total: int = 0
    current_blockstun_total: int = 0
    inferred_combo_hits: int = 0
    inferred_combo_timer: int = 0
    last_gap: Optional[int] = None
    pending_advantage_move: Optional[MoveRecord] = None
    pending_opp_stun_start: bool = False
    self_returned_idle_tick: Optional[int] = None
    opp_returned_idle_tick: Optional[int] = None


def _is_attack_kind(kind: FrameKind) -> bool:
    return kind in (FrameKind.STARTUP, FrameKind.ACTIVE, FrameKind.RECOVERY, FrameKind.CANCELABLE, FrameKind.THROW)


def _is_actionable(kind: FrameKind) -> bool:
    return kind in (FrameKind.IDLE, FrameKind.MOVEMENT)


def _is_stun(kind: FrameKind) -> bool:
    return kind in (FrameKind.HITSTUN, FrameKind.BLOCKSTUN)


class FrameDataEngine:
    """Tracks P1 and P2 frame timelines, numeric properties, advantage, gaps, and HSD."""

    def __init__(
        self,
        move_db: Optional[MoveDatabase] = None,
        timeline_len: int = 72,
        history_len: int = 16,
    ) -> None:
        self.move_db = move_db or MoveDatabase()
        self.timeline_len = timeline_len
        self.history_len = history_len
        self.p1 = _FighterTracker(side="P1", timeline=deque(maxlen=timeline_len))
        self.p2 = _FighterTracker(side="P2", timeline=deque(maxlen=timeline_len))
        self.move_history: deque[MoveRecord] = deque(maxlen=history_len)
        self.tick_count = 0
        self.last_game_frame = 0
        self.rollback_events = 0
        self._checkpoints: deque[tuple[int, int, _FighterTracker, _FighterTracker, deque[MoveRecord]]] = deque(maxlen=20)
        self._last_snapshot: Optional[EngineSnapshot] = None

    def reset(self) -> None:
        self.p1 = _FighterTracker(side="P1", timeline=deque(maxlen=self.timeline_len))
        self.p2 = _FighterTracker(side="P2", timeline=deque(maxlen=self.timeline_len))
        self.move_history.clear()
        self.tick_count = 0
        self.last_game_frame = 0
        self._checkpoints.clear()
        self._last_snapshot = None

    def _save_checkpoint(self, game_frame: int) -> None:
        self._checkpoints.append(
            (
                game_frame,
                self.tick_count,
                copy.deepcopy(self.p1),
                copy.deepcopy(self.p2),
                copy.deepcopy(self.move_history),
            )
        )

    def _rewind_before(self, target_game_frame: int) -> bool:
        """Restore the latest checkpoint strictly before `target_game_frame`."""
        while self._checkpoints and self._checkpoints[-1][0] >= target_game_frame:
            self._checkpoints.pop()
        if not self._checkpoints:
            return False
        gf, tc, p1_cp, p2_cp, hist_cp = self._checkpoints[-1]
        self.last_game_frame = gf
        self.tick_count = tc
        self.p1 = copy.deepcopy(p1_cp)
        self.p2 = copy.deepcopy(p2_cp)
        self.move_history = copy.deepcopy(hist_cp)
        return True

    def _classify_state(self, raw: PlayerRawState, tracker: _FighterTracker) -> tuple[FrameKind, bool]:
        """Classify fighter state for this tick and detect hitstop freeze frames."""
        is_hitstop = raw.hitstop_frames > 0
        if not is_hitstop and tracker.prev_raw is not None:
            prev = tracker.prev_raw
            same_anim = raw.move_id == prev.move_id and raw.anim_frame == prev.anim_frame
            same_stun = (
                raw.hitstun_remaining == prev.hitstun_remaining
                and raw.blockstun_remaining == prev.blockstun_remaining
            )
            if (
                same_anim
                and same_stun
                and (raw.in_hitstun or raw.in_blockstun or raw.hit_active or raw.throw_active)
                and raw.anim_frame > 0
            ):
                is_hitstop = True

        if raw.in_superflash:
            return FrameKind.SUPERFLASH, False
        if raw.in_hitstun or raw.hitstun_remaining > 0:
            return FrameKind.HITSTUN, is_hitstop
        if raw.in_blockstun or raw.blockstun_remaining > 0:
            return FrameKind.BLOCKSTUN, is_hitstop
        if raw.invulnerable and raw.move_id == 0:
            return FrameKind.INVULN, is_hitstop
        if raw.armor and raw.move_id == 0:
            return FrameKind.ARMOR, is_hitstop
        if raw.move_id == 0:
            if tracker.prev_raw is not None and (
                abs(raw.pos_x - tracker.prev_raw.pos_x) > 0.01
                or abs(raw.pos_y - tracker.prev_raw.pos_y) > 0.01
            ):
                return FrameKind.MOVEMENT, False
            return FrameKind.IDLE, False
        if raw.throw_active:
            return FrameKind.THROW, is_hitstop
        if raw.hit_active:
            return FrameKind.ACTIVE, is_hitstop
        if tracker.move_phase in ("active", "recovery") and tracker.current_move and tracker.current_move.move_id == raw.move_id:
            if raw.cancelable:
                return FrameKind.CANCELABLE, is_hitstop
            return FrameKind.RECOVERY, is_hitstop
        if raw.invulnerable:
            return FrameKind.INVULN, is_hitstop
        if raw.armor:
            return FrameKind.ARMOR, is_hitstop
        return FrameKind.STARTUP, is_hitstop

    def _finalize_move(self, tracker: _FighterTracker, cancelled: bool = False) -> None:
        mv = tracker.current_move
        if mv is None:
            return
        mv.cancelled = cancelled
        if cancelled and mv.outcome == "whiff":
            mv.outcome = "cancel"
        mv.finished = True
        tracker.last_move = mv
        # Avoid spamming duplicate idle entries
        if mv.total > 0:
            self.move_history.appendleft(mv)
        tracker.current_move = None
        tracker.move_phase = "idle"

    def _update_fighter_move(
        self,
        tracker: _FighterTracker,
        raw: PlayerRawState,
        kind: FrameKind,
        is_hitstop: bool,
        tick: int,
    ) -> None:
        prev_raw = tracker.prev_raw
        char_name = self.move_db.character_name(raw.character_id, raw.character_name)
        is_new_move_id = raw.move_id != 0 and (
            tracker.current_move is None or tracker.current_move.move_id != raw.move_id
        )
        is_anim_restart = (
            raw.move_id != 0
            and tracker.current_move is not None
            and tracker.current_move.move_id == raw.move_id
            and prev_raw is not None
            and raw.anim_frame < prev_raw.anim_frame
            and not is_hitstop
        )

        # Attack ended cleanly back to idle/movement/stun
        if raw.move_id == 0 or _is_stun(kind):
            if tracker.current_move is not None:
                self._finalize_move(tracker, cancelled=False)
            if _is_actionable(kind) and tracker.self_returned_idle_tick is None:
                tracker.self_returned_idle_tick = tick
            return

        # Starting or cancelling into a new move
        if is_new_move_id or is_anim_restart:
            if tracker.current_move is not None:
                self._finalize_move(tracker, cancelled=True)
            mv_name = self.move_db.move_name(raw.character_id, raw.move_id, raw.ati_id)
            tracker.current_move = MoveRecord(
                side=tracker.side,
                move_id=raw.move_id,
                move_name=mv_name,
                character_name=char_name,
                start_tick=tick,
                character_id=raw.character_id,
            )
            tracker.move_phase = "startup"
            tracker.self_returned_idle_tick = None

        mv = tracker.current_move
        if mv is None:
            return

        # Upgrade move name live if AtiID appears after frame 1 of an action
        if raw.ati_id >= 0 and mv.move_name.startswith("Move 0x"):
            better = self.move_db.move_name(raw.character_id, raw.move_id, raw.ati_id)
            if not better.startswith("Move 0x"):
                mv.move_name = better

        # Hitstop freezes animation progress — record separately without inflating startup/active/recovery.
        if is_hitstop:
            mv.hitstop_total += 1
            return

        # Superflash does not count as normal startup/recovery frames.
        if kind == FrameKind.SUPERFLASH:
            return

        mv.total += 1

        if kind in (FrameKind.ACTIVE, FrameKind.THROW):
            if mv.startup is None:
                mv.startup = mv.total
            mv.active += 1
            tracker.move_phase = "active"
            if kind == FrameKind.THROW and mv.outcome == "whiff":
                mv.outcome = "throw"
        elif tracker.move_phase in ("active", "recovery") or kind in (FrameKind.RECOVERY, FrameKind.CANCELABLE):
            mv.recovery += 1
            if kind == FrameKind.CANCELABLE:
                mv.cancel_frames += 1
                if mv.first_cancelable_frame is None:
                    mv.first_cancelable_frame = tick
            else:
                mv.first_cancelable_frame = None
            tracker.move_phase = "recovery"
        else:
            # Startup (including invuln/armor frames during startup)
            tracker.move_phase = "startup"

    def _update_stun_and_combo(
        self,
        defender: _FighterTracker,
        def_raw: PlayerRawState,
        def_kind: FrameKind,
        def_hitstop: bool,
        attacker: _FighterTracker,
        att_raw: PlayerRawState,
        tick: int,
    ) -> None:
        was_stun = _is_stun(defender.prev_kind)
        is_stun = _is_stun(def_kind)

        if is_stun:
            if not was_stun:
                # Fresh stun entered!
                if defender.last_stun_end_tick is not None:
                    gap = tick - defender.last_stun_end_tick
                    if 0 <= gap <= 30:
                        defender.last_gap = gap
                    else:
                        defender.last_gap = None
                else:
                    defender.last_gap = None
                defender.stun_duration_counter = 0
                defender.opp_returned_idle_tick = None

                if def_kind == FrameKind.HITSTUN:
                    defender.inferred_combo_hits += 1
                else:
                    defender.inferred_combo_hits = 0
                    defender.inferred_combo_timer = 0

                # Link attacker's current move to this stun event
                att_mv = attacker.current_move or attacker.last_move
                if att_mv is not None:
                    att_mv.outcome = "hit" if def_kind == FrameKind.HITSTUN else "block"
                    att_mv.gap = defender.last_gap
                    if def_raw.combo_hits > 0:
                        att_mv.combo_hits_at_hit = def_raw.combo_hits
                    elif defender.inferred_combo_hits > 0:
                        att_mv.combo_hits_at_hit = defender.inferred_combo_hits
                    hsd_val, hsd_lbl = self._compute_hsd(def_raw, defender)
                    att_mv.hsd_label = hsd_lbl
                    attacker.pending_advantage_move = att_mv
                    attacker.pending_opp_stun_start = True
                    attacker.self_returned_idle_tick = None
                    attacker.opp_returned_idle_tick = None

            # Re-hit during existing hitstun/blockstun (combo continuation / true blockstring)
            elif def_hitstop and not (defender.prev_raw and defender.prev_raw.hitstop_frames > 0):
                if def_kind == FrameKind.HITSTUN:
                    defender.inferred_combo_hits += 1
                defender.last_gap = 0
                defender.stun_duration_counter = 0
                att_mv = attacker.current_move or attacker.last_move
                if att_mv is not None:
                    att_mv.outcome = "hit" if def_kind == FrameKind.HITSTUN else "block"
                    att_mv.gap = 0
                    hsd_val, hsd_lbl = self._compute_hsd(def_raw, defender)
                    att_mv.hsd_label = hsd_lbl
                    attacker.pending_advantage_move = att_mv
                    attacker.pending_opp_stun_start = True
                    attacker.self_returned_idle_tick = None
                    attacker.opp_returned_idle_tick = None

            if not def_hitstop:
                defender.stun_duration_counter += 1
                if def_kind == FrameKind.HITSTUN:
                    defender.inferred_combo_timer += 1
                    defender.current_hitstun_total = max(
                        defender.stun_duration_counter + def_raw.hitstun_remaining,
                        defender.current_hitstun_total,
                    )
                    if attacker.pending_advantage_move:
                        attacker.pending_advantage_move.hitstun_total = max(
                            attacker.pending_advantage_move.hitstun_total,
                            defender.stun_duration_counter + def_raw.hitstun_remaining,
                        )
                elif def_kind == FrameKind.BLOCKSTUN:
                    defender.current_blockstun_total = max(
                        defender.stun_duration_counter + def_raw.blockstun_remaining,
                        defender.current_blockstun_total,
                    )
                    if attacker.pending_advantage_move:
                        attacker.pending_advantage_move.blockstun_total = max(
                            attacker.pending_advantage_move.blockstun_total,
                            defender.stun_duration_counter + def_raw.blockstun_remaining,
                        )

            # Live estimate if both remaining counters are provided by game memory / simulator
            if attacker.pending_advantage_move is not None:
                rem_stun = (
                    def_raw.hitstun_remaining
                    if def_kind == FrameKind.HITSTUN
                    else def_raw.blockstun_remaining
                )
                if rem_stun > 0 and att_raw.recovery_remaining >= 0 and (
                    att_raw.recovery_remaining > 0 or attacker.current_move is None
                ):
                    est = rem_stun - att_raw.recovery_remaining
                    if attacker.pending_advantage_move.advantage_source != "measured":
                        attacker.pending_advantage_move.advantage = est
                        attacker.pending_advantage_move.advantage_source = "estimated"

        else:
            if was_stun:
                defender.last_stun_end_tick = tick
                defender.current_hitstun_total = 0
                defender.current_blockstun_total = 0
                defender.inferred_combo_hits = 0
                defender.inferred_combo_timer = 0
                attacker.opp_returned_idle_tick = tick

        # Exact measured advantage once both attacker and defender are actionable again.
        if attacker.pending_advantage_move is not None and attacker.pending_opp_stun_start:
            att_mv = attacker.pending_advantage_move
            att_idle = attacker.self_returned_idle_tick
            opp_idle = attacker.opp_returned_idle_tick
            if att_idle is not None and opp_idle is not None:
                # Positive = attacker recovered BEFORE defender (frame advantage).
                raw_adv = opp_idle - att_idle
                att_mv.raw_advantage = raw_adv
                # Prefer exact first trailing actionable frame so skipped polls cannot shift advantage by 1F.
                if att_mv.first_cancelable_frame is not None:
                    att_mv.advantage = opp_idle - att_mv.first_cancelable_frame
                else:
                    att_mv.advantage = raw_adv + att_mv.cancel_frames
                att_mv.advantage_source = "measured"
                attacker.pending_advantage_move = None
                attacker.pending_opp_stun_start = False

    def _compute_hsd(self, raw: PlayerRawState, tracker: _FighterTracker) -> tuple[float, str]:
        if raw.hsd_factor is not None:
            factor = max(0.0, min(1.0, float(raw.hsd_factor)))
            return factor, hsd_label_from_factor(factor)
        timer = raw.combo_timer_frames if raw.combo_timer_frames > 0 else tracker.inferred_combo_timer
        return estimate_umvc3_hsd(timer)

    def _build_fighter_hud(self, tracker: _FighterTracker, raw: PlayerRawState) -> FighterHudState:
        mv = tracker.current_move or tracker.last_move
        char_name = self.move_db.character_name(raw.character_id, raw.character_name)
        move_id = raw.move_id if raw.move_id != 0 else (mv.move_id if mv else 0)
        move_name = (
            self.move_db.move_name(raw.character_id, raw.move_id, raw.ati_id)
            if raw.move_id != 0
            else (mv.move_name if mv else "Idle")
        )
        hsd_factor, hsd_stage = self._compute_hsd(raw, tracker)
        hsd_source = "memory" if raw.hsd_factor is not None else "estimated"
        combo_hits = raw.combo_hits if raw.combo_hits > 0 else tracker.inferred_combo_hits
        combo_timer = raw.combo_timer_frames if raw.combo_timer_frames > 0 else tracker.inferred_combo_timer
        display_kind = (
            FrameKind.HITSTOP.value
            if tracker.timeline and tracker.timeline[-1].is_hitstop
            else tracker.prev_kind.value
        )
        return FighterHudState(
            side=tracker.side,
            character_id=raw.character_id,
            character_name=char_name,
            current_kind=display_kind,
            move_id=move_id,
            move_id_hex=f"0x{move_id:04X}",
            move_name=move_name,
            anim_frame=raw.anim_frame,
            startup=mv.startup if mv else None,
            active=mv.active if mv else 0,
            recovery=mv.recovery if mv else 0,
            cancel_frames=mv.cancel_frames if mv else 0,
            total=mv.total if mv else 0,
            advantage=mv.advantage if mv else None,
            raw_advantage=mv.raw_advantage if mv else None,
            advantage_source=mv.advantage_source if mv else "none",
            outcome=mv.outcome if mv else "whiff",
            hitstop_frames=raw.hitstop_frames,
            hitstun_remaining=raw.hitstun_remaining,
            hitstun_total=tracker.current_hitstun_total,
            blockstun_remaining=raw.blockstun_remaining,
            blockstun_total=tracker.current_blockstun_total,
            gap=tracker.last_gap,
            combo_hits=combo_hits,
            combo_timer_frames=combo_timer,
            hsd_factor=round(hsd_factor, 2),
            hsd_stage=hsd_stage,
            hsd_source=hsd_source,
            pushblock_active=raw.pushblock_active,
            xfactor_level=raw.xfactor_level,
            health=raw.health,
            max_health=raw.max_health,
            meter=round(raw.meter, 2),
            pos_x=round(raw.pos_x, 2),
            pos_y=round(raw.pos_y, 2),
            facing=raw.facing,
            assist_active=raw.assist_active,
            timeline=[s.to_dict() for s in tracker.timeline],
            boxes=[b.to_dict() for b in raw.boxes],
        )

    def step(
        self,
        game_tick: GameTick,
        *,
        mode: str = "demo",
        platform_name: str = "linux",
        process_name: str = "umvc3.exe",
        pid: Optional[int] = None,
        profile_name: str = "umvc3_steam",
        profile_verified: bool = False,
        calibrated_fields: int = 0,
        total_fields: int = 0,
        paused: bool = False,
        status_message: str = "",
        hitbox_integration: Optional[dict[str, Any]] = None,
    ) -> EngineSnapshot:
        """Advance the frame analyzer by one 60Hz tick and return the HUD snapshot."""
        # Timestone rollback safety for live memory ticks:
        if game_tick.source == "live" and self._last_snapshot is not None:
            if game_tick.game_frame == self.last_game_frame:
                # Duplicate frame (game paused / polling faster than 60Hz) — do not double-count.
                self._last_snapshot.timestamp_ms = int(time.time() * 1000)
                self._last_snapshot.paused = paused
                self._last_snapshot.status_message = status_message
                self._last_snapshot.rollback_events = self.rollback_events
                return self._last_snapshot
            if game_tick.game_frame < self.last_game_frame:
                delta = self.last_game_frame - game_tick.game_frame
                if delta <= 15:
                    # Short backward jump = rollback netcode re-simulation (e.g., Timestone).
                    self.rollback_events += 1
                    if not self._rewind_before(game_tick.game_frame):
                        self.reset()
                else:
                    # Large backward jump = training reset / rematch.
                    self.reset()

        self.tick_count += 1
        t = self.tick_count
        self.last_game_frame = game_tick.game_frame

        p1_kind, p1_stop = self._classify_state(game_tick.p1, self.p1)
        p2_kind, p2_stop = self._classify_state(game_tick.p2, self.p2)

        # Use exact game_frame as the time base for idle/stun exit ticks so skipped polls
        # cannot introduce a 1-frame advantage measurement error.
        ref_frame = game_tick.game_frame if game_tick.source == "live" else t

        self._update_fighter_move(self.p1, game_tick.p1, p1_kind, p1_stop, ref_frame)
        self._update_fighter_move(self.p2, game_tick.p2, p2_kind, p2_stop, ref_frame)

        self._update_stun_and_combo(self.p2, game_tick.p2, p2_kind, p2_stop, self.p1, game_tick.p1, ref_frame)
        self._update_stun_and_combo(self.p1, game_tick.p1, p1_kind, p1_stop, self.p2, game_tick.p2, ref_frame)

        self.p1.timeline.append(
            FrameSample(
                tick=t,
                kind=FrameKind.HITSTOP.value if p1_stop else p1_kind.value,
                move_id=game_tick.p1.move_id,
                anim_frame=game_tick.p1.anim_frame,
                is_hitstop=p1_stop,
            )
        )
        self.p2.timeline.append(
            FrameSample(
                tick=t,
                kind=FrameKind.HITSTOP.value if p2_stop else p2_kind.value,
                move_id=game_tick.p2.move_id,
                anim_frame=game_tick.p2.anim_frame,
                is_hitstop=p2_stop,
            )
        )

        self.p1.prev_raw = game_tick.p1
        self.p1.prev_kind = p1_kind
        self.p2.prev_raw = game_tick.p2
        self.p2.prev_kind = p2_kind

        # Include in-progress move at top of history view cleanly
        history_dicts = [m.to_dict() for m in self.move_history]

        snap = EngineSnapshot(
            tick=t,
            game_frame=game_tick.game_frame,
            timestamp_ms=int(time.time() * 1000),
            mode=mode,
            platform=platform_name,
            process_name=process_name,
            pid=pid,
            profile_name=profile_name,
            profile_verified=profile_verified,
            calibrated_fields=calibrated_fields,
            total_fields=total_fields,
            paused=paused,
            fps_target=60,
            p1=self._build_fighter_hud(self.p1, game_tick.p1),
            p2=self._build_fighter_hud(self.p2, game_tick.p2),
            move_history=history_dicts,
            status_message=status_message,
            hitbox_integration=hitbox_integration or {},
            rollback_events=self.rollback_events,
        )
        if game_tick.source == "live":
            self._save_checkpoint(game_tick.game_frame)
        self._last_snapshot = snap
        return snap
