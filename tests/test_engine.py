"""Unit tests for FrameDataEngine and Umvc3DemoSimulator."""

from __future__ import annotations

import unittest

from umvc3_fd.demo import Umvc3DemoSimulator
from umvc3_fd.engine import FrameDataEngine, estimate_umvc3_hsd
from umvc3_fd.models import GameTick, PlayerRawState
from umvc3_fd.movelist import MoveDatabase


class TestFrameDataEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.db = MoveDatabase(
            {
                "characters": {"1": "Vergil", "2": "Dante"},
                "moves": {"1": {"0x0101": "cr.L", "0x0102": "cr.M"}},
            }
        )
        self.engine = FrameDataEngine(move_db=self.db)

    def _run_exchange(
        self,
        startup: int,
        active: int,
        recovery: int,
        hitstop: int,
        stun: int,
        is_block: bool = True,
    ):
        total_att = max(1, startup - 1) + active + recovery
        att_frame = 0
        stop_left = 0
        stun_left = 0
        hit_applied = False
        last_snap = None
        for tick in range(1, 100):
            att_mv = 0x0101 if att_frame < total_att else 0
            p1_active = False
            p1_rec_rem = 0
            frozen = stop_left > 0
            pending_stop = 0
            if att_mv:
                if not frozen:
                    att_frame += 1
                p1_active = startup <= att_frame < startup + active
                p1_rec_rem = max(0, total_att - att_frame)
                if p1_active and not hit_applied:
                    hit_applied = True
                    pending_stop = hitstop
                    stun_left = stun
            elif not frozen and stun_left == 0 and hit_applied:
                # One final idle tick so both fighters register actionable
                last_snap = self.engine.step(
                    GameTick(tick, 1000 + tick, PlayerRawState(1), PlayerRawState(2))
                )
                break

            p1 = PlayerRawState(
                character_id=1,
                move_id=att_mv,
                anim_frame=att_frame if att_mv else 0,
                hit_active=p1_active,
                hitstop_frames=stop_left,
                recovery_remaining=p1_rec_rem,
            )
            p2 = PlayerRawState(
                character_id=2,
                in_blockstun=(is_block and stun_left > 0),
                in_hitstun=(not is_block and stun_left > 0),
                blockstun_remaining=stun_left if is_block else 0,
                hitstun_remaining=stun_left if not is_block else 0,
                hitstop_frames=stop_left,
            )
            last_snap = self.engine.step(GameTick(tick, 1000 + tick, p1, p2))
            if frozen:
                stop_left -= 1
            elif pending_stop > 0:
                stop_left = pending_stop
            elif stun_left > 0:
                stun_left -= 1
        return last_snap

    def test_startup_active_recovery_and_plus_advantage_excluding_hitstop(self) -> None:
        # 5 startup (active on frame 5), 3 active, 8 recovery, 6 hitstop, 15 blockstun
        # P1 total after hit = 11 recovery-ish ticks remaining; P2 has 15 blockstun -> +3 / +4
        snap = self._run_exchange(startup=5, active=3, recovery=8, hitstop=6, stun=15, is_block=True)
        self.assertIsNotNone(snap)
        self.assertTrue(len(snap.move_history) >= 1)
        mv = snap.move_history[0]
        self.assertEqual(mv["move_name"], "cr.L")
        self.assertEqual(mv["startup"], 5)
        self.assertEqual(mv["active"], 3)
        self.assertEqual(mv["recovery"], 8)
        self.assertEqual(mv["total"], 15)
        self.assertEqual(mv["hitstop_total"], 6)
        self.assertEqual(mv["outcome"], "block")
        self.assertEqual(mv["advantage_source"], "measured")
        self.assertGreater(mv["advantage"], 0)

    def test_negative_advantage_on_block(self) -> None:
        # Long recovery (18) vs short blockstun (8) => negative on block
        snap = self._run_exchange(startup=8, active=3, recovery=18, hitstop=4, stun=8, is_block=True)
        mv = snap.move_history[0]
        self.assertEqual(mv["advantage_source"], "measured")
        self.assertLess(mv["advantage"], 0)

    def test_magic_series_cancel_finalizes_previous_move(self) -> None:
        t = 1
        for f in range(1, 5):
            self.engine.step(
                GameTick(
                    t,
                    t,
                    PlayerRawState(1, move_id=0x0101, anim_frame=f, hit_active=(f == 4)),
                    PlayerRawState(2),
                )
            )
            t += 1
        # Cancel straight into cr.M (0x0102)
        self.engine.step(
            GameTick(t, t, PlayerRawState(1, move_id=0x0102, anim_frame=1), PlayerRawState(2))
        )
        t += 1
        snap = self.engine.step(GameTick(t, t, PlayerRawState(1), PlayerRawState(2)))
        self.assertEqual(len(snap.move_history), 2)
        prev_move = snap.move_history[1]
        self.assertEqual(prev_move["move_id_hex"], "0x0101")
        self.assertTrue(prev_move["cancelled"])

    def test_frametrap_gap_measurement(self) -> None:
        # P2 in blockstun ticks 1-2, idle ticks 3-4, hit again at tick 5 -> gap = 2F
        self.engine.step(GameTick(1, 1, PlayerRawState(1, move_id=0x0101, anim_frame=1, hit_active=True), PlayerRawState(2, in_blockstun=True, blockstun_remaining=2)))
        self.engine.step(GameTick(2, 2, PlayerRawState(1, move_id=0x0101, anim_frame=2), PlayerRawState(2, in_blockstun=True, blockstun_remaining=1)))
        self.engine.step(GameTick(3, 3, PlayerRawState(1, move_id=0x0102, anim_frame=1), PlayerRawState(2)))
        self.engine.step(GameTick(4, 4, PlayerRawState(1, move_id=0x0102, anim_frame=2), PlayerRawState(2)))
        snap = self.engine.step(
            GameTick(5, 5, PlayerRawState(1, move_id=0x0102, anim_frame=3, hit_active=True), PlayerRawState(2, in_blockstun=True, blockstun_remaining=10))
        )
        self.assertEqual(snap.p2.gap, 2)

    def test_hsd_curve_and_memory_override(self) -> None:
        self.assertEqual(estimate_umvc3_hsd(0), (1.0, "Fresh"))
        self.assertEqual(estimate_umvc3_hsd(180), (0.85, "Light Decay"))
        self.assertEqual(estimate_umvc3_hsd(300), (0.70, "Moderate"))
        self.assertEqual(estimate_umvc3_hsd(600), (0.40, "Severe"))
        snap = self.engine.step(
            GameTick(1, 1, PlayerRawState(1), PlayerRawState(2, hsd_factor=0.52, combo_hits=9))
        )
        self.assertEqual(snap.p2.hsd_source, "memory")
        self.assertAlmostEqual(snap.p2.hsd_factor, 0.52, places=2)
        self.assertEqual(snap.p2.hsd_stage, "Heavy")

    def test_timestone_rollback_rewinds_and_skips_duplicates(self) -> None:
        # Advance live frames 100..104
        for gf in range(100, 105):
            snap = self.engine.step(
                GameTick(gf, gf, PlayerRawState(1, move_id=0x0101, anim_frame=gf - 99), PlayerRawState(2), source="live"),
                mode="live",
            )
        self.assertEqual(snap.p1.total, 5)
        self.assertEqual(snap.rollback_events, 0)

        # Duplicate game_frame poll must not double-count
        dup = self.engine.step(
            GameTick(105, 104, PlayerRawState(1, move_id=0x0101, anim_frame=5), PlayerRawState(2), source="live"),
            mode="live",
        )
        self.assertEqual(dup.p1.total, 5)
        self.assertEqual(dup.rollback_events, 0)

        # Rollback from 104 back to 102 (2-frame rewind) and re-simulate 102..105
        for gf in range(102, 106):
            snap = self.engine.step(
                GameTick(gf + 10, gf, PlayerRawState(1, move_id=0x0101, anim_frame=gf - 99), PlayerRawState(2), source="live"),
                mode="live",
            )
        self.assertEqual(snap.rollback_events, 1)
        # Frames 100, 101, 102, 103, 104, 105 => exactly 6 total frames (no double-counting!)
        self.assertEqual(snap.p1.total, 6)

    def test_cancelable_recovery_adjusts_effective_advantage(self) -> None:
        # 5F startup (1..4 startup, 5 active), 2F active (5..6), 10F uncancelable + 5F cancelable recovery
        # P2 gets 12F blockstun on tick 5 -> exits at tick 17; P1 exits at 22 (raw -5), cancelable at 17 (eff 0!)
        t = 1
        for f in range(1, 5):
            self.engine.step(GameTick(t, t, PlayerRawState(1, move_id=0x0168, anim_frame=f), PlayerRawState(2)))
            t += 1
        self.engine.step(GameTick(t, t, PlayerRawState(1, move_id=0x0168, anim_frame=5, hit_active=True), PlayerRawState(2, in_blockstun=True, blockstun_remaining=12)))
        t += 1
        self.engine.step(GameTick(t, t, PlayerRawState(1, move_id=0x0168, anim_frame=6, hit_active=True), PlayerRawState(2, in_blockstun=True, blockstun_remaining=11)))
        t += 1
        for rec_i in range(10):
            rem = max(0, 10 - rec_i)
            self.engine.step(GameTick(t, t, PlayerRawState(1, move_id=0x0168, anim_frame=7 + rec_i), PlayerRawState(2, in_blockstun=rem > 0, blockstun_remaining=rem)))
            t += 1
        for c_i in range(5):
            self.engine.step(GameTick(t, t, PlayerRawState(1, move_id=0x0168, anim_frame=17 + c_i, cancelable=True), PlayerRawState(2)))
            t += 1
        snap = self.engine.step(GameTick(t, t, PlayerRawState(1), PlayerRawState(2)))
        mv = snap.move_history[0]
        self.assertEqual(mv["cancel_frames"], 5)
        self.assertEqual(mv["raw_advantage"], -5)
        self.assertEqual(mv["advantage"], 0)

    def test_dante_5s_rep2_exact_minus_9_on_block(self) -> None:
        # Exact replay of live PID 13212 capture (frames 146546..146603):
        # P1 active at 146556, 8F hitstop 146557..146564, P2 exits BS at 146585,
        # P1 transition frame 146593 (cancelable=False), actionable tail 146594..146602 (9F),
        # P1 idle at 146603 => RAW = 146585 - 146603 = -18, EFF = 146585 - 146594 = -9 EXACT!
        snap = None
        for gf in range(146546, 146605):
            if gf < 146556:
                p1 = PlayerRawState(7, move_id=0x0168, anim_frame=gf - 146545)
                p2 = PlayerRawState(49)
            elif gf == 146556:
                p1 = PlayerRawState(7, move_id=0x0168, anim_frame=11, hit_active=True)
                p2 = PlayerRawState(49, move_id=0x001E, in_blockstun=True, blockstun_remaining=21)
            elif 146557 <= gf <= 146564:
                p1 = PlayerRawState(7, move_id=0x0168, anim_frame=12, hit_active=True, hitstop_frames=1)
                p2 = PlayerRawState(49, move_id=0x001E, in_blockstun=True, blockstun_remaining=21, hitstop_frames=1)
            elif gf < 146585:
                bs = 146585 - gf
                p1 = PlayerRawState(7, move_id=0x0168, anim_frame=gf - 146552, hit_active=(gf == 146565))
                p2 = PlayerRawState(49, move_id=0x001E, in_blockstun=True, blockstun_remaining=bs)
            elif gf < 146594:
                p1 = PlayerRawState(7, move_id=0x0168, anim_frame=gf - 146552, cancelable=False)
                p2 = PlayerRawState(49)
            elif gf < 146603:
                p1 = PlayerRawState(7, move_id=0x0168, anim_frame=gf - 146552, cancelable=True)
                p2 = PlayerRawState(49)
            else:
                p1 = PlayerRawState(7)
                p2 = PlayerRawState(49)
            snap = self.engine.step(GameTick(gf, gf, p1, p2, source="live"), mode="live")
        mv = next(m for m in snap.move_history if m["move_id_hex"] == "0x0168")
        self.assertEqual(mv["startup"], 11)
        self.assertEqual(mv["cancel_frames"], 9)
        self.assertEqual(mv["raw_advantage"], -18)
        self.assertEqual(mv["advantage"], -9)
        self.assertEqual(mv["advantage_source"], "measured")

    def test_universal_ati_labels_and_custom_override(self) -> None:
        self.assertEqual(self.db.move_name(7, 0x0168, ati_id=0x04), "5S (Launcher)")
        self.assertEqual(self.db.move_name(7, 0x0080, ati_id=0x1E), "5L")
        self.assertEqual(self.db.move_name(7, 0x0090, ati_id=0x35), "Special (ATI 0x35)")
        self.assertEqual(self.db.move_name(7, 0x0095, ati_id=0x52), "Hyper (ATI 0x52)")
        # Custom character mapping in moves.json always takes priority over ATI fallback
        self.assertEqual(self.db.move_name(1, 0x0101, ati_id=0x21), "cr.L")

    def test_demo_simulator_produces_rich_history(self) -> None:
        sim = Umvc3DemoSimulator()
        snap = None
        for _ in range(420):
            snap = self.engine.step(sim.next_tick(), mode="demo")
        self.assertIsNotNone(snap)
        self.assertGreaterEqual(len(snap.move_history), 4)
        self.assertEqual(len(snap.p1.timeline), 72)
        outcomes = {m["outcome"] for m in snap.move_history}
        self.assertTrue("block" in outcomes or "hit" in outcomes)


if __name__ == "__main__":
    unittest.main()
