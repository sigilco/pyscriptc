# SPDX-License-Identifier: Apache-2.0
# Issue #1936: the string scan memo. Iterating a string asks ps_str_counts
# and ps_str_offset for the same (pointer, length) pair on every step; the
# runtime memoizes both scans keyed by that pair. The probe exercises the
# shapes where a wrong memo answer is observable: forward and backward
# iteration, interleaved strings sharing no memory, sliced views, negative
# indexes, and non-ASCII code points of every UTF-8 width. stdout, stderr
# and the exit code must match the pinned CPython oracle byte for byte.


def forward(s: str) -> int:
    total = 0
    for ch in s:
        total += ord(ch)
    return total


def backward_indexed(s: str) -> int:
    total = 0
    n = len(s)
    for i in range(n):
        total += ord(s[n - 1 - i])
    return total


def interleaved(a: str, b: str) -> int:
    total = 0
    for i in range(len(a)):
        total += ord(a[i]) + ord(b[i])
    return total


def main() -> int:
    ascii_only = "the quick brown fox jumps over the lazy dog" * 4
    mixed = "aébÿcd́é"
    wide = "\u4e2d\u6587\U0001f600" * 3
    print(forward(ascii_only))
    print(forward(mixed))
    print(forward(wide))
    print(backward_indexed(ascii_only))
    print(backward_indexed(mixed))
    print(interleaved("xy", "péqÿ"))
    print(ord(mixed[-1]), ord(mixed[-2]), ord(mixed[0]))
    view = mixed[1:5]
    print(forward(view))
    print(len(ascii_only), len(mixed), len(wide))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
