"""Cross-platform process memory reader (Windows + Linux/Proton + Mock)."""

from __future__ import annotations

import ctypes
import os
import platform
import struct
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .models import PlayerRawState
from .offsets import OffsetProfile, PointerField, VALID_VALUE_TYPES

_STRUCT_FORMATS = {
    "u8": "<B",
    "i8": "<b",
    "u16": "<H",
    "i16": "<h",
    "u32": "<I",
    "i32": "<i",
    "u64": "<Q",
    "i64": "<q",
    "f32": "<f",
    "f64": "<d",
    "bool": "<?",
}


@dataclass
class MemoryRegion:
    """Readable virtual memory region used by the calibration scanner."""

    start: int
    end: int
    perms: str = "rw"
    label: str = ""

    @property
    def size(self) -> int:
        return max(0, self.end - self.start)


class MemoryReader(ABC):
    """Abstract memory reader interface shared across OS backends and tests."""

    pid: Optional[int] = None
    process_name: str = ""
    module_base: int = 0
    pointer_size: int = 8
    backend_name: str = "abstract"

    @abstractmethod
    def attach(self, process_name: str = "umvc3.exe", pid: Optional[int] = None) -> bool:
        """Attach to target process and resolve main module base address."""

    @abstractmethod
    def detach(self) -> None:
        """Release process handles."""

    @property
    @abstractmethod
    def attached(self) -> bool:
        """Return True if currently attached to a live process."""

    @abstractmethod
    def read_bytes(self, address: int, size: int) -> Optional[bytes]:
        """Read `size` bytes starting at `address`, returning None on failure."""

    @abstractmethod
    def list_readable_regions(self, writable_only: bool = True) -> list[MemoryRegion]:
        """List readable memory regions for calibration scanning."""

    def read_value(self, address: int, value_type: str):
        fmt = _STRUCT_FORMATS.get(value_type)
        size = VALID_VALUE_TYPES.get(value_type)
        if not fmt or not size:
            raise ValueError(f"Unsupported value_type: {value_type!r}")
        raw = self.read_bytes(address, size)
        if raw is None or len(raw) != size:
            return None
        return struct.unpack(fmt, raw)[0]

    def read_pointer(self, address: int) -> Optional[int]:
        vtype = "u64" if self.pointer_size == 8 else "u32"
        val = self.read_value(address, vtype)
        if val is None or val == 0:
            return None
        return int(val)

    def resolve_chain(self, field: PointerField) -> Optional[int]:
        """Resolve a module-relative pointer chain to its final target address."""
        if not field.is_configured or field.base_offset is None or self.module_base == 0:
            return None
        addr = self.module_base + field.base_offset
        if not field.offsets:
            return addr
        # Traverse pointer dereferences: for each offset, dereference current addr then add offset.
        for off in field.offsets:
            ptr = self.read_pointer(addr)
            if ptr is None:
                return None
            addr = ptr + off
        return addr

    def read_field(self, field: PointerField):
        """Resolve and read a typed PointerField value."""
        addr = self.resolve_chain(field)
        if addr is None:
            return None
        if field.bit_mask is not None and field.value_type == "bool":
            raw_byte = self.read_value(addr, "u8")
            if raw_byte is None:
                return None
            return (int(raw_byte) & field.bit_mask) != 0
        val = self.read_value(addr, field.value_type)
        if val is None:
            return None
        if field.bit_mask is not None and isinstance(val, int):
            return val & field.bit_mask
        return val


class MockMemoryReader(MemoryReader):
    """In-memory byte buffer reader used by unit tests and offline dry runs."""

    backend_name = "mock"

    def __init__(self, module_base: int = 0x140000000, pointer_size: int = 8) -> None:
        self.module_base = module_base
        self.pointer_size = pointer_size
        self.pid = 4242
        self.process_name = "umvc3.exe"
        self._attached = True
        self._segments: dict[int, bytearray] = {}

    def map_segment(self, start: int, size: int, initial: bytes = b"") -> None:
        buf = bytearray(size)
        if initial:
            buf[: len(initial)] = initial[:size]
        self._segments[start] = buf

    def write_bytes(self, address: int, data: bytes) -> None:
        for base, buf in self._segments.items():
            end = base + len(buf)
            if base <= address and address + len(data) <= end:
                rel = address - base
                buf[rel : rel + len(data)] = data
                return
        raise KeyError(f"Address 0x{address:X} not mapped in MockMemoryReader")

    def write_value(self, address: int, value_type: str, value) -> None:
        fmt = _STRUCT_FORMATS[value_type]
        self.write_bytes(address, struct.pack(fmt, value))

    def attach(self, process_name: str = "umvc3.exe", pid: Optional[int] = None) -> bool:
        self.process_name = process_name
        if pid is not None:
            self.pid = pid
        self._attached = True
        return True

    def detach(self) -> None:
        self._attached = False

    @property
    def attached(self) -> bool:
        return self._attached

    def read_bytes(self, address: int, size: int) -> Optional[bytes]:
        if not self._attached or size <= 0:
            return None
        for base, buf in self._segments.items():
            end = base + len(buf)
            if base <= address and address + size <= end:
                rel = address - base
                return bytes(buf[rel : rel + size])
        return None

    def list_readable_regions(self, writable_only: bool = True) -> list[MemoryRegion]:
        return [
            MemoryRegion(start=base, end=base + len(buf), perms="rw-p", label="mock")
            for base, buf in sorted(self._segments.items())
        ]


class _IOVec(ctypes.Structure):
    _fields_ = [("iov_base", ctypes.c_void_p), ("iov_len", ctypes.c_size_t)]


class LinuxProtonMemoryReader(MemoryReader):
    """Memory reader for UMvC3 Steam running on Linux via Proton / Wine."""

    backend_name = "linux-proton"

    def __init__(self, pointer_size: int = 8) -> None:
        self.pointer_size = pointer_size
        self.pid: Optional[int] = None
        self.process_name = ""
        self.module_base = 0
        self._mem_fd: Optional[int] = None
        self._libc = None
        self.last_error = ""
        try:
            self._libc = ctypes.CDLL("libc.so.6", use_errno=True)
            self._libc.process_vm_readv.argtypes = [
                ctypes.c_int,
                ctypes.POINTER(_IOVec),
                ctypes.c_ulong,
                ctypes.POINTER(_IOVec),
                ctypes.c_ulong,
                ctypes.c_ulong,
            ]
            self._libc.process_vm_readv.restype = ctypes.c_ssize_t
        except OSError:
            self._libc = None

    @property
    def attached(self) -> bool:
        if self.pid is None:
            return False
        return Path(f"/proc/{self.pid}").is_dir()

    def _find_candidate_pids(self, process_name: str) -> list[int]:
        needle = process_name.lower()
        proc = Path("/proc")
        if not proc.is_dir():
            return []
        matches: list[int] = []
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                cmdline = (entry / "cmdline").read_bytes().decode("utf-8", errors="ignore").lower()
                comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip().lower()
            except OSError:
                continue
            if needle in cmdline or needle in comm:
                matches.append(int(entry.name))
        return matches

    def _find_pid(self, process_name: str) -> Optional[int]:
        matches = self._find_candidate_pids(process_name)
        return matches[0] if matches else None

    def _find_module_base(self, pid: int, module_name: str) -> int:
        needle = module_name.lower()
        maps_path = Path(f"/proc/{pid}/maps")
        try:
            text = maps_path.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            self.last_error = f"Cannot read {maps_path}: {exc}"
            return 0
        candidates: list[int] = []
        for line in text.splitlines():
            parts = line.split(None, 5)
            if len(parts) < 6:
                continue
            addr_range, perms, _off, _dev, _inode, pathname = parts
            if needle in pathname.lower() and "r" in perms:
                start_hex = addr_range.split("-", 1)[0]
                try:
                    candidates.append(int(start_hex, 16))
                except ValueError:
                    pass
        if not candidates:
            return 0
        return min(candidates)

    def attach(self, process_name: str = "umvc3.exe", pid: Optional[int] = None) -> bool:
        self.detach()
        self.last_error = ""
        target_pids = [pid] if pid is not None else self._find_candidate_pids(process_name)
        if not target_pids:
            self.last_error = f"Process '{process_name}' not found."
            return False
        target_pid: Optional[int] = None
        base = 0
        for cand in target_pids:
            cand_base = self._find_module_base(cand, process_name)
            if cand_base != 0:
                target_pid = cand
                base = cand_base
                break
        if target_pid is None or base == 0:
            self.last_error = (
                f"Found {len(target_pids)} PID(s) matching '{process_name}', "
                f"but none mapped '{process_name}' in /proc/<pid>/maps (Proton wrapper or ptrace blocked)."
            )
            return False
        self.pid = target_pid
        self.process_name = process_name
        self.module_base = base
        try:
            self._mem_fd = os.open(f"/proc/{target_pid}/mem", os.O_RDONLY)
        except OSError as exc:
            # Keep attached if process_vm_readv works, record hint otherwise.
            self._mem_fd = None
            self.last_error = (
                f"Opened PID {target_pid} but /proc/{target_pid}/mem denied ({exc}). "
                "On Linux you may need ptrace_scope=0 or CAP_SYS_PTRACE."
            )
        return True

    def detach(self) -> None:
        if self._mem_fd is not None:
            try:
                os.close(self._mem_fd)
            except OSError:
                pass
            self._mem_fd = None
        self.pid = None
        self.module_base = 0

    def read_bytes(self, address: int, size: int) -> Optional[bytes]:
        if self.pid is None or address <= 0 or size <= 0:
            return None
        if self._libc is not None:
            buf = ctypes.create_string_buffer(size)
            local = _IOVec(ctypes.cast(buf, ctypes.c_void_p), size)
            remote = _IOVec(ctypes.c_void_p(address), size)
            nread = self._libc.process_vm_readv(
                self.pid, ctypes.byref(local), 1, ctypes.byref(remote), 1, 0
            )
            if nread == size:
                return buf.raw
        if self._mem_fd is not None:
            try:
                data = os.pread(self._mem_fd, size, address)
                if len(data) == size:
                    return data
            except OSError:
                return None
        return None

    def list_readable_regions(self, writable_only: bool = True) -> list[MemoryRegion]:
        if self.pid is None:
            return []
        regions: list[MemoryRegion] = []
        try:
            text = Path(f"/proc/{self.pid}/maps").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return []
        for line in text.splitlines():
            parts = line.split(None, 5)
            if len(parts) < 5:
                continue
            addr_range, perms = parts[0], parts[1]
            if "r" not in perms:
                continue
            if writable_only and "w" not in perms:
                continue
            label = parts[5] if len(parts) >= 6 else ""
            if label.startswith("[vvar]") or label.startswith("[vdso]") or label.startswith("[vsyscall]"):
                continue
            try:
                s_hex, e_hex = addr_range.split("-", 1)
                start, end = int(s_hex, 16), int(e_hex, 16)
            except ValueError:
                continue
            if end > start and (end - start) <= 256 * 1024 * 1024:
                regions.append(MemoryRegion(start=start, end=end, perms=perms, label=label))
        return regions


class WindowsMemoryReader(MemoryReader):
    """Memory reader for native Windows UMvC3 Steam (umvc3.exe) using Win32 API."""

    backend_name = "windows-win32"

    _PROCESS_VM_READ = 0x0010
    _PROCESS_QUERY_INFORMATION = 0x0400
    _TH32CS_SNAPPROCESS = 0x00000002
    _TH32CS_SNAPMODULE = 0x00000008
    _TH32CS_SNAPMODULE32 = 0x00000010
    _MEM_COMMIT = 0x1000
    _PAGE_GUARD = 0x100
    _PAGE_NOACCESS = 0x01
    _PAGE_READWRITE = 0x04
    _PAGE_WRITECOPY = 0x08
    _PAGE_EXECUTE_READWRITE = 0x40
    _PAGE_EXECUTE_WRITECOPY = 0x80

    def __init__(self, pointer_size: int = 8) -> None:
        self.pointer_size = pointer_size
        self.pid: Optional[int] = None
        self.process_name = ""
        self.module_base = 0
        self._handle = None
        self.last_error = ""
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    @property
    def attached(self) -> bool:
        return self._handle is not None and self.pid is not None

    def _find_pid(self, process_name: str) -> Optional[int]:
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        k32 = self._kernel32
        snap = k32.CreateToolhelp32Snapshot(self._TH32CS_SNAPPROCESS, 0)
        if snap == ctypes.c_void_p(-1).value:
            return None
        try:
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            needle = process_name.lower()
            if k32.Process32FirstW(snap, ctypes.byref(pe)):
                while True:
                    if pe.szExeFile.lower() == needle:
                        return int(pe.th32ProcessID)
                    if not k32.Process32NextW(snap, ctypes.byref(pe)):
                        break
        finally:
            k32.CloseHandle(snap)
        return None

    def _find_module_base(self, pid: int, module_name: str) -> int:
        from ctypes import wintypes

        class MODULEENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("th32ModuleID", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("GlblcntUsage", wintypes.DWORD),
                ("ProccntUsage", wintypes.DWORD),
                ("modBaseAddr", ctypes.c_void_p),
                ("modBaseSize", wintypes.DWORD),
                ("hModule", wintypes.HMODULE),
                ("szModule", wintypes.WCHAR * 256),
                ("szExePath", wintypes.WCHAR * 260),
            ]

        k32 = self._kernel32
        snap = k32.CreateToolhelp32Snapshot(
            self._TH32CS_SNAPMODULE | self._TH32CS_SNAPMODULE32, pid
        )
        if snap == ctypes.c_void_p(-1).value:
            return 0
        try:
            me = MODULEENTRY32W()
            me.dwSize = ctypes.sizeof(MODULEENTRY32W)
            needle = module_name.lower()
            if k32.Module32FirstW(snap, ctypes.byref(me)):
                while True:
                    if me.szModule.lower() == needle:
                        return int(me.modBaseAddr or 0)
                    if not k32.Module32NextW(snap, ctypes.byref(me)):
                        break
        finally:
            k32.CloseHandle(snap)
        return 0

    def attach(self, process_name: str = "umvc3.exe", pid: Optional[int] = None) -> bool:
        self.detach()
        self.last_error = ""
        target_pid = pid if pid is not None else self._find_pid(process_name)
        if target_pid is None:
            self.last_error = f"Process '{process_name}' not found."
            return False
        access = self._PROCESS_VM_READ | self._PROCESS_QUERY_INFORMATION
        handle = self._kernel32.OpenProcess(access, False, target_pid)
        if not handle:
            self.last_error = f"OpenProcess failed for PID {target_pid} (error {ctypes.get_last_error()})."
            return False
        base = self._find_module_base(target_pid, process_name)
        if base == 0:
            self._kernel32.CloseHandle(handle)
            self.last_error = f"Could not resolve base address for '{process_name}'."
            return False
        self._handle = handle
        self.pid = target_pid
        self.process_name = process_name
        self.module_base = base
        return True

    def detach(self) -> None:
        if self._handle is not None:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None
        self.pid = None
        self.module_base = 0

    def read_bytes(self, address: int, size: int) -> Optional[bytes]:
        if not self._handle or address <= 0 or size <= 0:
            return None
        buf = ctypes.create_string_buffer(size)
        bytes_read = ctypes.c_size_t(0)
        ok = self._kernel32.ReadProcessMemory(
            self._handle,
            ctypes.c_void_p(address),
            buf,
            ctypes.c_size_t(size),
            ctypes.byref(bytes_read),
        )
        if not ok or bytes_read.value != size:
            return None
        return buf.raw

    def list_readable_regions(self, writable_only: bool = True) -> list[MemoryRegion]:
        if not self._handle:
            return []
        from ctypes import wintypes

        class MEMORY_BASIC_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BaseAddress", ctypes.c_void_p),
                ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wintypes.DWORD),
                ("RegionSize", ctypes.c_size_t),
                ("State", wintypes.DWORD),
                ("Protect", wintypes.DWORD),
                ("Type", wintypes.DWORD),
            ]

        writable_flags = {
            self._PAGE_READWRITE,
            self._PAGE_WRITECOPY,
            self._PAGE_EXECUTE_READWRITE,
            self._PAGE_EXECUTE_WRITECOPY,
        }
        regions: list[MemoryRegion] = []
        addr = 0
        mbi = MEMORY_BASIC_INFORMATION()
        while addr < 0x7FFFFFFFFFFF:
            queried = self._kernel32.VirtualQueryEx(
                self._handle,
                ctypes.c_void_p(addr),
                ctypes.byref(mbi),
                ctypes.sizeof(mbi),
            )
            if not queried:
                break
            base = int(mbi.BaseAddress or 0)
            size = int(mbi.RegionSize or 0)
            if size == 0:
                break
            prot = int(mbi.Protect)
            readable = (
                mbi.State == self._MEM_COMMIT
                and not (prot & (self._PAGE_NOACCESS | self._PAGE_GUARD))
            )
            if readable and (not writable_only or (prot & 0xFF) in writable_flags):
                if size <= 256 * 1024 * 1024:
                    regions.append(MemoryRegion(start=base, end=base + size, perms="rw"))
            addr = base + size
        return regions


def create_platform_reader(pointer_size: int = 8) -> MemoryReader:
    """Instantiate the appropriate memory reader for the host OS."""
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return WindowsMemoryReader(pointer_size=pointer_size)
    return LinuxProtonMemoryReader(pointer_size=pointer_size)


def _read_opt(reader: MemoryReader, profile: OffsetProfile, key: str, default=None):
    pf = profile.fields.get(key)
    if pf is None or not pf.is_configured:
        return default
    val = reader.read_field(pf)
    return default if val is None else val


def read_fighter_state(reader: MemoryReader, profile: OffsetProfile, prefix: str) -> PlayerRawState:
    """Read all configured fields for 'p1' or 'p2' from game memory."""
    state = PlayerRawState(
        character_id=int(_read_opt(reader, profile, f"{prefix}_character_id", 0)),
        move_id=int(_read_opt(reader, profile, f"{prefix}_move_id", 0)),
        state_flags=int(_read_opt(reader, profile, f"{prefix}_state_flags", 0)),
        anim_frame=int(_read_opt(reader, profile, f"{prefix}_anim_frame", 0)),
        move_total_frames=int(_read_opt(reader, profile, f"{prefix}_move_total_frames", 0)),
        hit_active=bool(_read_opt(reader, profile, f"{prefix}_hit_active", False)),
        throw_active=bool(_read_opt(reader, profile, f"{prefix}_throw_active", False)),
        invulnerable=bool(_read_opt(reader, profile, f"{prefix}_invulnerable", False)),
        armor=bool(_read_opt(reader, profile, f"{prefix}_armor", False)),
        in_hitstun=bool(_read_opt(reader, profile, f"{prefix}_in_hitstun", False)),
        in_blockstun=bool(_read_opt(reader, profile, f"{prefix}_in_blockstun", False)),
        in_superflash=bool(_read_opt(reader, profile, f"{prefix}_in_superflash", False)),
        hitstop_frames=int(_read_opt(reader, profile, f"{prefix}_hitstop_frames", 0)),
        hitstun_remaining=int(_read_opt(reader, profile, f"{prefix}_hitstun_remaining", 0)),
        blockstun_remaining=int(_read_opt(reader, profile, f"{prefix}_blockstun_remaining", 0)),
        recovery_remaining=int(_read_opt(reader, profile, f"{prefix}_recovery_remaining", 0)),
        combo_hits=int(_read_opt(reader, profile, f"{prefix}_combo_hits", 0)),
        combo_timer_frames=int(_read_opt(reader, profile, f"{prefix}_combo_timer_frames", 0)),
        pushblock_active=bool(_read_opt(reader, profile, f"{prefix}_pushblock_active", False)),
        xfactor_level=int(_read_opt(reader, profile, f"{prefix}_xfactor_level", 0)),
        health=int(_read_opt(reader, profile, f"{prefix}_health", 0)),
        max_health=int(_read_opt(reader, profile, f"{prefix}_max_health", 0)),
        meter=float(_read_opt(reader, profile, f"{prefix}_meter", 0.0)),
        pos_x=float(_read_opt(reader, profile, f"{prefix}_pos_x", 0.0)),
        pos_y=float(_read_opt(reader, profile, f"{prefix}_pos_y", 0.0)),
        facing=int(_read_opt(reader, profile, f"{prefix}_facing", 1)) or 1,
        assist_active=bool(_read_opt(reader, profile, f"{prefix}_assist_active", False)),
    )
    hsd_val = _read_opt(reader, profile, f"{prefix}_hsd_factor", None)
    if hsd_val is not None:
        state.hsd_factor = float(hsd_val)
    return state


def read_game_frame(reader: MemoryReader, profile: OffsetProfile, fallback: int) -> int:
    val = _read_opt(reader, profile, "game_frame", None)
    return fallback if val is None else int(val)
