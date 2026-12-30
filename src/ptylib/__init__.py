"""ptylib: pseudo-terminal transport, compilable and CPython-debuggable.

The POSIX backend is the pyscriptc port of espetro/ptylib's syscall shape
(MIT): forkpty + execvpe spawn, TIOCSWINSZ resize, nonblocking drain
reads, WNOHANG reaping, signal and process-group kill. Windows uses a
separate native ConPTY backend: CreatePseudoConsole spawn,
ResizePseudoConsole, nonblocking pipe drains, process reaping and Job
Object group termination. It does not emulate POSIX termios. The same
typed composer API runs on CPython (ctypes twin against the shared shim)
and lowers with `--ffi packaging/adapters/pyscriptc-pty/ffi.toml` on
POSIX or `ffi-windows.toml` on Windows.

The seam is the control-plane shape the TS sidecar proved: each verb is
one small crossing, and the read crossing drains everything the terminal
has in one frame - the throughput trick the ptylib README measures (the
kernel chunks pty reads at the line-discipline size, so per-read overhead
dominates naive loops).

The composer owns the blob encoding, the frame decoding, POSIX waitpid
status bit math and Windows raw-exit decoding; the shim speaks raw
integers and bytes.
"""

from dataclasses import dataclass

import ptyio_low

READ_SIZE = 65536


@dataclass
class PtyExit:
    exit_code: int
    signal: int


def _u32le(frame: bytes, offset: int) -> int:
    value = frame[offset]
    value += frame[offset + 1] * 256
    value += frame[offset + 2] * 65536
    value += frame[offset + 3] * 16777216
    return value


def exit_code_of(status: int) -> int:
    """The exit code of a waitpid status, or -1 when the child did not
    exit normally - the bit math ptyshim_exit_code does, in pure Python."""
    if status & 0x7F == 0:
        return (status >> 8) & 0xFF
    return -1


def exit_signal_of(status: int) -> int:
    """The signal that killed the child, or 0 when it did not die of one."""
    low = status & 0x7F
    if low != 0 and low != 0x7F:
        return low
    return 0


def _encode_blob(cwd: str, argv: list[str], env: dict[str, str]) -> bytes:
    """The NUL-separated spawn contract: cwd, argv strings, an empty
    terminator, env strings, an empty terminator - the layout the shim
    walks, because the compiled side cannot build C arrays."""
    blob = cwd.encode("utf-8") + b"\x00"
    for arg in argv:
        blob += arg.encode("utf-8") + b"\x00"
    blob += b"\x00"
    for key in env:
        blob += (key + "=" + env[key]).encode("utf-8") + b"\x00"
    blob += b"\x00"
    return blob


# Reaped-but-unclaimed exits keyed by pid: reap_pty answers any child of
# this process, so a poll for one process must not lose another's frame.
_pending: dict[int, PtyExit] = {}


def _reap_once() -> None:
    frame = ptyio_low.reap_pty()
    if len(frame) < 9:
        return
    pid = _u32le(frame, 1)
    status = _u32le(frame, 5)
    if ptyio_low.PTYIO_WINDOWS:
        # ConPTY reports the native process exit code directly. Windows
        # termination is not a POSIX signal and never becomes one here.
        # The constant comes from the selected FFI backend when compiled,
        # not from the build host's sys.platform.
        _pending[pid] = PtyExit(exit_code=status, signal=0)
    else:
        _pending[pid] = PtyExit(exit_code=exit_code_of(status), signal=exit_signal_of(status))


class PtyProcess:
    """One pseudo-terminal child: a small transport token and the pid,
    with the verbs the TS PtyProcess interface names."""

    pid: int
    master: int
    exited: bool
    exit_code: int
    signal: int

    def __init__(self, pid: int, master: int):
        self.pid = pid
        self.master = master
        self.exited = False
        self.exit_code = -1
        self.signal = 0

    def write(self, data: bytes) -> int:
        """Bytes into the terminal; the count the kernel took, -1 on error."""
        return ptyio_low.write_pty(self.master, data)

    def read(self, bufsize: int = READ_SIZE) -> bytes:
        """Everything the terminal has right now, one crossing. Empty when
        drained - the master is nonblocking, mirroring ptyshim."""
        return ptyio_low.read_pty(self.master, bufsize)

    def resize(self, cols: int, rows: int) -> int:
        return ptyio_low.resize_pty(self.master, cols, rows)

    def kill(self, sig: int = 15) -> int:
        """Terminate or signal the child. On POSIX sig is the signal number
        (15 is SIGTERM). On Windows the native backend terminates the process
        and sig is ignored because Windows has no POSIX signal namespace."""
        return ptyio_low.kill_pty(self.pid, sig)

    def kill_group(self, sig: int = 15) -> int:
        """Kill the foreground process group on POSIX, or the native Job
        Object on Windows. The Windows backend ignores sig."""
        return ptyio_low.kill_group_pty(self.pid, sig)

    def close(self) -> int:
        return ptyio_low.close_pty(self.master)

    def poll(self) -> bool:
        """Reap-check: True when the child has exited, with exit_code and
        signal populated. Frames reaped for other children of this process
        are held for their own poll, not lost."""
        if self.exited:
            return True
        if self.pid in _pending:
            ev = _pending.pop(self.pid)
            self.exited = True
            self.exit_code = ev.exit_code
            self.signal = ev.signal
            return True
        _reap_once()
        if self.pid in _pending:
            ev = _pending.pop(self.pid)
            self.exited = True
            self.exit_code = ev.exit_code
            self.signal = ev.signal
            return True
        return False

    def wait(self, tries: int = 2000, usleep_us: int = 5000) -> bool:
        """Bounded blocking wait: polls until the child exits or the try
        budget runs out. Sleeps through the compiled subset's time veneer."""
        import time

        for _ in range(tries):
            if self.poll():
                return True
            time.sleep(usleep_us / 1000000.0)
        return False


def spawn(shell: str, args: list[str], cwd: str, cols: int, rows: int, env: dict[str, str]) -> PtyProcess:
    """Spawn a command on a fresh pseudo-terminal.

    shell is the executable (resolved through PATH on POSIX, or through
    CreateProcess command-line resolution on Windows), args the argv tail,
    cwd the child's working directory, cols/rows the initial window size,
    env the full environment - the child inherits nothing the dict does not
    name, matching the TS sidecar's explicit-env contract. Raises ValueError
    on a shim-level failure."""
    argv = [shell]
    for arg in args:
        argv.append(arg)
    blob = _encode_blob(cwd, argv, env)
    frame = ptyio_low.spawn_pty(cols, rows, blob)
    if len(frame) < 9:
        raise ValueError("ptylib: short spawn frame from the shim")
    if frame[0:1] == b"E":
        raise ValueError("ptylib: " + frame[2:].decode("utf-8"))
    master = _u32le(frame, 1)
    pid = _u32le(frame, 5)
    return PtyProcess(pid=pid, master=master)
