# ininative: the configparser lane verdict

The second stdlib-adjacent lane the showcase-tier migrations need (#1917:
meson's machine files, aws-cli's `~/.aws/config`, tox/poetry config). Same
verdict as glob: **ini parsing is a line-oriented string scan — zero
compiler work needed, the package rule covers it — byte-identical both
worlds, oracle-validated against CPython's configparser.**

## Scope

Mirrors configparser's defaults: bracketed sections, `key = value` /
`key: value` (earliest separator wins), `#`/`;` full-line and
whitespace-separated inline comments, empty-value keys, continuation
lines (indented past the key, newline-joined), case-insensitive keys,
DEFAULT-section fallback reads. Interpolation is OFF — the honest raw
read; callers layer it on typed data if they want it. Strict-mode
rejection of malformed documents is future work (v1 parses leniently).

## The receipt

`tests/test_two_worlds.py` — the fixture document byte-identical both
worlds (sections, continuation joining, inline comments, fallback,
case-insensitivity), plus direct oracle agreement with
`configparser.ConfigParser(interpolation=None)` on every shared shape.

## Lane recipes surfaced

- **Instance fields need class-level annotations** even when first-bound
  in `__init__` (PS2001 "not a field") — the pyte lesson confirmed again;
  the annotation discipline applies to hand-rolled classes, not just
  dataclasses.
- **Locals bound from attribute reads need annotations** when reassigned
  in a loop (`current: Section = out.default`, PS1001).
