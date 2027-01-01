"""Module-scope call results bind a global slot (#502).

A module-scope call assign lowers once, at init, into the same process
slot the threading records and containers use: the call result is one
object for the life of the process, and every read - at module scope
or inside a function body - is that value. Each acceptance case
compares stdout, stderr and the exit code against CPython byte for
byte.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import run_cli, write_case


def differential(tmp_path: Path, name: str, source: str) -> subprocess.CompletedProcess[str]:
    """Compile, run, and pin the three observable channels to CPython."""
    path = write_case(tmp_path, name, source)
    out = str(tmp_path / (name + ".bin"))
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "-o", out)
    expected = subprocess.run(
        [sys.executable, "-c", source],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (got.returncode, got.stdout, got.stderr) == (expected.returncode, expected.stdout, expected.stderr)
    return got


def test_lowered_function_call_at_module_scope(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "usercall.py",
        (
            "def make(n: int) -> int:\n"
            "    return n * 2\n"
            "x = make(21)\n"
            "\n"
            "\n"
            "def read() -> int:\n"
            "    return x\n"
            "\n"
            "\n"
            "print(read())\n"
        ),
    )


def test_stdlib_call_at_module_scope(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "stdlibcall.py",
        ("import math\ny = math.sqrt(4)\n\n\ndef read() -> float:\n    return y\n\n\nprint(f'{read():.1f}')\n"),
    )


def test_io_buffer_call_at_module_scope(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "iobuffer.py",
        (
            "import io\n"
            "buf = io.StringIO('buffered')\n"
            "\n"
            "\n"
            "def read() -> str:\n"
            "    return buf.read()\n"
            "\n"
            "\n"
            "print(read())\n"
        ),
    )


def test_os_call_at_module_scope(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "oscall.py",
        (
            "import os\n"
            "z = os.getcwd()\n"
            "\n"
            "\n"
            "def read() -> str:\n"
            "    return z\n"
            "\n"
            "\n"
            "p = os.path.join(z, 'probe')\n"
            "\n"
            "\n"
            "def read2() -> bool:\n"
            "    return p.startswith(read())\n"
            "\n"
            "\n"
            "print(read2())\n"
        ),
    )


def test_two_calls_same_module(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "twocalls.py",
        (
            "def f(a: int) -> int:\n"
            "    return a + 1\n"
            "a = f(1)\n"
            "b = f(2)\n"
            "\n"
            "\n"
            "def read() -> int:\n"
            "    return a + b\n"
            "\n"
            "\n"
            "print(read())\n"
        ),
    )


def test_call_result_in_later_module_expression(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "laterexpr.py",
        (
            "def f(a: int) -> int:\n"
            "    return a + 1\n"
            "x = f(1)\n"
            "\n"
            "\n"
            "def read() -> int:\n"
            "    return x\n"
            "\n"
            "\n"
            "y = f(read())\n"
            "\n"
            "\n"
            "def read2() -> int:\n"
            "    return y\n"
            "\n"
            "\n"
            "print(read2())\n"
        ),
    )


def test_slot_identity_holds_across_reads(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "identity.py",
        ("xs: list[int] = [1]\n\n\ndef get() -> list[int]:\n    return xs\n\n\nprint(get() is get())\n"),
    )


def test_call_order_with_script_statements(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "order.py",
        (
            "def f(a: int) -> int:\n"
            "    return a + 1\n"
            "x = f(1)\n"
            "print('side', x)\n"
            "\n"
            "\n"
            "def read() -> int:\n"
            "    return x\n"
            "\n"
            "\n"
            "print(read())\n"
        ),
    )


def test_entry_only_call_assign_stays_in_the_entry(tmp_path: Path) -> None:
    """A call result no definition reads keeps the E1 script shape.

    The slot serves a definition body read (one object for the process).
    With only entry readers, the assign lowers inside the entry with its
    readers in source order, so the call runs once at that point and the
    script keeps its order.
    """
    differential(
        tmp_path,
        "entryonly.py",
        ("def make(n: int) -> int:\n    return n * 2\nx = make(21)\nprint('side', x)\n"),
    )


def test_entry_only_call_assign_runs_once(tmp_path: Path) -> None:
    """The entry-only call runs once: a second read sees the same value."""
    differential(
        tmp_path,
        "entryonce.py",
        ("calls = 0\n\n\ndef make(n: int) -> int:\n    return n * 2\n\n\nx = make(21)\nprint(x, x)\n"),
    )


def test_call_result_read_by_a_definition_takes_the_slot(tmp_path: Path) -> None:
    """A definition body read is the #502 case: the slot holds one object."""
    differential(
        tmp_path,
        "slotread.py",
        (
            "def make(n: int) -> list[int]:\n"
            "    return [n]\n"
            "\n"
            "\n"
            "x = make(21)\n"
            "\n"
            "\n"
            "def read() -> list[int]:\n"
            "    return x\n"
            "\n"
            "\n"
            "print(read() is x)\n"
        ),
    )


def test_annotated_constructor_instance_shares_identity(tmp_path: Path) -> None:
    """The #1715 acceptance case: a mutation through one reader is visible
    to the others, and the constructor runs once."""
    differential(
        tmp_path,
        "modinst.py",
        (
            "class Rec:\n"
            "    name: str\n"
            "\n"
            "    def __init__(self, name: str):\n"
            "        self.name = name\n"
            "\n"
            "\n"
            "r: Rec = Rec('abc')\n"
            "\n"
            "\n"
            "def mutate() -> None:\n"
            "    r.name = 'xyz'\n"
            "\n"
            "\n"
            "def get() -> str:\n"
            "    return r.name\n"
            "\n"
            "\n"
            "print(get())\n"
            "mutate()\n"
            "print(get())\n"
        ),
    )


def test_annotated_call_result_runs_once(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "annonce.py",
        (
            "def compute() -> int:\n"
            "    print('compute runs')\n"
            "    return 42\n"
            "\n"
            "\n"
            "x: int = compute()\n"
            "\n"
            "\n"
            "def read() -> int:\n"
            "    return x\n"
            "\n"
            "\n"
            "print(read())\n"
            "print(read())\n"
        ),
    )


def test_bare_constructor_instance_shares_identity(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "bareinst.py",
        (
            "class Rec:\n"
            "    name: str\n"
            "\n"
            "    def __init__(self, name: str):\n"
            "        self.name = name\n"
            "\n"
            "\n"
            "r = Rec('abc')\n"
            "\n"
            "\n"
            "def mutate() -> None:\n"
            "    r.name = 'xyz'\n"
            "\n"
            "\n"
            "def get() -> str:\n"
            "    return r.name\n"
            "\n"
            "\n"
            "print(get())\n"
            "mutate()\n"
            "print(get())\n"
        ),
    )


def test_module_instance_rebind_through_global(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "modrebind.py",
        (
            "class Rec:\n"
            "    name: str\n"
            "\n"
            "    def __init__(self, name: str):\n"
            "        self.name = name\n"
            "\n"
            "\n"
            "r: Rec = Rec('first')\n"
            "\n"
            "\n"
            "def rebind() -> None:\n"
            "    global r\n"
            "    r = Rec('second')\n"
            "\n"
            "\n"
            "print(r.name)\n"
            "rebind()\n"
            "print(r.name)\n"
        ),
    )


def test_annotated_bool_call_lowers(tmp_path: Path) -> None:
    """A bool call result is a module slot like the other scalars: bools
    share the i64 storage class, so the one call result serves every read
    instead of fencing or replaying the call."""
    differential(
        tmp_path,
        "boolcall.py",
        "def pick() -> bool:\n    return True\nb: bool = pick()\n\n\n"
        "def read() -> bool:\n    return b\n\n\nprint(read())\n",
    )


def test_annotated_bytes_call_lowers(tmp_path: Path) -> None:
    """A bytes call result takes the copy-shaped str storage class: bytes
    are immutable, so the one stored value keeps CPython semantics."""
    differential(
        tmp_path,
        "bytescall.py",
        "def pick() -> bytes:\n    return b\"xy\"\nb: bytes = pick()\n\n\n"
        "def read() -> bytes:\n    return b\n\n\nprint(read())\n",
    )


def test_instance_assign_interleaved_with_script_statements(tmp_path: Path) -> None:
    """#1715: a module-level class-instance assign after the first script
    statement binds the global slot too, and the constructor runs at the
    assignment's textual position - not hoisted to module init.
    """
    differential(
        tmp_path,
        "interleaved.py",
        (
            "class Tracer:\n"
            "    def __init__(self, tag: str) -> None:\n"
            '        print("init", tag)\n'
            "        self.tag: str = tag\n"
            "\n"
            "\n"
            'print("before")\n'
            'first = Tracer("one")\n'
            'print("middle")\n'
            'second = Tracer("two")\n'
            'print("after")\n'
            "\n"
            "\n"
            "def read() -> None:\n"
            "    print(first.tag, second.tag)\n"
            "\n"
            "\n"
            "read()\n"
        ),
    )


def test_instance_assign_mutated_across_calls(tmp_path: Path) -> None:
    """#1715: the one-object identity holds - a mutation through one reader
    is visible to every other reader.
    """
    differential(
        tmp_path,
        "mutated.py",
        (
            "class Counter:\n"
            "    def __init__(self) -> None:\n"
            "        self.count: int = 0\n"
            "\n"
            "    def add(self) -> None:\n"
            "        self.count = self.count + 1\n"
            "\n"
            "\n"
            'print("boot")\n'
            "counter = Counter()\n"
            "\n"
            "\n"
            "def bump() -> None:\n"
            "    counter.add()\n"
            "\n"
            "\n"
            "def show() -> None:\n"
            "    print(counter.count)\n"
            "\n"
            "\n"
            "bump()\n"
            "bump()\n"
            "show()\n"
        ),
    )


def test_call_with_tuple_literal_argument(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "tuplearg.py",
        (
            "def make(pair: tuple[int, int]) -> int:\n"
            "    return pair[0] + pair[1]\n"
            "\n"
            "\n"
            "result = make((3, 4))\n"
            "\n"
            "\n"
            "def read() -> int:\n"
            "    return result\n"
            "\n"
            "\n"
            "print(read())\n"
        ),
    )


def test_call_with_tuple_and_scalar_arguments(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "mixedargs.py",
        (
            "def make(pair: tuple[int, int], extra: int) -> int:\n"
            "    return pair[0] + pair[1] + extra\n"
            "\n"
            "\n"
            "result = make((3, 4), 10)\n"
            "\n"
            "\n"
            "print(result)\n"
        ),
    )


def test_call_result_object_identity_through_slot(tmp_path: Path) -> None:
    differential(
        tmp_path,
        "objid.py",
        (
            "class Box:\n"
            "    def __init__(self, pair: tuple[int, int]) -> None:\n"
            "        self.pair = pair\n"
            "\n"
            "\n"
            "def make(pair: tuple[int, int]) -> Box:\n"
            "    return Box(pair)\n"
            "\n"
            "\n"
            "box = make((1, 2))\n"
            "\n"
            "\n"
            "def read() -> tuple[int, int]:\n"
            "    return box.pair\n"
            "\n"
            "\n"
            "print(read())\n"
        ),
    )
