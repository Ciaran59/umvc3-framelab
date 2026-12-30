"""Tests for MockMemoryReader pointer chains and live hitbox parsing."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from umvc3_fd.hitbox import detect_hitbox_integration, read_profile_boxes
from umvc3_fd.memory import MockMemoryReader, read_fighter_state, read_game_frame
from umvc3_fd.offsets import BoxArraySpec, OffsetProfile, PointerField


class TestMemoryAndHitbox(unittest.TestCase):
    def test_pointer_chain_and_fighter_state_read(self) -> None:
        reader = MockMemoryReader(module_base=0x140000000, pointer_size=8)
        reader.map_segment(0x140000000, 0x2000)
        reader.map_segment(0x200000000, 0x1000)
        reader.map_segment(0x300000000, 0x1000)

        # module_base + 0x100 -> 0x200000000 -> (+0x10) -> 0x300000000
        reader.write_value(0x140000100, "u64", 0x200000000)
        reader.write_value(0x200000010, "u64", 0x300000000)
        # frame counter directly at module_base + 0x200
        reader.write_value(0x140000200, "u32", 4242)
        # fighter fields at 0x300000000 + ...
        reader.write_value(0x300000020, "u32", 0x0103)
        reader.write_value(0x300000024, "u32", 9)
        reader.write_value(0x300000028, "u8", 0x04)  # bitmask 0x04 => hit_active=True
        reader.write_value(0x300000030, "f32", 0.72)

        profile = OffsetProfile(
            name="mock",
            fields={
                "game_frame": PointerField(base_offset=0x200, value_type="u32"),
                "p1_move_id": PointerField(base_offset=0x100, offsets=[0x10, 0x20], value_type="u32"),
                "p1_anim_frame": PointerField(base_offset=0x100, offsets=[0x10, 0x24], value_type="u32"),
                "p1_hit_active": PointerField(base_offset=0x100, offsets=[0x10, 0x28], value_type="bool", bit_mask=0x04),
                "p1_hsd_factor": PointerField(base_offset=0x100, offsets=[0x10, 0x30], value_type="f32"),
            },
        )
        self.assertEqual(read_game_frame(reader, profile, 0), 4242)
        p1 = read_fighter_state(reader, profile, "p1")
        self.assertEqual(p1.move_id, 0x0103)
        self.assertEqual(p1.anim_frame, 9)
        self.assertTrue(p1.hit_active)
        self.assertAlmostEqual(p1.hsd_factor or 0.0, 0.72, places=2)

    def test_read_profile_boxes(self) -> None:
        reader = MockMemoryReader(module_base=0x140000000, pointer_size=8)
        reader.map_segment(0x140000000, 0x1000)
        reader.map_segment(0x500000000, 0x200)
        reader.write_value(0x140000300, "u64", 0x500000000)
        # Box 0: hurtbox
        reader.write_bytes(0x500000000, struct.pack("<ffffI", -0.3, 0.0, 0.6, 1.8, 0))
        # Box 1: hitbox
        reader.write_bytes(0x500000020, struct.pack("<ffffI", 0.2, 0.8, 0.9, 0.5, 1))
        reader.write_value(0x140000310, "u32", 2)

        profile = OffsetProfile(
            name="mock_boxes",
            fields={"p1_box_count": PointerField(base_offset=0x310, value_type="u32")},
            hitbox_arrays={
                "p1_boxes": BoxArraySpec(
                    base_offset=0x300,
                    offsets=[0x0],
                    count_field="p1_box_count",
                    max_boxes=8,
                    stride=0x20,
                )
            },
        )
        boxes = read_profile_boxes(reader, profile, "p1")
        self.assertEqual(len(boxes), 2)
        self.assertEqual(boxes[0].kind, "hurt")
        self.assertEqual(boxes[1].kind, "hit")
        self.assertAlmostEqual(boxes[1].w, 0.9, places=2)

    def test_detect_external_hitbox_viewers(self) -> None:
        profile = OffsetProfile(name="empty")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "SphereTest.asi").write_bytes(b"")
            (Path(tmp) / "Timestone.asi").write_bytes(b"")
            info = detect_hitbox_integration(profile, game_dir=tmp)
        self.assertTrue(info["native_memory_boxes_configured"])
        self.assertTrue(info["timestone_detected"])
        self.assertEqual(len(info["detected_external_mods"]), 2)
        self.assertGreaterEqual(len(info["recommended_viewers"]), 2)


if __name__ == "__main__":
    unittest.main()
