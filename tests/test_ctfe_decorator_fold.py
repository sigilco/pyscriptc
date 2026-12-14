# SPDX-License-Identifier: Apache-2.0
"""The statically-applied class-decorator fold (issue #1774).

A user class decorator whose observable effect is registration into a
module table executes at compile time: the body is rewritten with the
class's compile-time constants substituted for the `cls.__name__` /
`cls.__qualname__` token surface, lowered and run in the statement
executor, and its table mutations splice into module init right after the
class — program order preserved, so the output matches CPython
byte-exactly. The decorator definition itself leaves the module: the
class object is no runtime value in the subset, so the wrap never had a
runtime spelling (it erased silently before, divergence 53).

Everything outside the v1 shape keeps the erasure exactly as before:
reads of mutable globals, non-identity returns, the class used as a
value, multiple or factory decorators, type-mismatched writes, and bodies
the executor cannot evaluate all fall back without ever making the
compile worse.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import compile_run, write_case

ZIG = shutil.which("zig") is not None

pytestmark = pytest.mark.skipif(not ZIG, reason="zig not on PATH")


def _oracle(source: str) -> str:
    proc = subprocess.run([sys.executable, "-c", source], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def _run(tmp_path: Path, source: str) -> tuple[str, str, int]:
    path = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, path, "probe")
    return got.stdout, got.stderr, got.returncode


def _byte_exact(tmp_path: Path, source: str) -> tuple[str, str, int]:
    stdout, stderr, rc = _run(tmp_path, source)
    assert rc == 0, stderr
    expected = _oracle(source + "\nprobe()\n") + "0\n"
    assert stdout == expected, f"native: {stdout!r} oracle: {expected!r}"
    return stdout, stderr, rc


BASIC = """
REGISTRY: dict[str, str] = {}

def register(cls):
    REGISTRY[cls.__name__] = cls.__qualname__
    return cls

@register
class Ping:
    pass

def probe() -> int:
    print(REGISTRY["Ping"])
    print(len(REGISTRY))
    return 0
"""


def test_the_registration_shape_matches_the_oracle(tmp_path: Path) -> None:
    _byte_exact(tmp_path, BASIC)


def test_the_ps3099_note_is_gone_when_the_fold_fires(tmp_path: Path) -> None:
    _stdout, stderr, rc = _run(tmp_path, BASIC)
    assert rc == 0, stderr
    assert "PS3099" not in stderr


TWO_CLASSES = """
REGISTRY: dict[str, str] = {}

def register(cls):
    REGISTRY[cls.__name__] = cls.__qualname__
    return cls

@register
class First:
    pass

@register
class Second:
    pass

def probe() -> int:
    print(REGISTRY["First"], REGISTRY["Second"], len(REGISTRY))
    return 0
"""


def test_two_classes_accumulate_in_program_order(tmp_path: Path) -> None:
    _byte_exact(tmp_path, TWO_CLASSES)


RUNTIME_MUTATION = """
REGISTRY: dict[str, str] = {}

def register(cls):
    REGISTRY[cls.__name__] = cls.__qualname__
    return cls

@register
class Temp:
    pass

def probe() -> int:
    REGISTRY["Temp"] = "overwritten"
    REGISTRY["runtime"] = "yes"
    print(REGISTRY["Temp"], REGISTRY["runtime"], len(REGISTRY))
    return 0
"""


def test_runtime_mutations_proceed_from_the_baked_state(tmp_path: Path) -> None:
    # The baked initializer is the post-init state; runtime writes inside
    # functions proceed from it exactly like CPython's.
    _byte_exact(tmp_path, RUNTIME_MUTATION)


PRESEEDED = """
REGISTRY: dict[str, str] = {"seed": "kept"}

def register(cls):
    REGISTRY[cls.__name__] = cls.__qualname__
    return cls

@register
class Ping:
    pass

def probe() -> int:
    print(REGISTRY["seed"], REGISTRY["Ping"], len(REGISTRY))
    return 0
"""


def test_a_preseeded_table_keeps_its_initializer(tmp_path: Path) -> None:
    _byte_exact(tmp_path, PRESEEDED)


COMPUTED = """
REGISTRY: dict[str, str] = {}
COUNTERS: dict[str, int] = {}

def register(cls):
    key = cls.__name__
    REGISTRY[key] = key + "!"
    total = 0
    for ch in key:
        total += 1
    COUNTERS[key] = total
    return cls

@register
class Abcd:
    pass

def probe() -> int:
    print(REGISTRY["Abcd"], COUNTERS["Abcd"])
    return 0
"""


def test_computed_keys_and_loop_bodies_execute(tmp_path: Path) -> None:
    _byte_exact(tmp_path, COMPUTED)


CONTAINER_VALUES = """
FIELDS: dict[str, list[str]] = {}

def register(cls):
    FIELDS[cls.__name__] = ["id", "slug"]
    return cls

@register
class Model:
    pass

def probe() -> int:
    print(FIELDS["Model"][0], FIELDS["Model"][1], len(FIELDS["Model"]))
    return 0
"""


def test_container_values_materialize(tmp_path: Path) -> None:
    _byte_exact(tmp_path, CONTAINER_VALUES)


# --- The refusal shapes: everything outside the v1 surface keeps the
# erasure exactly as before — the compile succeeds, the registration
# never happens, and the note says so. CPython would print the
# registration, so these programs diverge exactly the way divergence 53
# documents; the tests pin that the fold did not fire and the compile did
# not get worse.


def _erases(tmp_path: Path, source: str) -> str:
    stdout, stderr, rc = _run(tmp_path, source)
    assert rc == 0, stderr
    assert "PS3099" in stderr
    return stdout


READS_TABLE = """
REGISTRY: dict[str, str] = {}

def register(cls: object) -> object:
    if len(REGISTRY) > 0:
        REGISTRY["key"] = "dupe"
    else:
        REGISTRY["key"] = "first"
    return cls

@register
class Ping:
    pass

def probe() -> int:
    print(len(REGISTRY))
    return 0
"""


def test_a_table_read_inside_the_decorator_refuses(tmp_path: Path) -> None:
    # The body compiles (it never touches the token surface), so the
    # erasure pin is strong: the fold must not fire, the wrap never runs.
    assert _erases(tmp_path, READS_TABLE) == "0\n0\n"


IMPLICIT_NONE = """
REGISTRY: dict[str, str] = {}

def register(cls: object) -> None:
    REGISTRY["key"] = "value"

@register
class Ping:
    pass

def probe() -> int:
    print(len(REGISTRY))
    return 0
"""


def test_a_non_identity_return_refuses(tmp_path: Path) -> None:
    # No `return cls`: CPython rebinds the class name to None, a shape the
    # fold cannot reproduce — the erasure keeps it exactly as before.
    assert _erases(tmp_path, IMPLICIT_NONE) == "0\n0\n"


CLASS_AS_VALUE = """
REGISTRY: dict[str, str] = {}

def helper(x: object) -> object:
    return x

def register(cls: object) -> object:
    helper(cls)
    REGISTRY["key"] = "value"
    return cls

@register
class Ping:
    pass

def probe() -> int:
    print(len(REGISTRY))
    return 0
"""


def test_the_class_used_as_a_value_refuses(tmp_path: Path) -> None:
    assert _erases(tmp_path, CLASS_AS_VALUE) == "0\n0\n"


EFFECTFUL = """
REGISTRY: dict[str, str] = {}

def register(cls: object) -> object:
    print("registering")
    REGISTRY["key"] = "value"
    return cls

@register
class Ping:
    pass

def probe() -> int:
    print(len(REGISTRY))
    return 0
"""


def test_an_unevaluatable_body_refuses(tmp_path: Path) -> None:
    assert _erases(tmp_path, EFFECTFUL) == "0\n0\n"


TWO_DECORATORS = """
REGISTRY: dict[str, str] = {}

def register(cls: object) -> object:
    REGISTRY["key"] = "value"
    return cls

def other(cls: object) -> object:
    return cls

@other
@register
class Ping:
    pass

def probe() -> int:
    print(len(REGISTRY))
    return 0
"""


def test_stacked_decorators_keep_the_erasure(tmp_path: Path) -> None:
    assert _erases(tmp_path, TWO_DECORATORS) == "0\n0\n"


FENCES_LIKE_MASTER = """
REGISTRY: dict[str, str] = {}

def register(cls):
    REGISTRY[cls.__name__] = 42
    return cls

@register
class Ping:
    pass

def probe() -> int:
    print(len(REGISTRY))
    return 0
"""


def test_an_unfoldable_token_body_fences_exactly_like_master(tmp_path: Path) -> None:
    # A token-touching body that is not in the fold shape never compiled
    # in the subset (the cls parameter carries no type) — the fold leaving
    # it alone keeps exactly that refusal.
    _stdout, _stderr, rc = _run(tmp_path, FENCES_LIKE_MASTER)
    assert rc != 0


HELPER_WRITE = """
REGISTRY: dict[str, str] = {}

def _record(name: str, qual: str) -> None:
    REGISTRY[name] = qual

def register(cls):
    _record(cls.__name__, cls.__qualname__)
    return cls

@register
class Ping:
    pass

def probe() -> int:
    print(REGISTRY["Ping"])
    print(len(REGISTRY))
    return 0
"""


def test_a_helper_function_call_folds(tmp_path: Path) -> None:
    _byte_exact(tmp_path, HELPER_WRITE)


HELPER_CHAIN = """
REGISTRY: dict[str, str] = {}

def _write(key: str, value: str) -> None:
    REGISTRY[key] = value

def _record(name: str, qual: str) -> None:
    _write(name, qual)

def register(cls):
    _record(cls.__name__, cls.__qualname__)
    return cls

@register
class Ping:
    pass

def probe() -> int:
    print(REGISTRY["Ping"])
    return 0
"""


def test_a_transitive_helper_chain_folds(tmp_path: Path) -> None:
    _byte_exact(tmp_path, HELPER_CHAIN)


HELPER_BAD_WRITE = """
REGISTRY: dict[str, str] = {}
OTHER: dict[str, str] = {}

def _record(name: str) -> None:
    OTHER["touched"] = name

def register(cls):
    _record(cls.__name__)
    REGISTRY[cls.__name__] = cls.__qualname__
    return cls

@register
class Ping:
    pass

def probe() -> int:
    print(len(REGISTRY))
    print(OTHER["touched"])
    return 0
"""


def test_a_helper_write_into_a_second_table_folds(tmp_path: Path) -> None:
    # OTHER is annotated with a constant initializer, so it is a seeded
    # table the fold tracks — both writes land byte-exactly.
    _byte_exact(tmp_path, HELPER_BAD_WRITE)


HELPER_READS_TABLE = """
REGISTRY: dict[str, str] = {}

def _size() -> int:
    return len(REGISTRY)

def register(cls: object) -> object:
    REGISTRY["key"] = "value"
    if _size() > 100:
        REGISTRY["overflow"] = "yes"
    return cls

@register
class Ping:
    pass

def probe() -> int:
    print(len(REGISTRY))
    return 0
"""


def test_a_helper_reading_a_table_refuses(tmp_path: Path) -> None:
    # The read is a use outside the write-only shape: the compile-time
    # table state cannot know runtime mutations preceding the class.
    assert _erases(tmp_path, HELPER_READS_TABLE) == "0\n0\n"


FACTORY = """
REGISTRY: dict[str, str] = {}

def register(key):
    def decorator(cls):
        REGISTRY[key] = cls.__name__
        return cls
    return decorator

@register("ping")
class Ping:
    pass

@register("pong")
class Pong:
    pass

def probe() -> int:
    print(REGISTRY["ping"], REGISTRY["pong"], len(REGISTRY))
    return 0
"""


def test_a_decorator_factory_folds(tmp_path: Path) -> None:
    _byte_exact(tmp_path, FACTORY)


FACTORY_HELPERS = """
REGISTRY: dict[str, str] = {}

def _write(key: str, value: str) -> None:
    REGISTRY[key] = value

def register(prefix):
    def decorator(cls):
        _write(prefix, cls.__qualname__)
        return cls
    return decorator

@register("svc")
class Service:
    pass

def probe() -> int:
    print(REGISTRY["svc"])
    return 0
"""


def test_a_factory_inner_calling_helpers_folds(tmp_path: Path) -> None:
    _byte_exact(tmp_path, FACTORY_HELPERS)


FACTORY_NONCONST = """
REGISTRY: dict[str, str] = {}

KEY = "ping"

def register(key: str) -> object:
    def decorator(cls: object) -> object:
        REGISTRY[key] = "v"
        return cls
    return decorator

@register(KEY)
class Ping:
    pass

def probe() -> int:
    print(len(REGISTRY))
    return 0
"""


def test_a_factory_with_a_nonconstant_argument_fences_like_master(tmp_path: Path) -> None:
    # KEY is a module global read at the call site: the substitution only
    # answers literal constants, so the fold refuses. A call-shaped
    # decorator never compiled in the subset at all (the erasure only
    # covers bare names), so the refusal is exactly the pre-fold fence.
    _stdout, _stderr, rc = _run(tmp_path, FACTORY_NONCONST)
    assert rc != 0
