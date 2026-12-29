# pyscriptc-pty: the ptylib port, verdict

The pyscriptc port of [espetro/ptylib](https://github.com/espetro/ptylib)'s
syscall shape (MIT, master branch): posix pseudo-terminals for compiled
programs, with the same `import ptylib` debugging on CPython.

## What shipped

- `ptyio_low` - the FFI seam: spawn/read/write/resize/close/reap/kill,
  each verb one small crossing, the read crossing draining everything the
  terminal has in one frame. POSIX is one C translation unit with no
  vendored dependencies (forkpty is libc/libutil); Windows is a separate
  ConPTY translation unit selected through `ffi-windows.toml`.
- `ptylib` - the composer package: typed `spawn()`/`PtyProcess` owning
  the blob encoding, frame decoding, POSIX waitpid-status bit math and
  Windows raw-exit decoding in pure Python. The CPython twin rides a
  shared build of the same platform shim through ctypes.
- `tests/test_two_worlds.py` - the POSIX differential receipt: a
  two-session transcript (echo round-trip, resize visible inside the
  session through `stty size`, exact exit-42 reaping, process-group kill
  reaping signal 9) byte-identical between the compiled static binary and
  the CPython twin. **Passes.**
- `ffi-windows.toml` plus `ps_ffi_pty_conpty.c` - the separate native
  Windows backend behind the same typed ptylib transport API. It uses
  CreatePseudoConsole and `PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE` for
  spawn, ResizePseudoConsole for resize, PeekNamedPipe + bounded ReadFile
  for nonblocking drains, raw Windows process exit codes for reaping, and
  Job Objects for group termination. It deliberately does not emulate
  POSIX termios or synthesize POSIX signals. `tests/test_conpty.py`
  cross-compiles the translation unit with zig's real Windows headers and
  verifies exact ABI surface parity with the POSIX manifest, then
  cross-links the exported ctypes DLL. The CI windows parity lane also
  cross-compiles `tests/conpty_probe.c` plus `tests/conpty_child.c` and
  executes them on windows-2022 through `tests/run_conpty_receipt.py`,
  deliberately placing the child behind a spaced path. That receipt covers
  spawn through a quoted CreateProcess command line, output capture,
  input writes, ResizePseudoConsole visibility inside the child, raw
  exit-code reaping and close. **Compile and link shape pass locally; the
  CI job is the runtime receipt. Wine is not accepted as evidence because
  its pseudoconsole implementation does not faithfully redirect output or
  resize in the manual probe.**

## Lane recipes harvested

1. **Spawn must synchronize on the child's setsid.** forkpty returns to
   the parent after fork; a killpg fired before the child's setsid
   answers ESRCH, and a fast consumer (every compiled binary) hits the
   window always. The shim probe-waits `kill(-pid, 0)` for a bounded 50ms
   before returning - typically ~1ms - retiring the race class for every
   caller. This race is invisible in slow hosts (node, CPython ctypes
   overhead masks it), which is why the TS sidecar never needed it.
2. **Interactive shells ignore SIGTERM** once initialized (POSIX job
   control shells do). A kill receipt that wants determinism uses
   SIGKILL; SIGTERM to an interactive shell is a timing bet in BOTH
   worlds - the CPython twin passing was the masked race, not the truth.
3. **PTY echo poisons naive drain-until synchronization**: the terminal
   echoes input back, so `write(echo marker)` + drain-for-marker matches
   the echo of the input itself, microseconds after the write - long
   before the child has even exec'd. Only output the child could not echo
   (command output like `stty size` rows) is genuine synchronization.
4. **The ctypes twin links a ps_rt stub, not the runtime.** The ps_abi
   entries reference ps_buf_copy, which drags the full runtime's internal
   symbol graph in as dlopen-time undefined symbols. `ps_rt_stub.c` is
   the correct small implementation of that one symbol; the compiled
   world never links it. This recipe generalizes to every adapter lane
   (capstone/whisper's shim build was undocumented exactly here).
5. **argv/env travel as one NUL-separated blob** (cwd, argv strings,
   empty terminator, env strings, empty terminator) because the compiled
   side cannot build C arrays - the contract ptyshim.zig set, confirmed
   correct for the C port unchanged.
6. **forkpty children are session leaders**, so killpg hits the whole
   foreground tree - the right termination semantic for terminal
   sessions, and the reason the group primitive exists at all.

## Differences from the TS ptylib

- No sidecar process: the compiled binary IS the host, so the syscall
  surface lives in-process through the FFI seam. The framed IPC protocol
  of the TS sidecar is unnecessary here - the Python API *is* the
  protocol. (A sidecar shape would only be needed to serve non-pyscriptc
  hosts, which is what espetro/ptylib itself is for.)
- Throughput: the compiled binary drains the README's benchmark shape
  (cat of a 4MB file inside the pty) at ~205 MB/s, against the TS
  sidecar's 116 MB/s and node-pty's 11.6 MB/s. The margin over the TS
  lane is the missing IPC hop: the FFI seam crosses in-process, where the
  sidecar paid framed-protocol serialization per 64KB chunk. The drain
  shape is the whole story either way - the kernel chunks pty reads at
  the line-discipline size, so per-read overhead dominates naive loops.

## Relationship to vtscreen

ptylib is pure transport. Screen emulation is the separate `vtscreen`
package (the pyte-migration harvest), composed by the consumer:
spawn through ptylib, feed bytes into vtscreen. Neither imports the
other - the same separation as node-pty/xterm.js and the TS ptylib.
