"""str()/print() of island handles (the numpy print shape).

`print(arr)` and `str(arr)` of an island handle lower as the `__str__`
invoke island-side, the resulting str unmarshalled back - object.__str__
falls back to the type's __repr__ exactly the way CPython's str() does,
so the invoke IS the conversion. Each receipt compiles a typed program,
runs the binary and diffs against CPython + numpy byte for byte.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    subprocess.run([sys.executable, "-c", "import numpy"], capture_output=True).returncode != 0,
    reason="numpy is not importable on the host interpreter",
)


def _run_cli(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _both_worlds(tmp_path: Path, source_text: str) -> None:
    src = tmp_path / "receipt.py"
    src.write_text(source_text, encoding="utf-8")
    binary = tmp_path / "receipt_bin"
    comp = _run_cli("compile", str(src), "--emit", "bin", "-o", str(binary), "--allow-host-libpython", cwd=tmp_path)
    assert comp.returncode == 0, comp.stderr
    # The embedded interpreter wires sys.path from PYTHONPATH, so both
    # sides run with the host site-packages visible (numpy included).
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
    native = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, env=env)
    cpython = subprocess.run([sys.executable, str(src)], capture_output=True, text=True, timeout=60, env=env)
    assert native.returncode == 0, native.stderr
    assert cpython.returncode == 0, cpython.stderr
    assert native.stdout == cpython.stdout
    assert native.stdout, "the receipt prints nothing - the comparison is vacuous"


def test_island_print_array(tmp_path: Path) -> None:
    """print(arr) of a float array matches CPython byte for byte."""
    _both_worlds(
        tmp_path,
        """import numpy as np

def main() -> None:
    a = np.array([1.5, -2.25, 3.0, 4.125])
    print(a)

if __name__ == "__main__":
    main()
""",
    )


def test_island_str_of_array(tmp_path: Path) -> None:
    """str(arr) is the native str - it concatenates and prints."""
    _both_worlds(
        tmp_path,
        """import numpy as np

def main() -> None:
    a = np.array([1.5, -2.25, 3.0, 4.125])
    print(str(a))
    s = str(a) + " done"
    print(s)

if __name__ == "__main__":
    main()
""",
    )


def test_island_print_dtypes_and_kwargs(tmp_path: Path) -> None:
    """int and bool arrays print exactly, with sep/end riding along."""
    _both_worlds(
        tmp_path,
        """import numpy as np

def main() -> None:
    b = np.array([1, 2, 3])
    print(b, b, sep="|", end="!\\n")
    c = np.array([True, False])
    print(c)
    print(str(b))

if __name__ == "__main__":
    main()
""",
    )


def test_island_str_of_result_handle(tmp_path: Path) -> None:
    """str() of a handle that never touches a variable: the conversion
    applies to any island-typed value, not only named arrays."""
    _both_worlds(
        tmp_path,
        """import numpy as np

def main() -> None:
    print(str(np.array([2.5, -1.0])))

if __name__ == "__main__":
    main()
""",
    )
