"""tui.loop - the immediate-mode terminal lifecycle (issue #1865 slice 3).

The library owns the terminal state transitions; the application owns its
own loop. `enter` puts the terminal on the alternate screen with the
cursor hidden and raw mode on, and answers the screen model sized to the
terminal; `emit` writes one frame's diff; `leave` restores everything in
the inverse order. The frame shape between them is the app's own: read
input with `poll_event`/`read_event` (or the legacy key adapters), write
the frame declaratively into the screen, emit the diff. No callbacks and no subclassing - the composition
is explicit because virtual dispatch is compile-refused in the subset.
"""

import sys

from tui import _enter_screen, _exit_screen, enter_raw, exit_raw, height, width
from tui.screen import Screen

# the alternate screen and cursor-visibility escapes, xterm semantics:
# enter smcup + hide, leave show + rmcup. Order matters on the way out:
# the cursor is restored before leaving the alt screen so no shell prompt
# redraw artifacts leak into the scrollback.
_ENTER_SEQ = "\x1b[?1049h\x1b[?25l"
_EXIT_SEQ = "\x1b[?25h\x1b[?1049l"


def enter() -> Screen:
    enter_raw()
    _enter_screen()
    sys.stdout.write(_ENTER_SEQ)
    sys.stdout.flush()
    return Screen(width(), height())


def emit(scr: Screen) -> None:
    out = scr.diff()
    if out:
        sys.stdout.write(out)
        sys.stdout.flush()


def leave() -> None:
    sys.stdout.write(_EXIT_SEQ)
    sys.stdout.flush()
    _exit_screen()
    exit_raw()
