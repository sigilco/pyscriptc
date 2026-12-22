"""The x86 SHA-NI block function against the portable one, vector by vector.

Issue #1990: the network receipt lane - the only fleet coverage executing on
SHA-NI hardware - proved the accelerated path computes wrong digests, and the
audit found the implementation structurally faithful to the canonical Intel
reference. This probe compiles ps_hash.c into one translation unit with the
driver so the static block functions are visible, then runs both over the
same inputs. On hardware without the SHA extension the driver prints
`no-sha-ni-hardware` and the test passes vacuously; on the CI runners the
comparison executes for real, so the failure output names the exact block
count and trial of the first divergence.
"""

from __future__ import annotations

import shutil
import subprocess
import sysconfig
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

PROBE = r"""
#include "ps_hash.c"

#include <stdio.h>

int main(void) {
#if defined(PS_HASH_X86_64)
    unsigned int eax, ebx, ecx, edx;
    eax = 7; ecx = 0;
    __asm__ volatile("cpuid" : "+a"(eax), "=b"(ebx), "+c"(ecx), "=d"(edx));
    if (!(ebx & (1u << 29))) {
        printf("no-sha-ni-hardware\n");
        return 0;
    }
    uint8_t data[320];
    uint32_t x = 12345;
    for (int i = 0; i < 320; i++) {
        x = x * 1103515245u + 12345u;
        data[i] = (uint8_t)(x >> 16);
    }
    int bad = 0;
    for (int blocks = 1; blocks <= 5 && !bad; blocks++) {
        for (int trial = 0; trial < 40 && !bad; trial++) {
            uint32_t st_p[8] = {0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
                                0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u};
            uint32_t st_n[8];
            memcpy(st_n, st_p, 32);
            ps_sha256_blocks_portable(st_p, data + trial, (size_t)blocks);
            ps_sha256_blocks_x86_ni(st_n, data + trial, (size_t)blocks);
            if (memcmp(st_p, st_n, 32) != 0) {
                printf("MISMATCH blocks=%d trial=%d\n", blocks, trial);
                printf("  portable: %08x %08x %08x %08x %08x %08x %08x %08x\n",
                       st_p[0], st_p[1], st_p[2], st_p[3], st_p[4], st_p[5], st_p[6], st_p[7]);
                printf("  x86-ni  : %08x %08x %08x %08x %08x %08x %08x %08x\n",
                       st_n[0], st_n[1], st_n[2], st_n[3], st_n[4], st_n[5], st_n[6], st_n[7]);
                bad = 1;
            }
        }
    }
    if (!bad) {
        printf("parity-ok\n");
    }
    return bad;
#else
    printf("not-x86\n");
    return 0;
#endif
}
"""


@pytest.mark.linux_container  # shells out to clang; the unstarved lane carries it
def test_sha_ni_matches_the_portable_block_function(tmp_path: Path) -> None:
    probe_c = tmp_path / "ni_probe.c"
    probe_c.write_text(PROBE, encoding="utf-8")
    probe = tmp_path / "ni_probe"
    cc = shutil.which("clang") or shutil.which("cc")
    assert cc is not None, "no C compiler on PATH"
    runtime = ROOT / "src" / "pyscriptc" / "runtime"
    includes = [f"-I{runtime}", f"-I{sysconfig.get_path('include')}"]
    # ps_hash.c rides inside the probe translation unit, so it leaves the
    # object list; the island and mix units embed the host CPython and are
    # not part of this probe either.
    sources = sorted(p for p in runtime.glob("*.c") if p.name not in ("ps_hash.c", "ps_island.c", "ps_mix.c"))
    # The ported units are zig sources no C compiler parses: compile them
    # with zig build-obj exactly as the driver does and add the objects to
    # the clang link, which takes them like any target object.
    from tests.zigobjects import compile_zig_units

    zig_objects = compile_zig_units(runtime, tmp_path)
    built = subprocess.run(
        [cc, "-O1", *includes, str(probe_c), *(str(p) for p in sources), *zig_objects, "-o", str(probe), "-lm"],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert built.returncode == 0, built.stderr
    run = subprocess.run([str(probe)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, f"sha-ni parity probe diverged:\n{run.stdout}\n{run.stderr}"
