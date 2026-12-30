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
  mode, insert/delete chars and lines, CSI scroll-up/scroll-down (S/T),
  tab stops, save/restore cursor, alignment display, resize.
- Two-world receipt (`tests/test_two_worlds.py`): the 4.7MB static
  binary replays a session mixing all of the above byte-identically to
  the interpreted package.

## Provenance of the reused parts

The parser state machine, the wcwidth tables (generated original data,
oracle-checked on a 3000-codepoint sweep) and the control/mode/charset
constant tables carry over from the closed vtscreen lane. The screen
model in this package is written fresh for vtlib against the public DEC
manuals and the xterm ctlseqs document; nothing of the LGPL-licensed
reference implementation's screen layer is present.

Correction (licensing audit, same day the library landed): the carry-over
turned out to be narrower than this section first claimed. The control
and mode constant modules and the charset mapping tables were verbatim
files of the LGPL-licensed reference implementation, two of them marking
their mapping data as derived from GPL-licensed kernel tables. None of
them shipped in a code path the library uses - the parser consults seven
control bytes and the screen one DEC special-graphics table - and they
have been removed or rewritten outright: the control module is a fresh
naming of the ECMA-48 control bytes, the dead mode/charset modules are
deleted, and every lookup table the library actually ships is derived
from the public standards documents (ECMA-48, the DEC VT220 programmer
reference manual's special-graphics table, Unicode EastAsianWidth.txt),
with the wcwidth project's MIT-licensed generated tables as the width
data's shape reference. No LGPL or GPL text or data remains anywhere in
the package.

## xterm/headless comparison and the bulk-scan fast path (2026-12-16)

The honest cross-ecosystem comparison - the #1933 acceptance names
xterm/headless or vt100, not just the python incumbent. Same 792 KB
scroll-heavy workload (12000 colored rows, 80x24 + 1000 scrollback,
64 KiB chunks), best-of-5, content verified correct after the write:

- xterm/headless 0.12.x (node 26): 67 MB/s - the bar the fast
  emulators set, built on bulk typed-array scanning of printable runs.
- vtlib compiled, before: ~1.3 MB/s. After the bulk fast path below:
  4.22 MB/s (3.2x), byte-identical output.
- vtlib interpreted, before: 0.62 MB/s. After: 0.90 MB/s (1.45x).

The fast path is the design the fast emulators share: in the ground
state the parser scans the printable ASCII run (SP..~ can neither
change parser state nor invoke a control action) and writes it in one
batch - slice-oriented row writes with exact draw() wrap/scroll/dirty
semantics, per-char fallback for insert mode, charset translation,
non-wraparound pinning and anything non-ASCII. The remaining gap to
xterm is the per-char indexing inside the scan and cell writes; the
next multiplier is a memchr-class runtime primitive or vectorized cell
writes. Tracked as sigilco/pyscriptc#1947.

Update (2026-12-16, current master): the follow-ups landed and the
numbers above are obsolete. Compiled vtlib now feeds at 6-7.7 MB/s
uniform across every input shape measured - the mixed colored-rows
workload, escape-dense repaint-style streams, and long printable rows -
against xterm's 67 (inside 9x, was 50-100x) and CPython-interpreted
vtlib's 2.2 (3x). The steps: bulk row blanking and batched scroll
dirty-tracking (#1950), instance-materialized dispatch tables (#1951),
and the scan-memo eviction fix (#1953) - the last being the structural
one: the one-entry memo made any scan alternating with 64+ byte slices
quadratic, a 10x cliff exactly at the threshold, now flat-scaling. The
uniform throughput across shapes is the healthy-pipeline signature: no
input class hits a pathological path.

Update (2026-12-29, terminal consolidation spike): the parser no longer
materializes or consults dispatch dictionaries. Escape, control and CSI
final-byte handling is a static direct-call chain on the concrete listener,
the compile-native analogue of Rust's `Perform` parameterization and
Ghostty's compile-time stream handler. On a 619,850-byte scroll-heavy
colored-row workload (12000 rows, 80x24 plus 1000 scrollback, 64 KiB
chunks), five interleaved compiled runs measured median 4.67 MB/s with
the instance dispatch tables and 5.32 MB/s with static dispatch, a 1.14x
parser-pipeline improvement. The xterm/headless bar remains the recorded
67 MB/s, so this is a measured consolidation step for #1947 rather than
parity. The 64-case xterm corpus stayed byte-identical in both worlds.

Update (2026-12-30, throughput consolidation): the remaining measured
gaps were ownership and representation costs, not parser states. The
terminal grid is now one packed integer cell array - text code plus an
interned rendition id - rather than parallel text/foreground/background/
attribute arrays. Scrollback is a ring of physical row slots in the same
backing array, so a line entering scrollback is not copied and the
replacement row is recycled from the slot ring. The parser scans a
bytearray because compile-native bytearray indexing is a direct byte
load, while bytes indexing retains and releases the immutable backing at
every byte. CSI digits and final bytes dispatch as integers rather than
fresh one-character strings.

Interleaved measurements on this machine, median of five outer runs,
80x24 plus 1000 scrollback, xterm/headless 6.1.0-beta.302 on node 26
writing the same input in one callback-awaited write. The corpora and
harness are reproducible with `tests/bench_throughput.py`:

| workload | input | vtlib compiled | xterm/headless | ratio |
| --- | ---: | ---: | ---: | ---: |
| escape-dense repaint stream | 7.68 MB | 70.7 MB/s | 71.6 MB/s | 0.99x |
| scroll-heavy colored rows | 63.6 MB | 112.6 MB/s | 75.6 MB/s | 1.49x |
| long printable rows | 5.36 MB | 134.8 MB/s | 55.7 MB/s | 2.42x |

The dense shape is parity within measurement noise and the two printable
shapes are faster than xterm/headless, so #1947's competitiveness bar is
met on these corpora rather than merely approached. Interpreted vtlib on
the same shapes measures roughly 3.1 MB/s dense, 4.8-5.3 MB/s scrolling,
and 7.3 MB/s long printable input. Correctness stayed pinned: the
64-case xterm corpus passes interpreted and compiled byte-identically,
the two-world receipt passes, and a 30-seed randomized resize/scrollback
comparison against the prior copying implementation passes. The compile
receipt for the benchmark is fully native (108/108 definitions) with
`requiresLibpython: false`.

## Performance evidence (2026-12-15)

Mixed realistic workload (113 KB, 2000 rows with SGR/color/positioning/erase
sequences) fed end-to-end:

- vtlib interpreted (CPython): 0.93 MB/s - 1.21x FASTER than pyte 0.76 MB/s
  on the same workload, after the row-indirection scroll design (scrolls
  rotate a rowmap in O(rows) instead of copying O(rows x cols) cells).
- vtlib compiled (2026-12-15 evening, with the string scan memo of #1938):
  1.28 MB/s on a 1.5 MB mixed session - 1.68x faster than pyte and 1.4x
  faster than vtlib interpreted. The #1936 iteration wall (1814 ms for
  104 KB) is gone; what remains is ordinary per-character dispatch work,
  which is library-level optimization surface, not a runtime primitive.
  The parity-or-better acceptance bar of #1933 is met in both worlds.
- scrollback cost (2026-12-15 late, compiled, 1.1 MB scrolling-heavy
  workload, worst case for capture since nearly every line scrolls):
  0.39-0.64 s with or without a 1000-row ring - capture noise aside,
  throughput stays in the 1.7-2.8 MB/s band either way, far above the
  pyte bar. The ring copy is one O(cols) slice per scrolled line.

## v1 scope cuts

No DECRQSS. The charset translation covers the DEC special-graphics
set. Roadmap, not fences.
Scrollback shipped in the follow-up slice: Terminal(cols, rows,
scrollback=N) captures rows leaving the screen top into a physical-row
ring (xterm semantics: capture only when the scroll region starts at row
0, width-changing resizes and full resets clear it), readable through
scrollback_rows/scrollback_text/scrollback_cell.

## Compile-shape note (2026-12-15, retired 2026-12-16)

The lookup tables originally lived in `vtlib/_tables.py`, a leaf module
that imports nothing, because a module with a `from .x import` of its
own lost visibility of its local literal tables
(sigilco/pyscriptc#1939). The closed-literal exemption fix for #1939
landed in #1941, so the tables now live in the modules they serve -
`parser.py` holds the dispatch tables, `terminal.py` the DEC
special-graphics table - and the leaf module is retired. The package is
back to its natural written shape.

## xterm-differential conformance (2026-12-16)

`tests/conformance/` pins a 64-case corpus whose golden screen states
were captured from xterm/headless (the reference implementation): wrap
at the margin, the pending-wrap interaction with every control class
(CR, LF, BS, TAB, IND, NEL, RI, CHA, CUP, CUF, CUB), scroll regions
including the one-row edge, insert mode, erase variants, DECSG charset
designation and SI/SO switching, wide glyphs at the margin, combining
characters, DECALN, origin mode, NUL/DEL noise. Building the corpus
surfaced and fixed five genuine divergences from xterm semantics:

- NEL (ESC E) was a plain linefeed; it is the index plus the carriage
  return regardless of newline mode (ECMA-48 8.3.86).
- vertical moves (LF, IND, RI) did not clear the pending wrap, so a
  printable after a wrapped line plus LF re-wrapped instead of
  overwriting the margin cell.
- backspace at the pending margin stepped to the wrong cell and never
  clears the wrap backwards.
- horizontal cursor-back counted the pending position one past the
  margin instead of from the margin cell; TAB at the pending margin
  wraps to the next line's first column.
- charset designation and SI/SO were swallowed in UTF-8 mode, so the
  DEC special-graphics translation never fired - the ncurses acs
  border path. xterm honors designation in UTF-8 mode; vtlib now does
  the same in both the interpreter and the parser gates.
- blank fills did not carry the current background (BCE semantics):
  erase-in-line/display, scroll fills, and insert/delete blanks now
  paint the current SGR background the way xterm does.

The corpus then widened from text-plus-cursor to full attribute
comparison (foreground, background, bold/underline/inverse per cell)
and grew to 64 cases with 256-palette colors, partial resets, and BCE
scroll fills, then to scrollback capture content - all matching
xterm, including which rows land in the ring on region scrolls.

`tests/test_xterm_conformance.py` holds the corpus green in the
interpreted package and byte-identical compiled over the whole corpus.
