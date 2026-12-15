# ptylib - the compile-native terminal screen library (WIP)

Born from the pyte migration verdict (worktree pyscriptc-pyte,
vendor/pyte-port/MIGRATION.md round 7): pyte's generator-coroutine
parser and dynamic event dispatch are compiler-capability walls
(sigilco/pyscriptc#1925), so the compile-native terminal core is a
fresh package that owns its API. The screen/buffer/charset/mode layers
port from the migration's compile-ready shapes; the parser is new.

## Architecture deltas from pyte

- **Parser**: explicit pull-based state machine (parser.py) replacing
  the send-driven generator. States are int constants, all mutable
  parse state lives in annotated instance fields.
- **Dispatch**: static if-chains calling typed listener methods -
  no computed attribute lookup. Screen methods take the params list
  positionally (`set_mode(modes, private)`), never *args/**kwargs.
- **Width**: `_width.py` embeds the wcwidth 18.0.0 wide/zero tables
  as flat parallel arrays (oracle-exact on a 3000-codepoint random
  sweep against real wcwidth). Controls answer 0, not POSIX -1.
- **v1 scope cuts**: DiffScreen (deprecated upstream), HistoryScreen
  scrollback, DebugScreen dropped; the plain-text chunk fast path
  skipped (correctness identical, throughput lower - noted).

## Status: WIP

Probe compiles `probe/app` with remaining cascade fences in screens.py
(the Cursor-registration cascade is a symptom of the file's internal
fences, verified: the same class shape compiles standalone). The fence
grind continues per the pyte-port recipe catalog. Oracle battery plan:
feed a corpus of terminal input through pyte+real-wcwidth vs ptylib,
diff display/cursor byte-for-byte.

## License note for the user

pyte is LGPL-3.0; the screen layers here derive from the migration
port. Publishing espetro/ptylib under a permissive license requires
either the LGPL boundary or a clean-room rewrite of those layers -
the parser/width/dispatch are already original. Flagged, not resolved.
