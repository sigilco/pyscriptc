# vtscreen - the compile-native terminal screen library

The terminal-canvas core the pyte migration proved must be designed,
not migrated. Where pyte's parser is a coroutine generator driven by
`.send(char)` (sigilco/pyscriptc#1925) and its events dispatch through
computed attribute lookup - both compiler-capability walls - vtscreen
owns its API and is compile-native by construction:

- **Parser**: explicit pull-based state machine (`parser.py`). States
  are int constants, all mutable parse state lives in annotated
  instance fields, `feed` loops internally. Byte-exact with pyte's
  generator FSM on the oracle corpus, CSI/OSC/charset/escape coverage
  included.
- **Dispatch**: static if-chains calling typed listener methods.
  Screen methods take the params list positionally - no `*args`, no
  keyword-only `private`, no computed attribute lookup.
- **Width**: `_width.py` embeds the wcwidth 18.0.0 wide/zero tables as
  flat parallel arrays - oracle-exact against real wcwidth on a
  3000-codepoint random sweep. Controls answer 0 rather than POSIX -1
  (the screen never branches on -1).
- **Screen**: the migration's compile-ready shapes - sparse row dicts
  with static default fill, immutable Char records, membership-guarded
  pops, typed-local count narrowing.

## Validation (three worlds byte-exact)

1. **vtscreen interpreted == real pyte** (with real wcwidth): 32/32
   corpus cases byte-exact - display lines, cursor position, title,
   icon name. The corpus covers SGR (incl. 256-color), CUP/CUD/CUF/CUB,
   erase-in-line/display all variants, insert/delete chars/lines,
   scroll margins + origin mode, wide CJK, zero-width combining, OSC
   title/icon, private modes, charset designation, DECALN, C1 CSI,
   CAN abort, 30-line scrolling.
2. **vtscreen compiled == vtscreen interpreted**: the 4.7MB static binary
   replays the same corpus byte-identically (tests/test_two_worlds.py).

## v1 scope cuts

DiffScreen (deprecated upstream), HistoryScreen scrollback, DebugScreen
dropped. The plain-text chunk fast path is skipped - correctness
identical, per-char throughput lower; noted for a future optimization
pass. vttest-level sequence coverage (DECRQSS, mouse, bracketed paste)
is roadmap.

## Compiler harvest

- sigilco/pyscriptc#1925 - generator .send()/.throw() don't lower
  (the architectural wall that rerouted the migration into this package)
- sigilco/pyscriptc#1926 - cross-module nested instance-field reads
  don't prime the nested class (worked around with the `cursor_xy`
  package-internal helper; consumers compiling against vtscreen need it
  until the compiler fix lands)

## License note (user decision)

pyte is LGPL-3.0 and the screen layer shapes derive from the migration
port. Publishing espetro/vtscreen under a permissive license needs either
the LGPL boundary or a clean-room rewrite of those layers; the parser,
width tables and dispatch are already original work.
