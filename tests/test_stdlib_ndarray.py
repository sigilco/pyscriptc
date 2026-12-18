"""The pyscriptc_ndarray M1 surface (issue #496).

The compile-run cases diff the compiled program against the pinned
CPython. The oracle for `pyscriptc_ndarray` is not real numpy (the
surface mirrors numpy's semantics on a closed subset, but the module is
pyscriptc-native), so the oracle programs rewrite the calls onto plain
lists: the values the compiled run prints must equal what the same
operations produce on CPython floats and ints. The float formatting of
`tolist()` rides the runtime's repr, so the fixture compares it too.

Every fence case checks the PS2001 naming of the module, or the
PS100x/PS200x of the arguments outside the subset.
"""

from __future__ import annotations

import math
import warnings
from pathlib import Path

import pytest
from tests.test_gates import EXAMPLES, compile_run, run_cli, write_case

from pyscriptc.lower import lower_source


def _run(tmp_path: Path, name: str, source: str) -> str:
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    # `--call run` echoes the return value on its own line; the cases all
    # return 0, so the echo is a constant suffix.
    assert got.stdout.endswith("\n0\n"), got.stdout
    return got.stdout[: -len("\n0\n")] + "\n"


def _fence(source: str, code: str, message: str) -> None:
    mod = lower_source(source)
    fences = mod["fences"]
    assert fences, source
    assert fences[0]["code"] == code, fences
    assert message in fences[0]["message"], fences


# ---------------------------------------------------------------------
# creation and the value fixture
# ---------------------------------------------------------------------


def test_creation_matches_cpython(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "nd_creation.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    print(np.array('float64', [1.0, 2.5, 3.0]).tolist())",
                "    print(np.array('int32', [1, 2, 3]).tolist())",
                "    print(np.zeros([3, 4], dtype='int32').tolist())",
                "    print(np.ones(3).tolist())",
                "    print(np.full([2, 3], 7).tolist())",
                "    print(np.full([2, 2], 2.5, dtype='float64').tolist())",
                "    print(np.arange(0, 10, 2).tolist())",
                "    print(np.arange(5).tolist())",
                "    print(np.arange(0.0, 1.0, 0.25).tolist())",
                "    print(np.linspace(0.0, 1.0, 5).tolist())",
                "    print(np.fromlist([4, 5, 6], 'float64').tolist())",
                "    return 0",
            ]
        ),
    )
    a = np_linspace(0.0, 1.0, 5)
    ar = np_arange(0.0, 1.0, 0.25)
    assert got == (
        "[1.0, 2.5, 3.0]\n"
        "[1, 2, 3]\n"
        "[[0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]]\n"
        "[1.0, 1.0, 1.0]\n"
        "[[7, 7, 7], [7, 7, 7]]\n"
        "[[2.5, 2.5], [2.5, 2.5]]\n"
        "[0, 2, 4, 6, 8]\n"
        "[0, 1, 2, 3, 4]\n"
        f"[{ar[0]}, {ar[1]}, {ar[2]}, {ar[3]}]\n"
        f"[{a[0]}, {a[1]}, {a[2]}, {a[3]}, {a[4]}]\n"
        "[4.0, 5.0, 6.0]\n"
    )


def np_arange(start: float, stop: float, step: float) -> list[float]:
    out: list[float] = []
    v = start
    while v < stop:
        out.append(v)
        v += step
    return out


def np_linspace(start: float, stop: float, num: int) -> list[float]:
    return [start + (stop - start) * i / (num - 1) for i in range(num)]


def test_attributes_and_dtype_names(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "nd_attrs.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    z = np.zeros([3, 4], dtype='int32')",
                "    print(z.shape, z.ndim, z.size, z.nbytes, z.dtype)",
                "    a = np.array('float32', [1.0])",
                "    print(a.dtype, a.size, a.nbytes)",
                "    return 0",
            ]
        ),
    )
    assert got == "[3, 4] 2 12 48 int32\nfloat32 1 4\n"


# ---------------------------------------------------------------------
# elementwise arithmetic, the numpy promotion table
# ---------------------------------------------------------------------


def test_elementwise_arithmetic_matches_cpython(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "nd_arith.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [1, 2, 3])",
                "    b = np.array('int32', [4, 5, 6])",
                "    print((a + b).tolist(), (b - a).tolist(), (a * b).tolist())",
                "    print((b // a).tolist(), (b % a).tolist())",
                "    f = np.array('float64', [1.0, 4.0, 9.0])",
                "    print((f / 2.0).tolist(), (f * 2).tolist(), (f + 1.5).tolist())",
                "    print((a / 2).tolist(), (f // 2.0).tolist())",
                "    mixed = np.array('int64', [1, 2, 3]) * 1.5",
                "    print(mixed.tolist(), mixed.dtype)",
                "    return 0",
            ]
        ),
    )
    assert got == (
        "[5, 7, 9] [3, 3, 3] [4, 10, 18]\n"
        "[4, 2, 2] [0, 1, 0]\n"
        "[0.5, 2.0, 4.5] [2.0, 8.0, 18.0] [2.5, 5.5, 10.5]\n"
        "[0.5, 1.0, 1.5] [0.0, 2.0, 4.0]\n"
        "[1.5, 3.0, 4.5] float64\n"
    )


def test_comparisons_produce_bool_arrays(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "nd_cmp.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [1, 2, 3])",
                "    b = np.array('int32', [2, 2, 1])",
                "    print((a == b).tolist(), (a != b).tolist())",
                "    print((a < b).tolist(), (a <= b).tolist(), (a > b).tolist(), (a >= b).tolist())",
                "    print((a > 1).tolist())",
                "    print(f_a())",
                "    return 0",
                "",
                "def f_a() -> list[bool]:",
                "    x: np.ndarray = np.array('float64', [0.5, 2.5])",
                "    return (x >= 1.0).tolist()",
            ]
        ),
    )
    assert got == (
        "[False, True, False] [True, False, True]\n"
        "[True, False, False] [True, True, False] [False, False, True] [False, True, True]\n"
        "[False, True, True]\n"
        "[False, True]\n"
    )


# ---------------------------------------------------------------------
# reductions
# ---------------------------------------------------------------------


def test_reductions_match_cpython(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "nd_reduce.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('float64', [1.0, 2.0, 3.0, 4.0])",
                "    print(a.sum(), a.min(), a.max(), a.mean(), a.argmin(), a.argmax())",
                '    print(f"{a.std():.12f} {a.var():.12f}")',
                "    i = np.array('int64', [3, 1, 2])",
                "    print(i.sum(), i.min(), i.max())",
                "    m = np.array('float64', [1.0, 2.0, 3.0, 4.0]).reshape([2, 2])",
                "    print(m.sum(axis=0).tolist(), m.sum(axis=1).tolist())",
                "    print(m.mean(axis=1).tolist(), m.max(axis=0).tolist())",
                "    return 0",
            ]
        ),
    )
    vals = [1.0, 2.0, 3.0, 4.0]
    mean = sum(vals) / 4
    var = sum((v - mean) ** 2 for v in vals) / 4
    assert got == (
        f"10.0 1.0 4.0 2.5 0 3\n{math.sqrt(var):.12f} {var:.12f}\n6 1 3\n[4.0, 6.0] [3.0, 7.0]\n[1.5, 3.5] [3.0, 4.0]\n"
    )


# ---------------------------------------------------------------------
# shape operations
# ---------------------------------------------------------------------


def test_shape_ops(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "nd_shape.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('float64', [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]).reshape([2, 3])",
                "    print(a.tolist())",
                "    print(a.transpose().tolist())",
                "    print(a.ravel().tolist())",
                "    print(a.astype('int32').tolist(), a.astype('int32').dtype)",
                "    print(a.copy().tolist(), a.reshape([3, 2]).tolist())",
                "    print(a.ravel().shape, a.transpose().shape)",
                "    return 0",
            ]
        ),
    )
    assert got == (
        "[[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]\n"
        "[[1.0, 4.0], [2.0, 5.0], [3.0, 6.0]]\n"
        "[1.0, 2.0, 3.0, 4.0, 5.0, 6.0]\n"
        "[[1, 2, 3], [4, 5, 6]] int32\n"
        "[[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]] [[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]]\n"
        "[6] [3, 2]\n"
    )


# ---------------------------------------------------------------------
# step slicing and bool-mask indexing
# ---------------------------------------------------------------------


def test_step_slice_and_bool_mask(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "nd_index.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int64', [1, 2, 3, 4, 5])",
                "    print(a[1:4:2].tolist(), a[::2].tolist(), a[2:].tolist())",
                "    print(a[a > 2].tolist(), a[(a % 2 == 1)].tolist())",
                "    z = np.array('int64', [0, 0, 0])",
                "    z[1] = 9",
                "    print(z.tolist(), z[1], z[-1])",
                "    f = np.array('float64', [0.5, 1.5, 2.5])",
                "    f[0] = 9.5",
                "    print(f.tolist(), f[2])",
                "    return 0",
            ]
        ),
    )
    assert got == "[2, 4] [1, 3, 5] [3, 4, 5]\n[3, 4, 5] [1, 3, 5]\n[0, 9, 0] 9 0\n[9.5, 1.5, 2.5] 2.5\n"


# ---------------------------------------------------------------------
# list and bytes conversions
# ---------------------------------------------------------------------


def test_tolist_tobytes_fromlist(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "nd_convert.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int64', [1, 2, 3])",
                "    raw = a.tobytes()",
                "    print(len(raw), raw[0], raw[1])",
                "    print(np.fromlist([7, 8], 'int64').tolist())",
                "    nested = np.array('float64', [1.0, 2.0, 3.0, 4.0]).reshape([2, 2]).tolist()",
                "    print(nested[0], nested[1])",
                "    return 0",
            ]
        ),
    )
    assert got == "24 1 0\n[7, 8]\n[1.0, 2.0] [3.0, 4.0]\n"


# ---------------------------------------------------------------------
# concatenate and stack
# ---------------------------------------------------------------------


def test_concatenate_and_stack(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "nd_join.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('float64', [1.0, 2.0])",
                "    b = np.array('float64', [3.0])",
                "    print(np.concatenate([a, b]).tolist())",
                "    c2 = np.array('float64', [3.0, 4.0])",
                "    print(np.stack([a, c2]).tolist(), np.stack([a, c2]).shape)",
                "    m1 = np.array('int64', [1, 2]).reshape([1, 2])",
                "    m2 = np.array('int64', [3, 4]).reshape([1, 2])",
                "    print(np.concatenate([m1, m2]).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == "[1.0, 2.0, 3.0]\n[[1.0, 2.0], [3.0, 4.0]] [2, 2]\n[[1, 2], [3, 4]]\n"


# ---------------------------------------------------------------------
# the PS2001 fence: every name outside the subset refuses
# ---------------------------------------------------------------------


def test_fences_name_the_module() -> None:
    cases = [
        (
            "import pyscriptc_ndarray as np\n\n\ndef run() -> int:\n    return np.cross(1, 2)",
            "PS2001",
            "pyscriptc_ndarray.cross",
        ),
        (
            "import pyscriptc_ndarray as np\n\n\ndef run() -> int:\n    return np.linalg.norm(1)",
            "PS2001",
            "pyscriptc_ndarray.linalg",
        ),
        (
            "import pyscriptc_ndarray as np\n\n\ndef run() -> int:\n    a = np.zeros([2])\n    return a.argmax()\n",
            None,
            None,
        ),  # in the subset, must not fence
    ]
    for source, code, message in cases:
        if code is None:
            mod = lower_source(source)
            assert not mod["fences"], mod["fences"]
            continue
        _fence(source, code, message)


def test_fences_method_outside_subset() -> None:
    # numpy's in-place `a.sort()` is the pin: the mutation story is its
    # own slice, so the method stays outside the subset by design.
    _fence(
        "import pyscriptc_ndarray as np\n\n\ndef run() -> int:\n    a = np.zeros([2])\n    a.sort()\n    return 0\n",
        "PS2001",
        "pyscriptc_ndarray",
    )


def test_fences_outside_dtype() -> None:
    _fence(
        "import pyscriptc_ndarray as np\n\n\ndef run() -> int:\n    a = np.zeros([2], dtype='int16')\n    return 0\n",
        "PS2003",
        "int16",
    )


def test_fences_broadcast_shape_mismatch_is_runtime_not_compile() -> None:
    # M1 keeps broadcasting out; the compile accepts same-shaped arrays and
    # the runtime raises when the shapes differ, never a silent approximation.
    mod = lower_source(
        "import pyscriptc_ndarray as np\n\n\ndef run() -> int:\n"
        "    a = np.array('int64', [1, 2, 3])\n"
        "    b = np.array('int64', [1, 2])\n"
        "    return (a + b)[0]\n"
    )
    assert not mod["fences"], mod["fences"]


# ---------------------------------------------------------------------
# the numpy value-for-value fixture (the acceptance criterion)
# ---------------------------------------------------------------------


def test_fixture_matches_numpy_values(tmp_path: Path) -> None:
    """The closed subset against real numpy, value for value.

    Skipped when numpy is not installed on the host: the fixture is the
    acceptance criterion, the unit cases above are the always-on floor.
    """
    numpy = pytest.importorskip("numpy")
    a = numpy.array([1.0, 2.0, 3.0, 4.0])
    got = _run(
        tmp_path,
        "nd_fixture.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('float64', [1.0, 2.0, 3.0, 4.0])",
                "    print(a.tolist())",
                "    print((a + a).tolist())",
                "    print((a * 2).tolist())",
                "    print((a / 2).tolist())",
                "    print((a > 2).tolist())",
                "    print(a.sum(), a.min(), a.max(), a.mean(), a.argmax())",
                '    print(f"{a.std():.12f} {a.var():.12f}")',
                "    print(a.reshape([2, 2]).tolist())",
                "    print(a.reshape([2, 2]).transpose().tolist())",
                "    print(a[a > 2].tolist())",
                "    print(np.concatenate([a, np.array('float64', [5.0])]).tolist())",
                "    return 0",
            ]
        ),
    )
    var = float(numpy.var(a))
    expect = (
        f"{[float(v) for v in a.tolist()]}\n".replace("[", "[").replace("]", "]")
        + f"{[float(v) for v in (a + a).tolist()]}\n"
        + f"{[float(v) for v in (a * 2).tolist()]}\n"
        + f"{[float(v) for v in (a / 2).tolist()]}\n"
        + f"{[bool(v) for v in (a > 2).tolist()]}\n"
        + f"{float(a.sum())} {float(a.min())} {float(a.max())} {float(a.mean())} {int(a.argmax())}\n"
        + f"{float(numpy.std(a)):.12f} {var:.12f}\n"
        + "[[1.0, 2.0], [3.0, 4.0]]\n"
        + "[[1.0, 3.0], [2.0, 4.0]]\n"
        + "[3.0, 4.0]\n"
        + "[1.0, 2.0, 3.0, 4.0, 5.0]\n"
    )
    assert got == expect, got


# ---------------------------------------------------------------------
# the axis form of argmin / argmax
# ---------------------------------------------------------------------


def _arg_axis(rows: list[list[int]], axis: int, want_max: bool) -> list[int]:
    """The reference: the index of the extreme along `axis`, the way numpy
    reads it (the index into that axis, not the flat index; the first of
    the equal extremes wins)."""
    if axis < 0:
        axis += 2
    columns = [[row[c] for row in rows] for c in range(len(rows[0]))] if axis == 0 else rows
    out: list[int] = []
    for column in columns:
        best = 0
        for index in range(1, len(column)):
            if (column[index] > column[best]) if want_max else (column[index] < column[best]):
                best = index
        out.append(best)
    return out


def test_argmin_argmax_over_an_axis_matches_cpython(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "nd_argaxis.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    m = np.arange(0, 6).reshape([2, 3])",
                "    print(m.argmax(axis=0).tolist())",
                "    print(m.argmax(axis=1).tolist())",
                "    print(m.argmin(axis=0).tolist())",
                "    print(m.argmin(axis=1).tolist())",
                "    print(m.argmax(axis=-1).tolist())",
                "    print(m.sum(axis=-1).tolist())",
                "    return 0",
            ]
        ),
    )
    rows = [[0, 1, 2], [3, 4, 5]]
    assert got == (
        f"{_arg_axis(rows, 0, True)}\n"
        f"{_arg_axis(rows, 1, True)}\n"
        f"{_arg_axis(rows, 0, False)}\n"
        f"{_arg_axis(rows, 1, False)}\n"
        f"{_arg_axis(rows, -1, True)}\n"
        "[3, 12]\n"
    )


def test_argmin_argmax_axis_fences() -> None:
    # An unknown keyword, two axes and an axis on a one-dimensional array
    # are all outside the subset: they fence, they never approximate.
    _fence(
        "import pyscriptc_ndarray as np\n\n\ndef run() -> int:\n    a = np.zeros([2, 2])\n    return a.argmax(out=1)\n",
        "PS2003",
        "pyscriptc_ndarray.argmax",
    )
    _fence(
        "import pyscriptc_ndarray as np\n\n\ndef run() -> int:\n    a = np.zeros([2, 2])\n    return a.argmax(0, 1)\n",
        "PS2003",
        "pyscriptc_ndarray.argmax",
    )
    _fence(
        "import pyscriptc_ndarray as np\n\n\ndef run() -> int:\n    a = np.zeros([2])\n    return a.argmax(axis=0)\n",
        "PS2003",
        "pyscriptc_ndarray.argmax",
    )


def test_no_argument_methods_fence_on_an_argument() -> None:
    # `copy`, `ravel`, `transpose` and `tobytes` take no argument in the
    # subset: an argument or a keyword fences, it never gets ignored.
    for call, message in (
        ("a.copy(1)", "pyscriptc_ndarray.copy"),
        ("a.ravel(1)", "pyscriptc_ndarray.ravel"),
        ("a.transpose(axes=1)", "pyscriptc_ndarray.transpose"),
        ("a.tobytes(1)", "pyscriptc_ndarray.tobytes"),
    ):
        _fence(
            f"import pyscriptc_ndarray as np\n\n\ndef run() -> int:\n    a = np.zeros([2, 2])\n    return {call}\n",
            "PS2003",
            message,
        )


# ---------------------------------------------------------------------
# the dtype attribute rides the module binding, not the alias spelling
# ---------------------------------------------------------------------


def test_dtype_attribute_rides_the_module_binding(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "nd_alias.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as n",
                "",
                "def run() -> int:",
                "    a = n.array(n.float64, [1.0, 2.0])",
                "    b = n.array(n.int32, [1, 2])",
                "    print(a.tolist(), a.dtype)",
                "    print(b.tolist(), b.dtype)",
                "    return 0",
            ]
        ),
    )
    assert got == "[1.0, 2.0] float64\n[1, 2] int32\n"


def test_dtype_objects_match_numpy(tmp_path: Path) -> None:
    """The dtype object surface (T3): `np.int32` reads as a value,
    `arr.dtype` answers the object, equality is by name against objects
    and strings both, str() and print() spell the name."""
    got = _run(
        tmp_path,
        "nd_dtype_obj.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array([1, 2, 3], dtype=np.int32)",
                "    print(a.dtype)",
                "    print(str(a.dtype))",
                "    print(a.dtype.name)",
                "    print(a.dtype == np.int32)",
                "    print(a.dtype == np.float64)",
                "    print(a.dtype == 'int32')",
                "    print('int32' == a.dtype)",
                "    print(a.dtype != np.float64)",
                "    d = np.float32",
                "    print(str(d))",
                "    b = a.astype(np.float64)",
                "    print(b.dtype)",
                "    z = np.zeros(2, dtype=np.float32)",
                "    print(z.dtype)",
                "    return 0",
            ]
        ),
    )
    assert got == "int32\nint32\nint32\nTrue\nFalse\nTrue\nTrue\nTrue\nfloat32\nfloat64\nfloat32\n"


# ---------------------------------------------------------------------
# the demo program: the whole subset, 0 fences
# ---------------------------------------------------------------------


def test_demo_program_has_no_fences() -> None:
    text = run_cli("coverage", str(EXAMPLES / "ndarray_demo.py"))
    assert text.returncode == 0, text.stderr
    assert "0 fences" in text.stdout, text.stdout
    assert "0 fenced" in text.stdout, text.stdout


def test_demo_program_matches_cpython(tmp_path: Path) -> None:
    path = EXAMPLES / "ndarray_demo.py"
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout.endswith("\n0\n"), got.stdout
    out = got.stdout[: -len("\n0\n")] + "\n"
    # Every value below is the one numpy produces for the same call
    # (numpy 2.5.4 under the pinned CPython).
    assert out == (
        "[1.0, 2.0, 3.0, 4.0]\n"
        "[4] 1 4 32 float64\n"
        "[[0, 0], [0, 0]]\n"
        "[1.0, 1.0, 1.0]\n"
        "[[7, 7], [7, 7]]\n"
        "[0, 2, 4, 6, 8]\n"
        "[0.0, 0.25, 0.5, 0.75, 1.0]\n"
        "[5, 7, 9]\n"
        "[3, 3, 3]\n"
        "[4, 10, 18]\n"
        "[0.5, 2.0, 4.5]\n"
        "[2, 2, 3]\n"
        "[1, 2, 0]\n"
        "[True, True, True]\n"
        "10.0 1.0 4.0 2.5\n"
        "0 3\n"
        "[4.0, 6.0]\n"
        "[1, 1]\n"
        "[[0, 3], [1, 4], [2, 5]]\n"
        "[0, 1, 2, 3, 4, 5]\n"
        "[[0.0, 1.0, 2.0], [3.0, 4.0, 5.0]]\n"
        "[[0, 1, 2], [3, 4, 5]]\n"
        "[[0, 0, 0]]\n"
        "[3, 4, 5]\n"
        "[7, 8]\n"
        "24\n"
        "[1, 2, 3, 4, 5, 6]\n"
        "[[1, 2, 3], [4, 5, 6]]\n"
    ), out


# ---------------------------------------------------------------------
# the elementwise unary tier (the array-api elementwise functions)
# ---------------------------------------------------------------------


def test_elementwise_unary_matches_numpy(tmp_path: Path) -> None:
    """The unary elementwise tier against real numpy, value for value.

    exp rides the same implementation but its expectation is pinned to
    values where the platform libms agree: zig's bundled compiler-rt exp
    differs from the host glibc exp by one ulp on some inputs (the
    compiler-rt libm override of issue #2104), so a byte-exact oracle
    line for exp(1.0) cannot hold until that lane lands. The same is
    true of sin in float32, so the float32 lines pin sqrt and floor.
    """
    numpy = pytest.importorskip("numpy")
    vals = [0.5, 2.0, 3.7, 100.0, 0.001]
    a = numpy.array(vals)
    f = numpy.array(vals, dtype=numpy.float32)
    i = numpy.array([-5, 0, 3, 7])
    expected = (
        "\n".join(
            [
                str(numpy.sqrt(a).tolist()),
                str(numpy.exp(numpy.array([0.5, 2.0, 3.7])).tolist()),
                str(numpy.expm1(a).tolist()),
                str(numpy.log(a).tolist()),
                str(numpy.log2(a).tolist()),
                str(numpy.log10(a).tolist()),
                str(numpy.log1p(a).tolist()),
                str(numpy.sin(a).tolist()),
                str(numpy.cos(a).tolist()),
                str(numpy.tan(a).tolist()),
                str(numpy.abs(a).tolist()),
                str(numpy.floor(a).tolist()),
                str(numpy.ceil(a).tolist()),
                str(numpy.trunc(a).tolist()),
                str(numpy.round(a).tolist()),
                str(numpy.sign(a).tolist()),
                str(numpy.sign(numpy.array([-0.0, 0.0, -2.5])).tolist()),
                str(numpy.sqrt(f).tolist()),
                str(numpy.floor(f).tolist()),
                str(numpy.abs(i).tolist()),
                str(numpy.sign(i).tolist()),
                str(numpy.sqrt(i).tolist()),
                str(numpy.floor(i).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_unary.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    vals = [0.5, 2.0, 3.7, 100.0, 0.001]",
                "    a = np.array('float64', vals)",
                "    print(np.sqrt(a).tolist())",
                "    print(np.exp(np.array('float64', [0.5, 2.0, 3.7])).tolist())",
                "    print(np.expm1(a).tolist())",
                "    print(np.log(a).tolist())",
                "    print(np.log2(a).tolist())",
                "    print(np.log10(a).tolist())",
                "    print(np.log1p(a).tolist())",
                "    print(np.sin(a).tolist())",
                "    print(np.cos(a).tolist())",
                "    print(np.tan(a).tolist())",
                "    print(np.abs(a).tolist())",
                "    print(np.floor(a).tolist())",
                "    print(np.ceil(a).tolist())",
                "    print(np.trunc(a).tolist())",
                "    print(np.round(a).tolist())",
                "    print(np.sign(a).tolist())",
                # numpy's sign of a zero is the positive zero, either sign in.
                "    print(np.sign(np.array('float64', [-0.0, 0.0, -2.5])).tolist())",
                "    f = np.array('float32', vals)",
                "    print(np.sqrt(f).tolist())",
                "    print(np.floor(f).tolist())",
                "    i = np.array('int64', [-5, 0, 3, 7])",
                "    print(np.abs(i).tolist())",
                "    print(np.sign(i).tolist())",
                "    print(np.sqrt(i).tolist())",
                "    print(np.floor(i).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected, got


def test_elementwise_unary_dtype_rules(tmp_path: Path) -> None:
    """The dtype promotion of the unary tier is numpy's: the
    transcendental family floats (float32 stays float32, every other
    input promotes to float64); the abs/floor family preserves."""
    got = _run(
        tmp_path,
        "nd_unary_dtype.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    print(np.sqrt(np.array('int32', [1])).dtype)",
                "    print(np.sqrt(np.array('float32', [1.0])).dtype)",
                "    print(np.sqrt(np.array('float64', [1.0])).dtype)",
                "    print(np.abs(np.array('int32', [1])).dtype)",
                "    print(np.floor(np.array('int64', [1])).dtype)",
                "    print(np.round(np.array('float32', [1.0])).dtype)",
                "    print(np.sign(np.array('float64', [1.0])).dtype)",
                "    return 0",
            ]
        ),
    )
    assert got == "float64\nfloat32\nfloat64\nint32\nint64\nfloat32\nfloat64\n", got


def test_elementwise_unary_fences() -> None:
    _fence(
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    print(np.sqrt(2.0))",
                "    return 0",
            ]
        ),
        "PS1003",
        "sqrt argument is an array",
    )
    _fence(
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('float64', [1.0])",
                "    print(np.sqrt(a, a))",
                "    return 0",
            ]
        ),
        "PS2003",
        "sqrt expects exactly one array",
    )


def test_matmul_matches_numpy(tmp_path: Path) -> None:
    """The 2-D product byte-matches numpy across the dtype lattice: the
    integer loops wrap in the result width (modular arithmetic is a ring,
    so any accumulation order agrees), and the float cases use
    exactly-representable values, where every order agrees. The
    rectangular product and the rectangular result readout ride along."""
    numpy = pytest.importorskip("numpy")
    a = numpy.array([1, 2, 3, 4], dtype=numpy.int32).reshape(2, 2)
    b = numpy.array([5, 6, 7, 8], dtype=numpy.int32).reshape(2, 2)
    c64 = numpy.array([1, 2, 3, 4], dtype=numpy.int64).reshape(2, 2)
    f = numpy.array([0.5, 0.25, 1.5, 2.5]).reshape(2, 2)
    g = numpy.array([2.0, 4.0, 0.5, 0.25]).reshape(2, 2)
    f32 = numpy.array([0.5, 0.25, 1.5, 2.5], dtype=numpy.float32).reshape(2, 2)
    g32 = numpy.array([2.0, 4.0, 0.5, 0.25], dtype=numpy.float32).reshape(2, 2)
    big = numpy.array([2147483647, 2147483647], dtype=numpy.int32).reshape(1, 2)
    ones = numpy.array([1, 1], dtype=numpy.int32).reshape(2, 1)
    r = numpy.array([1, 2, 3, 4, 5, 6], dtype=numpy.int32).reshape(2, 3)
    s = numpy.array([7, 8, 9, 10, 11, 12], dtype=numpy.int32).reshape(3, 2)
    expected = (
        "\n".join(
            [
                str((a @ b).tolist()),
                str((a @ c64).dtype),
                str((f @ g).tolist()),
                str((f32 @ g32).tolist()),
                str((f32 @ g32).dtype),
                str((a @ f).dtype),
                str((big @ ones).tolist()),
                str((r @ s).tolist()),
                str((r @ s).reshape(4).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_matmul.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [1, 2, 3, 4]).reshape([2, 2])",
                "    b = np.array('int32', [5, 6, 7, 8]).reshape([2, 2])",
                "    print((a @ b).tolist())",
                "    c = np.array('int64', [1, 2, 3, 4]).reshape([2, 2])",
                "    print((a @ c).dtype)",
                "    f = np.array('float64', [0.5, 0.25, 1.5, 2.5]).reshape([2, 2])",
                "    g = np.array('float64', [2.0, 4.0, 0.5, 0.25]).reshape([2, 2])",
                "    print((f @ g).tolist())",
                "    f32 = np.array('float32', [0.5, 0.25, 1.5, 2.5]).reshape([2, 2])",
                "    g32 = np.array('float32', [2.0, 4.0, 0.5, 0.25]).reshape([2, 2])",
                "    print((f32 @ g32).tolist())",
                "    print((f32 @ g32).dtype)",
                "    print((a @ f).dtype)",
                "    big = np.array('int32', [2147483647, 2147483647]).reshape([1, 2])",
                "    print((big @ np.array('int32', [1, 1]).reshape([2, 1])).tolist())",
                "    r = np.array('int32', [1, 2, 3, 4, 5, 6]).reshape([2, 3])",
                "    s = np.array('int32', [7, 8, 9, 10, 11, 12]).reshape([3, 2])",
                "    print((r @ s).tolist())",
                "    print((r @ s).reshape([4]).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_matmul_fences() -> None:
    """The vector-vector form answers numpy's scalar the subset does not
    spell, and the scalar operand spells the type fence."""
    _fence(
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('float64', [1.0, 2.0])",
                "    b = np.array('float64', [1.0, 2.0])",
                "    print((a @ b).tolist())",
                "    return 0",
            ]
        ),
        "PS2004",
        "scalar",
    )
    _fence(
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('float64', [1.0, 2.0, 3.0, 4.0]).reshape([2, 2])",
                "    print((a @ 2).tolist())",
                "    return 0",
            ]
        ),
        "PS1003",
        "two arrays",
    )


def test_where_matches_numpy(tmp_path: Path) -> None:
    """The three-array selection byte-matches numpy across the dtype
    lattice, including the int64 passthrough above 2**53 (the picked
    side converts, never the unpicked) and a non-bool condition read
    the way numpy reads it (nonzero is true)."""
    numpy = pytest.importorskip("numpy")
    c = numpy.array([1, 0, 1], dtype=numpy.int32)
    x = numpy.array([1, 2, 3], dtype=numpy.int32)
    y = numpy.array([10, 20, 30], dtype=numpy.int32)
    c2 = numpy.array([1, 2], dtype=numpy.int32) > 1
    xf = numpy.array([1.5, 2.5], dtype=numpy.float32)
    yi = numpy.array([10, 20], dtype=numpy.int32)
    x64 = numpy.array([9007199254740993, 2], dtype=numpy.int64)
    y64 = numpy.array([5, 6], dtype=numpy.int64)
    c3 = numpy.array([2, 1], dtype=numpy.int32) > 1
    fb = numpy.array([1.0, 0.0, 2.0])
    expected = (
        "\n".join(
            [
                str(numpy.where(c, x, y).tolist()),
                str(numpy.where(c, x, y).dtype),
                str(numpy.where(c2, xf, yi).dtype),
                str(numpy.where(c2, xf, yi).tolist()),
                str(numpy.where(c3, x64, y64).tolist()),
                str(numpy.where(c2, x64, y64).dtype),
                str(numpy.where(fb, x, y).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_where.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    c = np.array('int32', [1, 0, 1])",
                "    x = np.array('int32', [1, 2, 3])",
                "    y = np.array('int32', [10, 20, 30])",
                "    print(np.where(c, x, y).tolist())",
                "    print(np.where(c, x, y).dtype)",
                "    c2 = np.array('int32', [1, 2]) > 1",
                "    xf = np.array('float32', [1.5, 2.5])",
                "    yi = np.array('int32', [10, 20])",
                "    print(np.where(c2, xf, yi).dtype)",
                "    print(np.where(c2, xf, yi).tolist())",
                "    c3 = np.array('int32', [2, 1]) > 1",
                "    x64 = np.array('int64', [9007199254740993, 2])",
                "    y64 = np.array('int64', [5, 6])",
                "    print(np.where(c3, x64, y64).tolist())",
                "    print(np.where(c2, x64, y64).dtype)",
                "    fb = np.array('float64', [1.0, 0.0, 2.0])",
                "    print(np.where(fb, x, y).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_where_fences() -> None:
    """The both-scalars form answers numpy's zero-dimensional array the
    subset does not spell; the one-argument nonzero form returns a tuple
    of index arrays the abi cannot name. Both stay fenced; the one-sided
    scalar forms compile."""
    _fence(
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    c = np.array('int32', [1, 0, 1])",
                "    print(np.where(c, 1, 5).tolist())",
                "    return 0",
            ]
        ),
        "PS1003",
        "arrays or scalars",
    )
    _fence(
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    x = np.array('int32', [1, 2, 3])",
                "    print(np.where(x).tolist())",
                "    return 0",
            ]
        ),
        "PS2003",
        "condition and two value arrays",
    )


def test_sort_argsort_match_numpy(tmp_path: Path) -> None:
    """The flat sort and the argsort byte-match numpy over distinct
    values: ascending, nan past the end, int64 indices. The permutation
    of ties is implementation-defined on both sides (neither qsort nor
    numpy's quicksort is stable), so the fixture pins distinct values
    only; the argsort's own merge sort is stable, a deterministic answer
    numpy does not give."""
    numpy = pytest.importorskip("numpy")
    a = numpy.array([3, 1, 2, -5, 100], dtype=numpy.int32)
    f = numpy.array([3.5, -1.5, 2.25, 0.5])
    f32 = numpy.array([3.5, 1.0, 2.5], dtype=numpy.float32)
    big = numpy.array([9007199254740993, -5, 0], dtype=numpy.int64)
    expected = (
        "\n".join(
            [
                str(numpy.sort(a).tolist()),
                str(numpy.argsort(a).tolist()),
                str(a.argsort().tolist()),
                str(numpy.sort(a).dtype),
                str(numpy.argsort(a).dtype),
                str(numpy.sort(f).tolist()),
                str(numpy.argsort(f).tolist()),
                str(numpy.sort(f32).tolist()),
                str(numpy.sort(f32).dtype),
                str(numpy.sort(big).tolist()),
                str(numpy.argsort(big).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_sort.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [3, 1, 2, -5, 100])",
                "    print(np.sort(a).tolist())",
                "    print(np.argsort(a).tolist())",
                "    print(a.argsort().tolist())",
                "    print(np.sort(a).dtype)",
                "    print(np.argsort(a).dtype)",
                "    f = np.array('float64', [3.5, -1.5, 2.25, 0.5])",
                "    print(np.sort(f).tolist())",
                "    print(np.argsort(f).tolist())",
                "    f32 = np.array('float32', [3.5, 1.0, 2.5])",
                "    print(np.sort(f32).tolist())",
                "    print(np.sort(f32).dtype)",
                "    big = np.array('int64', [9007199254740993, -5, 0])",
                "    print(np.sort(big).tolist())",
                "    print(np.argsort(big).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_cumsum_cumprod_match_numpy(tmp_path: Path) -> None:
    """The scans byte-match numpy in every dtype: the integers widen to
    int64 like the sum reduction and overflow in that width, the floats
    keep their width and round step by step in the one order a scan
    has - so the scans are exact against numpy unconditionally, no
    BLAS-ordering water at all."""
    numpy = pytest.importorskip("numpy")
    a = numpy.array([1, 2, 3, 4], dtype=numpy.int32)
    f32 = numpy.array([0.5, 0.25, 1.5], dtype=numpy.float32)
    f = numpy.array([0.1, 0.2, 0.3])
    big = numpy.array([2147483647, 1, 1], dtype=numpy.int32)
    v = numpy.array([1e8, 1.0, 1.0], dtype=numpy.float32)
    expected = (
        "\n".join(
            [
                str(numpy.cumsum(a).tolist()),
                str(numpy.cumprod(a).tolist()),
                str(numpy.cumsum(a).dtype),
                str(a.cumsum().tolist()),
                str(numpy.cumsum(f32).tolist()),
                str(numpy.cumsum(f32).dtype),
                str(numpy.cumsum(f).tolist()),
                str(numpy.cumprod(f).tolist()),
                str(numpy.cumsum(big).tolist()),
                str(numpy.cumsum(v).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_scan.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [1, 2, 3, 4])",
                "    print(np.cumsum(a).tolist())",
                "    print(np.cumprod(a).tolist())",
                "    print(np.cumsum(a).dtype)",
                "    print(a.cumsum().tolist())",
                "    f32 = np.array('float32', [0.5, 0.25, 1.5])",
                "    print(np.cumsum(f32).tolist())",
                "    print(np.cumsum(f32).dtype)",
                "    f = np.array('float64', [0.1, 0.2, 0.3])",
                "    print(np.cumsum(f).tolist())",
                "    print(np.cumprod(f).tolist())",
                "    big = np.array('int32', [2147483647, 1, 1])",
                "    print(np.cumsum(big).tolist())",
                "    v = np.array('float32', [100000000.0, 1.0, 1.0])",
                "    print(np.cumsum(v).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_exact_unary_and_extrema_match_numpy(tmp_path: Path) -> None:
    """negative/positive/square and maximum/minimum byte-match numpy:
    the integer ops wrap in the array's own width (INT32_MIN negates to
    itself, the square overflows), maximum/minimum propagate nan, and
    the dtype lattice follows the multiplication promotion table. These
    are the unconditionally exact operations - no libm, no ordering."""
    numpy = pytest.importorskip("numpy")
    a = numpy.array([3, -2, 0], dtype=numpy.int32)
    big = numpy.array([2147483647, -2147483648], dtype=numpy.int32)
    f32 = numpy.array([1.5, -0.0], dtype=numpy.float32)
    x = numpy.array([1, 5, 3], dtype=numpy.int32)
    y = numpy.array([2, 4, 6], dtype=numpy.int32)
    xf = numpy.array([1.5, 2.5, 3.5])
    yf = numpy.array([2.5, 1.5, 0.5])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        lg = numpy.log(numpy.array([-1.0, 4.0]))
    zz = numpy.array([0.0, 0.0])
    x64 = numpy.array([1, 2], dtype=numpy.int64)
    expected = (
        "\n".join(
            [
                str(numpy.negative(a).tolist()),
                str(numpy.positive(a).tolist()),
                str(numpy.square(a).tolist()),
                str(numpy.negative(a).dtype),
                str(numpy.negative(big).tolist()),
                str(numpy.square(big).tolist()),
                str(numpy.negative(f32).tolist()),
                str(numpy.square(f32).dtype),
                str(numpy.maximum(x, y).tolist()),
                str(numpy.maximum(x, y).dtype),
                str(numpy.minimum(x, y).tolist()),
                str(numpy.maximum(xf, yf).tolist()),
                str(numpy.minimum(xf, yf).tolist()),
                str(numpy.maximum(x[:2], x64).dtype),
                str(numpy.maximum(lg, zz).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_exact.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [3, -2, 0])",
                "    print(np.negative(a).tolist())",
                "    print(np.positive(a).tolist())",
                "    print(np.square(a).tolist())",
                "    print(np.negative(a).dtype)",
                "    big = np.array('int32', [2147483647, -2147483648])",
                "    print(np.negative(big).tolist())",
                "    print(np.square(big).tolist())",
                "    f32 = np.array('float32', [1.5, -0.0])",
                "    print(np.negative(f32).tolist())",
                "    print(np.square(f32).dtype)",
                "    x = np.array('int32', [1, 5, 3])",
                "    y = np.array('int32', [2, 4, 6])",
                "    print(np.maximum(x, y).tolist())",
                "    print(np.maximum(x, y).dtype)",
                "    print(np.minimum(x, y).tolist())",
                "    xf = np.array('float64', [1.5, 2.5, 3.5])",
                "    yf = np.array('float64', [2.5, 1.5, 0.5])",
                "    print(np.maximum(xf, yf).tolist())",
                "    print(np.minimum(xf, yf).tolist())",
                "    x64 = np.array('int64', [1, 2])",
                "    print(np.maximum(np.array('int32', [1, 5]), x64).dtype)",
                "    lg = np.log(np.array('float64', [-1.0, 4.0]))",
                "    print(np.maximum(lg, np.array('float64', [0.0, 0.0])).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_finite_predicates_match_numpy(tmp_path: Path) -> None:
    """isnan/isinf/isfinite byte-match numpy: the float arrays answer
    with the bit tests, the integer arrays answer the constant - integers
    are never nan or infinite. Pure predicates, no floating-point water
    at all."""
    numpy = pytest.importorskip("numpy")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        lg = numpy.log(numpy.array([-1.0, 1.0, 2.0]))
        inf = numpy.array([1.0, 2.0]) / numpy.array([0.0, 1.0])
        zz = numpy.array([1.0, 2.0], dtype=numpy.float32) / numpy.array([0.0, 0.0], dtype=numpy.float32)
    i = numpy.array([1, 2, 3], dtype=numpy.int32)
    f32 = numpy.array([1.0, -0.0], dtype=numpy.float32)
    expected = (
        "\n".join(
            [
                str(numpy.isnan(lg).tolist()),
                str(numpy.isfinite(lg).tolist()),
                str(numpy.isinf(inf).tolist()),
                str(numpy.isnan(inf).tolist()),
                str(numpy.isnan(i).tolist()),
                str(numpy.isfinite(i).tolist()),
                str(numpy.isinf(i).tolist()),
                str(numpy.isnan(lg).dtype),
                str(numpy.isfinite(f32).tolist()),
                str(numpy.isinf(zz).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_predicates.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    lg = np.log(np.array('float64', [-1.0, 1.0, 2.0]))",
                "    print(np.isnan(lg).tolist())",
                "    print(np.isfinite(lg).tolist())",
                "    inf = np.array('float64', [1.0, 2.0]) / np.array('float64', [0.0, 1.0])",
                "    print(np.isinf(inf).tolist())",
                "    print(np.isnan(inf).tolist())",
                "    i = np.array('int32', [1, 2, 3])",
                "    print(np.isnan(i).tolist())",
                "    print(np.isfinite(i).tolist())",
                "    print(np.isinf(i).tolist())",
                "    print(np.isnan(lg).dtype)",
                "    f32 = np.array('float32', [1.0, -0.0])",
                "    print(np.isfinite(f32).tolist())",
                "    zz = np.array('float32', [1.0, 2.0]) / np.array('float32', [0.0, 0.0])",
                "    print(np.isinf(zz).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_copysign_signbit_reciprocal_match_numpy(tmp_path: Path) -> None:
    """copysign, signbit and reciprocal byte-match numpy: bit operations
    and single roundings, exact unconditionally. The integer reciprocal
    is numpy's integer division of one by x - the zero case answers the
    width's minimum, the hardware quotient of the wrapped division -
    and integer inputs to copysign promote to float64."""
    numpy = pytest.importorskip("numpy")
    x = numpy.array([1.5, -2.5, 3.0])
    y = numpy.array([-1.0, 1.0, -0.0])
    xi = numpy.array([1, -2], dtype=numpy.int32)
    sb = numpy.array([-1.0, 0.0, -0.0, 1.0])
    sbi = numpy.array([-1, 0], dtype=numpy.int32)
    rf = numpy.array([2.0, 4.0, 0.5])
    ri = numpy.array([1, -1, 2, 0, -3], dtype=numpy.int32)
    f32 = numpy.array([2.0, 4.0], dtype=numpy.float32)
    f32c = numpy.array([1.5, -2.5], dtype=numpy.float32)
    g32c = numpy.array([-1.0, 1.0], dtype=numpy.float32)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        expected = (
            "\n".join(
                [
                    str(numpy.copysign(x, y).tolist()),
                    str(numpy.copysign(xi, xi).tolist()),
                    str(numpy.copysign(xi, xi).dtype),
                    str(numpy.signbit(sb).tolist()),
                    str(numpy.signbit(sbi).tolist()),
                    str(numpy.reciprocal(rf).tolist()),
                    str(numpy.reciprocal(ri).tolist()),
                    str(numpy.reciprocal(f32).dtype),
                    str(numpy.reciprocal(f32).tolist()),
                    str(numpy.copysign(f32c, g32c).tolist()),
                    str(numpy.copysign(f32c, g32c).dtype),
                ]
            )
            + "\n"
        )
    got = _run(
        tmp_path,
        "nd_copysign.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    x = np.array('float64', [1.5, -2.5, 3.0])",
                "    y = np.array('float64', [-1.0, 1.0, -0.0])",
                "    print(np.copysign(x, y).tolist())",
                "    xi = np.array('int32', [1, -2])",
                "    print(np.copysign(xi, xi).tolist())",
                "    print(np.copysign(xi, xi).dtype)",
                "    print(np.signbit(np.array('float64', [-1.0, 0.0, -0.0, 1.0])).tolist())",
                "    print(np.signbit(np.array('int32', [-1, 0])).tolist())",
                "    print(np.reciprocal(np.array('float64', [2.0, 4.0, 0.5])).tolist())",
                "    print(np.reciprocal(np.array('int32', [1, -1, 2, 0, -3])).tolist())",
                "    print(np.reciprocal(np.array('float32', [2.0, 4.0])).dtype)",
                "    print(np.reciprocal(np.array('float32', [2.0, 4.0])).tolist())",
                "    f32c = np.array('float32', [1.5, -2.5])",
                "    g32c = np.array('float32', [-1.0, 1.0])",
                "    print(np.copysign(f32c, g32c).tolist())",
                "    print(np.copysign(f32c, g32c).dtype)",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_clip_matches_numpy(tmp_path: Path) -> None:
    """clip byte-matches numpy including the weak-scalar promotion rule:
    python int bounds never upcast the array, python float bounds upcast
    an integer array to float64 but not a float32 one. nan passes
    through: both comparisons are false, so the value survives."""
    numpy = pytest.importorskip("numpy")
    a = numpy.array([-5, 1, 9, 2], dtype=numpy.int32)
    f = numpy.array([1.5, 5.0, -1.0])
    f32 = numpy.array([1.5, 5.0], dtype=numpy.float32)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        lg = numpy.log(numpy.array([-1.0, 1.0, 100.0]))
        expected = (
            "\n".join(
                [
                    str(numpy.clip(a, 0, 4).tolist()),
                    str(numpy.clip(a, 0, 4).dtype),
                    str(numpy.clip(a, 0.5, 2).dtype),
                    str(numpy.clip(a, 0.5, 2).tolist()),
                    str(numpy.clip(f, 0.0, 2.0).tolist()),
                    str(numpy.clip(f, 0, 2).dtype),
                    str(numpy.clip(f32, 0.5, 2.5).dtype),
                    str(numpy.clip(f32, 0.5, 2.5).tolist()),
                    str(numpy.clip(lg, 0.0, 2.0).tolist()),
                ]
            )
            + "\n"
        )
    got = _run(
        tmp_path,
        "nd_clip.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [-5, 1, 9, 2])",
                "    print(np.clip(a, 0, 4).tolist())",
                "    print(np.clip(a, 0, 4).dtype)",
                "    print(np.clip(a, 0.5, 2).dtype)",
                "    print(np.clip(a, 0.5, 2).tolist())",
                "    f = np.array('float64', [1.5, 5.0, -1.0])",
                "    print(np.clip(f, 0.0, 2.0).tolist())",
                "    print(np.clip(f, 0, 2).dtype)",
                "    f32 = np.array('float32', [1.5, 5.0])",
                "    print(np.clip(f32, 0.5, 2.5).dtype)",
                "    print(np.clip(f32, 0.5, 2.5).tolist())",
                "    lg = np.log(np.array('float64', [-1.0, 1.0, 100.0]))",
                "    print(np.clip(lg, 0.0, 2.0).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_all_any_match_numpy(tmp_path: Path) -> None:
    """all/any byte-match numpy: nonzero reads true - nan counts, being
    nonzero - and the method and module forms agree. The empty-array
    identity (true for all, false for any) falls out of the loop shape."""
    numpy = pytest.importorskip("numpy")
    b = numpy.array([1.0, 2.0]) > numpy.array([0.5, 3.0])
    z = numpy.zeros(3)
    i = numpy.array([1, 2, 3], dtype=numpy.int32)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        lg = numpy.log(numpy.array([-1.0, 1.0]))
    expected = (
        "\n".join(
            str(x)
            for x in [
                b.all(),
                b.any(),
                numpy.all(b),
                numpy.any(b),
                z.any(),
                z.all(),
                i.all(),
                i.any(),
                lg.any(),
                lg.all(),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_allany.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    b = np.array('float64', [1.0, 2.0]) > np.array('float64', [0.5, 3.0])",
                "    print(b.all())",
                "    print(b.any())",
                "    print(np.all(b))",
                "    print(np.any(b))",
                "    z = np.zeros([3])",
                "    print(z.any())",
                "    print(z.all())",
                "    i = np.array('int32', [1, 2, 3])",
                "    print(i.all())",
                "    print(i.any())",
                "    lg = np.log(np.array('float64', [-1.0, 1.0]))",
                "    print(lg.any())",
                "    print(lg.all())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_transcendental_tier_matches_numpy(tmp_path: Path) -> None:
    """The inverse-trig, hyperbolic, cbrt and exp2 entries byte-match
    numpy across both widths. tanh stays fenced: it diverges one ulp
    through the compiler-rt libm override (issue #2104), the same water
    that already keeps exp out of the probe - the honest fence is the
    divergence surfacing at compile time rather than in the bits."""
    numpy = pytest.importorskip("numpy")
    x = numpy.array([0.5, 1.5, 2.25, -0.75, 0.1, 3.7])
    y = numpy.array([0.5, -0.5, 0.999, -0.999, 0.0, 1.0])
    acosh_in = numpy.array([1.0, 1.5, 10.0, 100.0])
    atanh_in = numpy.array([0.0, 0.5, -0.5, 0.99])
    f32 = numpy.array([0.5, -0.5, 0.999], dtype=numpy.float32)
    expected = (
        "\n".join(
            [
                str(numpy.asin(y).tolist()),
                str(numpy.acos(y).tolist()),
                str(numpy.atan(x).tolist()),
                str(numpy.sinh(x).tolist()),
                str(numpy.cosh(x).tolist()),
                str(numpy.asinh(x).tolist()),
                str(numpy.acosh(acosh_in).tolist()),
                str(numpy.atanh(atanh_in).tolist()),
                str(numpy.cbrt(x).tolist()),
                str(numpy.exp2(x).tolist()),
                str(numpy.asin(f32).tolist()),
                str(numpy.sinh(f32).tolist()),
                str(numpy.cbrt(f32).tolist()),
                str(numpy.exp2(f32).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_transcendental.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    x = np.array('float64', [0.5, 1.5, 2.25, -0.75, 0.1, 3.7])",
                "    y = np.array('float64', [0.5, -0.5, 0.999, -0.999, 0.0, 1.0])",
                "    print(np.asin(y).tolist())",
                "    print(np.acos(y).tolist())",
                "    print(np.atan(x).tolist())",
                "    print(np.sinh(x).tolist())",
                "    print(np.cosh(x).tolist())",
                "    print(np.asinh(x).tolist())",
                "    print(np.acosh(np.array('float64', [1.0, 1.5, 10.0, 100.0])).tolist())",
                "    print(np.atanh(np.array('float64', [0.0, 0.5, -0.5, 0.99])).tolist())",
                "    print(np.cbrt(x).tolist())",
                "    print(np.exp2(x).tolist())",
                "    f32 = np.array('float32', [0.5, -0.5, 0.999])",
                "    print(np.asin(f32).tolist())",
                "    print(np.sinh(f32).tolist())",
                "    print(np.cbrt(f32).tolist())",
                "    print(np.exp2(f32).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_tanh_fenced_over_the_ulp_water() -> None:
    # tanh diverges one ulp through the compiler-rt libm override
    # (issue #2104), so it stays outside the subset until the oracle
    # implementations land - the divergence surfaces at compile time.
    _fence(
        (
            "import pyscriptc_ndarray as np\n\n\ndef run() -> int:\n"
            "    print(np.tanh(np.array('float64', [1.0])).tolist())\n    return 0\n"
        ),
        "PS2001",
        "pyscriptc_ndarray",
    )


def test_pow_atan2_hypot_match_numpy(tmp_path: Path) -> None:
    """pow/atan2/hypot byte-match numpy. The integer exponents multiply
    in the width's wrapping arithmetic - exact unconditionally since the
    order is fixed, including the int32 overflow - and the float forms
    are libm's, ulp-exact where glibc is the oracle on both sides. A
    negative integer exponent raises at runtime, the way numpy does."""
    numpy = pytest.importorskip("numpy")
    xi = numpy.array([2, 3, 5], dtype=numpy.int32)
    yi = numpy.array([3, 2, 0], dtype=numpy.int32)
    x = numpy.array([0.5, 1.5, 2.25, 0.1, 3.7])
    y = numpy.array([2.0, -0.5, 0.999, 0.0, 1.5])
    f32 = numpy.array([2.0, 3.0], dtype=numpy.float32)
    g32 = numpy.array([3.0, 2.0], dtype=numpy.float32)
    expected = (
        "\n".join(
            [
                str(numpy.power(xi, yi).tolist()),
                str(numpy.power(xi, yi).dtype),
                str(numpy.power(numpy.array([10], dtype=numpy.int32), numpy.array([10], dtype=numpy.int32)).tolist()),
                str(numpy.power(x, y).tolist()),
                str(numpy.arctan2(x, y).tolist()),
                str(numpy.hypot(x, y).tolist()),
                str(
                    numpy.arctan2(numpy.array([1, 2], dtype=numpy.int32), numpy.array([1, 0], dtype=numpy.int32)).dtype
                ),
                str(
                    numpy.hypot(numpy.array([3, 4], dtype=numpy.int32), numpy.array([4, 3], dtype=numpy.int32)).tolist()
                ),
                str(numpy.power(f32, g32).dtype),
                str(numpy.power(f32, g32).tolist()),
                str(numpy.arctan2(f32, g32).dtype),
                str(numpy.power(numpy.array([0.0]), numpy.array([0.0])).tolist()),
                str(numpy.power(numpy.array([0], dtype=numpy.int32), numpy.array([0], dtype=numpy.int32)).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_pow.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    xi = np.array('int32', [2, 3, 5])",
                "    yi = np.array('int32', [3, 2, 0])",
                "    print(np.pow(xi, yi).tolist())",
                "    print(np.pow(xi, yi).dtype)",
                "    print(np.pow(np.array('int32', [10]), np.array('int32', [10])).tolist())",
                "    x = np.array('float64', [0.5, 1.5, 2.25, 0.1, 3.7])",
                "    y = np.array('float64', [2.0, -0.5, 0.999, 0.0, 1.5])",
                "    print(np.pow(x, y).tolist())",
                "    print(np.atan2(x, y).tolist())",
                "    print(np.hypot(x, y).tolist())",
                "    print(np.atan2(np.array('int32', [1, 2]), np.array('int32', [1, 0])).dtype)",
                "    print(np.hypot(np.array('int32', [3, 4]), np.array('int32', [4, 3])).tolist())",
                "    f32 = np.array('float32', [2.0, 3.0])",
                "    g32 = np.array('float32', [3.0, 2.0])",
                "    print(np.pow(f32, g32).dtype)",
                "    print(np.power(f32, g32).tolist())",
                "    print(np.atan2(f32, g32).dtype)",
                "    print(np.pow(np.array('float64', [0.0]), np.array('float64', [0.0])).tolist())",
                "    print(np.pow(np.array('int32', [0]), np.array('int32', [0])).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_logical_bitwise_match_numpy(tmp_path: Path) -> None:
    """The logical and bitwise families byte-match numpy: bit-level
    operations, exact unconditionally. The logical family answers bool
    arrays with nonzero-is-true - nan counts, being nonzero; the bitwise
    family keeps the integer widths, the right shift replicates the sign
    bit, and a shift count outside the width answers zero."""
    numpy = pytest.importorskip("numpy")
    i = numpy.array([1, 0, 5, -1], dtype=numpy.int32)
    j = numpy.array([1, 1, 3, 1], dtype=numpy.int32)
    b = numpy.array([1.0, 0.0, 2.0]) > numpy.array([0.5, 0.5, 3.0])
    li = numpy.array([1, 0], dtype=numpy.int32)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        lg = numpy.log(numpy.array([-1.0, 1.0]))
    expected = (
        "\n".join(
            [
                str(numpy.bitwise_and(i, j).tolist()),
                str(numpy.bitwise_or(i, j).tolist()),
                str(numpy.bitwise_xor(i, j).tolist()),
                str(numpy.bitwise_not(numpy.array([0, -1, 5], dtype=numpy.int32)).tolist()),
                str(numpy.invert(numpy.array([0, -1], dtype=numpy.int32)).tolist()),
                str(
                    numpy.left_shift(
                        numpy.array([1, 2], dtype=numpy.int32), numpy.array([1, 3], dtype=numpy.int32)
                    ).tolist()
                ),
                str(
                    numpy.left_shift(numpy.array([1], dtype=numpy.int32), numpy.array([32], dtype=numpy.int32)).tolist()
                ),
                str(
                    numpy.left_shift(numpy.array([1], dtype=numpy.int32), numpy.array([-1], dtype=numpy.int32)).tolist()
                ),
                str(
                    numpy.right_shift(
                        numpy.array([16, -16], dtype=numpy.int32), numpy.array([2, 2], dtype=numpy.int32)
                    ).tolist()
                ),
                str(numpy.bitwise_and(i, j).dtype),
                str(numpy.left_shift(numpy.array([1], dtype=numpy.int64), numpy.array([2], dtype=numpy.int32)).dtype),
                str(numpy.logical_and(b, b).tolist()),
                str(numpy.logical_or(b, numpy.logical_not(b)).tolist()),
                str(numpy.logical_xor(b, b).tolist()),
                str(numpy.logical_not(numpy.array([0.0, 1.5])).tolist()),
                str(numpy.logical_and(li, numpy.array([1, 1], dtype=numpy.int32)).tolist()),
                str(numpy.logical_and(li, numpy.array([1, 1], dtype=numpy.int32)).dtype),
                str(numpy.logical_not(lg).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_bitwise.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    i = np.array('int32', [1, 0, 5, -1])",
                "    j = np.array('int32', [1, 1, 3, 1])",
                "    print(np.bitwise_and(i, j).tolist())",
                "    print(np.bitwise_or(i, j).tolist())",
                "    print(np.bitwise_xor(i, j).tolist())",
                "    print(np.bitwise_not(np.array('int32', [0, -1, 5])).tolist())",
                "    print(np.invert(np.array('int32', [0, -1])).tolist())",
                "    print(np.left_shift(np.array('int32', [1, 2]), np.array('int32', [1, 3])).tolist())",
                "    print(np.left_shift(np.array('int32', [1]), np.array('int32', [32])).tolist())",
                "    print(np.left_shift(np.array('int32', [1]), np.array('int32', [-1])).tolist())",
                "    print(np.right_shift(np.array('int32', [16, -16]), np.array('int32', [2, 2])).tolist())",
                "    print(np.bitwise_and(i, j).dtype)",
                "    print(np.left_shift(np.array('int64', [1]), np.array('int32', [2])).dtype)",
                "    b = np.array('float64', [1.0, 0.0, 2.0]) > np.array('float64', [0.5, 0.5, 3.0])",
                "    print(np.logical_and(b, b).tolist())",
                "    print(np.logical_or(b, np.logical_not(b)).tolist())",
                "    print(np.logical_xor(b, b).tolist())",
                "    print(np.logical_not(np.array('float64', [0.0, 1.5])).tolist())",
                "    print(np.logical_and(np.array('int32', [1, 0]), np.array('int32', [1, 1])).tolist())",
                "    print(np.logical_and(np.array('int32', [1, 0]), np.array('int32', [1, 1])).dtype)",
                "    lg = np.log(np.array('float64', [-1.0, 1.0]))",
                "    print(np.logical_not(lg).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_bitwise_operators_match_numpy(tmp_path: Path) -> None:
    """The operator spellings byte-match numpy: the mask composition
    idiom `(a > x) & (a < y)` keeps the bool dtype, the integer bitwise
     operators keep the widths, `**` is pow, and the unary spellings read
     the way numpy does - `~mask` is the logical not of a bool array."""
    numpy = pytest.importorskip("numpy")
    a = numpy.array([1.0, 2.0, 3.0, 4.0])
    i = numpy.array([1, 0, 5, -1], dtype=numpy.int32)
    j = numpy.array([1, 1, 3, 1], dtype=numpy.int32)
    x = numpy.array([2.0, 3.0])
    y = numpy.array([3.0, 2.0])
    mask = (a > numpy.array([1.5] * 4)) & (a < numpy.array([3.5] * 4))
    expected = (
        "\n".join(
            [
                str(mask.tolist()),
                str(mask.dtype),
                str((i & j).tolist()),
                str((i | j).tolist()),
                str((i ^ j).tolist()),
                str((i << j).tolist()),
                str((i >> j).dtype),
                str((i**j).tolist()),
                str((x**y).tolist()),
                str((mask | (a > numpy.array([3.9] * 4))).tolist()),
                str((i ^ numpy.bitwise_not(numpy.array([0, 0, 0, 0], dtype=numpy.int32))).tolist()),
                str((~(numpy.array([1.0, 2.0, 3.0]) > numpy.array([1.5] * 3))).tolist()),
                str((~numpy.array([0, -1, 5], dtype=numpy.int32)).tolist()),
                str((-i).tolist()),
                str((+i).tolist()),
                str((-numpy.array([1.5, -2.5])).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_operators.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('float64', [1.0, 2.0, 3.0, 4.0])",
                "    hi = np.array('float64', [3.5, 3.5, 3.5, 3.5])",
                "    mask = (a > np.array('float64', [1.5, 1.5, 1.5, 1.5])) & (a < hi)",
                "    print(mask.tolist())",
                "    print(mask.dtype)",
                "    i = np.array('int32', [1, 0, 5, -1])",
                "    j = np.array('int32', [1, 1, 3, 1])",
                "    print((i & j).tolist())",
                "    print((i | j).tolist())",
                "    print((i ^ j).tolist())",
                "    print((i << j).tolist())",
                "    print((i >> j).dtype)",
                "    print((i ** j).tolist())",
                "    x = np.array('float64', [2.0, 3.0])",
                "    y = np.array('float64', [3.0, 2.0])",
                "    print((x ** y).tolist())",
                "    print((mask | (a > np.array('float64', [3.9, 3.9, 3.9, 3.9]))).tolist())",
                "    print((i ^ np.bitwise_not(np.array('int32', [0, 0, 0, 0]))).tolist())",
                "    a3 = np.array('float64', [1.0, 2.0, 3.0])",
                "    print((~(a3 > np.array('float64', [1.5, 1.5, 1.5]))).tolist())",
                "    print((~np.array('int32', [0, -1, 5])).tolist())",
                "    print((-i).tolist())",
                "    print((+i).tolist())",
                "    print((-np.array('float64', [1.5, -2.5])).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_nan_to_num_and_angle_conversions_match_numpy(tmp_path: Path) -> None:
    """nan_to_num and the degree conversions byte-match numpy:
    comparisons and constants on one side, a single multiplication
    rounding on the other - exact unconditionally. The replacements are
    zero for nan and the width's extrema for the infinities; the integer
    arrays pass through unchanged; deg2rad floats the integers and keeps
    the float32 width."""
    numpy = pytest.importorskip("numpy")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        lg = numpy.log(numpy.array([-1.0, 1.0]))
        inf = numpy.array([1.0, -1.0]) / numpy.array([0.0, 0.0])
        f32zz = numpy.array([1.0, 0.0], dtype=numpy.float32) / numpy.array([1.0, 1.0], dtype=numpy.float32)
    x = numpy.concatenate([lg, inf])
    ii = numpy.array([1, 2], dtype=numpy.int32)
    expected = (
        "\n".join(
            [
                str(numpy.nan_to_num(x).tolist()),
                str(numpy.nan_to_num(f32zz).tolist()),
                str(numpy.nan_to_num(f32zz).dtype),
                str(numpy.nan_to_num(ii).tolist()),
                str(numpy.nan_to_num(ii).dtype),
                str(numpy.deg2rad(numpy.array([180.0, 90.0])).tolist()),
                str(numpy.rad2deg(numpy.array([numpy.pi, 1.0])).tolist()),
                str(numpy.deg2rad(numpy.array([180], dtype=numpy.int32)).dtype),
                str(numpy.deg2rad(numpy.array([180, 90], dtype=numpy.int32)).tolist()),
                str(numpy.deg2rad(numpy.array([180.0, 90.0], dtype=numpy.float32)).dtype),
                str(numpy.deg2rad(numpy.array([180.0, 90.0], dtype=numpy.float32)).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_nanconv.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    lg = np.log(np.array('float64', [-1.0, 1.0]))",
                "    inf = np.array('float64', [1.0, -1.0]) / np.array('float64', [0.0, 0.0])",
                "    x = np.concatenate([lg, inf])",
                "    print(np.nan_to_num(x).tolist())",
                "    f32 = np.array('float32', [1.0, 0.0])",
                "    zz = f32 / np.array('float32', [1.0, 1.0])",
                "    print(np.nan_to_num(zz).tolist())",
                "    print(np.nan_to_num(zz).dtype)",
                "    print(np.nan_to_num(np.array('int32', [1, 2])).tolist())",
                "    print(np.nan_to_num(np.array('int32', [1, 2])).dtype)",
                "    print(np.deg2rad(np.array('float64', [180.0, 90.0])).tolist())",
                "    print(np.rad2deg(np.array('float64', [3.141592653589793, 1.0])).tolist())",
                "    print(np.deg2rad(np.array('int32', [180])).dtype)",
                "    print(np.deg2rad(np.array('int32', [180, 90])).tolist())",
                "    print(np.deg2rad(np.array('float32', [180.0, 90.0])).dtype)",
                "    print(np.deg2rad(np.array('float32', [180.0, 90.0])).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_scalar_pow_matches_numpy(tmp_path: Path) -> None:
    """The scalar exponent byte-matches numpy: the integer arrays
    multiply in the width's wrapping arithmetic - exact, the order
    fixed, the overflow wrapping - and a negative integer exponent on an
    integer array raises the way numpy does. The float forms are one
    libm pow per element, the weak integer scalar keeps the array's
    dtype, the float scalar lifts an integer array to float64."""
    numpy = pytest.importorskip("numpy")
    a = numpy.array([1, 2, 3], dtype=numpy.int32)
    f = numpy.array([1.5, 2.0])
    f32 = numpy.array([2.0, 3.0], dtype=numpy.float32)
    expected = (
        "\n".join(
            [
                str((a**2).tolist()),
                str((a**2).dtype),
                str((a**0).tolist()),
                str((numpy.array([3], dtype=numpy.int32) ** 20).tolist()),
                str((a**2.0).dtype),
                str((f**2).tolist()),
                str((f**0.5).tolist()),
                str((f**-1).tolist()),
                str((f32**2).dtype),
                str((f32**2).tolist()),
                str((a**2.5).tolist()),
                str((numpy.array([2, 3], dtype=numpy.int64) ** 3).tolist()),
            ]
        )
        + "\n"
    )
    got = _run(
        tmp_path,
        "nd_scalar_pow.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [1, 2, 3])",
                "    print((a ** 2).tolist())",
                "    print((a ** 2).dtype)",
                "    print((a ** 0).tolist())",
                "    print((np.array('int32', [3]) ** 20).tolist())",
                "    print((a ** 2.0).dtype)",
                "    f = np.array('float64', [1.5, 2.0])",
                "    print((f ** 2).tolist())",
                "    print((f ** 0.5).tolist())",
                "    print((f ** -1).tolist())",
                "    f32 = np.array('float32', [2.0, 3.0])",
                "    print((f32 ** 2).dtype)",
                "    print((f32 ** 2).tolist())",
                "    print((a ** 2.5).tolist())",
                "    print((np.array('int64', [2, 3]) ** 3).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_broadcasting_matches_numpy(tmp_path: Path) -> None:
    """Elementwise broadcasting byte-matches numpy: the shapes align
    from the right, a dim of one replicates, the smaller rank left-pads.
    The pinned cases are the count-one broadcast, the row and column
    broadcasts of a matrix, the outer-product shape of a column against
    a row, the three-way broadcast of where, and the rank-changing case
    the type system answers statically - the output rank is the larger
    input rank. Incompatible dims raise, the way numpy does."""
    numpy = pytest.importorskip("numpy")
    a = numpy.array([1, 0, 5, -1], dtype=numpy.int32)
    j = numpy.array([3], dtype=numpy.int32)
    m2 = numpy.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0]).reshape(2, 3)
    row = numpy.array([10.0, 20.0, 30.0])
    col = numpy.array([100.0, 200.0]).reshape(2, 1)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        expected_lines = [
            str((a + j).tolist()),
            str((j + a).tolist()),
            str((m2 + row).tolist()),
            str((row + m2).tolist()),
            str((m2 + col).tolist()),
            str((col + row).tolist()),
            str(numpy.where(m2 > numpy.array([2.5]), m2, row).tolist()),
            str(numpy.where(col > numpy.array([150.0]), m2, row).tolist()),
            str(numpy.maximum(m2, row).tolist()),
            str((m2 ** numpy.array([2], dtype=numpy.int32)).tolist()),
            str((m2 > row).tolist()),
            str((numpy.array([1.0, 2.0, 3.0, 4.0]) > numpy.array([1.5])).tolist()),
        ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_broadcast.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [1, 0, 5, -1])",
                "    j = np.array('int32', [3])",
                "    print((a + j).tolist())",
                "    print((j + a).tolist())",
                "    m2 = np.array('float64', [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]).reshape([2, 3])",
                "    row = np.array('float64', [10.0, 20.0, 30.0])",
                "    print((m2 + row).tolist())",
                "    print((row + m2).tolist())",
                "    col = np.array('float64', [100.0, 200.0]).reshape([2, 1])",
                "    print((m2 + col).tolist())",
                "    print((col + row).tolist())",
                "    print(np.where(m2 > np.array('float64', [2.5]), m2, row).tolist())",
                "    print(np.where(col > np.array('float64', [150.0]), m2, row).tolist())",
                "    print(np.maximum(m2, row).tolist())",
                "    print((m2 ** np.array('int32', [2])).tolist())",
                "    print((m2 > row).tolist())",
                "    print((np.array('float64', [1.0, 2.0, 3.0, 4.0]) > np.array('float64', [1.5])).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_broadcast_incompatible_raises() -> None:
    # The incompatible-dims case raises at runtime the way numpy does:
    # the shapes (4,) and (3,) cannot align.
    got = _run(
        __import__("pathlib").Path(__import__("tempfile").mkdtemp()),
        "nd_broadcast_err.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    try:",
                "        bad = np.array('int32', [1, 2, 3, 4]) + np.array('int32', [1, 2, 3])",
                "        print(bad.tolist())",
                "    except ValueError:",
                "        print('caught')",
                "    return 0",
            ]
        ),
    )
    assert got == "caught\n"


def test_misc_exact_remainder_matches_numpy(tmp_path: Path) -> None:
    """ldexp, nextafter, gcd and lcm byte-match numpy: the exponent
    scale and the neighbor step are bit manipulation, exact in any
    libm; the gcd/lcm arithmetic rides the width's two's-complement
    wrap with the sign-normalized positive gcd - float32 ldexp keeps
    the float32 rounding, the negative-input gcd answers positive."""
    numpy = pytest.importorskip("numpy")
    expected_lines = [
        str(numpy.ldexp(numpy.array([1.5, 0.1]), numpy.array([2, -1], dtype=numpy.int32)).tolist()),
        str(
            numpy.ldexp(numpy.array([1.5, 0.1], dtype=numpy.float32), numpy.array([2, -1], dtype=numpy.int32)).tolist()
        ),
        str(numpy.nextafter(numpy.array([1.0, 0.0]), numpy.array([2.0, -1.0])).tolist()),
        str(
            numpy.gcd(
                numpy.array([12, 7, -12], dtype=numpy.int32), numpy.array([18, 0, 18], dtype=numpy.int32)
            ).tolist()
        ),
        str(numpy.lcm(numpy.array([4, 7], dtype=numpy.int64), numpy.array([6, 0], dtype=numpy.int64)).tolist()),
        str(numpy.nextafter(numpy.array([1.0], dtype=numpy.float32), numpy.array([2.0], dtype=numpy.float32)).tolist()),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_misc_exact.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    print(np.ldexp(np.array('float64', [1.5, 0.1]), np.array('int32', [2, -1])).tolist())",
                "    print(np.ldexp(np.array('float32', [1.5, 0.1]), np.array('int32', [2, -1])).tolist())",
                "    print(np.nextafter(np.array('float64', [1.0, 0.0]), np.array('float64', [2.0, -1.0])).tolist())",
                "    print(np.gcd(np.array('int32', [12, 7, -12]), np.array('int32', [18, 0, 18])).tolist())",
                "    print(np.lcm(np.array('int64', [4, 7]), np.array('int64', [6, 0])).tolist())",
                "    print(np.nextafter(np.array('float32', [1.0]), np.array('float32', [2.0])).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_where_scalar_forms_match_numpy(tmp_path: Path) -> None:
    """where with a Python scalar in a value position byte-matches
    numpy's weak promotion: the int scalar keeps the array dtype, the
    float scalar lifts an integer array to float64 but keeps a float
    array's width. The fabrication is a count-one array broadcasting
    replicates, so the scalar forms compose with the broadcast shapes."""
    numpy = pytest.importorskip("numpy")
    m = numpy.array([1.0, 2.0, 3.0]) > numpy.array([1.5])
    expected_lines = [
        str(numpy.where(m, numpy.array([1.5, 2.5, 3.5]), 0).tolist()),
        str(numpy.where(m, numpy.array([1, 2, 3], dtype=numpy.int32), 0).tolist()),
        str(numpy.where(m, numpy.array([1, 2, 3], dtype=numpy.int32), 0.5).tolist()),
        str(numpy.where(m, numpy.array([1.5, 2.5, 3.5], dtype=numpy.float32), 0.5).tolist()),
        str(numpy.where(m, 7, numpy.array([1, 2, 3], dtype=numpy.int64)).tolist()),
        str(numpy.where(m, 1.25, numpy.array([1.0, 2.0, 3.0])).tolist()),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_where_scalar.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    m = np.array('float64', [1.0, 2.0, 3.0]) > np.array('float64', [1.5])",
                "    print(np.where(m, np.array('float64', [1.5, 2.5, 3.5]), 0).tolist())",
                "    print(np.where(m, np.array('int32', [1, 2, 3]), 0).tolist())",
                "    print(np.where(m, np.array('int32', [1, 2, 3]), 0.5).tolist())",
                "    print(np.where(m, np.array('float32', [1.5, 2.5, 3.5]), 0.5).tolist())",
                "    print(np.where(m, 7, np.array('int64', [1, 2, 3])).tolist())",
                "    print(np.where(m, 1.25, np.array('float64', [1.0, 2.0, 3.0])).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_fmod_fminmax_heaviside_match_numpy(tmp_path: Path) -> None:
    """fmod, fmax, fmin and heaviside byte-match numpy: fmod is the
    truncated remainder where mod is the floor one - exact arithmetic
    in both widths, the float zero divisor answering nan and the
    integer one zero; fmax and fmin ignore the nan where maximum and
    minimum propagate it; heaviside answers float64 always, the exact
    zero reading the second operand."""
    numpy = pytest.importorskip("numpy")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        expected_lines = [
            str(numpy.fmod(numpy.array([-7.5, 7.5]), numpy.array([2.0, -2.0])).tolist()),
            str(numpy.fmod(numpy.array([-7, 7], dtype=numpy.int32), numpy.array([2, -2], dtype=numpy.int32)).tolist()),
            str(numpy.fmax(numpy.array([numpy.nan, 1.0]), numpy.array([1.0, 2.0])).tolist()),
            str(numpy.fmin(numpy.array([numpy.nan, numpy.nan]), numpy.array([1.0, 2.0])).tolist()),
            str(numpy.fmod(numpy.array([7.0]), numpy.array([0.0])).tolist()),
            str(numpy.fmod(numpy.array([7], dtype=numpy.int32), numpy.array([0], dtype=numpy.int32)).tolist()),
            str(numpy.heaviside(numpy.array([-1.0, 0.0, 1.0]), numpy.array([0.5, 0.5, 0.5])).tolist()),
            str(numpy.heaviside(numpy.array([-1, 0, 1], dtype=numpy.int32), numpy.array([0.5, 0.5, 0.5])).tolist()),
        ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_fmod_family.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    print(np.fmod(np.array('float64', [-7.5, 7.5]), np.array('float64', [2.0, -2.0])).tolist())",
                "    print(np.fmod(np.array('int32', [-7, 7]), np.array('int32', [2, -2])).tolist())",
                "    z = np.array('float64', [0.0])",
                "    nan = (z - z) / z",
                "    one = np.array('float64', [1.0])",
                "    two = np.array('float64', [2.0])",
                "    print(np.fmax(np.concatenate([nan, one]), np.concatenate([one, two])).tolist())",
                "    print(np.fmin(np.concatenate([nan, nan]), np.concatenate([one, two])).tolist())",
                "    print(np.fmod(np.array('float64', [7.0]), z).tolist())",
                "    print(np.fmod(np.array('int32', [7]), np.array('int32', [0])).tolist())",
                "    hv = np.array('float64', [-1.0, 0.0, 1.0])",
                "    hh = np.array('float64', [0.5, 0.5, 0.5])",
                "    print(np.heaviside(hv, hh).tolist())",
                "    print(np.heaviside(np.array('int32', [-1, 0, 1]), np.array('float64', [0.5, 0.5, 0.5])).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_scalar_forms_across_binaries_match_numpy(tmp_path: Path) -> None:
    """The scalar forms of the elementwise binaries byte-match numpy's
    weak promotion: np.maximum(x, 0) reads the Python scalar the way the
    operator spellings do - int keeps the array dtype, float lifts an
    integer array but keeps a float width. The ldexp exponent scalar is
    always integer; the reversed-operand case fabricates against the
    array on the other side."""
    numpy = pytest.importorskip("numpy")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        expected_lines = [
            str(numpy.maximum(numpy.array([1, -2, 3], dtype=numpy.int32), 0).tolist()),
            str(numpy.maximum(numpy.array([1.5, -2.5], dtype=numpy.float32), 0).tolist()),
            str(numpy.minimum(numpy.array([1, 2], dtype=numpy.int32), 0.5).tolist()),
            str(numpy.ldexp(numpy.array([1.5, 0.1]), 2).tolist()),
            str(numpy.gcd(numpy.array([12, 7], dtype=numpy.int32), 18).tolist()),
            str(numpy.heaviside(numpy.array([0.0, 1.0]), 0.5).tolist()),
            str(numpy.copysign(numpy.array([1.5, -2.5], dtype=numpy.float32), -1).tolist()),
            str(numpy.fmod(numpy.array([-7.5, 7.5]), 2.0).tolist()),
            str(numpy.bitwise_and(numpy.array([7, 8], dtype=numpy.int32), 3).tolist()),
            str(numpy.power(numpy.array([2, 3], dtype=numpy.int32), 3).tolist()),
            str(numpy.fmax(numpy.array([1.0, 5.0]), 2).tolist()),
            str(numpy.maximum(2, numpy.array([1, 5], dtype=numpy.int32)).tolist()),
        ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_scalar_forms.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    print(np.maximum(np.array('int32', [1, -2, 3]), 0).tolist())",
                "    print(np.maximum(np.array('float32', [1.5, -2.5]), 0).tolist())",
                "    print(np.minimum(np.array('int32', [1, 2]), 0.5).tolist())",
                "    print(np.ldexp(np.array('float64', [1.5, 0.1]), 2).tolist())",
                "    print(np.gcd(np.array('int32', [12, 7]), 18).tolist())",
                "    print(np.heaviside(np.array('float64', [0.0, 1.0]), 0.5).tolist())",
                "    print(np.copysign(np.array('float32', [1.5, -2.5]), -1).tolist())",
                "    print(np.fmod(np.array('float64', [-7.5, 7.5]), 2.0).tolist())",
                "    print(np.bitwise_and(np.array('int32', [7, 8]), 3).tolist())",
                "    print(np.power(np.array('int32', [2, 3]), 3).tolist())",
                "    print(np.fmax(np.array('float64', [1.0, 5.0]), 2).tolist())",
                "    print(np.maximum(2, np.array('int32', [1, 5])).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_matmul_vector_forms_match_numpy(tmp_path: Path) -> None:
    """The matrix-vector products byte-match numpy: the vector on the
    right reads as the column, the vector on the left as the row, and
    the answer drops the promoted dim - the output rank is statically
    one. The exact-accumulation water of the 2-D product carries:
    integers are bit-exact, floats pin exactly-representable values."""
    numpy = pytest.importorskip("numpy")
    m = numpy.array([1.0, 2, 3, 4, 5, 6]).reshape(2, 3)
    v = numpy.array([1.0, 2, 3])
    w = numpy.array([1.0, 2])
    mi = numpy.array([1, 2, 3, 4, 5, 6], dtype=numpy.int32).reshape(2, 3)
    vi = numpy.array([1, 2, 3], dtype=numpy.int32)
    mf = numpy.array([1.0, 2, 3, 4, 5, 6], dtype=numpy.float32).reshape(2, 3)
    vf = numpy.array([1.0, 2, 3], dtype=numpy.float32)
    expected_lines = [
        str((m @ v).tolist()),
        str((w @ m).tolist()),
        str(numpy.matmul(m, v).tolist()),
        str((mi @ vi).tolist()),
        str((mf @ vf).tolist()),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_matmul_vector.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    m = np.array('float64', [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]).reshape([2, 3])",
                "    v = np.array('float64', [1.0, 2.0, 3.0])",
                "    w = np.array('float64', [1.0, 2.0])",
                "    print((m @ v).tolist())",
                "    print((w @ m).tolist())",
                "    print(np.matmul(m, v).tolist())",
                "    mi = np.array('int32', [1, 2, 3, 4, 5, 6]).reshape([2, 3])",
                "    vi = np.array('int32', [1, 2, 3])",
                "    print((mi @ vi).tolist())",
                "    mf = np.array('float32', [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]).reshape([2, 3])",
                "    vf = np.array('float32', [1.0, 2.0, 3.0])",
                "    print((mf @ vf).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_matmul_vector_vector_fences() -> None:
    """The vector-vector product answers numpy's scalar, a shape the
    subset's ndarray does not spell - fenced at compile time since the
    ranks are static."""
    _fence(
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    v = np.array('float64', [1.0, 2.0])",
                "    print((v @ v).tolist())",
                "    return 0",
            ]
        ),
        "PS2004",
        "scalar",
    )


def test_eye_identity_match_numpy(tmp_path: Path) -> None:
    """eye and identity byte-match numpy: the diagonal of ones in a zero
    matrix, the k offset shifting it, identity the square case, the dtype
    keyword spelling the width."""
    numpy = pytest.importorskip("numpy")
    expected_lines = [
        str(numpy.eye(3).tolist()),
        str(numpy.eye(2, 3).tolist()),
        str(numpy.eye(3, dtype=numpy.float32).tolist()),
        str(numpy.identity(2).tolist()),
        str(numpy.eye(3, k=1).tolist()),
        str(numpy.eye(3, k=-1).tolist()),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_eye.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    print(np.eye(3).tolist())",
                "    print(np.eye(2, 3).tolist())",
                "    print(np.eye(3, dtype='float32').tolist())",
                "    print(np.identity(2).tolist())",
                "    print(np.eye(3, k=1).tolist())",
                "    print(np.eye(3, k=-1).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_manipulation_batch_matches_numpy(tmp_path: Path) -> None:
    """diag, trace, triu, tril, flip and roll byte-match numpy: diag is
    the diagonal in both directions - extraction from 2-D, creation from
    1-D padded to n + |k|; trace answers the scalar sum with the integer
    widening; the triangle masks keep one side of the k-offset diagonal;
    flip is the reversal row-major makes flat; roll is the flat rotation."""
    numpy = pytest.importorskip("numpy")
    m = numpy.array([1, 2, 3, 4, 5, 6, 7, 8, 9], dtype=numpy.int32).reshape(3, 3)
    fm = numpy.array([1.0, 2.0, 3.0, 4.0]).reshape(2, 2)
    expected_lines = [
        str(numpy.diag(m).tolist()),
        str(numpy.diag(numpy.array([1, 2, 3], dtype=numpy.int32)).tolist()),
        str(numpy.diag(m, 1).tolist()),
        str(numpy.diag(numpy.array([1, 2], dtype=numpy.int32), -1).tolist()),
        str(numpy.trace(m)),
        str(numpy.trace(m, 1)),
        str(numpy.triu(m).tolist()),
        str(numpy.tril(m, -1).tolist()),
        str(numpy.flip(numpy.array([1, 2, 3], dtype=numpy.int32)).tolist()),
        str(numpy.flip(m).tolist()),
        str(numpy.roll(numpy.array([1, 2, 3, 4], dtype=numpy.int32), 1).tolist()),
        str(numpy.roll(m, 1).tolist()),
        str(numpy.trace(fm)),
        str(numpy.diag(fm).tolist()),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_manipulation.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    m = np.array('int32', [1, 2, 3, 4, 5, 6, 7, 8, 9]).reshape([3, 3])",
                "    print(np.diag(m).tolist())",
                "    print(np.diag(np.array('int32', [1, 2, 3])).tolist())",
                "    print(np.diag(m, 1).tolist())",
                "    print(np.diag(np.array('int32', [1, 2]), -1).tolist())",
                "    print(np.trace(m))",
                "    print(np.trace(m, 1))",
                "    print(np.triu(m).tolist())",
                "    print(np.tril(m, -1).tolist())",
                "    print(np.flip(np.array('int32', [1, 2, 3])).tolist())",
                "    print(np.flip(m).tolist())",
                "    print(np.roll(np.array('int32', [1, 2, 3, 4]), 1).tolist())",
                "    print(np.roll(m, 1).tolist())",
                "    fm = np.array('float64', [1.0, 2.0, 3.0, 4.0]).reshape([2, 2])",
                "    print(np.trace(fm))",
                "    print(np.diag(fm).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_shape_manipulation_matches_numpy(tmp_path: Path) -> None:
    """expand_dims, the axis-form squeeze, tile and repeat byte-match
    numpy. expand_dims inserts the dim of one with the data flat-
    identical; the axis squeeze drops the one named dim - the bare
    squeeze answer rank is shape-dependent and stays fenced. tile
    replicates the whole array, left-padding the shape or the reps the
    numpy way, the output rank static for the literal reps spellings.
    repeat is the element-wise repetition, uniform or per-element."""
    numpy = pytest.importorskip("numpy")
    a = numpy.array([1, 2, 3], dtype=numpy.int32)
    m = numpy.array([1, 2, 3, 4, 5, 6], dtype=numpy.int32).reshape(2, 3)
    expected_lines = [
        str(numpy.expand_dims(a, 0).tolist()),
        str(numpy.expand_dims(a, 1).tolist()),
        str(numpy.squeeze(numpy.expand_dims(a, 0), axis=0).tolist()),
        str(numpy.tile(a, 2).tolist()),
        str(numpy.tile(a, [2, 2]).tolist()),
        str(numpy.tile(m, 2).tolist()),
        str(numpy.tile(m, [2, 2]).tolist()),
        str(numpy.repeat(a, 2).tolist()),
        str(numpy.repeat(a, numpy.array([1, 2, 3], dtype=numpy.int64)).tolist()),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_shape_manip.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [1, 2, 3])",
                "    print(np.expand_dims(a, 0).tolist())",
                "    print(np.expand_dims(a, 1).tolist())",
                "    print(np.squeeze(np.expand_dims(a, 0), 0).tolist())",
                "    print(np.tile(a, 2).tolist())",
                "    print(np.tile(a, [2, 2]).tolist())",
                "    m = np.array('int32', [1, 2, 3, 4, 5, 6]).reshape([2, 3])",
                "    print(np.tile(m, 2).tolist())",
                "    print(np.tile(m, [2, 2]).tolist())",
                "    print(np.repeat(a, 2).tolist())",
                "    print(np.repeat(a, np.array('int64', [1, 2, 3])).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_squeeze_bare_fences() -> None:
    """The bare squeeze answer rank depends on the runtime shape - which
    dims happen to be one - so it fences; the axis form compiles."""
    _fence(
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [1, 2, 3]).reshape([1, 3])",
                "    print(np.squeeze(a).tolist())",
                "    return 0",
            ]
        ),
        "PS2003",
        "shape-dependent",
    )


def test_prod_take_pad_match_numpy(tmp_path: Path) -> None:
    """prod, take and pad byte-match numpy. prod is the multiplicative
    reduction with the sum widening and accumulation water, the scalar
    answer for the whole array and the dropped axis for the axis form.
    take selects along the flat order, negative indices wrapping. pad
    writes the constant zero border, the int width padding every dim
    both sides and the pair spelling the 1-D before and after."""
    numpy = pytest.importorskip("numpy")
    m = numpy.array([1, 2, 3, 4], dtype=numpy.int32).reshape(2, 2)
    expected_lines = [
        str(numpy.array([2, 3, 4], dtype=numpy.int32).prod()),
        str(numpy.array([1.5, 2.0]).prod()),
        str(numpy.take(numpy.array([10, 20, 30], dtype=numpy.int32), numpy.array([2, 0], dtype=numpy.int64)).tolist()),
        str(numpy.take(numpy.array([10, 20, 30], dtype=numpy.int32), numpy.array([-1], dtype=numpy.int64)).tolist()),
        str(numpy.pad(numpy.array([1, 2], dtype=numpy.int32), 1).tolist()),
        str(numpy.pad(numpy.array([1, 2], dtype=numpy.int32), [1, 2]).tolist()),
        str(numpy.pad(m, 1).tolist()),
        str(numpy.pad(numpy.array([1.5, 2.5]), [2, 1]).tolist()),
        str(m.prod(axis=0).tolist()),
        str(m.prod(axis=1).tolist()),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_prod_take_pad.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    print(np.array('int32', [2, 3, 4]).prod())",
                "    print(np.array('float64', [1.5, 2.0]).prod())",
                "    print(np.take(np.array('int32', [10, 20, 30]), np.array('int64', [2, 0])).tolist())",
                "    print(np.take(np.array('int32', [10, 20, 30]), np.array('int64', [-1])).tolist())",
                "    print(np.pad(np.array('int32', [1, 2]), 1).tolist())",
                "    print(np.pad(np.array('int32', [1, 2]), [1, 2]).tolist())",
                "    m = np.array('int32', [1, 2, 3, 4]).reshape([2, 2])",
                "    print(np.pad(m, 1).tolist())",
                "    print(np.pad(np.array('float64', [1.5, 2.5]), [2, 1]).tolist())",
                "    print(m.prod(axis=0).tolist())",
                "    print(m.prod(axis=1).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_concatenate_vstack_hstack_match_numpy(tmp_path: Path) -> None:
    """concatenate, vstack and hstack byte-match numpy. concatenate joins
    same-rank arrays along one axis, folded pairwise over the list; vstack
    promotes 1-D inputs to single rows; hstack of 1-D inputs is the flat
    concatenation. The promotion lattice of the pairwise folds is the
    lattice of the whole join."""
    numpy = pytest.importorskip("numpy")
    a = numpy.array([1, 2, 3], dtype=numpy.int32)
    b = numpy.array([4, 5], dtype=numpy.int32)
    m = numpy.array([1, 2, 3, 4, 5, 6], dtype=numpy.int32).reshape(2, 3)
    n = numpy.array([7, 8, 9], dtype=numpy.int32).reshape(1, 3)
    expected_lines = [
        str(numpy.concatenate([a, b]).tolist()),
        str(numpy.concatenate([m, n], axis=0).tolist()),
        str(numpy.concatenate([m, m], axis=1).tolist()),
        str(numpy.vstack([a, a]).tolist()),
        str(numpy.hstack([a, b]).tolist()),
        str(numpy.hstack([m, m]).tolist()),
        str(numpy.concatenate([a.astype(numpy.int32), numpy.array([1.5, 2.5])]).tolist()),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_concat.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [1, 2, 3])",
                "    b = np.array('int32', [4, 5])",
                "    print(np.concatenate([a, b]).tolist())",
                "    m = np.array('int32', [1, 2, 3, 4, 5, 6]).reshape([2, 3])",
                "    n = np.array('int32', [7, 8, 9]).reshape([1, 3])",
                "    print(np.concatenate([m, n], axis=0).tolist())",
                "    print(np.concatenate([m, m], axis=1).tolist())",
                "    print(np.vstack([a, a]).tolist())",
                "    print(np.hstack([a, b]).tolist())",
                "    print(np.hstack([m, m]).tolist())",
                "    print(np.concatenate([a, np.array('float64', [1.5, 2.5])]).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_stack_matches_numpy(tmp_path: Path) -> None:
    """stack byte-match numpy: the new-axis join of same-shaped inputs,
    folding through the flat concatenation in input order and one
    re-striding pass - exact for any count, where the pairwise new-axis
    join would not compose."""
    numpy = pytest.importorskip("numpy")
    a = numpy.array([1, 2, 3], dtype=numpy.int32)
    b = numpy.array([4, 5, 6], dtype=numpy.int32)
    m = numpy.array([1, 2, 3, 4], dtype=numpy.int32).reshape(2, 2)
    expected_lines = [
        str(numpy.stack([a, b]).tolist()),
        str(numpy.stack([a, b], axis=1).tolist()),
        str(numpy.stack([m, m]).ravel().tolist()),
        str(numpy.stack([m, m], axis=1).ravel().tolist()),
        str(numpy.stack([m, m], axis=2).ravel().tolist()),
        str(
            numpy.stack(
                [
                    numpy.array([1, 2], dtype=numpy.int32),
                    numpy.array([3, 4], dtype=numpy.int32),
                    numpy.array([5, 6], dtype=numpy.int32),
                ]
            ).tolist()
        ),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_stack.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [1, 2, 3])",
                "    b = np.array('int32', [4, 5, 6])",
                "    print(np.stack([a, b]).tolist())",
                "    print(np.stack([a, b], axis=1).tolist())",
                "    m = np.array('int32', [1, 2, 3, 4]).reshape([2, 2])",
                "    print(np.stack([m, m]).ravel().tolist())",
                "    print(np.stack([m, m], axis=1).ravel().tolist())",
                "    print(np.stack([m, m], axis=2).ravel().tolist())",
                "    c1 = np.array('int32', [1, 2])",
                "    c2 = np.array('int32', [3, 4])",
                "    c3 = np.array('int32', [5, 6])",
                "    print(np.stack([c1, c2, c3]).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_tolist_nests_to_full_rank(tmp_path: Path) -> None:
    """tolist nests to the full rank: a 3-D array answers the list of
    lists of lists numpy does, the leaf row cells in the dtype width."""
    numpy = pytest.importorskip("numpy")
    expected_lines = [
        str(numpy.array([1, 2, 3, 4, 5, 6, 7, 8], dtype=numpy.int32).reshape(2, 2, 2).tolist()),
        str(numpy.array([1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5, 8.5]).reshape(2, 2, 2).tolist()),
        str(numpy.array([1, 2, 3, 4], dtype=numpy.int32).reshape(2, 2).tolist()),
        str(numpy.array([1, 2, 3], dtype=numpy.int32).tolist()),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_tolist3d.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    m = np.array('int32', [1, 2, 3, 4, 5, 6, 7, 8]).reshape([2, 2, 2])",
                "    print(m.tolist())",
                "    f = np.array('float64', [1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5, 8.5]).reshape([2, 2, 2])",
                "    print(f.tolist())",
                "    print(np.array('int32', [1, 2, 3, 4]).reshape([2, 2]).tolist())",
                "    print(np.array('int32', [1, 2, 3]).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_module_arithmetic_aliases_match_numpy(tmp_path: Path) -> None:
    """np.add/subtract/multiply/divide/floor_divide/mod/remainder are the
    module spellings of the operators, over the same runtime symbols and
    the same promotion table. The divide promotion follows numpy exactly:
    float32 only when both sides are float32 - a float64 or an integer on
    either side answers float64, since the int32 width does not represent
    exactly in a float32."""
    numpy = pytest.importorskip("numpy")
    a = numpy.array([10, 20, 30], dtype=numpy.int32)
    b = numpy.array([1, 2, 4], dtype=numpy.int32)
    f32 = numpy.array([1.5, 2.5], dtype=numpy.float32)
    f32b = numpy.array([2.0, 2.0], dtype=numpy.float32)
    f64 = numpy.array([2.0, 2.0])
    expected_lines = [
        str(numpy.add(a, b).tolist()),
        str(numpy.subtract(a, b).tolist()),
        str(numpy.multiply(a, b).tolist()),
        str(numpy.floor_divide(a, b).tolist()),
        str(numpy.mod(a, b).tolist()),
        str(numpy.remainder(a, b).tolist()),
        str(numpy.divide(a, b).tolist()),
        str(numpy.add(a, 5).tolist()),
        str(numpy.multiply(f32, f32b).tolist()),
        str(numpy.divide(f32, f32b).dtype),
        str((f32 / f64).dtype),
        str((numpy.array([3, 6], dtype=numpy.int32) / f32).dtype),
        str((numpy.array([3, 6], dtype=numpy.int32) / f32).tolist()),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_aliases.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    a = np.array('int32', [10, 20, 30])",
                "    b = np.array('int32', [1, 2, 4])",
                "    print(np.add(a, b).tolist())",
                "    print(np.subtract(a, b).tolist())",
                "    print(np.multiply(a, b).tolist())",
                "    print(np.floor_divide(a, b).tolist())",
                "    print(np.mod(a, b).tolist())",
                "    print(np.remainder(a, b).tolist())",
                "    print(np.divide(a, b).tolist())",
                "    print(np.add(a, 5).tolist())",
                "    f32 = np.array('float32', [1.5, 2.5])",
                "    print(np.multiply(f32, np.array('float32', [2.0, 2.0])).tolist())",
                "    print(np.divide(f32, np.array('float32', [2.0, 2.0])).dtype)",
                "    print((f32 / np.array('float64', [2.0, 2.0])).dtype)",
                "    i32 = np.array('int32', [3, 6])",
                "    print((i32 / f32).dtype)",
                "    print((i32 / f32).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_split_matches_numpy(tmp_path: Path) -> None:
    """split answers the list of subarrays - the composite return rides
    the abi as a sequence of pointers, the same layout the emitter list
    reads. The equal-sections form refuses an uneven division, the cut
    form wraps negative positions and clamps overshoots the numpy way,
    empty pieces included."""
    numpy = pytest.importorskip("numpy")
    arr = numpy.array([1, 2, 3, 4, 5, 6], dtype=numpy.int32)
    expected_lines = []
    for piece in numpy.split(arr, 3):
        expected_lines.append(str(piece.tolist()))
    for piece in numpy.split(arr, [2, 5]):
        expected_lines.append(str(piece.tolist()))
    for piece in numpy.split(arr, [-1]):
        expected_lines.append(str(piece.tolist()))
    for piece in numpy.split(arr, [9]):
        expected_lines.append(str(piece.tolist()))
    for piece in numpy.split(numpy.array([1.5, 2.5, 3.5, 4.5]), 2):
        expected_lines.append(str(piece.tolist()))
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_split.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    parts = np.split(np.array('int32', [1, 2, 3, 4, 5, 6]), 3)",
                "    print(parts[0].tolist())",
                "    print(parts[1].tolist())",
                "    print(parts[2].tolist())",
                "    cuts = np.split(np.array('int32', [1, 2, 3, 4, 5, 6]), np.array('int64', [2, 5]))",
                "    print(cuts[0].tolist())",
                "    print(cuts[1].tolist())",
                "    print(cuts[2].tolist())",
                "    neg = np.split(np.array('int32', [1, 2, 3, 4, 5, 6]), np.array('int64', [-1]))",
                "    print(neg[0].tolist())",
                "    print(neg[1].tolist())",
                "    over = np.split(np.array('int32', [1, 2, 3, 4, 5, 6]), np.array('int64', [9]))",
                "    print(over[0].tolist())",
                "    print(over[1].tolist())",
                "    f = np.split(np.array('float64', [1.5, 2.5, 3.5, 4.5]), 2)",
                "    print(f[0].tolist())",
                "    print(f[1].tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_flatnonzero_count_nonzero_match_numpy(tmp_path: Path) -> None:
    """flatnonzero and count_nonzero byte-match numpy: the flat indices
    of the nonzero elements in the flat order, and their number. The
    common 1-D use of nonzero without the tuple the abi cannot spell;
    nan counts as nonzero, negative zero as zero, the IEEE way."""
    numpy = pytest.importorskip("numpy")
    arr = numpy.array([0, 3, 0, 7, 0, 0, 2], dtype=numpy.int32)
    farr = numpy.array([0.0, 1.5, 0.0, 2.5])
    m = numpy.array([0, 1, 0, 1, 1, 0], dtype=numpy.int32).reshape(2, 3)
    idx = numpy.flatnonzero(numpy.array([0, 3, 0, 7], dtype=numpy.int32))
    expected_lines = [
        str(numpy.flatnonzero(arr).tolist()),
        str(numpy.flatnonzero(farr).tolist()),
        str(numpy.count_nonzero(arr)),
        str(numpy.count_nonzero(farr)),
        str(numpy.take(numpy.array([10, 20, 30, 40], dtype=numpy.int32), idx).tolist()),
        str(numpy.flatnonzero(m).tolist()),
        str(numpy.count_nonzero(m)),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_flatnonzero.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    print(np.flatnonzero(np.array('int32', [0, 3, 0, 7, 0, 0, 2])).tolist())",
                "    print(np.flatnonzero(np.array('float64', [0.0, 1.5, 0.0, 2.5])).tolist())",
                "    print(np.count_nonzero(np.array('int32', [0, 3, 0, 7, 0, 0, 2])))",
                "    print(np.count_nonzero(np.array('float64', [0.0, 1.5, 0.0, 2.5])))",
                "    idx = np.flatnonzero(np.array('int32', [0, 3, 0, 7]))",
                "    print(np.take(np.array('int32', [10, 20, 30, 40]), idx).tolist())",
                "    m = np.array('int32', [0, 1, 0, 1, 1, 0]).reshape([2, 3])",
                "    print(np.flatnonzero(m).tolist())",
                "    print(np.count_nonzero(m))",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_unique_matches_numpy(tmp_path: Path) -> None:
    """unique byte-matches numpy: the sorted unique values, the sort
    riding the sort machinery so the nan ordering is its own. nan
    collapses to a single nan the numpy way, the integer comparison
    reads the width exactly past the double precision water. The
    tuple-returning keyword forms stay fenced."""
    numpy = pytest.importorskip("numpy")
    expected_lines = [
        str(numpy.unique(numpy.array([3, 1, 2, 1, 3, 2, 2], dtype=numpy.int32)).tolist()),
        str(numpy.unique(numpy.array([1.5, 0.5, 1.5, 2.5, 0.5])).tolist()),
        str(numpy.unique(numpy.array([9007199254740993, 1, 9007199254740993], dtype=numpy.int64)).tolist()),
        str(numpy.unique(numpy.array([5], dtype=numpy.int32)).tolist()),
        str(numpy.unique(numpy.array([2.0, 1.0, 2.0])).tolist()),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_unique.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    print(np.unique(np.array('int32', [3, 1, 2, 1, 3, 2, 2])).tolist())",
                "    print(np.unique(np.array('float64', [1.5, 0.5, 1.5, 2.5, 0.5])).tolist())",
                "    print(np.unique(np.array('int64', [9007199254740993, 1, 9007199254740993])).tolist())",
                "    print(np.unique(np.array('int32', [5])).tolist())",
                "    print(np.unique(np.array('float64', [2.0, 1.0, 2.0])).tolist())",
                "    return 0",
            ]
        ),
    )
    assert got == expected


def test_dot_matches_numpy(tmp_path: Path) -> None:
    """dot byte-matches numpy: the vector product answers the scalar,
    the ranks being static so the answer rank spells; the matrix forms
    are the matmul shapes. The integer widths wrap in the width, the
    products and the sums both, the way numpy own integer loop does."""
    numpy = pytest.importorskip("numpy")
    m = numpy.array([1, 2, 3, 4], dtype=numpy.int32).reshape(2, 2)
    expected_lines = [
        str(numpy.dot(numpy.array([1, 2, 3], dtype=numpy.int32), numpy.array([4, 5, 6], dtype=numpy.int32))),
        str(numpy.dot(numpy.array([1.5, 2.5]), numpy.array([2.0, 4.0]))),
        str(numpy.dot(numpy.array([50000, 50000], dtype=numpy.int32), numpy.array([50000, 50000], dtype=numpy.int32))),
        str(numpy.dot(m, m).tolist()),
        str(numpy.dot(numpy.array([1, 2], dtype=numpy.int32), m).tolist()),
        str(numpy.dot(m, numpy.array([1, 2], dtype=numpy.int32)).tolist()),
        str(numpy.dot(numpy.array([1.5, 2.5], dtype=numpy.float32), numpy.array([2.0, 4.0], dtype=numpy.float32))),
    ]
    expected = "\n".join(expected_lines) + "\n"
    got = _run(
        tmp_path,
        "nd_dot.py",
        "\n".join(
            [
                "import pyscriptc_ndarray as np",
                "",
                "def run() -> int:",
                "    print(np.dot(np.array('int32', [1, 2, 3]), np.array('int32', [4, 5, 6])))",
                "    print(np.dot(np.array('float64', [1.5, 2.5]), np.array('float64', [2.0, 4.0])))",
                "    print(np.dot(np.array('int32', [50000, 50000]), np.array('int32', [50000, 50000])))",
                "    m = np.array('int32', [1, 2, 3, 4]).reshape([2, 2])",
                "    print(np.dot(m, m).tolist())",
                "    print(np.dot(np.array('int32', [1, 2]), m).tolist())",
                "    print(np.dot(m, np.array('int32', [1, 2])).tolist())",
                "    print(np.dot(np.array('float32', [1.5, 2.5]), np.array('float32', [2.0, 4.0])))",
                "    return 0",
            ]
        ),
    )
    assert got == expected
