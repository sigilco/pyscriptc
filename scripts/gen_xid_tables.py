# SPDX-License-Identifier: Apache-2.0
"""Regenerate the XID tables in `src/pyscriptc/runtime/ps_xid_data.c`.

The tables back `str.isidentifier`: the start set is XID_Start plus the
underscore (the exact set CPython accepts as the first code point of an
identifier) and the continue set is XID_Continue. Both are derived
mechanically from this interpreter's answers: a code point is a start
when the one-character string is an identifier, a continue when it can
follow an ascii letter. The sets compile to sorted, non-overlapping
half-open ranges the runtime binary-searches.

Run from the repo root:

    uv run python scripts/gen_xid_tables.py

The self-check sweeps every code point against this interpreter's
`str.isidentifier`, plus a randomized replay of multi-code-point strings
against the exact runtime scan (first in start, rest in continue), so a
data drift fails the run instead of landing. Run it with the CPython the
oracle uses (the project pins 3.14) so the stamped version matches the
runtime's `unicodedata.unidata_version`.
"""

from __future__ import annotations

import random
import sys
import unicodedata
from pathlib import Path

TARGET = Path("src/pyscriptc/runtime/ps_xid_data.c")

MAX_CP = 0x110000


def scan_sets() -> tuple[list[int], list[int]]:
    starts: list[int] = []
    continues: list[int] = []
    for cp in range(MAX_CP):
        ch = chr(cp)
        if ch.isidentifier():
            starts.append(cp)
        if ("a" + ch).isidentifier():
            continues.append(cp)
    return starts, continues


def ranges(cps: list[int]) -> list[tuple[int, int]]:
    """Compress the sorted code points into half-open ranges."""
    out: list[tuple[int, int]] = []
    for cp in cps:
        if out and cp == out[-1][1]:
            out[-1] = (out[-1][0], cp + 1)
        else:
            out.append((cp, cp + 1))
    return out


def emit_table(name: str, rows: list[tuple[int, int]]) -> str:
    lines = [f"static const uint32_t {name}[][2] = {{"]
    for lo, hi in rows:
        lines.append(f"    {{0x{lo:X}u, 0x{hi:X}u}},")
    lines.append("};")
    lines.append(f"#define {name.upper()}_LEN {len(rows)}u")
    return "\n".join(lines)


def main() -> int:
    starts, continues = scan_sets()
    start_rows = ranges(starts)
    continue_rows = ranges(continues)

    version = unicodedata.unidata_version
    body = f"""/* Generated XID range tables (Unicode {version}, via CPython 3.14's str.isidentifier).

   Sorted, non-overlapping half-open ranges: the start set is XID_Start
   plus the underscore, the continue set XID_Continue, both derived
   mechanically from the host interpreter's answers. Regenerate with
   scripts/gen_xid_tables.py; the version is stamped here and checked by
   the generator's self-test. Included by ps_xid.c; it compiles only
   through that include. */

#include <stdint.h>

#define PS_XID_UNICODE_VERSION "{version}"

{emit_table("ps_xid_start_ranges", start_rows)}

{emit_table("ps_xid_continue_ranges", continue_rows)}
"""
    TARGET.write_text(body + "\n")
    print(f"wrote {TARGET} ({len(start_rows)} start, {len(continue_rows)} continue ranges)")

    def in_ranges(rows: list[tuple[int, int]], cp: int) -> bool:
        # Linear scan mirrors the binary search's ordering exactly.
        for lo, hi in rows:
            if cp < lo:
                return False
            if lo <= cp < hi:
                return True
        return False

    for cp in range(MAX_CP):
        ch = chr(cp)
        if ch.isidentifier() != in_ranges(start_rows, cp):
            print(f"start mismatch at U+{cp:04X}", file=sys.stderr)
            return 1
        if ("a" + ch).isidentifier() != in_ranges(continue_rows, cp):
            print(f"continue mismatch at U+{cp:04X}", file=sys.stderr)
            return 1

    rng = random.Random(20261207)
    for _ in range(20000):
        length = rng.randrange(0, 6)
        s = "".join(chr(rng.randrange(0x1000)) for _ in range(length))
        if not s:
            expected = False
        else:
            expected = in_ranges(start_rows, ord(s[0])) and all(in_ranges(continue_rows, ord(c)) for c in s[1:])
        if s.isidentifier() != expected:
            print(f"multi-char mismatch for {s!r}", file=sys.stderr)
            return 1
    print("self-check passed: every code point and 20000 random strings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
