"""Zero-dependency HTTP + 60Hz Server-Sent Events (SSE) overlay server."""

from __future__ import annotations

import json
import mimetypes
import platform
import queue
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from .demo import Umvc3DemoSimulator
from .engine import FrameDataEngine
from .hitbox import detect_hitbox_integration, read_profile_boxes
from .memory import (
    MemoryReader,
    create_platform_reader,
    read_fighter_state,
    read_game_frame,
)
from .models import EngineSnapshot, GameTick, PlayerRawState
from .movelist import MoveDatabase
from .offsets import OffsetProfile, PointerField, parse_cheat_engine_xml
from .umvc3_native import Umvc3NativeReader


class FrameDataRuntime:
    """Coordinates the 60Hz sampling loop, process attachment, and SSE fan-out."""

    def __init__(
        self,
        *,
        profile_path: Path,
        moves_path: Path,
        web_dir: Path,
        mode: str = "auto",
        target_process: str = "umvc3.exe",
        pid: Optional[int] = None,
        game_dir: Optional[str] = None,
        reader: Optional[MemoryReader] = None,
        fps: int = 60,
    ) -> None:
        self.profile_path = profile_path
        self.moves_path = moves_path
        self.web_dir = web_dir
        self.requested_mode = mode  # "auto" | "demo" | "live"
        self.target_process = target_process
        self.requested_pid = pid
        self.game_dir = game_dir
        self.fps = max(10, min(120, fps))

        self.profile = OffsetProfile.load(profile_path)
        self.move_db = MoveDatabase.load(moves_path)
        self.engine = FrameDataEngine(move_db=self.move_db)
        self.demo = Umvc3DemoSimulator()
        self.reader: MemoryReader = reader or create_platform_reader(self.profile.pointer_size)
        self.native_reader = Umvc3NativeReader(self.reader)
        self.use_native_umvc3 = True

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._subscribers: list[queue.Queue[str]] = []
        self._paused = False
        self._step_once = False
        self._live_attach_attempted = False
        self._last_attach_retry = 0.0
        self._last_mode = ""
        self._latest_snapshot: Optional[EngineSnapshot] = None
        self._tick_counter = 0

        # Run one initial tick so GET /api/state always has immediate data.
        self._advance_once()

    def start(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._stop_event.clear()
        self._worker = threading.Thread(target=self._run_loop, name="umvc3-fd-loop", daemon=True)
        self._worker.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._worker is not None:
            self._worker.join(timeout=2.0)
        self.reader.detach()

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=4)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _broadcast(self, payload_json: str) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            if q.full():
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
            try:
                q.put_nowait(payload_json)
            except queue.Full:
                pass

    def _maybe_attach_live(self, now: float) -> None:
        if self.requested_mode == "demo":
            return
        if self.reader.attached:
            return
        if now - self._last_attach_retry < 2.0:
            return
        self._last_attach_retry = now
        self._live_attach_attempted = True
        self.reader.attach(self.target_process, pid=self.requested_pid)

    def _build_tick(self, now: float) -> tuple[GameTick, str, str]:
        if self.requested_mode == "demo":
            return (
                self.demo.next_tick(),
                "demo",
                "Demo simulation active (60Hz scripted UMvC3 exchanges).",
            )

        self._maybe_attach_live(now)

        if not self.reader.attached:
            err = getattr(self.reader, "last_error", "")
            if self.requested_mode == "auto":
                msg = (
                    f"Waiting for {self.target_process} — showing demo simulation. {err}".strip()
                )
                return self.demo.next_tick(), "demo", msg
            self._tick_counter += 1
            empty_tick = GameTick(
                tick_index=self._tick_counter,
                game_frame=0,
                p1=PlayerRawState(character_name="Waiting…"),
                p2=PlayerRawState(character_name="Waiting…"),
                is_demo=False,
                source="waiting",
            )
            return (
                empty_tick,
                "waiting",
                f"Waiting for {self.target_process} ({self.reader.backend_name}). {err}".strip(),
            )

        if self.use_native_umvc3 and not self.profile.has_minimum_live_fields:
            tick, msg = self.native_reader.read_tick(include_boxes=True)
            if tick is not None:
                return tick, "live", msg
            self._tick_counter += 1
            wait_tick = GameTick(
                tick_index=self._tick_counter,
                game_frame=0,
                p1=PlayerRawState(character_name="Menu / Lobby"),
                p2=PlayerRawState(character_name="Menu / Lobby"),
                is_demo=False,
                source="waiting",
            )
            return wait_tick, "waiting", msg

        if not self.profile.has_minimum_live_fields:
            msg = (
                f"Attached to {self.target_process} (PID {self.reader.pid} @ 0x{self.reader.module_base:X}), "
                f"but profile '{self.profile.name}' is UNCALIBRATED ({self.profile.calibrated_count}/"
                f"{self.profile.total_fields} fields set). Demo data is paused so no fake frames are shown. "
                f"Open Offsets (O) or run 'python3 run.py scan'."
            )
            self._tick_counter += 1
            blank_tick = GameTick(
                tick_index=self._tick_counter,
                game_frame=0,
                p1=PlayerRawState(character_name="Uncalibrated"),
                p2=PlayerRawState(character_name="Uncalibrated"),
                is_demo=False,
                source="uncalibrated",
            )
            return blank_tick, "uncalibrated", msg

        self._tick_counter += 1
        gf = read_game_frame(self.reader, self.profile, fallback=self._tick_counter)
        p1 = read_fighter_state(self.reader, self.profile, "p1")
        p2 = read_fighter_state(self.reader, self.profile, "p2")
        p1.boxes = read_profile_boxes(self.reader, self.profile, "p1")
        p2.boxes = read_profile_boxes(self.reader, self.profile, "p2")
        tick = GameTick(
            tick_index=self._tick_counter,
            game_frame=gf,
            p1=p1,
            p2=p2,
            is_demo=False,
            source="live",
        )
        return (
            tick,
            "live",
            f"Live: {self.target_process} PID {self.reader.pid} @ 0x{self.reader.module_base:X} ({self.reader.backend_name})",
        )

    def _advance_once(self) -> EngineSnapshot:
        now = time.monotonic()
        with self._lock:
            tick, mode, msg = self._build_tick(now)
            # Reset stale demo history/timeline whenever switching between modes (e.g., demo -> uncalibrated/live).
            if self._last_mode and self._last_mode != mode:
                self.engine.reset()
            self._last_mode = mode
            # Skip duplicate live broadcasts when polling faster than 60Hz (same sAction+0xF0 frame)
            if (
                mode == "live"
                and self._latest_snapshot is not None
                and self._latest_snapshot.mode == "live"
                and tick.game_frame == self._latest_snapshot.game_frame
                and self._latest_snapshot.paused == self._paused
            ):
                return self._latest_snapshot
            hitbox_info = detect_hitbox_integration(self.profile, game_dir=self.game_dir)
            snap = self.engine.step(
                tick,
                mode=mode,
                platform_name=platform.system(),
                process_name=self.target_process,
                pid=self.reader.pid if self.reader.attached else None,
                profile_name=self.profile.name,
                profile_verified=self.profile.verified or (mode == "live" and self.use_native_umvc3),
                calibrated_fields=self.profile.calibrated_count,
                total_fields=self.profile.total_fields,
                paused=self._paused,
                status_message=msg,
                hitbox_integration=hitbox_info,
            )
            self._latest_snapshot = snap
        payload = json.dumps(snap.to_dict(), separators=(",", ":"))
        self._broadcast(payload)
        return snap

    def _run_loop(self) -> None:
        interval = 1.0 / float(self.fps)
        next_due = time.monotonic()
        while not self._stop_event.is_set():
            if not self._paused or self._step_once:
                self._step_once = False
                self._advance_once()
            next_due += interval
            sleep_for = next_due - time.monotonic()
            if sleep_for > 0:
                self._stop_event.wait(timeout=sleep_for)
            else:
                next_due = time.monotonic()

    def get_snapshot_dict(self) -> dict[str, Any]:
        with self._lock:
            if self._latest_snapshot is None:
                raise RuntimeError("No snapshot available")
            return self._latest_snapshot.to_dict()

    def control(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = payload or {}
        if action == "toggle_pause":
            with self._lock:
                self._paused = not self._paused
                if self._latest_snapshot is not None:
                    self._latest_snapshot.paused = self._paused
                    encoded = json.dumps(self._latest_snapshot.to_dict(), separators=(",", ":"))
                else:
                    encoded = None
            if encoded:
                self._broadcast(encoded)
        elif action == "step":
            with self._lock:
                self._paused = True
                self._step_once = True
            self._advance_once()
        elif action == "reset":
            with self._lock:
                self.engine.reset()
                self.demo.reset()
                self.native_reader.reset_tracking()
                self._paused = False
            self._advance_once()
        elif action == "set_mode":
            new_mode = str(data.get("mode", "auto"))
            if new_mode not in ("auto", "demo", "live"):
                raise ValueError("mode must be 'auto', 'demo', or 'live'")
            with self._lock:
                self.requested_mode = new_mode
                if new_mode == "demo":
                    self.reader.detach()
                self._last_attach_retry = 0.0
            self._advance_once()
        else:
            raise ValueError(f"Unknown control action: {action!r}")
        return {"ok": True, "paused": self._paused, "mode": self.requested_mode}

    def update_profile_field(self, field_name: str, field_data: dict[str, Any], save: bool = True) -> dict[str, Any]:
        with self._lock:
            if field_name not in self.profile.fields:
                raise KeyError(f"Unknown profile field: {field_name!r}")
            self.profile.fields[field_name] = PointerField.from_dict(field_data)
            if save:
                self.profile.save(self.profile_path)
            summary = self.profile.summary()
        return {"ok": True, "profile": summary}

    def import_ct(self, xml_text: str) -> dict[str, Any]:
        entries = parse_cheat_engine_xml(xml_text)
        return {"ok": True, "entries": entries, "count": len(entries)}

    def save_move_name(self, character_id: int, move_id: int, name: str) -> dict[str, Any]:
        clean = str(name or "").strip()[:48]
        with self._lock:
            self.move_db.set_move_name(character_id, move_id, clean)
            self.move_db.save(self.moves_path)
            # Update matching entries already sitting in the live exchange log
            resolved = self.move_db.move_name(character_id, move_id)
            for mv in self.engine.move_history:
                if mv.move_id == move_id and (mv.character_id == character_id or character_id == -1):
                    mv.move_name = resolved
            if self.engine.p1.current_move and self.engine.p1.current_move.move_id == move_id and (
                self.engine.p1.current_move.character_id == character_id or character_id == -1
            ):
                self.engine.p1.current_move.move_name = resolved
            if self.engine.p2.current_move and self.engine.p2.current_move.move_id == move_id and (
                self.engine.p2.current_move.character_id == character_id or character_id == -1
            ):
                self.engine.p2.current_move.move_name = resolved
            if self.engine.p1.last_move and self.engine.p1.last_move.move_id == move_id and (
                self.engine.p1.last_move.character_id == character_id or character_id == -1
            ):
                self.engine.p1.last_move.move_name = resolved
            if self.engine.p2.last_move and self.engine.p2.last_move.move_id == move_id and (
                self.engine.p2.last_move.character_id == character_id or character_id == -1
            ):
                self.engine.p2.last_move.move_name = resolved
        return {
            "ok": True,
            "character_id": character_id,
            "move_id": f"0x{move_id:04X}",
            "move_name": resolved,
        }


def make_handler(runtime: FrameDataRuntime):
    class OverlayRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def _serve_static(self, rel_path: str) -> None:
            if rel_path in ("", "/"):
                rel_path = "/index.html"
            candidate = (runtime.web_dir / rel_path.lstrip("/")).resolve()
            if not str(candidate).startswith(str(runtime.web_dir.resolve())) or not candidate.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "Not found")
                return
            mime, _ = mimetypes.guess_type(str(candidate))
            body = candidate.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/state":
                self._send_json(runtime.get_snapshot_dict())
                return
            if path == "/api/profile":
                self._send_json(runtime.profile.summary())
                return
            if path == "/api/hitbox":
                self._send_json(detect_hitbox_integration(runtime.profile, game_dir=runtime.game_dir))
                return
            if path == "/api/status":
                self._send_json(
                    {
                        "ok": True,
                        "platform": platform.system(),
                        "backend": runtime.reader.backend_name,
                        "attached": runtime.reader.attached,
                        "pid": runtime.reader.pid,
                        "mode": runtime.requested_mode,
                        "profile_path": str(runtime.profile_path),
                    }
                )
                return
            if path == "/api/stream":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                q = runtime.subscribe()
                try:
                    initial = json.dumps(runtime.get_snapshot_dict(), separators=(",", ":"))
                    self.wfile.write(f"data: {initial}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    while True:
                        try:
                            msg = q.get(timeout=5.0)
                            self.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    runtime.unsubscribe(q)
                return

            self._serve_static(path)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
                if path == "/api/control":
                    action = str(body.get("action", ""))
                    result = runtime.control(action, body)
                    self._send_json(result)
                    return
                if path == "/api/profile/field":
                    name = str(body.get("name", ""))
                    data = body.get("field") or {}
                    save = bool(body.get("save", True))
                    result = runtime.update_profile_field(name, data, save=save)
                    self._send_json(result)
                    return
                if path == "/api/ct-import":
                    xml_text = str(body.get("xml", ""))
                    result = runtime.import_ct(xml_text)
                    self._send_json(result)
                    return
                if path == "/api/moves":
                    cid = int(body.get("character_id", 0))
                    raw_mid = body.get("move_id", 0)
                    mid = int(raw_mid, 0) if isinstance(raw_mid, str) else int(raw_mid)
                    mname = str(body.get("name", ""))
                    if cid < -1 or cid > 100 or mid < 0 or mid > 0xFFFF:
                        raise ValueError("character_id or move_id out of range")
                    result = runtime.save_move_name(cid, mid, mname)
                    self._send_json(result)
                    return
                self._send_json({"ok": False, "error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            except (ValueError, KeyError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    return OverlayRequestHandler


def create_server(runtime: FrameDataRuntime, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    handler = make_handler(runtime)
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server
