"""End-to-end tests for Umvc3NativeReader against real MT Framework struct layouts."""

from __future__ import annotations

import unittest

from umvc3_fd.engine import FrameDataEngine
from umvc3_fd.memory import MockMemoryReader
from umvc3_fd.umvc3_native import (
    BS_CHAR_ID_BASE,
    BS_CHAR_ID_STRIDE,
    BS_GAME_MODE,
    CH_ACTION_ID,
    CH_AIR_GROUND_STATE,
    CH_ANIM_FRAME,
    CH_ARMOR_SHIELD,
    CH_ATI_ID,
    CH_BLOCKSTUN_REM,
    CH_CUR_HP,
    CH_FRAMES_BEFORE_ACTIVE,
    CH_HITBOX_ARRAY,
    CH_HITSTUN_AIR_REM,
    CH_HITSTUN_GROUND_REM,
    CH_HITSTUN_GROUND_TIMER,
    CH_HURTBOX_ARRAY,
    CH_MAX_HP,
    CH_POS_X,
    CH_POS_Y,
    CH_PUSHBLOCK_TIMER,
    CH_RECOVERY_FRAMES,
    CH_REMAINING_ACTIVE,
    CH_STATE_FLAGS_14FC,
    CH_TAG_STATE,
    NODE_CHAR_DATA,
    NODE_NEXT,
    OFF_S_ACTION,
    OFF_S_BATTLE_SETTING,
    OFF_S_CHARACTER,
    SA_GAME_FRAME,
    SA_TEAM1_OFF,
    SA_TEAM2_OFF,
    SC_P1_TEAM_ROOT,
    SC_P2_TEAM_ROOT,
    TAG_ACTIVE,
    TAG_INACTIVE,
    TEAM_METER_OFF,
    TEAM_XFACTOR_TIMER,
    Umvc3NativeReader,
)


class TestNativeUmvc3Reader(unittest.TestCase):
    def _build_mock_world(self) -> tuple[MockMemoryReader, int, int, int, int]:
        base = 0x140000000
        r = MockMemoryReader(module_base=base, pointer_size=8)
        r.map_segment(base, 0xF00000)
        battle_setting = 0x200000000
        s_char = 0x200010000
        s_action = 0x200020000
        p1_node0 = 0x200030000
        p1_node1 = 0x200030100
        p2_node0 = 0x200030200
        p1_c0 = 0x200040000
        p1_c1 = 0x200050000
        p2_c0 = 0x200060000
        p1_hb_root = 0x200070000
        p1_hb_arr = 0x200070100
        p1_hb_entry = 0x200070200
        p2_hurt_root = 0x200080000
        p2_hurt_arr = 0x200080100
        p2_hurt_node = 0x200080200
        p2_hurt_data = 0x200080300

        for seg in (
            battle_setting,
            s_char,
            s_action,
            p1_node0,
            p1_node1,
            p2_node0,
            p1_c0,
            p1_c1,
            p2_c0,
            p1_hb_root,
            p1_hb_arr,
            p1_hb_entry,
            p2_hurt_root,
            p2_hurt_arr,
            p2_hurt_node,
            p2_hurt_data,
        ):
            r.map_segment(seg, 0x10000 if seg in (p1_c0, p1_c1, p2_c0) else 0x1000)

        # Singletons
        r.write_value(base + OFF_S_BATTLE_SETTING, "u64", battle_setting)
        r.write_value(base + OFF_S_CHARACTER, "u64", s_char)
        r.write_value(base + OFF_S_ACTION, "u64", s_action)

        # GameMode == 5 (Training/Versus) and char IDs
        r.write_value(battle_setting + BS_GAME_MODE, "i32", 5)
        r.write_value(battle_setting + BS_CHAR_ID_BASE + 0 * BS_CHAR_ID_STRIDE, "i32", 22)  # slot 0 (tagged out)
        r.write_value(battle_setting + BS_CHAR_ID_BASE + 1 * BS_CHAR_ID_STRIDE, "i32", 14)  # slot 1 (active P1!)
        r.write_value(battle_setting + BS_CHAR_ID_BASE + 3 * BS_CHAR_ID_STRIDE, "i32", 7)   # active P2!

        # Team meter, X-Factor, and monotonic 60Hz global match frame counter
        r.write_value(s_action + SA_GAME_FRAME, "u32", 1000)
        r.write_value(s_action + SA_TEAM1_OFF + TEAM_METER_OFF, "f32", 32500.0)
        r.write_value(s_action + SA_TEAM1_OFF + TEAM_XFACTOR_TIMER, "f32", 600.0)
        r.write_value(s_action + SA_TEAM2_OFF + TEAM_METER_OFF, "f32", 15000.0)

        # Team linked lists
        r.write_value(s_char + SC_P1_TEAM_ROOT, "u64", p1_node0)
        r.write_value(p1_node0 + NODE_CHAR_DATA, "u64", p1_c0)
        r.write_value(p1_node0 + NODE_NEXT, "u64", p1_node1)
        r.write_value(p1_node1 + NODE_CHAR_DATA, "u64", p1_c1)

        r.write_value(s_char + SC_P2_TEAM_ROOT, "u64", p2_node0)
        r.write_value(p2_node0 + NODE_CHAR_DATA, "u64", p2_c0)

        # P1 slot 0 is bench assist active on-screen
        r.write_value(p1_c0 + CH_TAG_STATE, "u8", TAG_INACTIVE)
        r.write_value(p1_c0 + CH_ACTION_ID, "i32", 0x55)
        r.write_value(p1_c0 + CH_POS_X, "f32", -180.0)
        r.write_value(p1_c0 + CH_POS_Y, "f32", 10.0)

        # P1 slot 1 is ACTIVE point fighter mid-attack with active hitbox
        r.write_value(p1_c1 + CH_TAG_STATE, "u8", TAG_ACTIVE)
        r.write_value(p1_c1 + CH_ACTION_ID, "i32", 0x120)
        r.write_value(p1_c1 + CH_ANIM_FRAME, "f32", 6.0)
        r.write_value(p1_c1 + CH_ATI_ID, "i32", 3)
        r.write_value(p1_c1 + CH_FRAMES_BEFORE_ACTIVE, "f32", 0.0)
        r.write_value(p1_c1 + CH_REMAINING_ACTIVE, "f32", 2.0)
        r.write_value(p1_c1 + CH_RECOVERY_FRAMES, "f32", 10.0)
        r.write_value(p1_c1 + CH_POS_X, "f32", -80.0)
        r.write_value(p1_c1 + CH_POS_Y, "f32", 0.0)
        r.write_value(p1_c1 + CH_MAX_HP, "i32", 900000)
        r.write_value(p1_c1 + CH_CUR_HP, "f32", 850000.0)
        r.write_value(p1_c1 + CH_ARMOR_SHIELD, "i32", 2)
        r.write_value(p1_c1 + CH_HITBOX_ARRAY, "u64", p1_hb_root)
        r.write_value(p1_hb_root + 0x20, "u32", 1)
        r.write_value(p1_hb_root + 0x30, "u64", p1_hb_arr)
        r.write_value(p1_hb_arr, "u64", p1_hb_entry)
        r.write_value(p1_hb_entry + 0x20, "f32", -20.0)
        r.write_value(p1_hb_entry + 0x24, "f32", 90.0)
        r.write_value(p1_hb_entry + 0x38, "f32", 45.0)
        # Optional capsule endpoint data (entry + 0x10 -> cap_data)
        p1_hb_cap = 0x200070300
        r.map_segment(p1_hb_cap, 0x100)
        r.write_value(p1_hb_entry + 0x10, "u64", p1_hb_cap)
        r.write_value(p1_hb_cap + 0x20, "f32", -40.0)
        r.write_value(p1_hb_cap + 0x24, "f32", 85.0)
        r.write_value(p1_hb_cap + 0x30, "f32", 25.0)
        r.write_value(p1_hb_cap + 0x34, "f32", 110.0)

        # P2 is ACTIVE in blockstun with pushblock + hurtbox sphere
        r.write_value(p2_c0 + CH_TAG_STATE, "u8", TAG_ACTIVE)
        r.write_value(p2_c0 + CH_ACTION_ID, "i32", 0x90)
        r.write_value(p2_c0 + CH_ANIM_FRAME, "f32", 3.0)
        r.write_value(p2_c0 + CH_ATI_ID, "i32", -1)
        r.write_value(p2_c0 + CH_POS_X, "f32", 80.0)
        r.write_value(p2_c0 + CH_POS_Y, "f32", 0.0)
        r.write_value(p2_c0 + CH_BLOCKSTUN_REM, "f32", 14.0)
        r.write_value(p2_c0 + CH_HITSTUN_GROUND_REM, "f32", 0.0)
        r.write_value(p2_c0 + CH_HITSTUN_AIR_REM, "f32", 0.0)
        r.write_value(p2_c0 + CH_PUSHBLOCK_TIMER, "f32", 8.0)
        r.write_value(p2_c0 + CH_HITSTUN_GROUND_TIMER, "f32", 120.0)
        r.write_value(p2_c0 + CH_HURTBOX_ARRAY, "u64", p2_hurt_root)
        r.write_value(p2_hurt_root + 0x30, "u64", p2_hurt_arr)
        r.write_value(p2_hurt_arr, "u64", p2_hurt_node)
        r.write_value(p2_hurt_node + 0x10, "u64", p2_hurt_data)
        r.write_value(p2_hurt_data + 0x20, "f32", 80.0)
        r.write_value(p2_hurt_data + 0x24, "f32", 80.0)
        r.write_value(p2_hurt_data + 0x2C, "f32", 55.0)

        return r, battle_setting, p1_c1, p2_c0, s_action

    def test_reads_active_fighter_boxes_meter_and_stun(self) -> None:
        r, battle_setting, p1_c1, p2_c0, s_action = self._build_mock_world()
        native = Umvc3NativeReader(r)

        tick, msg = native.read_tick(include_boxes=True)
        self.assertIsNotNone(tick)
        self.assertEqual(tick.game_frame, 1000)
        self.assertIn("Live UMvC3", msg)
        self.assertEqual(tick.p1.character_id, 14)  # picked active tagged-in slot 1!
        self.assertTrue(tick.p1.assist_active)      # slot 0 has Z=0.0 & act!=0 => active assist on plane!
        self.assertEqual(tick.p1.move_id, 0x120)
        self.assertEqual(tick.p1.anim_frame, 6)
        self.assertTrue(tick.p1.hit_active)
        self.assertFalse(tick.p1.armor)
        self.assertAlmostEqual(tick.p1.meter, 3.25, places=2)
        self.assertEqual(tick.p1.xfactor_level, 1)
        self.assertEqual(tick.p1.recovery_remaining, 0)  # +0x18B8 counts UP elapsed recovery, not remaining
        self.assertEqual(len(tick.p1.boxes), 1)
        self.assertEqual(tick.p1.boxes[0].kind, "hit")
        self.assertEqual(tick.p1.boxes[0].shape, "capsule")
        self.assertGreater(tick.p1.boxes[0].r, 0.0)

        self.assertEqual(tick.p2.character_id, 7)
        self.assertTrue(tick.p2.in_blockstun)
        self.assertEqual(tick.p2.blockstun_remaining, 14)
        self.assertTrue(tick.p2.pushblock_active)
        self.assertEqual(tick.p2.combo_timer_frames, 0)  # only tracked while in hitstun, not blockstun
        self.assertAlmostEqual(tick.p2.meter, 1.5, places=2)
        self.assertEqual(len(tick.p2.boxes), 1)
        self.assertEqual(tick.p2.boxes[0].kind, "hurt")
        self.assertEqual(tick.p2.boxes[0].shape, "sphere")
        # Uniform 1:1 aspect ratio: sphere bounding box width == height
        self.assertAlmostEqual(tick.p2.boxes[0].w, tick.p2.boxes[0].h, places=4)

        # Verify FrameDataEngine feeds the tick cleanly without fabricating bogus estimated advantage
        eng = FrameDataEngine()
        snap = eng.step(tick, mode="live")
        self.assertIsNone(snap.p1.advantage)
        self.assertEqual(snap.p1.advantage_source, "none")

        # Rollback: real monotonic global frame counter sAction+0xF0 jumps backward 1000 -> 998
        r.write_value(s_action + SA_GAME_FRAME, "u32", 998)
        tick2, _ = native.read_tick(include_boxes=False)
        self.assertIsNotNone(tick2)
        self.assertEqual(tick2.game_frame, 998)

        # Stale AirRemainingHitstun=11.0 while idle (action_id=0) must be filtered out!
        r.write_value(s_action + SA_GAME_FRAME, "u32", 1005)
        r.write_value(p2_c0 + CH_ACTION_ID, "i32", 0)
        r.write_value(p2_c0 + CH_HITSTUN_AIR_REM, "f32", 11.0)
        r.write_value(p2_c0 + CH_BLOCKSTUN_REM, "f32", 0.0)
        r.write_value(p2_c0 + CH_HITSTUN_GROUND_TIMER, "f32", 0.0)
        tick3_stale, _ = native.read_tick(include_boxes=False)
        self.assertIsNotNone(tick3_stale)
        self.assertFalse(tick3_stale.p2.in_hitstun)
        self.assertEqual(tick3_stale.p2.hitstun_remaining, 0)

        # Transition frame 41 (0x14FC=0x11000000) must NOT count as actionable yet!
        r.write_value(s_action + SA_GAME_FRAME, "u32", 1010)
        r.write_value(p1_c1 + CH_ATI_ID, "i32", 4)
        r.write_value(p1_c1 + CH_FRAMES_BEFORE_ACTIVE, "f32", -30.0)
        r.write_value(p1_c1 + CH_REMAINING_ACTIVE, "f32", 0.0)
        r.write_value(p1_c1 + CH_ACTION_ID, "i32", 0x0168)
        r.write_value(p1_c1 + CH_AIR_GROUND_STATE, "u32", 0x00400001)
        r.write_value(p1_c1 + CH_STATE_FLAGS_14FC, "u32", 0x11000000)
        tick_trans, _ = native.read_tick(include_boxes=False)
        self.assertIsNotNone(tick_trans)
        self.assertFalse(tick_trans.p1.cancelable)

        # Frame 42 (0x14FC=0x01000000, transition bit 0x10000000 cleared) IS actionable -> exact -9 on Dante 5S!
        r.write_value(s_action + SA_GAME_FRAME, "u32", 1011)
        r.write_value(p1_c1 + CH_STATE_FLAGS_14FC, "u32", 0x01000000)
        tick_actionable, _ = native.read_tick(include_boxes=False)
        self.assertIsNotNone(tick_actionable)
        self.assertTrue(tick_actionable.p1.cancelable)

        # Menu mode returns None safely
        r.write_value(battle_setting + BS_GAME_MODE, "i32", 2)
        tick3, msg3 = native.read_tick()
        self.assertIsNone(tick3)
        self.assertIn("menu/lobby", msg3)


if __name__ == "__main__":
    unittest.main()
