"""capstoneio: disassembly, compilable and CPython-debuggable.

The package shape every pyscriptc ecosystem package follows: the same
`import capstoneio` runs on CPython (ctypes twin against the shared shim)
and lowers when compiling with `--ffi packaging/adapters/pyscriptc-capstone/ffi.toml`.
The seam is the pwndbg lane's thin typed shape: one coarse crossing per
buffer, bytes in, typed instruction rows out.

The composer owns the row decoding and the arch/mode vocabulary; the shim
speaks raw integers, mirroring capstone's own headers. pwndbg's use is the
showcase: disassembly inside GDB is exactly this shape - a buffer and an
architecture, typed rows out - and capstone's C API is the textbook FFI
candidate the outreach doc named (cleanest FFI story in the list).
"""

from dataclasses import dataclass

import capstoneio_low

# cs_arch values, mirroring capstone.h - the composer owns the vocabulary
# so callers never see raw integers.
ARCH_X86 = 3
ARCH_ARM = 0
ARCH_ARM64 = 1

# cs_mode values for the archs the receipt exercises.
MODE_32 = 4
MODE_64 = 8
MODE_ARM = 0
MODE_LITTLE_ENDIAN = 0


@dataclass
class Insn:
    addr: int
    mnemonic: str
    operands: str


def _hex_to_int(text: str) -> int:
    value = 0
    for ch in text:
        value *= 16
        if "0" <= ch <= "9":
            value += ord(ch) - ord("0")
        elif "a" <= ch <= "f":
            value += ord(ch) - ord("a") + 10
    return value


def disassemble(arch: int, mode: int, addr: int, code: bytes) -> list[Insn]:
    """One buffer: bytes in, the typed instruction rows out.

    arch/mode are the module constants (ARCH_X86/MODE_64 etc.); addr is
    the base address the rows number from. Raises on an engine or decode
    failure - the 'E'-frame surfaces as ValueError, the same contract the
    STT lane set."""
    frame = capstoneio_low.disassemble_raw(arch, mode, addr, code)
    if len(frame) == 0:
        raise ValueError("capstoneio: empty frame from the engine")
    if frame[0:1] == b"E":
        raise ValueError("capstoneio: " + frame[2:].decode("utf-8"))
    text: str = frame[1:].decode("utf-8")
    rows: list[Insn] = []
    for line in text.split("\n"):
        if line == "":
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        rows.append(Insn(addr=_hex_to_int(parts[0]), mnemonic=parts[1], operands=parts[2]))
    return rows


def format_rows(rows: list[Insn]) -> str:
    """The canonical text rendering of a row list, one 'addr mnemonic
    operands' line per instruction. Lives inside the package because the
    compiled subset's cross-module dataclass field export does not prime
    off consumer modules (#1897) - the composer owns its semantics."""
    out = ""
    for insn in rows:
        out += hex(insn.addr) + " " + insn.mnemonic + " " + insn.operands + "\n"
    return out
