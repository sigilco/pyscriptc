# ruff: noqa: E501
# SPDX-License-Identifier: Apache-2.0
"""Diagnostic receipt for the windows-arm64 island loader failure (#2264).

The lane compiles one forced-island probe on the real runner, prints the
interpreter/linker architecture facts and the produced PE imports, then runs
the probe and reports the exact status. This is evidence gathering: the
command exits zero even when the probe hits the loader failure so the log and
artifact stay available for inspection.
"""

import os
import platform
import shutil
import struct
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PROBE = """import threading

results = []

def work(i):
    results.append(i)

ts = [threading.Thread(target=work, args=(i,)) for i in range(3)]
for t in ts:
    t.start()
for t in ts:
    t.join()
print(len(results), sorted(set(results)))
"""

MACHINES = {
    0x014C: "x86",
    0x8664: "x86_64",
    0x01C0: "arm32",
    0xAA64: "arm64",
    0xA641: "arm64ec",
}


def u16(data: bytes, off: int) -> int:
    return struct.unpack_from("<H", data, off)[0]


def u32(data: bytes, off: int) -> int:
    return struct.unpack_from("<I", data, off)[0]


def machine_name(machine: int) -> str:
    return MACHINES.get(machine, hex(machine))


def pe_info(path: Path) -> dict[str, object]:
    data = path.read_bytes()
    if len(data) < 0x40 or data[:2] != b"MZ":
        return {"error": "not a PE image"}
    pe = u32(data, 0x3C)
    if pe + 24 > len(data) or data[pe : pe + 4] != b"PE\0\0":
        return {"error": "missing PE signature"}
    machine = u16(data, pe + 4)
    section_count = u16(data, pe + 6)
    optional_size = u16(data, pe + 20)
    optional = pe + 24
    magic = u16(data, optional)
    directory_base = optional + (112 if magic == 0x20B else 96)
    import_rva = u32(data, directory_base + 8)
    sections_at = optional + optional_size

    def rva_to_offset(rva: int) -> int | None:
        for index in range(section_count):
            row = sections_at + index * 40
            virtual_size = u32(data, row + 8)
            virtual_address = u32(data, row + 12)
            raw_size = u32(data, row + 16)
            raw_pointer = u32(data, row + 20)
            size = max(virtual_size, raw_size)
            if virtual_address <= rva < virtual_address + size:
                return raw_pointer + (rva - virtual_address)
        return None

    imports: list[str] = []
    if import_rva:
        at = rva_to_offset(import_rva)
        if at is not None:
            for _ in range(256):
                if at + 20 > len(data):
                    break
                original_thunk = u32(data, at)
                name_rva = u32(data, at + 12)
                first_thunk = u32(data, at + 16)
                if original_thunk == 0 and name_rva == 0 and first_thunk == 0:
                    break
                name_at = rva_to_offset(name_rva)
                if name_at is not None:
                    end = data.find(b"\0", name_at)
                    if end > name_at:
                        imports.append(data[name_at:end].decode("ascii", "replace"))
                at += 20
    return {
        "machine": machine_name(machine),
        "machine_hex": hex(machine),
        "imports": imports,
        "import_count": len(imports),
    }


def archive_machines(path: Path) -> list[str]:
    data = path.read_bytes()
    if not data.startswith(b"!<arch>\n"):
        return []
    found: list[str] = []
    at = 8
    while at + 60 <= len(data) and len(found) < 12:
        header = data[at : at + 60]
        try:
            size = int(header[48:58].decode("ascii", "replace").strip())
        except ValueError:
            break
        member = data[at + 60 : at + 60 + size]
        if len(member) >= 2:
            machine = u16(member, 0)
            if machine in MACHINES and machine_name(machine) not in found:
                found.append(machine_name(machine))
        at += 60 + size + (size % 2)
    return found


def print_fact(name: str, value: object) -> None:
    print(f"DIAG {name}: {value}")


def main() -> int:
    print_fact("platform.machine", platform.machine())
    print_fact("sys.executable", sys.executable)
    print_fact("sys.base_prefix", sys.base_prefix)
    print_fact("sys.base_exec_prefix", sys.base_exec_prefix)
    for key in ("VERSION", "LDVERSION", "LIBDIR", "LIBRARY", "LDLIBRARY", "BINDIR", "exec_prefix", "base_prefix"):
        print_fact(f"sysconfig.{key}", sysconfig.get_config_var(key))
    print_fact("PATH", os.environ.get("PATH", ""))
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory:
            continue
        root = Path(directory)
        for dll_name in ("python314.dll", "python3.dll"):
            candidate = root / dll_name
            if candidate.exists():
                print_fact(f"PATH dll {candidate}", pe_info(candidate))
    for root_text in {sys.base_prefix, sys.base_exec_prefix, str(sysconfig.get_config_var("exec_prefix") or "")}:
        if not root_text:
            continue
        root = Path(root_text)
        for dll_name in ("python314.dll", "python3.dll"):
            candidate = root / dll_name
            if candidate.exists():
                print_fact(f"base dll {candidate}", pe_info(candidate))

    zig = shutil.which("zig")
    if zig is None:
        try:
            import ziglang

            candidate = Path(ziglang.__file__).resolve().parent / "zig.exe"
            zig = str(candidate) if candidate.exists() else None
        except Exception as exc:
            zig = None
            print_fact("ziglang import error", repr(exc))
    print_fact("zig.path", zig)
    if zig is not None and Path(zig).exists():
        print_fact("zig.pe", pe_info(Path(zig)))

    libdir_text = str(sysconfig.get_config_var("LIBDIR") or "")
    libdir = Path(libdir_text)
    if libdir.is_dir():
        for lib in sorted(libdir.glob("python*.lib")):
            print_fact(f"python importlib {lib.name}", {"size": lib.stat().st_size, "machines": archive_machines(lib)})

    with tempfile.TemporaryDirectory(prefix="pysc-win-island-diag-") as td:
        work = Path(td)
        source = work / "probe_island.py"
        exe = work / "probe_island.exe"
        source.write_text(PROBE, encoding="utf-8")
        cmd = [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(source),
            "--force-island",
            "--embed-python",
            "host",
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(exe),
        ]
        print_fact("compile.cmd", cmd)
        comp = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=300)
        print_fact("compile.rc", comp.returncode)
        print_fact("compile.stdout", comp.stdout.decode("utf-8", "replace")[:2000])
        print_fact("compile.stderr", comp.stderr.decode("utf-8", "replace")[:4000])
        if exe.exists():
            print_fact("exe.size", exe.stat().st_size)
            print_fact("exe.pe", pe_info(exe))
            run = subprocess.run([str(exe)], cwd=work, capture_output=True, timeout=60)
            print_fact("run.rc", run.returncode)
            print_fact("run.stdout", run.stdout.decode("utf-8", "replace")[:2000])
            print_fact("run.stderr", run.stderr.decode("utf-8", "replace")[:2000])

            # Loader-search experiment: static imports resolve before user code
            # runs, so the process cannot prefer the build interpreter's directory
            # itself. Copying the exact base DLLs beside the probe distinguishes a
            # shadowed python314.dll on PATH from a malformed import table or a
            # bad dependency inside the correct DLL.
            copied: list[str] = []
            for root_text in {sys.base_prefix, sys.base_exec_prefix}:
                if not root_text:
                    continue
                for dll_name in ("python314.dll", "python3.dll"):
                    source_dll = Path(root_text) / dll_name
                    if source_dll.exists():
                        target_dll = work / dll_name
                        shutil.copy2(source_dll, target_dll)
                        copied.append(str(target_dll))
                        print_fact(f"copied dll {target_dll}", pe_info(target_dll))
            if copied:
                run_copy = subprocess.run([str(exe)], cwd=work, capture_output=True, timeout=60)
                print_fact("run.with-copied-dlls.rc", run_copy.returncode)
                print_fact("run.with-copied-dlls.stdout", run_copy.stdout.decode("utf-8", "replace")[:2000])
                print_fact("run.with-copied-dlls.stderr", run_copy.stderr.decode("utf-8", "replace")[:2000])
        else:
            print_fact("exe", "missing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
