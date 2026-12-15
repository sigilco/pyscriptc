# vtlib - clean-room VTxxx terminal emulation, compile-native both worlds

Closes the direction set in #1933: a clean-room (no LGPL-derived code),
MIT/Apache-shaped terminal screen-emulation library following the ptylib
philosophy. Not a port of any existing emulator: the screen model is a
flat row-major grid of mutable slots in parallel arrays (chars,
foregrounds, backgrounds, packed attribute bits), so a frame diff is
one linear scan and a scroll is a slice copy - a deliberately different
architecture from the sparse immutable-row designs, aimed at parity or
better feed throughput and cheap snapshot reads.

## API surface (comparable to the widely-used solutions)

- `Terminal(cols, rows)` - the screen. `feed`-side methods are the
  VTxxx event surface; consumer-side reads are `cell(x, y)`,
  `line_text(y)`, `screen_text()`, `cursor()`, `dirty_rows()` (a
  resetting diff window) plus a monotonic `version` counter, and
  `resize(cols, rows)` preserving the shared top-left window.
- `Parser(terminal)` - the pull-based explicit state machine (no
  generator coroutines, static dispatch). `feed(str)` drives the
  terminal. CSI/OSC/charset/escape coverage, CAN/SUB abort, clamped
  decimal params, both C1 forms.
- Composition is consumer-side: ptylib provides transport bytes, vtlib
  turns them into screen state; recordings feed the same way.

## Correctness evidence

- Behavioral conformance, not byte-exact parity with any reference
  implementation: the smoke matrix covers wide glyphs with continuation
  slots, zero-width combining overlay, CSI cursor movement, SGR color
  and attribute lifecycles (incl 256-palette and truecolor packing),
  scrolling inside and outside margins, insert mode, erase in line and
  display all variants, OSC title/icon, DECSTBM margins with origin
  mode, insert/delete chars and lines, tab stops, save/restore cursor,
  alignment display, resize.
- Two-world receipt (`tests/test_two_worlds.py`): the 4.7MB static
  binary replays a session mixing all of the above byte-identically to
  the interpreted package.

## Provenance of the reused parts

The parser state machine, the wcwidth tables (generated original data,
oracle-checked on a 3000-codepoint sweep) and the control/mode/charset
constant tables carry over from the closed vtscreen lane - they were
already original work there, as documented in that lane's verdict. The
screen model in this package is written fresh for vtlib against the
public DEC manuals and the xterm ctlseqs document; nothing of the
LGPL-licensed reference implementation's screen layer is present.

## Performance evidence (2026-12-15)

Mixed realistic workload (113 KB, 2000 rows with SGR/color/positioning/erase
sequences) fed end-to-end:

- vtlib interpreted (CPython): 0.93 MB/s - 1.21x FASTER than pyte 0.76 MB/s
  on the same workload, after the row-indirection scroll design (scrolls
  rotate a rowmap in O(rows) instead of copying O(rows x cols) cells).
- vtlib compiled: currently slower than interpreted, but the bottleneck is
  NOT the library - a micro-benchmark of pure `for ch in data: ord(ch)`
  iteration over 104 KB runs in 1814 ms compiled vs 15 ms interpreted, a
  ~120x regression inside the runtime's string iteration/ord primitives.
  Every parser-shaped workload hits this; filed as a compiler issue.

## v1 scope cuts

No scrollback buffer (the grid is the visible region), no mouse or
bracketed-paste reporting surface, no DECRQSS. The charset translation
covers the DEC special-graphics set. Roadmap, not fences.
