# SPDX-License-Identifier: Apache-2.0
"""A dict mutated during iteration raises no RuntimeError in the compiled
program (divergence 126). CPython detects the size change on the next
iteration step and raises `RuntimeError: dictionary changed size during
iteration`; the compiled iteration walks the dense row array with no
mutation check, so the loop finishes the rows the dict started with and
the guard prints `raise-miss` where CPython prints `raise-hit`. The keys
are strings so the int-growth island routing of divergence 41 does not
capture the probe: it compiles natively under the default tiered mode.
Found by the CPython-corpus extraction of test_dict.py's
test_mutating_iteration (#2326).
"""


def probe_main() -> None:
    d: dict[str, int] = {}
    d["a"] = 1
    try:
        for k in d:
            d[k + "x"] = 1
        print("raise-miss")
    except RuntimeError:
        print("raise-hit")


probe_main()
