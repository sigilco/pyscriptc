# SPDX-License-Identifier: Apache-2.0
"""Generate src/pyscriptc/runtime/ps_html_entities.h from CPython's html5 table.

The table is the data half of `html.unescape`: every named character
reference of the HTML5 standard, including the legacy forms without the
trailing semicolon. The generator reads the table of the CPython running
it, which is the same table the differential probes pin against.
"""

from html.entities import html5
from pathlib import Path

HEADER = """/* Generated from CPython's html.entities.html5 by scripts/gen_html_entities.py.
   Included by ps_html.c; it compiles only through that include. */
"""


def main() -> None:
    rows = []
    for name, val in sorted(html5.items()):
        # Entity names are alphanumeric plus the optional trailing ';', so
        # the name rides as plain text; the expansion is UTF-8 hex bytes.
        ub = val.encode("utf-8")
        uc = "".join(f"\\x{b:02x}" for b in ub)
        rows.append(f'    {{"{name}", {len(name)}, "{uc}", {len(ub)}}},')
    out = [HEADER, "\n"]
    out.append("static const PsHtmlEnt PS_HTML5[] = {\n")
    out.extend(row + "\n" for row in rows)
    out.append("};\n")
    out.append(f"#define PS_HTML5_COUNT {len(rows)}\n")
    target = Path(__file__).resolve().parent.parent / "src/pyscriptc/runtime/ps_html_entities.h"
    target.write_text("".join(out), encoding="utf-8")
    print(f"wrote {target} ({len(rows)} entities)")


if __name__ == "__main__":
    main()
