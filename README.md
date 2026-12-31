# UMvC3 FrameLab

Cross-platform (**Linux/Proton & Windows**) **read-only live frame data & hitbox overlay** for **Ultimate Marvel vs. Capcom 3 (Steam)** — designed for **Timestone rollback netcode** compatibility with **zero external Python dependencies**.

Combines **TekkenOverlay-style numeric readouts** with a **StriveFrameViewer / SF6-style 60Hz scrolling frame meter** and a **uniform-aspect sphere/capsule hitbox viewer**.

## Features

- **Exact Live UMvC3 Steam (v1.0.6) Frame Data** (`umvc3_fd/umvc3_native.py`)
  - Tracks **monotonic 60Hz match frame counter** (`sAction + 0xF0`) with **seqlock-style atomic reads** (`gf_before == gf_after`) to prevent torn mid-tick frames.
  - Exact **Startup (`SU`)**, **Active (`AC`)**, **Recovery (`RC`)**, **Total (`TOT`)**, **Hitstop (`STOP`)**, and **Gap (`GAP`)** counts using UMvC3's own `cAtkCtrl` timing floats (`+0x18AC/+0x18B0/+0x18BC`).
  - **Cancelable / Early-Actionable Recovery** tail detection (`+0x14F4 & 0x00400000` + `+0x14FC & 0x01000000` with transition bit `0x10000000` excluded) — displays purple `Cancel` frames and both effective and `(raw)` advantage (e.g. **Dante `5S`: `-9` on block, raw `-18`**).
  - **Active point-character linked-list tracking** across tags, snaps, KOs, and active assists (ignoring idle bench teammates off the `Z=0` plane).
  - **Live Hitstun / Blockstun** remaining & totals with stale-float filtering (`+0x414C` / `+0x4150` flags).
  - **Pushblock (`PB`)**, **X-Factor (`XF`)**, **Assist (`AST`)**, **Meter**, **HP**, and **HSD** decay indicators.
- **Timestone Rollback Safe**
  - Strictly **external & read-only** — never writes to `umvc3.exe`, never modifies `dinput8.dll`, and never causes online desyncs.
  - 20-frame checkpoint rewind buffer handles backward `sAction + 0xF0` jumps during rollbacks (`RB` counter badge).
- **High-Precision Hitbox / Hurtbox View (`H`)**
  - Renders true **1:1 uniform-aspect spheres** (`+0x4E10` hurtboxes) and **capsules/spheres** (`+0x4200` active hitboxes, only drawn during active frames), stage floor ticks, and live `dX` spacing readout.
- **All 52 Characters + Click-to-Name Move IDs + SuperCombo Links**
  - Built-in roster (`0–51`) with color-coded character emblems beside each fighter's name (drop optional `<id>.png` files into `web/icons/` to override locally).
  - Click any **Move ID** in the HUD or any row in the **Exchange Log** to label it — saved straight to `data/moves.json`.
  - Direct **`SC`** link next to each fighter's name opens their **SuperCombo Wiki** page.
- **OBS Ready & Zero Dependencies**
  - Runs on Python 3.10+ stdlib only (`http.server`, SSE `/api/stream`, `ctypes`).
  - Transparent OBS Browser Source URL: `http://127.0.0.1:8765/?transparent=1`
  - Hotkeys: `Space` Pause, `.` Step +1F, `R` Reset, `H` Boxes, `C` Compact, `T` OBS Alpha, `O` Offsets, `?` Guide.

## Quick Start

```bash
# Requires Python 3.10+ (no pip install needed)
python3 run.py serve --fps 120 --open
```

- Open `http://127.0.0.1:8765/` if your browser doesn't launch automatically.
- Preview without the game open: `python3 run.py serve --mode demo --open`
- Check process attachment: `python3 run.py status`
- Windows native uses Win32 `ReadProcessMemory` via `ctypes`.
- Linux / Steam Deck (Proton) uses `/proc/<pid>/maps` + `process_vm_readv` (`/proc/<pid>/mem` fallback). If reads are blocked by Yama:
  ```bash
  sudo sysctl -w kernel.yama.ptrace_scope=0
  ```
  *(Re-enable later with `sudo sysctl -w kernel.yama.ptrace_scope=1`.)*

## How It Was Built

1. **Cross-platform Memory Layer** (`umvc3_fd/memory.py`): Pure-stdlib `ctypes` bindings for Windows (`kernel32`) and Linux/Proton (`libc.so.6` `process_vm_readv` + `/proc/<pid>/mem`).
2. **MT Framework Reader** (`umvc3_fd/umvc3_native.py`): Module-relative (ASLR-safe) pointers verified against open-source UMvC3 tooling and live 60Hz frame traces (`sBattleSetting`, `sCharacter`, `sAction`, `cAtkCtrl`, state bitmasks, and collision sphere/capsule arrays).
3. **Frame Data Engine** (`umvc3_fd/engine.py`): Tracks 60Hz state transitions, excludes hitstop, measures exact `opp_idle - self_idle` (and `opp_idle - first_cancelable_frame`) in real game frames, and rewinds on rollbacks.
4. **Local SSE Overlay** (`umvc3_fd/server.py`, `web/`): Stdlib `ThreadingHTTPServer` pushing live JSON snapshots over Server-Sent Events to an HTML5 Canvas UI.

## Security & Safety

- **Read-only memory access:** Opens `umvc3.exe` strictly with `PROCESS_VM_READ | PROCESS_QUERY_INFORMATION` (Windows) or `O_RDONLY` / `process_vm_readv` (Linux). **Never writes to game memory or injects DLLs.**
- **Safe with Timestone online:** Does not replace `dinput8.dll` and cannot alter game state or trigger desyncs. *(Do not overwrite Timestone's `dinput8.dll` with separate internal mod loaders.)*
- **Localhost-only by default:** Binds to `127.0.0.1:8765`, makes zero outbound network requests, collects zero telemetry, and uses no third-party Python packages. Only pass `--host 0.0.0.0` on a trusted private LAN.
- **No game assets redistributed:** Character emblems are generated SVG/CSS monograms, and move labels live in editable JSON.
- **Caveats:**
  - On Linux, `ptrace_scope=0` relaxes ptrace restrictions for your user session until reboot (or until reset to `1`).
  - If you later package the script as a Windows `.exe` (e.g., PyInstaller), memory-reading tools can occasionally trigger false-positive antivirus warnings; running from readable Python source avoids this.

## Contributing Move Names

Every character has hundreds of internal `anmchr` IDs. You can label moves while labbing by clicking any `0xXXXX` move in the overlay — it saves to `data/moves.json`. Pull requests adding verified character move ID maps are very welcome!

## Tests & Diagnostics

```bash
python3 -m unittest discover -s tests -v
python3 run.py status
python3 tools/probe_cancel_bits.py --seconds 8
```

## AI Disclosure

This project was built with AI assistance using **Gemini Helium (High)** in **Google Antigravity**. Memory offsets were derived from the open-source community tools credited below and verified live against UMvC3 Steam (with Timestone rollback) along with automated unit tests (`python3 -m unittest discover -s tests -v`).

## Credits & Acknowledgements

UMvC3 Steam memory layout and tooling research made possible by the community:
- [EternalYoshi/UMVC3TrainingToolsInt](https://github.com/EternalYoshi/UMVC3TrainingToolsInt)
- [EternalYoshi/SphereTest](https://github.com/EternalYoshi/SphereTest)
- [newtonjin/UMVC3HitboxViewer](https://github.com/newtonjin/UMVC3HitboxViewer)
- [ermaccer/UMVC3Hook](https://github.com/ermaccer/UMVC3Hook)
- [tilderain/Timestone](https://github.com/tilderain/Timestone) (rollback netcode)
- HKHaan (`sMvc3Main` / MT Framework research)
- [SuperCombo Wiki](https://wiki.supercombo.gg/w/UMVC3)

## License

[MIT](LICENSE). This project is an independent fan-made training utility and is not affiliated with Capcom or Marvel.
