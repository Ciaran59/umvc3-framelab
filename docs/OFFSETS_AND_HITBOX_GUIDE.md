# UMvC3 Steam Offset Calibration & Hitbox Integration Guide

This project intentionally ships an **uncalibrated template profile** (`profiles/umvc3_steam.json`) with `base_offset: null` and `verified: false`. No unverified hardcoded addresses are bundled so the tool never displays bogus live frame data.

## 1. Minimum Required Fields for Live Mode

To switch from `demo` / `uncalibrated` to live `umvc3.exe` frame analysis, populate these 5 core pointer chains:

1. `game_frame` (`u32`) — increments by `1` every 60Hz frame during Training Mode / matches.
2. `p1_move_id` (`u32`) — changes when P1 switches action/attack.
3. `p1_anim_frame` (`u32`) — counts up during P1's animation, resets on a new move.
4. `p2_move_id` (`u32`) — same for P2.
5. `p2_anim_frame` (`u32`) — same for P2.

Optional fields unlock full precision:
- `p1_hit_active` / `p2_hit_active` (`bool`) — exact Startup / Active / Recovery splits.
- `p1_hitstun_remaining` / `p2_hitstun_remaining` / `p1_blockstun_remaining` / `p2_blockstun_remaining` (`u32`) — live estimated advantage right on contact (before both fighters return to idle).
- `p1_hitstop_frames` / `p2_hitstop_frames` (`u32`) — direct hitstop counter (the engine also infers hitstop automatically when `anim_frame` freezes during contact/stun).
- `p1_combo_timer_frames` / `p2_combo_timer_frames` (`u32`) and `p1_hsd_factor` / `p2_hsd_factor` (`f32`) — replaces the time-based UMvC3 hitstun deterioration (HSD) estimate with live memory values.
- `p1_pushblock_active` / `p2_pushblock_active` (`bool`), `p1_xfactor_level` / `p2_xfactor_level` (`u8`), `p1_assist_active` / `p2_assist_active` (`bool`).

## 2. Linux / Steam Deck (Proton) Setup

`LinuxProtonMemoryReader` locates `umvc3.exe` via `/proc/<pid>/cmdline`, resolves the module base in `/proc/<pid>/maps`, and reads memory with `process_vm_readv` (falling back to `/proc/<pid>/mem`).

If Yama blocks non-child process reads:

```bash
sudo sysctl -w kernel.yama.ptrace_scope=0
```

Verify attachment before launching the overlay:

```bash
python3 run.py status
```

## 3. Windows Setup

`WindowsMemoryReader` uses Win32 APIs (`CreateToolhelp32Snapshot`, `OpenProcess`, `ReadProcessMemory`, `VirtualQueryEx`) via Python's built-in `ctypes` — no `pip install` needed. Run from the same privilege level as Steam/UMvC3.

## 4. Finding & Importing Pointer Chains

### Option A — Built-in Cross-Platform Scanner

```bash
python3 run.py scan --type u32 --align 4
```

Example workflow in Training Mode for `p1_anim_frame`:
1. `first exact 0` (while standing idle)
2. Perform a move and pause mid-animation → `next increased`
3. Return to idle → `next exact 0`
4. Repeat until a small list remains → `list 20`

### Option B — Import from Cheat Engine `.CT` XML

Paste a `<CheatTable>` or `<CheatEntry>` XML snippet inside the **Offsets** drawer (`O` hotkey) or run:

```bash
python3 run.py import-ct path/to/table.CT
```

Cheat Engine stores `<Offsets>` from deepest to shallowest dereference; the importer automatically reverses them into traversal order matching `profiles/umvc3_steam.json`.

### Tip: Community Reference Tools

For reverse-engineering context and existing pointer research on UMvC3 Steam (MT Framework):
- [EternalYoshi/UMVC3TrainingToolsInt](https://github.com/EternalYoshi/UMVC3TrainingToolsInt) — internal ImGui training mode utility (D3D11)
- [ermaccer/UMVC3Hook](https://github.com/ermaccer/UMVC3Hook) — base ASI loader / hook framework (`dinput8.dll`)
- [tge-was-taken/umvc3-tools](https://github.com/tge-was-taken/umvc3-tools) — MT Framework binary templates & research

## 5. Timestone Rollback Netcode Compatibility

Timestone (`tilderain/Timestone`) injects into `umvc3.exe` via `dinput8.dll` + `Timestone.asi` — it does **not** change the process name.

- **No loader conflict & no desyncs:** UMvC3 FrameLab is strictly an **external, read-only** process memory reader. It never writes to `umvc3.exe` memory and never touches `dinput8.dll`.
- **Rollback-safe frame tracking:** In live mode, `FrameDataEngine` ignores duplicate `game_frame` polls (e.g., paused/loading) and keeps a ring buffer of frame checkpoints so backward `game_frame` jumps of 1–15 frames (rollbacks) cleanly **rewind** startup/active/recovery/stun/timeline state instead of double-counting frames. Larger backward jumps (>15 frames) trigger a clean round/training reset.
- **Avoid overwriting `dinput8.dll`:** Do **not** overwrite Timestone's `dinput8.dll` with separate loaders from `SphereTest` or `UMVC3Hook` when playing online. Prefer external read-only viewers like `UMVC3HitboxViewer` or mapped live box offsets.

## 6. Hitbox / Hurtbox Toggle & External Viewer Integration

Press `H` in the overlay (or click **Boxes**) to open the 2D box viewer with Hit, Hurt, Push, and Throw layer toggles:

- **Demo mode (`--mode demo`)**: renders synchronized demo collision boxes alongside the scripted UMvC3 exchanges.
- **Live memory boxes**: configure `hitbox_arrays.p1_boxes` and `hitbox_arrays.p2_boxes` in `profiles/umvc3_steam.json` (`base_offset`, `offsets`, `stride`, `x_off`, `y_off`, `w_off`, `h_off`, `kind_off`). Box kind integers map `0=hurt`, `1=hit`, `2=push`, `3=throw`.
- **External hitbox viewers**: pass `--game-dir "/path/to/ULTIMATE MARVEL VS. CAPCOM 3"` (or set `UMVC3_GAME_DIR`) to detect installed viewer mods:
  - [EternalYoshi/SphereTest](https://github.com/EternalYoshi/SphereTest) — internal `.asi` hitsphere viewer (hotkey configured via hex Windows VK code in `SphereTest.ini`)
  - [newtonjin/UMVC3HitboxViewer](https://github.com/newtonjin/UMVC3HitboxViewer) — external transparent overlay for UMvC3 Steam v1.0.6 (windowed / borderless)
