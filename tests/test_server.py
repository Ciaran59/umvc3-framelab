"""Integration smoke tests for the HTTP + SSE overlay server."""

from __future__ import annotations

import json
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from umvc3_fd.memory import MockMemoryReader
from umvc3_fd.server import FrameDataRuntime, create_server


class TestOverlayServer(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(__file__).resolve().parent.parent
        self.runtime = FrameDataRuntime(
            profile_path=root / "profiles" / "umvc3_steam.json",
            moves_path=root / "data" / "moves.json",
            web_dir=root / "web",
            mode="demo",
            fps=60,
        )
        self.runtime.start()
        self.server = create_server(self.runtime, host="127.0.0.1", port=0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.runtime.stop()

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def test_index_and_api_endpoints(self) -> None:
        with urlopen(self._url("/")) as resp:
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("UMvC3 FrameLab", html)

        with urlopen(self._url("/api/state")) as resp:
            state = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(state["mode"], "demo")
            self.assertIn("p1", state)
            self.assertIn("p2", state)

        with urlopen(self._url("/api/profile")) as resp:
            prof = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(prof["name"], "umvc3_steam_v106")
            self.assertTrue(prof["verified"])
            self.assertGreaterEqual(prof["calibrated_fields"], 6)

        with urlopen(self._url("/api/hitbox")) as resp:
            hb = json.loads(resp.read().decode("utf-8"))
            self.assertIn("recommended_viewers", hb)

    def test_control_pause_step_and_sse_stream(self) -> None:
        req = Request(
            self._url("/api/control"),
            data=json.dumps({"action": "toggle_pause"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertTrue(data["paused"])

        with urlopen(self._url("/api/stream"), timeout=3) as resp:
            self.assertEqual(resp.headers.get("Content-Type"), "text/event-stream")
            line = resp.readline().decode("utf-8")
            self.assertTrue(line.startswith("data: "))
            payload = json.loads(line[6:])
            self.assertIn("game_frame", payload)
            self.assertTrue(payload["paused"])

    def test_ct_import_endpoint(self) -> None:
        xml = '<CheatEntry><Description>"Frame"</Description><Address>"umvc3.exe"+100</Address><Offsets><Offset>20</Offset><Offset>10</Offset></Offsets></CheatEntry>'
        req = Request(
            self._url("/api/ct-import"),
            data=json.dumps({"xml": xml}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertEqual(data["count"], 1)
            self.assertEqual(data["entries"][0]["offsets"], ["0x10", "0x20"])

    def test_uncalibrated_mode_does_not_leak_demo_data(self) -> None:
        root = Path(__file__).resolve().parent.parent
        reader = MockMemoryReader()
        rt = FrameDataRuntime(
            profile_path=root / "profiles" / "umvc3_steam.json",
            moves_path=root / "data" / "moves.json",
            web_dir=root / "web",
            mode="auto",
            reader=reader,
            fps=60,
        )
        rt.use_native_umvc3 = False
        rt._advance_once()
        snap = rt.get_snapshot_dict()
        self.assertEqual(snap["mode"], "uncalibrated")
        self.assertEqual(snap["move_history"], [])
        self.assertEqual(snap["p1"]["character_name"], "Uncalibrated")
        self.assertEqual(snap["p1"]["move_id"], 0)
        self.assertNotIn("Vergil", snap["p1"]["character_name"])

    def test_moves_api_saves_name_to_temp_file(self) -> None:
        import shutil
        import tempfile

        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            tmp_moves = Path(tmp) / "moves.json"
            shutil.copy(root / "data" / "moves.json", tmp_moves)
            rt = FrameDataRuntime(
                profile_path=root / "profiles" / "umvc3_steam.json",
                moves_path=tmp_moves,
                web_dir=root / "web",
                mode="demo",
                fps=60,
            )
            srv = create_server(rt, host="127.0.0.1", port=0)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                req = Request(
                    f"http://127.0.0.1:{port}/api/moves",
                    data=json.dumps({"character_id": 7, "move_id": "0x00B5", "name": "cr.H (Test)"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(req) as resp:
                    out = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(out["ok"])
                    self.assertEqual(out["move_name"], "cr.H (Test)")
                saved = json.loads(tmp_moves.read_text(encoding="utf-8"))
                self.assertEqual(saved["moves"]["7"]["0x00B5"], "cr.H (Test)")
            finally:
                srv.shutdown()
                srv.server_close()
                rt.stop()

    def test_native_reader_attached_menu_shows_waiting_not_demo(self) -> None:
        root = Path(__file__).resolve().parent.parent
        reader = MockMemoryReader()
        reader.map_segment(0x140000000, 0xF00000)
        rt = FrameDataRuntime(
            profile_path=root / "profiles" / "umvc3_steam.json",
            moves_path=root / "data" / "moves.json",
            web_dir=root / "web",
            mode="auto",
            reader=reader,
            fps=60,
        )
        snap = rt.get_snapshot_dict()
        self.assertEqual(snap["mode"], "waiting")
        self.assertEqual(snap["move_history"], [])
        self.assertNotIn("Vergil", snap["p1"]["character_name"])


if __name__ == "__main__":
    unittest.main()
