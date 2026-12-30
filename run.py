#!/usr/bin/env python3
"""UMvC3 FrameLab — cross-platform live frame data overlay CLI."""

from __future__ import annotations

import argparse
import json
import platform
import sys
import webbrowser
from pathlib import Path

from umvc3_fd.memory import create_platform_reader
from umvc3_fd.offsets import OffsetProfile, parse_cheat_engine_xml
from umvc3_fd.scanner import MemoryScanner
from umvc3_fd.server import FrameDataRuntime, create_server

ROOT = Path(__file__).resolve().parent
DEFAULT_PROFILE = ROOT / "profiles" / "umvc3_steam.json"
DEFAULT_MOVES = ROOT / "data" / "moves.json"
WEB_DIR = ROOT / "web"


def cmd_serve(args: argparse.Namespace) -> int:
    runtime = FrameDataRuntime(
        profile_path=Path(args.profile),
        moves_path=Path(args.moves),
        web_dir=WEB_DIR,
        mode=args.mode,
        target_process=args.process,
        pid=args.pid,
        game_dir=args.game_dir,
        fps=args.fps,
    )
    runtime.start()
    server = create_server(runtime, host=args.host, port=args.port)
    url = f"http://{args.host}:{args.port}/"
    print(f"UMvC3 FrameLab running at {url}")
    print(f"  OBS Browser Source: {url}?transparent=1")
    print(f"  Mode: {args.mode} | Platform: {platform.system()} ({runtime.reader.backend_name})")
    print(f"  Profile: {args.profile} ({runtime.profile.calibrated_count}/{runtime.profile.total_fields} configured)")
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping UMvC3 FrameLab…")
    finally:
        server.server_close()
        runtime.stop()
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    reader = create_platform_reader(pointer_size=8)
    if not reader.attach(args.process, pid=args.pid):
        print(f"Failed to attach to {args.process}: {getattr(reader, 'last_error', 'not found')}")
        return 1
    print(f"Attached to {args.process} (PID {reader.pid}) base=0x{reader.module_base:X} [{reader.backend_name}]")
    scanner = MemoryScanner(reader, value_type=args.type, alignment=args.align)
    print("Commands: first <unknown|exact VAL> | next <exact VAL|changed|unchanged|increased|decreased> | list [N] | quit")
    while True:
        try:
            line = input("scan> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        parts = line.split()
        cmd = parts[0].lower()
        try:
            if cmd in ("quit", "exit", "q"):
                break
            elif cmd == "first" and len(parts) >= 2:
                mode = parts[1].lower()
                val = parts[2] if len(parts) >= 3 else None
                count = scanner.first_scan(mode=mode, value=val, writable_only=not args.all_regions)
                print(f"  Found {count} candidate(s).")
            elif cmd == "next" and len(parts) >= 2:
                mode = parts[1].lower()
                val = parts[2] if len(parts) >= 3 else None
                count = scanner.next_scan(mode=mode, value=val)
                print(f"  Remaining: {count} candidate(s).")
            elif cmd == "list":
                lim = int(parts[1]) if len(parts) >= 2 else 20
                for item in scanner.top_results(limit=lim):
                    print(f"  {item['address']} (base+{item['module_offset'] or '?'}) = {item['value']} (prev {item['previous']})")
            else:
                print("  Unknown command.")
        except Exception as exc:
            print(f"  Error: {exc}")
    reader.detach()
    return 0


def cmd_import_ct(args: argparse.Namespace) -> int:
    xml_text = Path(args.file).read_text(encoding="utf-8", errors="replace")
    entries = parse_cheat_engine_xml(xml_text)
    print(json.dumps(entries, indent=2))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    profile = OffsetProfile.load(args.profile)
    reader = create_platform_reader(profile.pointer_size)
    attached = reader.attach(args.process, pid=args.pid)
    info = {
        "platform": platform.system(),
        "backend": reader.backend_name,
        "process": args.process,
        "attached": attached,
        "pid": reader.pid if attached else None,
        "module_base": f"0x{reader.module_base:X}" if attached else None,
        "last_error": getattr(reader, "last_error", ""),
        "profile_verified": profile.verified,
        "native_umvc3_v106_reader": True,
        "profile_calibrated": f"{profile.calibrated_count}/{profile.total_fields}",
        "minimum_live_fields_ready": profile.verified or profile.has_minimum_live_fields,
    }
    reader.detach()
    print(json.dumps(info, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="UMvC3 FrameLab — live frame data overlay")
    sub = parser.add_subparsers(dest="command")

    p_serve = sub.add_parser("serve", help="Start the local 60Hz overlay server (default)")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--mode", choices=("auto", "demo", "live"), default="auto")
    p_serve.add_argument("--process", default="umvc3.exe")
    p_serve.add_argument("--pid", type=int, default=None)
    p_serve.add_argument("--profile", default=str(DEFAULT_PROFILE))
    p_serve.add_argument("--moves", default=str(DEFAULT_MOVES))
    p_serve.add_argument("--game-dir", default=None)
    p_serve.add_argument("--fps", type=int, default=60)
    p_serve.add_argument("--open", action="store_true", help="Open overlay URL in default browser")

    p_scan = sub.add_parser("scan", help="Interactive cross-platform memory calibration scanner")
    p_scan.add_argument("--process", default="umvc3.exe")
    p_scan.add_argument("--pid", type=int, default=None)
    p_scan.add_argument("--type", default="u32", choices=("u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64", "f32", "f64"))
    p_scan.add_argument("--align", type=int, default=4)
    p_scan.add_argument("--all-regions", action="store_true", help="Include read-only mappings")

    p_ct = sub.add_parser("import-ct", help="Parse a Cheat Engine .CT file into pointer chain JSON")
    p_ct.add_argument("file")

    p_stat = sub.add_parser("status", help="Check process attach status and profile readiness")
    p_stat.add_argument("--process", default="umvc3.exe")
    p_stat.add_argument("--pid", type=int, default=None)
    p_stat.add_argument("--profile", default=str(DEFAULT_PROFILE))

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw or raw[0].startswith("-"):
        raw = ["serve"] + raw
    args = parser.parse_args(raw)
    if args.command == "serve":
        return cmd_serve(args)
    if args.command == "scan":
        return cmd_scan(args)
    if args.command == "import-ct":
        return cmd_import_ct(args)
    if args.command == "status":
        return cmd_status(args)
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
