"""Hitbox/hurtbox struct reading and external viewer integration helpers."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .memory import MemoryReader
from .models import Box2D
from .offsets import BoxArraySpec, OffsetProfile

_BOX_KIND_MAP = {
    0: "hurt",
    1: "hit",
    2: "push",
    3: "throw",
}


def read_box_array(reader: MemoryReader, spec: BoxArraySpec, count: int | None = None) -> list[Box2D]:
    """Read an array of 2D-projected collision boxes using a configured BoxArraySpec."""
    if not spec.is_configured or spec.base_offset is None:
        return []
    addr = reader.module_base + spec.base_offset
    if reader.module_base == 0:
        return []
    for off in spec.offsets:
        ptr = reader.read_pointer(addr)
        if ptr is None:
            return []
        addr = ptr + off

    total = spec.max_boxes if count is None else max(0, min(count, spec.max_boxes))
    boxes: list[Box2D] = []
    for i in range(total):
        entry = addr + i * spec.stride
        x = reader.read_value(entry + spec.x_off, "f32")
        y = reader.read_value(entry + spec.y_off, "f32")
        w = reader.read_value(entry + spec.w_off, "f32")
        h = reader.read_value(entry + spec.h_off, "f32")
        kind_raw = reader.read_value(entry + spec.kind_off, "u32")
        if None in (x, y, w, h, kind_raw) or w <= 0 or h <= 0:
            continue
        boxes.append(
            Box2D(
                kind=_BOX_KIND_MAP.get(int(kind_raw), "hurt"),
                x=float(x),
                y=float(y),
                w=float(w),
                h=float(h),
                label=f"{_BOX_KIND_MAP.get(int(kind_raw), 'box')}_{i}",
            )
        )
    return boxes


def read_profile_boxes(reader: MemoryReader, profile: OffsetProfile, prefix: str) -> list[Box2D]:
    """Read configured collision box array for 'p1' or 'p2', if present."""
    spec = profile.hitbox_arrays.get(f"{prefix}_boxes")
    if spec is None or not spec.is_configured:
        return []
    count = None
    if spec.count_field and spec.count_field in profile.fields:
        cf = profile.fields[spec.count_field]
        if cf.is_configured:
            raw_count = reader.read_field(cf)
            if isinstance(raw_count, int):
                count = raw_count
    return read_box_array(reader, spec, count=count)


def detect_hitbox_integration(profile: OffsetProfile, game_dir: str | None = None) -> dict[str, Any]:
    """Report live box reader readiness and external UMvC3 viewer integration options."""
    p1_cfg = profile.hitbox_arrays.get("p1_boxes")
    p2_cfg = profile.hitbox_arrays.get("p2_boxes")
    native_ready = True  # Built-in Umvc3NativeReader reads +0x4200 / +0x4E10 live sphere arrays

    detected_files: list[str] = []
    search_dirs: list[Path] = []
    if game_dir:
        search_dirs.append(Path(game_dir))
    env_dir = os.environ.get("UMVC3_GAME_DIR")
    if env_dir:
        search_dirs.append(Path(env_dir))

    known_markers = (
        "Timestone.asi",
        "Timestone.dll",
        "SphereTest.asi",
        "SphereTest.ini",
        "dinput8.dll",
        "UMVC3Hook.asi",
        "UMVC3HitboxViewer.exe",
    )
    timestone_detected = False
    for directory in search_dirs:
        if directory.is_dir():
            for marker in known_markers:
                if (directory / marker).exists():
                    detected_files.append(str(directory / marker))
                    if marker.lower().startswith("timestone"):
                        timestone_detected = True

    return {
        "native_memory_boxes_configured": native_ready,
        "timestone_detected": timestone_detected,
        "timestone_note": (
            "Timestone runs inside umvc3.exe via dinput8.dll. This tool is strictly external & read-only "
            "(no dinput8.dll replacement, no memory writes, safe against desyncs). "
            "Do NOT overwrite Timestone's dinput8.dll with SphereTest/UMVC3Hook loaders."
        ),
        "detected_external_mods": detected_files,
        "recommended_viewers": [
            {
                "name": "SphereTest (EternalYoshi)",
                "url": "https://github.com/EternalYoshi/SphereTest",
                "method": "Internal ASI plugin via dinput8.dll (Windows/Proton); toggle hotkey configured via hex VK code in SphereTest.ini.",
            },
            {
                "name": "UMVC3HitboxViewer (newtonjin)",
                "url": "https://github.com/newtonjin/UMVC3HitboxViewer",
                "method": "External transparent overlay targeting UMvC3 Steam v1.0.6 (windowed / borderless).",
            },
            {
                "name": "UMVC3Hook (ermaccer)",
                "url": "https://github.com/ermaccer/UMVC3Hook",
                "method": "Base ASI loader framework commonly paired with SphereTest and training tools.",
            },
        ],
    }
