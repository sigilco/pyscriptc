"""`typed_loads(Model, text)` — the explicit typed-parse spelling.

The compile-native layer's honest shape: the model type is an ordinary
first argument, not annotation magic CPython cannot see. Under CPython the
same file runs the pure-Python hydrate in the pyscriptc package; the
compiler lowers the identical call natively — the tests oracle-compare
the two worlds byte-for-byte.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import tests.test_gates as gates
from tests.test_gates import ROOT, compile_run, write_case

ENV = {**gates.os.environ, "PYTHONPATH": str(ROOT / "src")}


def oracle(path: Path, func: str, args: str = "[]") -> str:
    """The CPython run of the same file, with the worktree's pyscriptc
    package importable — the compat surface ships in the one package."""
    source = (
        "import importlib.util\n"
        f"spec = importlib.util.spec_from_file_location('mod', r'{path}')\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        f"value = mod.{func}(*{args})\n"
        "print('%.17g' % value if isinstance(value, float) else value)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", source],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
        encoding="latin-1",
        check=True,
    )
    return proc.stdout


MODEL = """
import json
from dataclasses import dataclass, field
from typing import Optional
from pyscriptc import typed_dumps, typed_loads


@dataclass
class Nested:
    tag: str = "x"
    count: int = 0


@dataclass
class User:
    name: str
    age: int = 0
    nick: Optional[str] = None


@dataclass
class Wrapper:
    user: User
    seq: int = 0

%s
"""


def run_case(
    tmp_path: Path, name: str, body: str, model: str = MODEL
) -> tuple[subprocess.CompletedProcess[str], str, Path]:
    path = write_case(tmp_path, name, model % body)
    got = compile_run(tmp_path, path, "f")
    want = oracle(path, "f")
    return got, want, path


def check(tmp_path: Path, name: str, body: str, model: str = MODEL) -> None:
    got, want, path = run_case(tmp_path, name, body, model)
    assert got.returncode == 0, got.stderr
    assert got.stdout == want, f"compiled {got.stdout!r} != oracle {want!r}"


def test_flat_model_parse_byte_exact(tmp_path: Path) -> None:
    check(
        tmp_path,
        "tl_flat.py",
        "def f() -> int:\n"
        '    u = typed_loads(User, \'{"name": "quim", "age": 3}\')\n'
        '    print("name:", u.name)\n'
        '    print("age:", u.age)\n'
        "    return 0\n",
    )


def test_defaults_fill_and_extra_keys_skip(tmp_path: Path) -> None:
    check(
        tmp_path,
        "tl_defaults.py",
        "def f() -> int:\n"
        '    u = typed_loads(User, \'{"name": "q", "extra": [1, 2]}\')\n'
        '    print("age:", u.age)\n'
        "    return 0\n",
    )


def test_missing_required_raises_in_both_worlds(tmp_path: Path) -> None:
    check(
        tmp_path,
        "tl_missing.py",
        "def f() -> int:\n"
        "    try:\n"
        "        typed_loads(User, '{\"age\": 1}')\n"
        '        print("no raise")\n'
        "    except ValueError:\n"
        '        print("missing raises")\n'
        "    return 0\n",
    )


def test_explicit_null_fills_optional(tmp_path: Path) -> None:
    check(
        tmp_path,
        "tl_null.py",
        "def f() -> int:\n"
        '    u = typed_loads(User, \'{"name": "q", "nick": null}\')\n'
        '    print("nick:", u.nick)\n'
        "    return 0\n",
    )


def test_nested_model_parses_into_the_child(tmp_path: Path) -> None:
    check(
        tmp_path,
        "tl_nested.py",
        "def f() -> int:\n"
        '    w = typed_loads(Wrapper, \'{"user": {"name": "q", "age": 7}, "seq": 2}\')\n'
        '    print("name:", w.user.name)\n'
        '    print("age:", w.user.age)\n'
        '    print("seq:", w.seq)\n'
        "    return 0\n",
    )


def test_non_object_raises(tmp_path: Path) -> None:
    check(
        tmp_path,
        "tl_nonobject.py",
        "def f() -> int:\n"
        "    try:\n"
        "        typed_loads(User, '[1, 2]')\n"
        '        print("no raise")\n'
        "    except ValueError:\n"
        '        print("non-object raises")\n'
        "    return 0\n",
    )


def test_bare_import_passes_through_to_the_ordinary_lane(tmp_path: Path) -> None:
    # A bare `import pyscriptc` is not a compat spelling: the interception
    # leaves it untouched and the ordinary module machinery answers — the
    # same island-lane verdict any unknown import reads.
    path = write_case(
        tmp_path,
        "tl_bare.py",
        "import pyscriptc\n\n\ndef f() -> int:\n    return 0\n",
    )
    got = compile_run(tmp_path, path, "f")
    assert "not in the closed import table" in got.stderr


def test_unknown_member_passes_through_to_the_ordinary_lane(tmp_path: Path) -> None:
    # `from pyscriptc import compile` names no compat spelling: the member
    # stays on the import and the ordinary machinery answers it.
    path = write_case(
        tmp_path,
        "tl_unknown.py",
        "from pyscriptc import compile\n\n\ndef f() -> int:\n    return 0\n",
    )
    got = compile_run(tmp_path, path, "f")
    assert "not in the closed import table" in got.stderr


def test_computed_type_token_fences(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "tl_computed.py",
        MODEL % "def f() -> int:\n    u = typed_loads([User][0], '{}')\n    return 0\n",
    )
    got = compile_run(tmp_path, path, "f")
    assert got.returncode != 0
    assert "bare class name" in got.stderr


def test_dumps_writes_the_wire_shape(tmp_path: Path) -> None:
    check(
        tmp_path,
        "tl_dumps.py",
        "def f() -> int:\n    u = User(name='quim', age=3)\n    print(typed_dumps(u))\n    return 0\n",
    )


def test_dumps_nested_models_recurse(tmp_path: Path) -> None:
    check(
        tmp_path,
        "tl_dumps_nested.py",
        "def f() -> int:\n"
        "    w = Wrapper(user=User(name='q', age=1), seq=2)\n"
        "    print(typed_dumps(w))\n"
        "    return 0\n",
    )


def test_round_trip_byte_exact(tmp_path: Path) -> None:
    check(
        tmp_path,
        "tl_roundtrip.py",
        "def f() -> int:\n"
        "    u = User(name='quim', age=3, nick='q')\n"
        "    wire = typed_dumps(u)\n"
        "    back = typed_loads(User, wire)\n"
        '    print("same:", back.name == u.name and back.age == u.age and back.nick == u.nick)\n'
        "    return 0\n",
    )


def test_dumps_non_model_fences(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "tl_dumps_scalar.py",
        MODEL % "def f() -> int:\n    print(typed_dumps({'a': 1}))\n    return 0\n",
    )
    got = compile_run(tmp_path, path, "f")
    assert got.returncode != 0
    assert "expected a model instance" in got.stderr


def test_scalar_root_roundtrip(tmp_path: Path) -> None:
    """Scalar and scalar-list roots: typed_loads parses them, typed_dumps
    writes them, and the two worlds answer byte-identically."""
    body = (
        "def f() -> int:\n"
        "    xs = typed_loads(list[int], '[1, 2, 3]')\n"
        "    print(len(xs), xs[2])\n"
        '    ss = typed_loads(list[str], \'["a", "b"]\')\n'
        "    print(len(ss), ss[1])\n"
        "    n = typed_loads(int, '42')\n"
        "    print(n)\n"
        "    s = typed_loads(str, '\"hello\"')\n"
        "    print(s)\n"
        "    print(typed_dumps(xs))\n"
        "    return 0\n"
    )
    path = write_case(tmp_path, "tl_scalar_roots.py", MODEL % body)
    got = compile_run(tmp_path, path, "f")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "f")


ALIASED = """import json
from dataclasses import dataclass
from typing import Annotated, Optional
from pyscriptc import AfterValidator, Field, typed_loads

def positive(v: int) -> int:
    if v <= 0:
        raise ValueError("not positive")
    return v

@dataclass
class Account:
    user_age: Annotated[int, Field(alias="userAge"), AfterValidator(positive)]
    name: str = "anon"

%s
"""


def test_alias_and_validator_weave_through_typed_loads(tmp_path: Path) -> None:
    check(
        tmp_path,
        "tl_alias_validator.py",
        "def f() -> int:\n"
        "    a = typed_loads(Account, '{\"userAge\": 3}')\n"
        "    print(a.user_age, a.name)\n"
        "    return 0\n",
        model=ALIASED,
    )


def test_validator_raises_in_both_worlds(tmp_path: Path) -> None:
    check(
        tmp_path,
        "tl_validator_raise.py",
        "def f() -> int:\n"
        "    try:\n"
        "        typed_loads(Account, '{\"userAge\": -2}')\n"
        '        print("no raise")\n'
        "    except ValueError:\n"
        '        print("raised")\n'
        "    return 0\n",
        model=ALIASED,
    )


def test_alias_only_wire_key(tmp_path: Path) -> None:
    check(
        tmp_path,
        "tl_alias_only.py",
        "def f() -> int:\n"
        "    try:\n"
        "        typed_loads(Account, '{\"user_age\": 3}')\n"
        '        print("no raise")\n'
        "    except ValueError:\n"
        '        print("field name is not the wire key")\n'
        "    return 0\n",
        model=ALIASED,
    )
