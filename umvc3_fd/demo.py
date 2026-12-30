"""Realistic 60Hz UMvC3 demo simulator for testing the overlay without a live game."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .models import Box2D, GameTick, PlayerRawState


@dataclass
class _ActiveMove:
    move_id: int
    startup: int
    active: int
    recovery: int
    hitstop: int
    hitstun: int
    blockstun: int
    outcome: str  # "hit" | "block" | "whiff"
    cancel_at: Optional[int] = None
    pushblock: bool = False
    is_super: bool = False
    reach: float = 1.0
    box_y: float = 1.0
    box_h: float = 0.55
    frame: int = 0
    contact_done: bool = False


class Umvc3DemoSimulator:
    """Loops curated UMvC3-style exchanges (plus-frame jabs, frametraps, chains, HSD, whiff punish)."""

    def __init__(self) -> None:
        self.tick = 0
        self.game_frame = 1000
        self._script = self._build_script()
        self._cursor = 0
        self._wait_frames = 18
        self.p1_move: Optional[_ActiveMove] = None
        self.p2_move: Optional[_ActiveMove] = None
        self.p1_hitstop = 0
        self.p2_hitstop = 0
        self.p2_hitstun = 0
        self.p2_blockstun = 0
        self.p1_hitstun = 0
        self.p1_blockstun = 0
        self.p2_combo_hits = 0
        self.p2_combo_timer = 0
        self.p2_pushblock = False
        self.p1_health = 1_000_000
        self.p2_health = 900_000
        self.p1_meter = 2.4
        self.p2_meter = 1.6
        self.p1_x = -0.58
        self.p2_x = 0.58
        self.assist_frames = 0
        self.superflash_frames = 0

    def _build_script(self) -> list[dict]:
        return [
            # Scenario 1: Blockstring with cr.L (+2) -> 2-frame frametrap into cr.M -> pushblock H
            {
                "side": "P1",
                "move": _ActiveMove(0x0101, 5, 3, 9, 6, 15, 14, "block", reach=0.82, box_y=0.58, box_h=0.35),
                "wait_after": 12,
            },
            {
                "side": "P1",
                "move": _ActiveMove(0x0102, 7, 4, 15, 8, 22, 17, "block", pushblock=True, reach=1.08, box_y=0.72, box_h=0.45),
                "wait_after": 32,
            },
            # Scenario 2: Magic series chain L -> M -> H -> S -> Special (combo + HSD growth)
            {
                "side": "P1",
                "move": _ActiveMove(0x0101, 5, 3, 9, 6, 18, 12, "hit", cancel_at=7, reach=0.82, box_y=0.58, box_h=0.35),
                "wait_after": 0,
            },
            {
                "side": "P1",
                "move": _ActiveMove(0x0102, 7, 4, 14, 8, 26, 15, "hit", cancel_at=10, reach=1.08, box_y=0.72, box_h=0.45),
                "wait_after": 0,
            },
            {
                "side": "P1",
                "move": _ActiveMove(0x0103, 9, 5, 20, 10, 32, 19, "hit", cancel_at=13, reach=1.28, box_y=0.95, box_h=0.62),
                "wait_after": 0,
            },
            {
                "side": "P1",
                "move": _ActiveMove(0x0201, 12, 6, 22, 11, 38, 20, "hit", reach=1.32, box_y=1.05, box_h=0.82),
                "wait_after": 0,
                "assist": True,
            },
            # Scenario 3: Superflash Hyper finisher demonstration
            {
                "side": "P1",
                "move": _ActiveMove(0x0401, 6, 14, 24, 12, 48, 28, "hit", is_super=True, reach=1.45, box_y=0.92, box_h=0.88),
                "wait_after": 54,
            },
            # Scenario 4: P1 whiffs heavy, P2 whiff-punishes!
            {
                "side": "P1",
                "move": _ActiveMove(0x0103, 10, 4, 26, 0, 0, 0, "whiff", reach=0.95, box_y=0.92, box_h=0.58),
                "wait_after": 22,
            },
            {
                "side": "P2",
                "move": _ActiveMove(0x0301, 6, 4, 16, 9, 28, 16, "hit", reach=1.25, box_y=0.98, box_h=0.68),
                "wait_after": 44,
            },
        ]

    def _clone_move(self, mv: _ActiveMove) -> _ActiveMove:
        return _ActiveMove(
            move_id=mv.move_id,
            startup=mv.startup,
            active=mv.active,
            recovery=mv.recovery,
            hitstop=mv.hitstop,
            hitstun=mv.hitstun,
            blockstun=mv.blockstun,
            outcome=mv.outcome,
            cancel_at=mv.cancel_at,
            pushblock=mv.pushblock,
            is_super=mv.is_super,
            reach=mv.reach,
            box_y=mv.box_y,
            box_h=mv.box_h,
        )

    def _make_boxes(
        self,
        origin_x: float,
        facing: int,
        mv: Optional[_ActiveMove],
        active: bool,
        in_stun: bool,
    ) -> list[Box2D]:
        boxes = [
            Box2D(kind="push", x=origin_x - 0.24, y=0.0, w=0.48, h=1.35, label="push"),
            Box2D(
                kind="hurt",
                x=origin_x - (0.34 if in_stun else 0.30),
                y=0.05,
                w=0.68 if in_stun else 0.60,
                h=1.78,
                label="hurt_body",
            ),
        ]
        if active and mv is not None:
            hx = origin_x + (0.18 if facing > 0 else -0.18 - mv.reach * 0.72)
            boxes.append(
                Box2D(
                    kind="hit",
                    x=hx,
                    y=mv.box_y,
                    w=mv.reach * 0.72,
                    h=mv.box_h,
                    label=f"hit_0x{mv.move_id:04X}",
                )
            )
            # Extended limb hurtbox during active frames
            boxes.append(
                Box2D(
                    kind="hurt",
                    x=hx + (0.04 if facing > 0 else -0.04),
                    y=mv.box_y + 0.05,
                    w=mv.reach * 0.64,
                    h=max(0.28, mv.box_h - 0.1),
                    label="hurt_limb",
                )
            )
        return boxes

    def reset(self) -> None:
        self.__init__()

    def next_tick(self) -> GameTick:
        self.tick += 1
        self.game_frame += 1

        if self.superflash_frames > 0:
            self.superflash_frames -= 1
            return self._build_tick(superflash=True)

        # Spawn next scripted action
        if self.p1_move is None and self.p2_move is None and self.p1_hitstop == 0 and self.p2_hitstop == 0:
            if self._wait_frames > 0:
                self._wait_frames -= 1
            else:
                item = self._script[self._cursor]
                self._cursor = (self._cursor + 1) % len(self._script)
                mv = self._clone_move(item["move"])
                if item.get("assist"):
                    self.assist_frames = 42
                if mv.is_super:
                    self.superflash_frames = 14
                    self.p1_meter = max(0.0, self.p1_meter - 1.0)
                if item["side"] == "P1":
                    self.p1_move = mv
                else:
                    self.p2_move = mv
                self._wait_frames = item.get("wait_after", 20)

        # Check cancel into next scripted P1 move
        if self.p1_move is not None and self.p1_move.cancel_at is not None and self.p1_hitstop == 0:
            if self.p1_move.frame >= self.p1_move.cancel_at:
                nxt = self._script[self._cursor]
                if nxt["side"] == "P1":
                    self._cursor = (self._cursor + 1) % len(self._script)
                    mv = self._clone_move(nxt["move"])
                    if nxt.get("assist"):
                        self.assist_frames = 42
                    if mv.is_super:
                        self.superflash_frames = 14
                    self.p1_move = mv
                    self._wait_frames = nxt.get("wait_after", 20)

        if self.assist_frames > 0:
            self.assist_frames -= 1

        # Advance hitstop
        p1_frozen = self.p1_hitstop > 0
        p2_frozen = self.p2_hitstop > 0
        if p1_frozen:
            self.p1_hitstop -= 1
        if p2_frozen:
            self.p2_hitstop -= 1

        # Advance P1 move (apply hitstop starting the tick after contact so active frame counts cleanly)
        p1_active = False
        p1_rec_rem = 0
        pending_p1_stop = 0
        pending_p2_stop = 0
        if self.p1_move is not None:
            mv = self.p1_move
            total = max(1, mv.startup - 1) + mv.active + mv.recovery
            if not p1_frozen:
                mv.frame += 1
            p1_active = mv.startup <= mv.frame < mv.startup + mv.active
            p1_rec_rem = max(0, total - mv.frame)
            if p1_active and not mv.contact_done and mv.outcome in ("hit", "block"):
                mv.contact_done = True
                pending_p1_stop = max(pending_p1_stop, mv.hitstop)
                pending_p2_stop = max(pending_p2_stop, mv.hitstop)
                if mv.outcome == "hit":
                    hsd = self._current_hsd()
                    scaled_stun = max(8, int(round(mv.hitstun * hsd)))
                    self.p2_hitstun = scaled_stun
                    self.p2_blockstun = 0
                    self.p2_combo_hits += 1
                    self.p2_health = max(100_000, self.p2_health - 48_000)
                    self.p1_meter = min(5.0, self.p1_meter + 0.18)
                else:
                    self.p2_blockstun = mv.blockstun
                    self.p2_hitstun = 0
                    self.p2_pushblock = mv.pushblock
                    self.p1_meter = min(5.0, self.p1_meter + 0.08)
            if mv.frame >= total and not p1_frozen:
                self.p1_move = None
                p1_active = False
                p1_rec_rem = 0

        # Advance P2 move
        p2_active = False
        p2_rec_rem = 0
        if self.p2_move is not None:
            mv = self.p2_move
            total = max(1, mv.startup - 1) + mv.active + mv.recovery
            if not p2_frozen:
                mv.frame += 1
            p2_active = mv.startup <= mv.frame < mv.startup + mv.active
            p2_rec_rem = max(0, total - mv.frame)
            if p2_active and not mv.contact_done and mv.outcome in ("hit", "block"):
                mv.contact_done = True
                pending_p1_stop = max(pending_p1_stop, mv.hitstop)
                pending_p2_stop = max(pending_p2_stop, mv.hitstop)
                self.p1_hitstun = mv.hitstun
                self.p1_health = max(100_000, self.p1_health - 55_000)
                self.p2_meter = min(5.0, self.p2_meter + 0.22)
            if mv.frame >= total and not p2_frozen:
                self.p2_move = None
                p2_active = False
                p2_rec_rem = 0

        tick = self._build_tick(
            superflash=False,
            p1_active=p1_active,
            p2_active=p2_active,
            p1_rec_rem=p1_rec_rem,
            p2_rec_rem=p2_rec_rem,
        )

        # Advance stun counters when not frozen
        if not p2_frozen and pending_p2_stop == 0:
            if self.p2_hitstun > 0:
                self.p2_hitstun -= 1
                self.p2_combo_timer += 1
                if self.p2_hitstun == 0:
                    self.p2_combo_hits = 0
                    self.p2_combo_timer = 0
            if self.p2_blockstun > 0:
                self.p2_blockstun -= 1
                if self.p2_blockstun == 0:
                    self.p2_pushblock = False

        if not p1_frozen and pending_p1_stop == 0 and self.p1_hitstun > 0:
            self.p1_hitstun -= 1

        if pending_p1_stop > 0:
            self.p1_hitstop = pending_p1_stop
        if pending_p2_stop > 0:
            self.p2_hitstop = pending_p2_stop

        # Gentle health refill between loops
        if self.p1_hitstun == 0 and self.p2_hitstun == 0 and self._cursor == 0 and self._wait_frames == 10:
            self.p1_health = 1_000_000
            self.p2_health = 900_000

        return tick

    def _current_hsd(self) -> float:
        sec = self.p2_combo_timer / 60.0
        if sec < 2.0:
            return 1.0
        if sec < 4.0:
            return 0.85
        if sec < 6.0:
            return 0.70
        return 0.55

    def _build_tick(
        self,
        superflash: bool,
        p1_active: bool = False,
        p2_active: bool = False,
        p1_rec_rem: int = 0,
        p2_rec_rem: int = 0,
    ) -> GameTick:
        p1_raw = PlayerRawState(
            character_id=1,
            character_name="Vergil (Demo)",
            move_id=self.p1_move.move_id if self.p1_move else 0,
            anim_frame=self.p1_move.frame if self.p1_move else 0,
            move_total_frames=(
                max(1, self.p1_move.startup - 1) + self.p1_move.active + self.p1_move.recovery
                if self.p1_move
                else 0
            ),
            hit_active=p1_active,
            in_hitstun=self.p1_hitstun > 0,
            in_blockstun=self.p1_blockstun > 0,
            in_superflash=superflash,
            hitstop_frames=self.p1_hitstop,
            hitstun_remaining=self.p1_hitstun,
            blockstun_remaining=self.p1_blockstun,
            recovery_remaining=p1_rec_rem,
            xfactor_level=1,
            health=self.p1_health,
            max_health=1_000_000,
            meter=self.p1_meter,
            pos_x=self.p1_x,
            pos_y=0.0,
            facing=1,
            assist_active=self.assist_frames > 0,
            boxes=self._make_boxes(self.p1_x, 1, self.p1_move, p1_active, self.p1_hitstun > 0),
        )
        p2_raw = PlayerRawState(
            character_id=2,
            character_name="Dante (Demo)",
            move_id=self.p2_move.move_id if self.p2_move else 0,
            anim_frame=self.p2_move.frame if self.p2_move else 0,
            move_total_frames=(
                max(1, self.p2_move.startup - 1) + self.p2_move.active + self.p2_move.recovery
                if self.p2_move
                else 0
            ),
            hit_active=p2_active,
            in_hitstun=self.p2_hitstun > 0,
            in_blockstun=self.p2_blockstun > 0,
            in_superflash=False,
            hitstop_frames=self.p2_hitstop,
            hitstun_remaining=self.p2_hitstun,
            blockstun_remaining=self.p2_blockstun,
            recovery_remaining=p2_rec_rem,
            combo_hits=self.p2_combo_hits,
            combo_timer_frames=self.p2_combo_timer,
            hsd_factor=self._current_hsd(),
            pushblock_active=self.p2_pushblock,
            xfactor_level=0,
            health=self.p2_health,
            max_health=900_000,
            meter=self.p2_meter,
            pos_x=self.p2_x,
            pos_y=0.0,
            facing=-1,
            assist_active=False,
            boxes=self._make_boxes(self.p2_x, -1, self.p2_move, p2_active, self.p2_hitstun > 0),
        )
        return GameTick(
            tick_index=self.tick,
            game_frame=self.game_frame,
            p1=p1_raw,
            p2=p2_raw,
            is_demo=True,
            source="demo",
        )
