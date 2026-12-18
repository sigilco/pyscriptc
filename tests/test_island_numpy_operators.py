"""Regression tests for numpy idioms on island handles (issue #93).

Operators, comparisons, indexing, slicing and attribute reads on island
objects lower as invocations of the operator/builtins modules island-side,
reproducing CPython's abstract-object protocol exactly - the reflected
dispatch and ndarray elementwise semantics included. Nested lists marshal
recursively in both directions, so 2-D construction and 2-D tolist answers
cross the boundary. All tests skip when numpy is not importable on the host.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    subprocess.run([sys.executable, "-c", "import numpy"], capture_output=True).returncode != 0,
    reason="numpy is not importable on the host interpreter",
)


def _run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", *args],
        cwd=cwd or ROOT,
        capture_output=True,
        text=True,
        timeout=240,
    )


def _island_env() -> dict[str, str]:
    """The embedded interpreter wires sys.path from PYTHONPATH (and the
    venv detection), so the binary sees numpy exactly where the host
    interpreter does."""
    import os
    import site

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(site.getsitepackages())
    return env


def _both_worlds(tmp_path: Path, source: str, name: str = "app") -> None:
    src = tmp_path / f"{name}.py"
    src.write_text(source, encoding="utf-8")
    binary = tmp_path / f"{name}_bin"
    comp = _run_cli("compile", str(src), "--emit", "bin", "--allow-host-libpython", "-o", str(binary), cwd=tmp_path)
    assert comp.returncode == 0, comp.stderr

    native = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path, env=_island_env())
    cpython = subprocess.run([sys.executable, str(src)], capture_output=True, text=True, timeout=60, cwd=tmp_path)

    assert native.returncode == 0, native.stderr
    assert cpython.returncode == 0, cpython.stderr
    assert native.stdout == cpython.stdout


def test_island_numpy_elementwise_operators(tmp_path: Path) -> None:
    """a + b, a * b chained into np.sum, scalar-array mixing, unary negation."""
    _both_worlds(
        tmp_path,
        """import numpy as np

def main() -> None:
    a = np.array([1.0, 2.0, 3.0])
    b = np.array([4.0, 5.0, 6.0])
    c = a + b
    out: list[float] = c.tolist()
    print(out)
    s: float = np.sum(a * b)
    print(s)
    scaled = a * 2.0
    so: list[float] = scaled.tolist()
    print(so)
    neg = -a
    no: list[float] = neg.tolist()
    print(no)

if __name__ == "__main__":
    main()
""",
    )


def test_island_numpy_matmul_and_comparison(tmp_path: Path) -> None:
    """The matmul spelling and elementwise comparisons answer the mask array."""
    _both_worlds(
        tmp_path,
        """import numpy as np

def main() -> None:
    a = np.array([1.0, 2.0, 3.0])
    b = np.array([4.0, 5.0, 6.0])
    m = a @ b
    mm: float = float(m)
    print(mm)
    mask = a > 1.5
    mo: list[bool] = mask.tolist()
    print(mo)

if __name__ == "__main__":
    main()
""",
    )


def test_island_numpy_indexing_and_slicing(tmp_path: Path) -> None:
    """Integer indexing, open and stepped slices, item and slice writes."""
    _both_worlds(
        tmp_path,
        """import numpy as np

def main() -> None:
    a = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    first: float = a[0]
    print(first)
    s = a[1:3]
    so: list[float] = s.tolist()
    print(so)
    t = a[::2]
    to: list[float] = t.tolist()
    print(to)
    u = a[2:]
    uo: list[float] = u.tolist()
    print(uo)
    a[0] = 9.0
    fo: list[float] = a.tolist()
    print(fo)
    a[1:3] = 0.0
    ao: list[float] = a.tolist()
    print(ao)

if __name__ == "__main__":
    main()
""",
    )


def test_island_numpy_shape_attribute(tmp_path: Path) -> None:
    """Attribute reads chain as island handles: shape subscripts back out."""
    _both_worlds(
        tmp_path,
        """import numpy as np

def main() -> None:
    a = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    sh = a.shape
    n: int = sh[0]
    print(n)

if __name__ == "__main__":
    main()
""",
    )


def test_island_numpy_nested_construction(tmp_path: Path) -> None:
    """2-D construction, 2-D tolist, chained element indexing, elementwise on 2-D."""
    _both_worlds(
        tmp_path,
        """import numpy as np

def main() -> None:
    m = np.array([[1.0, 2.0], [3.0, 4.0]])
    out: list[list[float]] = m.tolist()
    print(out)
    sh = m.shape
    rows: int = sh[0]
    cols: int = sh[1]
    print(rows)
    print(cols)
    cell: float = m[0][1]
    print(cell)
    total: float = np.sum(m)
    print(total)
    sq = m * m
    so: list[list[float]] = sq.tolist()
    print(so)

if __name__ == "__main__":
    main()
""",
    )


def test_island_numpy_mask_indexing(tmp_path: Path) -> None:
    """A boolean mask (itself an island array) indexes its array."""
    _both_worlds(
        tmp_path,
        """import numpy as np

def main() -> None:
    a = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    mask = a > 2.5
    picked = a[mask]
    out: list[float] = picked.tolist()
    print(out)

if __name__ == "__main__":
    main()
""",
    )
