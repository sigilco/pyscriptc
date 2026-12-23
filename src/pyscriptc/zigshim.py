"""Locate a usable `zig` even when the user only ran `pip install ziglang`.

The `ziglang` PyPI wheel ships upstream Zig, but its console script is
`python-zig`, not `zig`, so `shutil.which("zig")` never finds a wheel-only
install. This module closes that gap:

1. If a real `zig` is on PATH, use it.
2. On Windows, return the wheel's own `ziglang/zig.exe`: a Win32 executable
   the compiler's subprocess calls can run directly.
3. Otherwise install a `zig` (and on Windows also a `zig.bat` for shells)
   shim into `~/.cache/pyscriptc/shim` that execs `python -m ziglang` with
   an interpreter that has the `ziglang` package, and prepend that directory
   to PATH for the current process, so the compiler and its children resolve
   `zig` by name.

No zig toolchain is pinned or downloaded here: whatever `ziglang` (or the
system install) provides is what runs. The supported version range lives in
`packaging/TOOLCHAIN.md` and is CI-verified on more than one zig version.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from pyscriptc.tacc import tget, tset


def shim_dir() -> Path:
    """Where the `zig` PATH shims live."""
    return Path.home() / ".cache" / "pyscriptc" / "shim"


def _python_has_ziglang(python: str) -> bool:
    try:
        proc = subprocess.run(
            [python, "-c", "import ziglang"],
            capture_output=True,
            timeout=60,
        )
    except Exception:
        return False
    return proc.returncode == 0


def find_ziglang_interpreter() -> str | None:
    """An interpreter whose `python -m ziglang` works.

    The running interpreter first (the common `uv tool install` or venv case,
    where pyscriptc and ziglang share an environment), then `python3` and
    `python` on PATH.
    """
    for python in (sys.executable, "python3", "python"):
        if python and _python_has_ziglang(python):
            return python
    return None


def _shim_text(python: str) -> str:
    return f'#!/bin/sh\nexec "{python}" -m ziglang "$@"\n'


def _shim_interpreter(path: str | Path) -> str | None:
    """The interpreter a shim execs, read back from the shim itself."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return None
    marker = 'exec "'
    start = text.find(marker)
    if start < 0:
        return None
    start += len(marker)
    end = text.find('"', start)
    if end < 0:
        return None
    return text[start:end]


def _valid_shim(path: str | Path) -> bool:
    """A shim whose interpreter can still run `python -m ziglang`.

    Shims outlive the environments that created them (a deleted venv leaves
    a shim pointing nowhere), so a found shim is probed before it is trusted.
    """
    python = _shim_interpreter(path)
    return python is not None and _python_has_ziglang(python)


def _bat_text(python: str) -> str:
    return f'@"{python}" -m ziglang %*\n'


def _ziglang_package() -> Path | None:
    """The directory of an importable `ziglang` package, if there is one.

    The wheel ships the zig binary next to its `__init__.py`, so the package
    directory is the anchor for both the Windows `zig.exe` and the POSIX
    shim's interpreter probe.
    """
    try:
        import ziglang  # noqa: PLC0415
    except ImportError:
        return None
    return Path(ziglang.__file__).resolve().parent


def _package_zig_exe() -> str | None:
    """The zig binary inside an importable `ziglang` package (Windows).

    The wheel ships `site-packages/ziglang/zig.exe`, a real Win32 executable.
    On Windows the shim scripts are not subprocess-safe (`CreateProcess` runs
    neither a `.bat` without `cmd.exe` nor an extensionless `#!/bin/sh`
    script), so the compiler's own subprocess calls resolve this path
    directly. The `.bat` shim stays for interactive shells, where PATHEXT
    and `cmd.exe` do the dispatch.
    """
    package = _ziglang_package()
    if package is None:
        return None
    exe: Path = package / "zig.exe"
    return str(exe) if exe.is_file() else None


def install_shim(python: str) -> Path:
    """Write the `zig` shim for `python` and make it executable."""
    directory = shim_dir()
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / "zig"
    script.write_text(_shim_text(python))
    script.chmod(0o755)
    if sys.platform == "win32":
        (directory / "zig.bat").write_text(_bat_text(python))
    return script


def resolve_zig() -> str | None:
    """Path of a runnable `zig`, installing the PATH shim if needed.

    Returns the resolved path (a PATH hit or the installed shim), or None
    when no zig is available at all. On Windows the returned path is the
    wheel's own `zig.exe`: the shim scripts are for shells, not for
    `subprocess`.
    """
    found = shutil.which("zig")
    if found and probe_zig(found):
        return found
    # A PATH hit that does not run (a version-manager shim with no version
    # configured, issue #1443) or runs outside the supported range falls
    # through to the wheel resolution: since the zig runtime units compile
    # through this path even under --driver clang, trusting the broken hit
    # would kill every compile with another tool's error text.
    if tget(os.environ, "PYSC_DISABLE_ZIGLANG", "") == "1":
        # Diagnostics/test hatch: treat the wheel as absent. ziglang is a
        # hard dependency now, so a zig-less host is otherwise impossible
        # to simulate (or to limp through when the wheel itself is broken).
        return None
    if sys.platform == "win32":
        return _package_zig_exe()
    existing = shim_dir() / "zig"
    if existing.exists() and _valid_shim(existing):
        return str(existing)
    python = find_ziglang_interpreter()
    if python is None:
        return None
    return str(install_shim(python))


def ensure_on_path() -> bool:
    """Make `zig` resolvable by name for this process and its subprocesses.

    Installs the shim when needed and prepends its directory to PATH. A shim
    whose interpreter is gone is dropped from PATH and rebuilt, so a deleted
    venv cannot leave a broken `zig` on the path. On Windows the wheel's
    real `zig.exe` directory joins PATH instead: the exe is directly
    executable, unlike the POSIX shim scripts.
    Returns True when a zig is reachable afterwards.
    """
    directory = shim_dir()
    script = directory / "zig"
    if script.exists() and not _valid_shim(script):
        script.unlink(missing_ok=True)
    resolved = resolve_zig()
    entries = [part for part in tget(os.environ, "PATH", "").split(os.pathsep) if part]
    entries = [part for part in entries if Path(part).as_posix() != directory.as_posix()]
    if resolved is not None and Path(resolved).parent.as_posix() == directory.as_posix():
        entries.insert(0, str(directory))
    if sys.platform == "win32" and resolved is not None:
        # The wheel ships a real zig.exe, which subprocess resolves by name
        # once its directory is on PATH; the compile pipeline invokes the
        # driver as plain `zig`, so the exe directory rides PATH exactly the
        # way the shim directory does on POSIX. No shim script is written:
        # the scripts are shell text, not subprocess-resolvable binaries.
        wheel_dir = str(Path(resolved).parent)
        if wheel_dir not in entries:
            entries.insert(0, wheel_dir)
    tset(os.environ, "PATH", os.pathsep.join(entries))
    return resolved is not None


SUPPORTED_ZIG_RANGE = ">=0.16.0,<0.18.0"


def zig_version(path: str) -> str | None:
    """The candidate's `zig version` output, or None when it does not run."""
    try:
        proc = subprocess.run([path, "version"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip().splitlines()[0] if proc.stdout.strip() else None


def parse_zig_version(text: str) -> tuple[int, int, int] | None:
    """A semantic zig version tuple, or None for an unparseable build string."""
    parts = text.split(".")
    if len(parts) < 3:
        return None
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2].split("-", 1)[0]))
    except ValueError:
        return None


def supported_zig_version(text: str) -> bool:
    """True for the CI-verified zig range pyscriptc accepts as a C driver."""
    version = parse_zig_version(text)
    return version is not None and version[0] == 0 and 16 <= version[1] < 18


def probe_zig(path: str) -> bool:
    """True when the candidate runs and is in the supported zig range.

    A broken version-manager shim is not runnable (issue #1443), and an old
    but runnable zig can produce confusing undefined-symbol link failures
    (issue #1448); neither is a usable default driver.
    """

    version = zig_version(path)
    return version is not None and supported_zig_version(version)


def is_shim(path: str | None) -> bool:
    """True when `path` points at the installed shim rather than a real zig."""
    if not path:
        return False
    return Path(path).parent.as_posix() == shim_dir().as_posix()


def is_wheel_zig(path: str | None) -> bool:
    """True when `path` is the zig binary inside an installed `ziglang` wheel.

    On Windows the wheel route resolves `ziglang/zig.exe` directly instead of
    a PATH shim, so `doctor` reports it as the wheel's binary rather than as
    a system zig.
    """
    if not path:
        return False
    resolved = Path(path).resolve()
    if resolved.name != "zig.exe":
        return False
    package = _ziglang_package()
    return package is not None and resolved.parent == package


def install_command(shape: str) -> str | None:
    """The exact one-liner that adds ziglang to this install, or None.

    The shapes are `doctor.install_shape()`: `binary` (no package manager
    involved, so nothing to append to), `source` (editable/checkout, the
    dev's own `uv sync --extra zig`), `tool` (a uv tool environment, which
    `pip install` into the ambient interpreter would not touch), `pipx` (a
    pipx environment, which reinstalls with the extra) and `wheel` (a plain
    pip/venv install, where `pip install ziglang` lands in the same
    environment). This is what makes the first-run hint actionable instead
    of generic (issue #1291).
    """
    if shape == "tool":
        return "uv tool install pyscriptc --with ziglang --force"
    if shape == "pipx":
        return 'pipx install "pyscriptc[zig]" --force'
    if shape == "wheel":
        return "pip install ziglang"
    return None


def install_hint(shape: str | None = None) -> str:
    """The user-facing fix for a missing zig.

    With the install shape (from `doctor.install_shape()`), the hint leads
    with the one command that works for this install; the generic
    alternatives stay listed behind it for the cases the shape cannot see
    (a system zig from brew/mise/winget, or the upstream download).
    """
    command = install_command(shape) if shape is not None else None
    if command is not None:
        lead = f"Install the toolchain wheel into this install: `{command}` "
        lead += "(pulls the ziglang wheel; pyscriptc installs a `zig` PATH shim over it). "
        lead += "Other ways: "
    else:
        lead = "Install one of: "
    return (
        lead + '`uv tool install "pyscriptc[zig]"` (or `pip install '
        "pyscriptc[zig]`), which pulls the ziglang wheel and gives pyscriptc a "
        "`zig` PATH shim over it; `pip install ziglang` (the wheel ships zig and "
        "pyscriptc installs a `zig` PATH shim for it), `mise use -g zig`, "
        "`brew install zig`, `winget install zig`, or the download at "
        "https://ziglang.org/download/"
    )
