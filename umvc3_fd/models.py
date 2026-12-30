"""Core data structures for frame data tracking, hitboxes, and HUD snapshots."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Optional


class FrameKind(str, Enum):
    IDLE = "idle"
    MOVEMENT = "movement"
    STARTUP = "startup"
    ACTIVE = "active"
    RECOVERY = "recovery"
    CANCELABLE = "cancelable"
    HITSTUN = "hitstun"
    BLOCKSTUN = "blockstun"
    HITSTOP = "hitstop"
    INVULN = "invuln"
    ARMOR = "armor"
    THROW = "throw"
    SUPERFLASH = "superflash"
    UNKNOWN = "unknown"


@dataclass
class Box2D:
    """Normalized 2D collision primitive in stage space around fighter origin.

    Coordinates use screen-oriented stage units where +X is right and +Y is up.
    Supports rects (demo/fallback), spheres (UMvC3 hurtboxes), and capsules
    (UMvC3 attack hitboxes).
    """

    kind: str  # "hit" | "hurt" | "push" | "throw"
    x: float
    y: float
    w: float
    h: float
    label: str = ""
    shape: str = "rect"  # "rect" | "sphere" | "capsule"
    cx: float = 0.0
    cy: float = 0.0
    r: float = 0.0
    cx2: float = 0.0
    cy2: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PlayerRawState:
    """Raw single-tick snapshot read from game memory or demo simulator."""

    character_id: int = 0
    character_name: str = ""
    move_id: int = 0
    ati_id: int = -1
    state_flags: int = 0
    anim_frame: int = 0
    move_total_frames: int = 0
    hit_active: bool = False
    throw_active: bool = False
    invulnerable: bool = False
    armor: bool = False
    cancelable: bool = False
    cancel_flags: int = 0
    in_hitstun: bool = False
    in_blockstun: bool = False
    in_superflash: bool = False
    hitstop_frames: int = 0
    hitstun_remaining: int = 0
    blockstun_remaining: int = 0
    recovery_remaining: int = 0
    combo_hits: int = 0
    combo_timer_frames: int = 0
    hsd_factor: Optional[float] = None  # 1.0 = fresh, lower = more decay
    pushblock_active: bool = False
    xfactor_level: int = 0
    health: int = 0
    max_health: int = 0
    meter: float = 0.0
    pos_x: float = 0.0
    pos_y: float = 0.0
    facing: int = 1  # 1 right, -1 left
    assist_active: bool = False
    boxes: list[Box2D] = field(default_factory=list)


@dataclass
class GameTick:
    """Single 60Hz tick input to the FrameDataEngine."""

    tick_index: int
    game_frame: int
    p1: PlayerRawState
    p2: PlayerRawState
    is_demo: bool = False
    source: str = "demo"


@dataclass
class FrameSample:
    """One recorded cell in the scrolling frame meter timeline."""

    tick: int
    kind: str
    move_id: int
    anim_frame: int
    is_hitstop: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MoveRecord:
    """Completed or in-progress move summary for numeric HUD and move tape."""

    side: str  # "P1" | "P2"
    move_id: int
    move_name: str
    character_name: str
    start_tick: int
    character_id: int = 0
    startup: Optional[int] = None
    active: int = 0
    recovery: int = 0
    cancel_frames: int = 0
    first_cancelable_frame: Optional[int] = None
    total: int = 0
    hitstop_total: int = 0
    advantage: Optional[int] = None
    raw_advantage: Optional[int] = None
    advantage_source: str = "none"  # "none" | "estimated" | "measured"
    outcome: str = "whiff"  # "whiff" | "hit" | "block" | "throw" | "cancel"
    cancelled: bool = False
    gap: Optional[int] = None
    blockstun_total: int = 0
    hitstun_total: int = 0
    combo_hits_at_hit: int = 0
    hsd_label: str = ""
    finished: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["move_id_hex"] = f"0x{self.move_id:04X}"
        return d


@dataclass
class FighterHudState:
    """Processed per-fighter state broadcast to the overlay UI."""

    side: str
    character_id: int
    character_name: str
    current_kind: str
    move_id: int
    move_id_hex: str
    move_name: str
    anim_frame: int
    startup: Optional[int]
    active: int
    recovery: int
    cancel_frames: int
    total: int
    advantage: Optional[int]
    raw_advantage: Optional[int]
    advantage_source: str
    outcome: str
    hitstop_frames: int
    hitstun_remaining: int
    hitstun_total: int
    blockstun_remaining: int
    blockstun_total: int
    gap: Optional[int]
    combo_hits: int
    combo_timer_frames: int
    hsd_factor: float
    hsd_stage: str
    hsd_source: str  # "memory" | "estimated"
    pushblock_active: bool
    xfactor_level: int
    health: int
    max_health: int
    meter: float
    pos_x: float
    pos_y: float
    facing: int
    assist_active: bool
    timeline: list[dict[str, Any]]
    boxes: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EngineSnapshot:
    """Top-level payload streamed at up to 60Hz over SSE."""

    tick: int
    game_frame: int
    timestamp_ms: int
    mode: str  # "demo" | "live" | "waiting" | "uncalibrated"
    platform: str
    process_name: str
    pid: Optional[int]
    profile_name: str
    profile_verified: bool
    calibrated_fields: int
    total_fields: int
    paused: bool
    fps_target: int
    p1: FighterHudState
    p2: FighterHudState
    move_history: list[dict[str, Any]]
    status_message: str
    hitbox_integration: dict[str, Any]
    rollback_events: int = 0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d
