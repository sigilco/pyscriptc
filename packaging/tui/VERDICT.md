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
  (stdout winsize, 80x24 default), `read_event`/`poll_event` answering a
  closed tagged `InputEvent` record. POSIX `enter_raw` installs a SIGWINCH
  wake pipe and fatal-signal hooks for SIGHUP/SIGINT/SIGQUIT/SIGTERM.
  Fatal delivery writes the alternate-screen/cursor repair sequence when
  `tui.loop` marked the screen active, restores the saved termios mode, then
  redelivers the original signal semantics; `exit_raw` tears down the wake
  pipe, restores termios and then disarms the fatal hooks. `wake` writes an
  application wake byte from any thread and a blocked input read answers
  `EV_WAKE`.
  `read_key`/`poll_key` remain as a compatibility adapter over the event
  stream.
- `tui.input` - the streaming input decoder. The host seam reads bytes;
  this layer owns terminal input policy. Covered shapes: printable UTF-8,
  CSI/SS3 navigation and function keys, xterm modifiers, basic Kitty
  `CSI u` keys, X10 and SGR mouse, bracketed paste, focus in/out, cursor
  position/device replies, and injected resize events. The tagged record
  is the compile-native stand-in for the eventual closed multi-arm union.
  A `poll_event` timeout in the middle of a sequence abandons that partial
  sequence because compile-native module slots cannot hold the decoder
  object; applications needing timeout-independent partial state own an
  `InputDecoder` themselves.
- `tui.screen` - the packed-cell damage renderer: two flat cell buffers,
  each cell a text cluster plus one packed rendition word. Writes maintain
  dirty row spans, so untouched rows cost nothing; inside a dirty row the
  scan is bounded by the first and last touched cell. A bounded scroll-band
  detector recognizes vertically shifted contiguous bands and emits
  scroll-region CSI S/T before ordinary cell damage repairs the remaining
  rows. Width policy uses the full zero/wide Unicode tables: zero-width
  marks overlay into the previous cell cluster, wide glyphs use a blank
  continuation cell, edge-straddling wide glyphs clip rather than splitting,
  and overwriting either half invalidates the whole wide glyph.
- `tui.loop` - the immediate-mode lifecycle: `enter` (alt screen, cursor
  hidden, raw mode, sized screen), `emit` (one frame's diff), `leave`
  (inverse-order restore). No callbacks, no subclassing - the app owns
  its loop because virtual dispatch is compile-refused in the subset.

## Correctness evidence

- `tests/test_two_worlds.py` - the legacy key adapter probe byte-identical
  both worlds over piped stdin.
- `tests/test_input.py` - the protocol matrix plus a 14-event public seam
  probe byte-identical compiled and interpreted: CSI/SS3 keys, modifiers,
  Kitty keyboard, SGR mouse, focus, bracketed paste, cursor replies and
  UTF-8 text.
- `tests/test_resize.py` - SIGWINCH wakes a blocked `read_event` through
  the wake pipe in both worlds and surfaces the new 100x30 winsize as
  `EV_RESIZE`; teardown restores the prior signal state and termios in
  inverse order.
- `tests/test_wake.py` - a worker thread wakes a blocked input poll in both
  worlds and the public event is `EV_WAKE`, with resize and application wake
  bytes distinguished rather than merged.
- `tests/test_fatal.py` - SIGTERM against a raw-mode alternate-screen child
  on a real pty leaves the slave termios mode restored and emits exactly the
  screen teardown bytes in both worlds while the child still exits by
  SIGTERM.
- `tests/test_screen.py` - the diff emission fed through the vtlib
  oracle reproduces the back buffer exactly, and the frame scenario is
  byte-identical compiled and interpreted.
- `tests/test_damage.py` - packed-cell dirty-span receipts, full width
  policy (combining overlay, wide continuation invalidation, edge clipping
  and control suppression), scroll-up/scroll-down band emission through the
  vtlib oracle, and a byte-identical compiled/interpreted probe.
- The compile receipts for the input, damage, fatal, wake and genUI probes
  plan `moduleTopLevel` native with `requiresLibpython` false. The package
  is therefore measured as compile-native code rather than as an embedded
  CPython island.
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

## Rendering measurements (2026-12-29)

Measured on this host against the pre-consolidation line-diff renderer,
with old and new compile-native binaries measured separately so a class-name
collision could not put both renderers in one embedded-CPython island. Each
number is the median of three runs:

- Sparse one-cell frames, 10k alternating writes on 120x40: compiled
  5.211s to 0.0271s (192x faster); interpreted 9.830s to 0.0774s (127x
  faster). This is the dirty-span win the packed renderer exists for.
- Full-frame nonrepeating ASCII rewrites, 500 frames on 80x24: compiled
  0.2318s to 0.0808s (2.9x faster); interpreted 0.4551s to 0.1624s (2.8x
  faster). Output size is unchanged at about 192 bytes per frame; the win
  is packed rendition comparison plus bounded dirty-span copying.
- Scroll-shaped rewrites, 500 frames on 80x24: compiled 0.2277s to
  0.1272s (1.8x faster); interpreted 0.3999s to 0.3083s (1.3x faster).
  Output drops from about 187 to 100 bytes per frame because the scroll
  band moves rows with CSI S instead of reprinting them.

## Not yet

Host lifecycle consolidation now covers resize, application wakeups and
fatal teardown of the raw mode plus the alternate screen/cursor state.
Rendering is packed cell damage with dirty spans and bounded scroll-band
detection. ptylib now has a separate native ConPTY transport backend
behind the same typed API, validated here only at Windows cross-compile
and DLL link shape. The current-terminal `_tui` raw-mode seam remains
POSIX-only rather than faking termios on Windows.
