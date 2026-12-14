"""ptyio: process management inside a real pseudo-terminal.

The package shape every pyscriptc ecosystem package follows: the same
`import ptyio` spelling runs on CPython through this pure-Python twin
(the stdlib `os`/`pty` machinery) and lowers to the FFI adapter when
compiling with `--ffi packaging/adapters/pyscriptc-pty/ffi.toml`, so a
consumer program debugs on CPython and compiles unmodified.

The surface is the pty management layer terminal-emulation consumers
build on: spawn a shell command inside a real pty, write input, drain
output in one call, resize, wait for the exit code, kill the child's
process group.
"""

from __future__ import annotations

import fcntl
import os
import select
import signal
import struct
import subprocess
import termios

# The per-fd child records of the compiled adapter's shape: the object
# the exit-code wait and the group kill act on.
_children: dict[int, subprocess.Popen[bytes]] = {}


def spawn(cmd: str, cols: int, rows: int) -> int:
    """The master fd of a pty running `/bin/sh -c cmd`.

    The child is a session leader, so the group kill reaches every
    member it forked.
    """
    master, slave = os.openpty()
    size = struct.pack("HHHH", rows, cols, 0, 0)
    fcntl.ioctl(slave, termios.TIOCSWINSZ, size)
    proc = subprocess.Popen(
        ["/bin/sh", "-c", cmd],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        start_new_session=True,
        close_fds=True,
    )
    os.close(slave)
    _children[master] = proc
    return master


def read(fd: int) -> bytes:
    """Everything the terminal has pending, drained in one call.

    A brief grace for the first byte, then nonblocking drain; empty
    bytes mean nothing pending right now.
    """
    out = bytearray()
    while len(out) < 65536:
        timeout = 0.05 if not out else 0.0
        ready, _, _ = select.select([fd], [], [], timeout)
        if not ready:
            break
        try:
            chunk = os.read(fd, 65536 - len(out))
        except OSError:
            # EIO: the child side closed entirely — the Linux master's
            # end-of-file, same as the adapter's read() returning -1.
            break
        if not chunk:
            break
        out += chunk
    return bytes(out)


def write(fd: int, data: bytes) -> int:
    """Bytes written to the terminal."""
    return os.write(fd, data)


def resize(fd: int, cols: int, rows: int) -> None:
    """TIOCSWINSZ on the terminal."""
    size = struct.pack("HHHH", rows, cols, 0, 0)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, size)


def wait_exit(fd: int) -> int:
    """The child's exit code, blocking; -1 when the child is unknown."""
    proc = _children.pop(fd, None)
    if proc is None:
        return -1
    return proc.wait()


def kill9(fd: int) -> None:
    """Process-group kill of the child."""
    proc = _children.get(fd)
    if proc is not None and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    _children.pop(fd, None)


def close_fd(fd: int) -> None:
    """Close the master fd."""
    try:
        os.close(fd)
    except OSError:
        pass


__all__ = ["spawn", "read", "write", "resize", "wait_exit", "kill9", "close_fd"]
