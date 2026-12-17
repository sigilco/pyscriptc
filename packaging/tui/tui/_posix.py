"""The pure-python POSIX fallback for the `_tui` seam - interpreted world only.

Mirrors `runtime/ps_tui.c` exactly: raw mode is ICANON|ECHO off with
VMIN=1/VTIME=0 on fd 0, the size answers the stdout winsize with an 80x24
default, and key reads return small int keycodes - printable ascii as
itself, 1000 up, 1001 down, 1002 right, 1003 left, 1004 enter, 1005 esc,
-1 eof. This module never executes when compiled: the optional-import
guard binds the `_tui` intrinsics branch statically, so the island notes
its stdlib imports draw here are inert.
"""

import os
import select
import sys
import termios

_state = {"saved": None}


def enter_raw() -> None:
    # best effort, matching the intrinsic: a stdin that is not a terminal
    # (a pipe, a file) cannot take termios attributes and the raw-mode
    # request is simply inert there.
    try:
        saved = termios.tcgetattr(0)
    except (OSError, termios.error):
        return
    _state["saved"] = saved
    raw = termios.tcgetattr(0)
    raw[3] = raw[3] & ~(termios.ICANON | termios.ECHO)
    raw[6][termios.VMIN] = 1
    raw[6][termios.VTIME] = 0
    termios.tcsetattr(0, termios.TCSAFLUSH, raw)


def exit_raw() -> None:
    saved = _state["saved"]
    if saved is not None:
        try:
            termios.tcsetattr(0, termios.TCSAFLUSH, saved)
        except (OSError, termios.error):
            pass


def width() -> int:
    try:
        return os.get_terminal_size(sys.stdout.fileno()).columns
    except OSError:
        return 80


def height() -> int:
    try:
        return os.get_terminal_size(sys.stdout.fileno()).lines
    except OSError:
        return 24


def _key_of(c):
    if c != 0x1B:
        if c in (13, 10):
            return 1004
        return c
    seq = os.read(0, 2)
    if len(seq) < 2:
        return 1005
    if seq[0:1] == b"[":
        if seq[1:2] == b"A":
            return 1000
        if seq[1:2] == b"B":
            return 1001
        if seq[1:2] == b"C":
            return 1002
        if seq[1:2] == b"D":
            return 1003
    return 1005


def read_key() -> int:
    data = os.read(0, 1)
    if not data:
        return -1
    return _key_of(data[0])


def poll_key(ms: int) -> int:
    ready = select.select([0], [], [], ms / 1000.0)[0]
    if not ready:
        return 0
    data = os.read(0, 1)
    if not data:
        return -1
    return _key_of(data[0])
