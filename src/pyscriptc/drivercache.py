# SPDX-License-Identifier: Apache-2.0
"""The cached native driver (spike, issue #2365 distribution shape).

pyscriptc can compile itself: the self-compile receipt (scripts/
selfcompile_receipt.py) proves the self-compiled binary produces
byte-identical artifacts. This module uses that as a distribution
mechanism: with PYSC_NATIVE_DRIVER=1 the cli re-execs into a
self-compiled copy of the compiler cached per (version, python, platform)
key, building it in the background on first use.

Performance honesty: as of the 0.13.x memory rearchitecture the native
driver compiles at PARITY with the cpython driver for typical programs,
not faster - the remaining frontend costs are small next to the backend
subprocess floor, and allocation-heavy phases pay the reference-counting
churn the ownership optimizations (cursor inference, precise drops) are
designed to remove. This module exists so the distribution mechanics are
proven end to end before the performance case arrives; it is opt-in and
must stay opt-in until measurements justify otherwise.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Set in the environment of the re-exec'd driver so the binary never tries
# to re-exec itself.
_GUARD = "PYSC_DRIVER_SELF"
_OPTIN = "PYSC_NATIVE_DRIVER"


def driver_cache_root() -> Path:
    override = os.environ.get("PYSC_DRIVER_CACHE_DIR")
    if override:
        return Path(override)
    return Path.home() / ".cache" / "pyscriptc" / "driver"


def driver_key() -> str:
    """The cache key: compiler version, interpreter minor (the libpython
    soname granularity), and platform. A wheel upgrade or python minor
    upgrade invalidates; a python patch upgrade keeps the same soname and
    the binary keeps loading."""
    import pyscriptc

    material = "|".join(
        [
            getattr(pyscriptc, "__version__", "0+unknown"),
            platform.python_version_tuple()[0] + "." + platform.python_version_tuple()[1],
            sys.platform,
            platform.machine(),
        ]
    )
    return hashlib.sha256(material.encode()).hexdigest()[:16]


def driver_path(key: str) -> Path:
    return driver_cache_root() / key / "psc-self"


def _negative_sentinel(key: str) -> Path:
    return driver_cache_root() / key / "build-failed"


def _lockdir(key: str) -> Path:
    return driver_cache_root() / key / "building.lock"


def maybe_reexec() -> None:
    """Re-exec into the cached native driver when opted in and the driver
    exists; otherwise arrange for a background build and return. Never
    blocks the compile, never raises: any failure leaves the cpython
    driver in charge, which is correct either way."""
    if os.environ.get(_GUARD) or not os.environ.get(_OPTIN):
        return
    try:
        key = driver_key()
        binary = driver_path(key)
        if binary.is_file():
            env = dict(os.environ)
            env[_GUARD] = "1"
            os.execve(str(binary), [str(binary), *sys.argv[1:]], env)
            # execve only returns on failure; fall through to cpython.
        if _negative_sentinel(key).exists() or _lockdir(key).exists():
            return
        subprocess.Popen(  # noqa: S603 - argv is fixed, no shell
            [sys.executable, "-m", "pyscriptc.drivercache", "--build", key],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        return


def build_driver(key: str) -> int:
    """Compile the installed package into the driver cache. Self-contained:
    runs the same directory-program shape as the self-compile receipt,
    smoke-tests the binary, installs atomically, and writes a negative
    sentinel on failure so a broken build is not retried on every compile."""
    root = driver_cache_root() / key
    lock = _lockdir(key)
    try:
        lock.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        return 0  # another build is in flight
    except OSError:
        return 1
    try:
        import pyscriptc

        package = Path(pyscriptc.__file__).resolve().parent
        workspace = Path(tempfile.mkdtemp(prefix="pysc-driver-"))
        staged = workspace / "pyscriptc"
        shutil.copytree(package, staged, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "prebuilt"))
        output = workspace / "psc-self"
        comp = subprocess.run(
            [
                sys.executable,
                "-m",
                "pyscriptc",
                "compile",
                str(staged),
                "--program",
                "--fallback=cpython",
                "--skip-check",
                "--embed-python",
                "host",
                "--emit",
                "bin",
                "-o",
                str(output),
            ],
            capture_output=True,
            timeout=1800,
        )
        if comp.returncode != 0 or not output.is_file():
            _negative_sentinel(key).write_text(comp.stderr.decode("utf-8", "replace")[-2000:], encoding="utf-8")
            return 1
        smoke = subprocess.run([str(output), "--version"], capture_output=True, timeout=30)
        if smoke.returncode != 0:
            _negative_sentinel(key).write_text(
                "smoke test failed: " + smoke.stderr.decode("utf-8", "replace")[-1000:], encoding="utf-8"
            )
            return 1
        root.mkdir(parents=True, exist_ok=True)
        final = driver_path(key)
        staging = root / "psc-self.tmp"
        shutil.copy2(output, staging)
        os.replace(staging, final)
        _negative_sentinel(key).unlink(missing_ok=True)
        return 0
    except Exception as exc:  # noqa: BLE001 - the sentinel names the failure
        try:
            _negative_sentinel(key).parent.mkdir(parents=True, exist_ok=True)
            _negative_sentinel(key).write_text(f"build exception: {exc!r}"[:2000], encoding="utf-8")
        except OSError:
            pass
        return 1
    finally:
        shutil.rmtree(lock, ignore_errors=True)


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--build":
        return build_driver(sys.argv[2])
    print("usage: python -m pyscriptc.drivercache --build KEY", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
