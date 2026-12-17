# tui - compile-native terminal UI, both worlds

The public package over the `_tui` intrinsic seam (issue #1865). One
contract, both worlds: compiled, the seam is the runtime's ps_tui.c
intrinsics; interpreted under CPython or PyPy for debugging, the same
functions ride the pure-python termios fallback in `_posix.py`. The
package is the proof-of-shape for the dead-guard cataloguing: the
fallback file rides inside the package tree as inert cargo when compiled
- reachable only through the statically dead branch of the #1337
optional-import guard - while the interpreted world imports it for real.

## Surface

- `tui` - the seam: `enter_raw`/`exit_raw` (ICANON|ECHO off, VMIN=1,
  TCSAFLUSH, best-effort inert on a non-terminal stdin), `width`/`height`
  (stdout winsize, 80x24 default), `read_key`/`poll_key` answering small
  int keycodes - printable ascii as itself; `K_UP` 1000, `K_DOWN` 1001,
  `K_RIGHT` 1002, `K_LEFT` 1003, `K_ENTER` 1004, `K_ESC` 1005, `K_EOF` -1.
- `tui.screen` - the line-diff screen model: two flat cell buffers in
  vtlib's parallel-array model, a diff pass emitting the minimal escape
  stream transforming front into back. Untouched cells cost nothing;
  one absolute CUP per dirty run; rendition re-emits only on change;
  wide glyphs write through a blank continuation cell.
- `tui.loop` - the immediate-mode lifecycle: `enter` (alt screen, cursor
  hidden, raw mode, sized screen), `emit` (one frame's diff), `leave`
  (inverse-order restore). No callbacks, no subclassing - the app owns
  its loop because virtual dispatch is compile-refused in the subset.

## Correctness evidence

- `tests/test_two_worlds.py` - the seam probe byte-identical both
  worlds over piped stdin.
- `tests/test_screen.py` - the diff emission fed through the vtlib
  oracle reproduces the back buffer exactly, and the frame scenario is
  byte-identical compiled and interpreted.
- `tests/test_pty.py` - the loop composition driven on a real
  pseudo-terminal both worlds: raw mode live (echo suppressed),
  keycodes decode (97 for a, 1000 for the up arrow), teardown restores.
- `tests/test_widgets.py` - the widget rendering through the vtlib
  oracle (border, title, selection inversion) plus the two-worlds
  byte-identity receipt.
- `tests/test_genui.py` - the spec parse/assemble/render emission
  byte-identical both worlds, the vtlib oracle over the rendered frame,
  and the stream assembler reassembling split and concatenated
  documents.

- `tui.widgets` - the immediate-mode widget surface: border/text/wrapped
  drawing, progress bars, select lists, text inputs, tables. Pure
  functions over the screen; the app owns all state (`InputState`,
  `select_move`). No retained widget tree, no callbacks.
- `tui.genui` - the genUI surface (json-render for the terminal): AI
  interfaces as typed spec documents constrained to a catalog, no
  arbitrary code execution. Flat element list with id/parent references -
  the streaming-natural shape, and the one the typed parse supports
  today (recursive models and dict fields are compile-refused; a flat
  list of element models is neither). Prop values are strings by
  contract. The catalog is an ordinary dict of render functions users
  extend by merging their own entries; unknown types render their
  children without chrome, so newer specs degrade on older renderers.
  Layout is vertical flow with pad insets. `SpecStream` reassembles
  documents split across any chunk boundary; the live SSE transport
  rides #1835.

## Not yet

Resize events, mouse. The screen model re-queries size only at `enter`;
a resize mid-session is not yet a frame event.
