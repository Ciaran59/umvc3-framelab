"""Tests for offset profiles, Cheat Engine .CT import, and memory scanner."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from umvc3_fd.memory import MockMemoryReader
from umvc3_fd.offsets import OffsetProfile, PointerField, parse_cheat_engine_xml
from umvc3_fd.scanner import MemoryScanner


class TestOffsetsAndScanner(unittest.TestCase):
    def test_profile_template_loads_cleanly_and_is_verified(self) -> None:
        profile_path = Path(__file__).resolve().parent.parent / "profiles" / "umvc3_steam.json"
        profile = OffsetProfile.load(profile_path)
        self.assertTrue(profile.verified)
        self.assertGreaterEqual(profile.calibrated_count, 6)

    def test_profile_save_roundtrip(self) -> None:
        profile = OffsetProfile(
            name="test_profile",
            fields={
                "game_frame": PointerField(base_offset=0x1234, offsets=[0x10, 0x24], value_type="u32", verified=True)
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "p.json"
            profile.save(out)
            loaded = OffsetProfile.load(out)
        self.assertEqual(loaded.fields["game_frame"].base_offset, 0x1234)
        self.assertEqual(loaded.fields["game_frame"].offsets, [0x10, 0x24])
        self.assertTrue(loaded.fields["game_frame"].verified)

    def test_cheat_engine_xml_reverses_offsets(self) -> None:
        xml = """
        <CheatTable>
          <CheatEntries>
            <CheatEntry>
              <Description>"P1 Anim Frame"</Description>
              <VariableType>4 Bytes</VariableType>
              <Address>"umvc3.exe"+00A1B2C3</Address>
              <Offsets>
                <Offset>4C</Offset>
                <Offset>18</Offset>
                <Offset>8</Offset>
              </Offsets>
            </CheatEntry>
          </CheatEntries>
        </CheatTable>
        """
        entries = parse_cheat_engine_xml(xml)
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual(e["description"], "P1 Anim Frame")
        self.assertEqual(e["module"], "umvc3.exe")
        self.assertEqual(e["base_offset"], "0xA1B2C3")
        self.assertEqual(e["offsets"], ["0x8", "0x18", "0x4C"])
        self.assertEqual(e["value_type"], "u32")

    def test_scanner_narrows_candidates_across_delta_scans(self) -> None:
        reader = MockMemoryReader(module_base=0x140000000)
        reader.map_segment(0x200000000, 0x100)
        reader.write_value(0x200000010, "u32", 0)
        reader.write_value(0x200000020, "u32", 0)
        reader.write_value(0x200000030, "u32", 77)

        scanner = MemoryScanner(reader, value_type="u32", alignment=4)
        self.assertEqual(scanner.first_scan("exact", 0), 63)  # 64 u32 slots minus the 77 slot

        reader.write_value(0x200000010, "u32", 5)
        self.assertEqual(scanner.next_scan("increased"), 1)
        results = scanner.top_results()
        self.assertEqual(results[0]["address"], "0x200000010")
        self.assertEqual(results[0]["value"], 5)

        reader.write_value(0x200000010, "u32", 2)
        self.assertEqual(scanner.next_scan("decreased"), 1)
        self.assertEqual(scanner.next_scan("unchanged"), 1)


if __name__ == "__main__":
    unittest.main()
