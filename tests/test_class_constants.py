"""Class-body constants (#732): `name = <fold>` and `name: T = <fold>`.

A class-body assignment whose value folds to a compile-time constant is a
class attribute, not an instance field: `C.name` and `obj.name` (including
`self.name` inside methods) read the constant, instance fields still
shadow it, and ancestors' constants resolve through the MRO. Values that
do not fold, annotation mismatches and instance writes keep their fences.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, run_cli, write_case

from pyscriptc.coverage import build_report
from pyscriptc.lower import lower_source
from pyscriptc.lower._classes_more import _DECO_ERASED_MESSAGE


def _fences(source: str) -> list[dict[str, str]]:
    return lower_source(source, "case.py")["fences"]


def test_annotated_and_plain_constants_lower_clean() -> None:
    module = lower_source(
        'class C:\n    LIMIT: int = 3\n    NAME = "x"\n\n\ndef probe() -> int:\n    return C.LIMIT + len(C.NAME)\n',
        "case.py",
    )
    assert module["fences"] == []


def test_reads_via_class_instance_self_and_inheritance() -> None:
    module = lower_source(
        "class Base:\n"
        '    KIND = "base"\n'
        "\n"
        "\n"
        "class C(Base):\n"
        "    LIMIT: int = 3\n"
        "    NEG = -4\n"
        "    EXPR = 1 + 2\n"
        "\n"
        "    def total(self) -> int:\n"
        "        return self.LIMIT + C.NEG + C.EXPR\n"
        "\n"
        "\n"
        "def probe() -> int:\n"
        "    c: C = C()\n"
        "    return c.total() + len(C.KIND) + len(c.KIND)\n",
        "case.py",
    )
    assert module["fences"] == []


def test_values_with_no_slot_form_keep_the_ps1204_fence() -> None:
    # A tuple and a multi-target assign have no runtime slot form, so they
    # keep the fence and the class routes to the island.
    for stmt in ("x = (1, 2)", "x = y = 3"):
        fences = _fences(f"class C:\n    {stmt}\n")
        assert any(fence["code"] == "PS1204" for fence in fences), (stmt, fences)


def test_an_annotation_mismatch_is_a_type_fence() -> None:
    fences = _fences("class C:\n    x: str = 3\n")
    assert any(fence["code"] == "PS1003" for fence in fences), fences


def test_an_instance_write_to_a_constant_still_fences() -> None:
    fences = _fences("class C:\n    X = 3\n\n\ndef wr(c: C) -> int:\n    c.X = 9\n    return c.X\n")
    assert any(fence["code"] == "PS2001" and "not a field" in fence["message"] for fence in fences), fences


def test_a_dataclass_default_reads_as_a_class_constant() -> None:
    module = lower_source(
        "from dataclasses import dataclass\n"
        "\n"
        "\n"
        "@dataclass\n"
        "class D:\n"
        "    a: int = 7\n"
        '    b: str = "hi"\n'
        "\n"
        "\n"
        "def probe() -> int:\n"
        "    return D.a + len(D.b)\n",
        "case.py",
    )
    assert module["fences"] == []


def test_constants_cross_a_sibling_import(tmp_path: Path) -> None:
    (tmp_path / "defs.py").write_text('class Config:\n    LIMIT: int = 3\n    NAME = "cfg"\n', encoding="utf-8")
    (tmp_path / "__main__.py").write_text(
        "from defs import Config\n\n\nprint(Config.LIMIT, Config.NAME, Config().LIMIT)\n",
        encoding="utf-8",
    )
    report = build_report(tmp_path)
    assert report["fences"] == [], report["fences"]


_PROBE = """
class Base:
    KIND = "base"
    N: int = 1


class C(Base):
    LIMIT: int = 3
    NAME = "x"
    NEG = -4
    EXPR = 1 + 2
    CAT = "a" + "b"
    FLAG = True
    PI = 2.5
    OTHER = Base.N + 1
    OPT: int | None = None

    def describe(self) -> str:
        return f"{self.NAME}:{self.LIMIT}:{C.NEG}:{C.EXPR}"


def probe() -> int:
    print(C.LIMIT, C.NAME, C.NEG, C.EXPR, C.CAT, C.FLAG, C.PI, C.OTHER)
    print(C().LIMIT, C().NAME, C().KIND, C().N, C().OPT is None)
    print(C.OPT is None, C().describe())
    return 0
"""


_RUNTIME_PROBE = """
def make(n: int) -> list[int]:
    return [i * n for i in range(3)]


class Base:
    SHARED = [1, 2]
    KIND = "base"


class C(Base):
    a = make(2)
    b = [x + 1 for x in make(1)]
    c: list[str] = ["p", "q"]
    d = Base.SHARED
    e = len(Base.SHARED)

    def total(self) -> int:
        return len(self.a) + self.e + len(C.c)


def probe() -> int:
    print(C.a, C.b, C.c, C.d, C.e)
    print(C().a, C().d, C().total())
    print(Base.SHARED, Base.KIND)
    seen = C.a
    seen.append(99)
    print(C.a)
    return 0
"""


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_class_constants_match_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "class_constants.py", _PROBE)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_non_constant_class_body_still_fences_the_compile(tmp_path: Path) -> None:
    path = write_case(tmp_path, "fenced.py", "class C:\n    x = (1, 2)\n")
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "fenced.ll"))
    assert got.returncode == 3, got.stdout + got.stderr
    assert "PS1204" in got.stderr


def test_a_call_value_lowers_as_a_runtime_class_attribute() -> None:
    # A scalar-returning pure call folds at compile time now, so the runtime
    # initializer shape only survives for heap values: the list the call
    # builds must materialize once, as one mutable object every read shares.
    module = lower_source(
        "def make(n: int) -> list[int]:\n"
        "    return [i * n for i in range(3)]\n"
        "\n"
        "\n"
        "class C:\n"
        "    a = make(2)\n"
        "\n"
        "\n"
        "def probe() -> int:\n"
        "    return len(C.a)\n",
        "case.py",
    )
    assert module["fences"] == [], module["fences"]
    assert "__clsattr_C" in {record["name"] for record in module["functions"]}, [f["name"] for f in module["functions"]]


def test_runtime_attribute_reads_through_class_instance_and_self() -> None:
    module = lower_source(
        "def f() -> int:\n"
        "    return 7\n"
        "\n"
        "\n"
        "class C:\n"
        "    a = f()\n"
        "\n"
        "    def total(self) -> int:\n"
        "        return self.a + C.a\n"
        "\n"
        "\n"
        "def probe() -> int:\n"
        "    return C().total()\n",
        "case.py",
    )
    assert module["fences"] == [], module["fences"]


def test_a_comprehension_value_lowers() -> None:
    module = lower_source(
        "class C:\n    a = [i * 2 for i in range(3)]\n\n\ndef probe() -> int:\n    return len(C.a)\n",
        "case.py",
    )
    assert module["fences"] == [], module["fences"]


def test_a_slot_storing_type_is_required() -> None:
    # A tuple has no slot form: the fence names the class body statement.
    module = lower_source("class C:\n    a = (1, 2)\n", "case.py")
    assert any(fence["code"] == "PS1204" for fence in module["fences"]), module["fences"]


def test_an_annotated_runtime_attribute_checks_its_annotation() -> None:
    module = lower_source("class C:\n    a: int = (1, 2)\n", "case.py")
    assert any(fence["code"] == "PS1003" for fence in module["fences"]), module["fences"]


def test_the_initializer_runs_before_the_first_read(tmp_path: Path) -> None:
    path = write_case(tmp_path, "init_order.py", _RUNTIME_PROBE)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_a_user_class_decorator_is_erased() -> None:
    module = lower_source(
        "def deco(c: int) -> int:\n"
        "    return c\n"
        "\n"
        "\n"
        "print(deco(1))\n"
        "\n"
        "\n"
        "class C:\n"
        "    def hi(self) -> str:\n"
        '        return "hi"\n'
        "\n"
        "\n"
        "@deco\n"
        "class D(C):\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "\n"
        "def probe() -> str:\n"
        "    return D().hi()\n",
        "case.py",
    )
    assert module["fences"] == [], module["fences"]
    assert module.get("_notes") == [f"note: PS3099 (D): {_DECO_ERASED_MESSAGE}"], module.get("_notes")
    names = {record["name"] for record in module["classes"]}
    assert {"C", "D"} <= names, names
    d = next(record for record in module["classes"] if record["name"] == "D")
    assert d["fields"] == [], d
    assert any(method["name"] == "__init__" for method in d["methods"]), d
    c = next(record for record in module["classes"] if record["name"] == "C")
    assert any(method["name"] == "hi" for method in c["methods"]), c
    assert "deco" in {record["name"] for record in module["functions"]}


def test_a_dataclass_keeps_lowering() -> None:
    module = lower_source(
        "from dataclasses import dataclass\n\n\n@dataclass\nclass P:\n    a: int\n    b: str = 'x'\n",
        "case.py",
    )
    assert module["fences"] == [], module["fences"]


def test_a_stacked_class_decorator_is_erased() -> None:
    module = lower_source(
        "def deco(c: int) -> int:\n    return c\n\n\n@deco\n@deco\nclass C:\n    a: int\n",
        "case.py",
    )
    assert module["fences"] == [], module["fences"]
    assert len(module.get("_notes", [])) == 1 and module["_notes"][0].startswith("note: PS3099 (C):"), module.get(
        "_notes"
    )


def test_a_user_method_decorator_is_erased() -> None:
    module = lower_source(
        "def deco(fn: int) -> int:\n"
        "    print('wrapped')\n"
        "    return fn\n"
        "\n"
        "\n"
        "class C:\n"
        "    @deco\n"
        "    def m(self) -> int:\n"
        "        return 1\n"
        "\n"
        "    @staticmethod\n"
        "    def s() -> int:\n"
        "        return 2\n"
        "\n"
        "    @classmethod\n"
        "    def c(cls) -> int:\n"
        "        return 3\n",
        "case.py",
    )
    assert module["fences"] == [], module["fences"]
    notes = module.get("_notes", [])
    assert len(notes) == 1 and notes[0].startswith("note: PS3099 (m): the method decorator is erased"), notes
    c = next(record for record in module["classes"] if record["name"] == "C")
    kinds = {method["name"] for method in c["methods"]}
    assert {"m", "s", "c"} <= kinds, kinds


def test_a_stacked_method_decorator_is_erased() -> None:
    source = (
        "def deco(fn: int) -> int:\n"
        "    return fn\n"
        "\n"
        "\n"
        "class C:\n"
        "    @deco\n"
        "    @deco\n"
        "    def m(self) -> int:\n"
        "        return 1\n"
    )
    module = lower_source(source, "case.py")
    assert module["fences"] == [], module["fences"]
    assert len(module.get("_notes", [])) == 1 and module["_notes"][0].startswith("note: PS3099 (m):"), module.get(
        "_notes"
    )


def test_a_synthesizing_method_decorator_keeps_the_fence() -> None:
    module = lower_source(
        "import functools\n"
        "\n"
        "\n"
        "class C:\n"
        "    @functools.lru_cache(maxsize=8)\n"
        "    def m(self, n: int) -> int:\n"
        "        return n + 1\n",
        "case.py",
    )
    assert any(fence["code"] == "PS1201" for fence in module["fences"]), module["fences"]
    assert not module.get("_notes"), module.get("_notes")


def test_a_stacked_synthesizing_method_decorator_keeps_the_fence() -> None:
    # The stack would lower undecorated, so the memoization would be lost
    # with it: the whole stack keeps the fence, no erase.
    module = lower_source(
        "import functools\n"
        "\n"
        "\n"
        "def deco(fn: int) -> int:\n"
        "    return fn\n"
        "\n"
        "\n"
        "class C:\n"
        "    @deco\n"
        "    @functools.lru_cache(maxsize=8)\n"
        "    def m(self, n: int) -> int:\n"
        "        return n + 1\n",
        "case.py",
    )
    assert any(fence["code"] == "PS1201" for fence in module["fences"]), module["fences"]
    assert not module.get("_notes"), module.get("_notes")


def test_a_user_module_function_decorator_is_erased() -> None:
    module = lower_source(
        "def deco(fn: int) -> int:\n    print('wrapped')\n    return fn\n\n\n@deco\ndef g() -> int:\n    return 7\n",
        "case.py",
    )
    assert module["fences"] == [], module["fences"]
    notes = module.get("_notes", [])
    assert len(notes) == 1 and notes[0].startswith("note: PS3099 (g): the function decorator is erased"), notes
    assert "g" in {record["name"] for record in module["functions"]}


def test_a_stacked_synthesizing_module_decorator_keeps_the_fence() -> None:
    # The module stack would lower undecorated, so the memoization would
    # be lost with it: the stack keeps its fence, no erase.
    module = lower_source(
        "import functools\n"
        "\n"
        "\n"
        "def deco(fn: int) -> int:\n"
        "    return fn\n"
        "\n"
        "\n"
        "@deco\n"
        "@functools.lru_cache(maxsize=8)\n"
        "def g(n: int) -> int:\n"
        "    return n + 1\n",
        "case.py",
    )
    assert module["fences"], module["fences"]
    assert not module.get("_notes"), module.get("_notes")


def test_a_from_imported_synthesizing_decorator_keeps_the_fence() -> None:
    # `from functools import lru_cache` names the stdlib member even though
    # the member is outside the lowered subset (the import fences): the
    # decorator must not take the erase.
    module = lower_source(
        "from functools import lru_cache\n"
        "\n"
        "\n"
        "class C:\n"
        "    @lru_cache(maxsize=8)\n"
        "    def m(self, n: int) -> int:\n"
        "        return n + 1\n",
        "case.py",
    )
    assert any(fence["code"] == "PS1201" for fence in module["fences"]), module["fences"]
    assert not module.get("_notes"), module.get("_notes")


def test_method_decorators_keep_the_closed_set() -> None:
    module = lower_source(
        "def deco(fn: int) -> int:\n"
        "    return fn\n"
        "\n"
        "\n"
        "class C:\n"
        "    @deco\n"
        "    def m(self) -> int:\n"
        "        return 1\n",
        "case.py",
    )
    assert not any(fence["code"] == "PS1201" for fence in module["fences"]), module["fences"]


def test_user_class_instances_ride_the_class_attribute_slot() -> None:
    # A class-body assignment of a user-class instance has CPython's class
    # dictionary semantics: one object, created once at class creation,
    # shared by reads through the class, through instances, and through
    # `self`, with mutation visible across every read.
    module = lower_source(
        "class Field:\n    def __init__(self) -> None:\n        self.value = 0\n\n\nclass User:\n    id = Field()\n",
        "case.py",
    )
    assert module["fences"] == []


def test_user_class_instance_semantics_byte_match(tmp_path: Path) -> None:
    source = (
        "class Field:\n"
        "    def __init__(self) -> None:\n"
        "        self.value = 0\n"
        "\n"
        "\n"
        "class User:\n"
        "    id = Field()\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    User.id.value = 42\n"
        "    u = User()\n"
        '    print("via class", User.id.value)\n'
        '    print("via instance", u.id.value)\n'
        "    u.id.value = 7\n"
        '    print("shared", User.id.value)\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_declarative_field_shape_byte_matches_with_inheritance(tmp_path: Path) -> None:
    # The Django-model shape: declarative field instances as unannotated
    # class attributes, reads through subclasses resolving to the defining
    # class's one object, and two attributes of one class distinct.
    source = (
        "class Field:\n"
        "    def __init__(self) -> None:\n"
        "        self.value = 0\n"
        '        self.label = ""\n'
        "\n"
        "\n"
        "class Model:\n"
        "    pass\n"
        "\n"
        "\n"
        "class User(Model):\n"
        "    id = Field()\n"
        "    name = Field()\n"
        "\n"
        "\n"
        "class Admin(User):\n"
        "    extra = Field()\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    User.id.value = 1\n"
        '    User.name.label = "n"\n'
        "    a = Admin()\n"
        '    print("id", User.id.value, a.id.value)\n'
        '    print("label", User.name.label, a.name.label)\n'
        '    print("extra", a.extra.value)\n'
        '    print("distinct", User.id is not User.name)\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_set_name_fires_at_class_creation(tmp_path: Path) -> None:
    # The descriptor protocol: every class-body value defining __set_name__
    # is invoked at class creation with the owner class id and the
    # attribute name, before any read of the attribute.
    source = (
        "class Field:\n"
        "    def __init__(self) -> None:\n"
        '        self.name = ""\n'
        "        self.value = 0\n"
        "\n"
        "    def __set_name__(self, owner: object, name: str) -> None:\n"
        "        self.name = name\n"
        "\n"
        "\n"
        "class User:\n"
        "    id = Field()\n"
        "    label = Field()\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        '    print("names", User.id.name, User.label.name)\n'
        "    User.id.value = 5\n"
        "    u = User()\n"
        '    print("shared", u.id.value, u.id.name)\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_set_name_owner_id_registration_byte_matches(tmp_path: Path) -> None:
    # The declarative-registry shape: owner-keyed registration keyed on the
    # compile-time class id, the encoding of divergence 119.
    source = (
        "REGISTRY: dict[int, list[str]] = {}\n"
        "\n"
        "\n"
        "class Field:\n"
        "    def __init__(self) -> None:\n"
        '        self.name = ""\n'
        "\n"
        "    def __set_name__(self, owner: int, name: str) -> None:\n"
        "        self.name = name\n"
        "        if owner not in REGISTRY:\n"
        "            REGISTRY[owner] = []\n"
        "        REGISTRY[owner].append(name)\n"
        "\n"
        "\n"
        "class User:\n"
        "    id = Field()\n"
        "    label = Field()\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    n: int = 0\n"
        "    for k in REGISTRY:\n"
        "        n += len(REGISTRY[k])\n"
        '    print("registered", n, User.id.name)\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_set_name_with_an_unspellable_owner_fences() -> None:
    fences = _fences(
        "class Field:\n"
        "    def __set_name__(self, owner: str, name: str) -> None:\n"
        "        pass\n"
        "\n"
        "\n"
        "class User:\n"
        "    id = Field()\n"
    )
    assert any(fence["code"] == "PS1204" and "__set_name__" in fence["message"] for fence in fences), fences


def test_descriptor_get_set_dispatch_byte_matches(tmp_path: Path) -> None:
    # The instance-side descriptor protocol: `obj.x` answers the __get__
    # call and `obj.x = v` the __set__ call, with the one object the class
    # body created shared across instances.
    source = (
        "class Field:\n"
        "    def __init__(self) -> None:\n"
        '        self.name = ""\n'
        '        self.stored = "empty"\n'
        "\n"
        "    def __set_name__(self, owner: object, name: str) -> None:\n"
        "        self.name = name\n"
        "\n"
        "    def __get__(self, obj: 'Model', objtype: object) -> str:\n"
        '        return "got_" + self.name + "_" + self.stored\n'
        "\n"
        "    def __set__(self, obj: 'Model', value: str) -> None:\n"
        "        self.stored = value\n"
        "\n"
        "\n"
        "class Model:\n"
        "    id = Field()\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    m = Model()\n"
        "    print(m.id)\n"
        '    m.id = "x"\n'
        "    print(m.id)\n"
        "    n = Model()\n"
        "    print(n.id)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_descriptor_inherited_access_byte_matches(tmp_path: Path) -> None:
    # A subclass instance read dispatches with the subclass's own class id
    # for objtype, CPython's type(obj) spelling; the obj parameter typed as
    # the definer's owner accepts the subclass instance through the MRO.
    source = (
        "class Field:\n"
        "    def __init__(self) -> None:\n"
        '        self.stored = "empty"\n'
        "\n"
        "    def __get__(self, obj: 'Base', objtype: object) -> str:\n"
        '        return "v_" + self.stored\n'
        "\n"
        "    def __set__(self, obj: 'Base', value: str) -> None:\n"
        "        self.stored = value\n"
        "\n"
        "\n"
        "class Base:\n"
        "    code = Field()\n"
        "\n"
        "\n"
        "class Sub(Base):\n"
        "    pass\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    s = Sub()\n"
        "    print(s.code)\n"
        '    s.code = "w"\n'
        "    print(s.code)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_descriptor_obj_object_annotation_fences() -> None:
    # An object-typed obj cannot receive the instance today (PS2002): the
    # access fences honestly rather than skipping the promised protocol.
    fences = _fences(
        "class Field:\n"
        "    def __get__(self, obj: object, objtype: object) -> str:\n"
        '        return "x"\n'
        "\n"
        "\n"
        "class Model:\n"
        "    id = Field()\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    m = Model()\n"
        "    print(m.id)\n"
        "    return 0\n"
    )
    assert any(fence["code"] == "PS1204" and "__get__" in fence["message"] for fence in fences), fences


def test_descriptor_objtype_unspellable_fences() -> None:
    fences = _fences(
        "class Field:\n"
        "    def __get__(self, obj: 'Model', objtype: str) -> str:\n"
        '        return "x"\n'
        "\n"
        "\n"
        "class Model:\n"
        "    id = Field()\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    m = Model()\n"
        "    print(m.id)\n"
        "    return 0\n"
    )
    assert any(fence["code"] == "PS1204" and "objtype" in fence["message"] for fence in fences), fences


def test_descriptor_optional_obj_class_access_byte_matches(tmp_path: Path) -> None:
    # The Owner | None spelling: the class-level read dispatches to
    # __get__ with the empty optional, CPython's __get__(None, C).
    source = (
        "from __future__ import annotations\n"
        "\n"
        "class Field:\n"
        "    def __init__(self) -> None:\n"
        '        self.stored = "empty"\n'
        "\n"
        "    def __get__(self, obj: Model | None, objtype: object) -> str:\n"
        "        if obj is None:\n"
        '            return "cls-" + self.stored\n'
        '        return "inst-" + self.stored\n'
        "\n"
        "    def __set__(self, obj: Model | None, value: str) -> None:\n"
        "        self.stored = value\n"
        "\n"
        "\n"
        "class Model:\n"
        "    id = Field()\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    m = Model()\n"
        "    print(m.id)\n"
        '    m.id = "x"\n'
        "    print(m.id)\n"
        "    print(Model.id)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_runtime_attr_reads_an_earlier_class_local(tmp_path: Path) -> None:
    # A runtime-valued class attribute reads a class-local the body already
    # bound: the value resolves through the slot the earlier store wrote, in
    # the initializer's own sequential order — the namespace semantics the
    # class body has in CPython.
    source = (
        "import os\n"
        "\n"
        "class Model:\n"
        "    a = len(os.getcwd())\n"
        "    b = a + 2\n"
        "    c = b * 3\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    print(Model.c)\n"
        "    print(Model.b)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_runtime_attr_read_shadows_the_module_global(tmp_path: Path) -> None:
    # The class namespace wins inside the class body even when a module
    # global of the same name exists: the read binds the class-local slot.
    source = (
        "import os\n"
        "\n"
        'x = len("xxxxxxx")\n'
        "\n"
        "class Model:\n"
        "    x = len(os.getcwd())\n"
        "    y = x + 100\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    print(Model.y)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_forward_class_local_read_keeps_the_fence() -> None:
    # A read of a class-local the body binds only later stays a fence: the
    # slot holds nothing at that point (CPython raises NameError there).
    module = lower_source(
        'class Model:\n    a = len("ab")\n    b = c + 1\n    c = len("xy")\n',
        "case.py",
    )
    assert any("reads the class-local name c" in fence["message"] for fence in module["fences"])


def test_runtime_attr_rebind_appends_in_source_order(tmp_path: Path) -> None:
    source = (
        "import os\n"
        "\n"
        "class Model:\n"
        "    a = len(os.getcwd())\n"
        "    a = a + 1\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    print(Model.a)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_constant_rebind_after_a_runtime_attr_wins_the_reads(tmp_path: Path) -> None:
    source = (
        "import os\n"
        "\n"
        "class Model:\n"
        "    x = len(os.getcwd())\n"
        "    x = 5\n"
        "    y = x + 100\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    print(Model.y, Model.x)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_runtime_rebind_after_a_constant_reads_the_constant(tmp_path: Path) -> None:
    source = (
        "import os\n"
        "\n"
        "class Model:\n"
        "    x = 1\n"
        "    x = len(os.getcwd())\n"
        "    y = x + 100\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    print(Model.y)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_constant_if_inlines_the_taken_branch(tmp_path: Path) -> None:
    source = (
        "class Model:\n"
        "    a = 10\n"
        "    if a > 5:\n"
        "        b = a + 1\n"
        "    else:\n"
        "        b = 0\n"
        "    z = b + 1\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    print(Model.b, Model.z)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_constant_if_false_takes_the_else_branch(tmp_path: Path) -> None:
    source = (
        "class Model:\n"
        '    if "":\n'
        "        c = 1\n"
        "    else:\n"
        "        c = 2\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    print(Model.c)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_constant_if_nested_splices_in_source_order(tmp_path: Path) -> None:
    source = (
        "class Model:\n"
        "    b = 11\n"
        "    c = 2\n"
        "    if b == 11:\n"
        "        if c == 2:\n"
        "            d = 7\n"
        "        else:\n"
        "            d = 8\n"
        "    else:\n"
        "        d = 9\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    print(Model.d)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_constant_if_over_runtime_slot_reads(tmp_path: Path) -> None:
    source = (
        "import os\n"
        "\n"
        "class Model:\n"
        "    a = len(os.getcwd())\n"
        "    if True:\n"
        "        b = a + 1\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    print(Model.b)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_a_non_constant_if_keeps_the_fence() -> None:
    fences = _fences("import os\nclass C:\n    if len(os.getcwd()) > 3:\n        x = 1\n")
    assert any(fence["code"] == "PS1204" and "If in a class body" in fence["message"] for fence in fences), fences


def test_type_checking_guard_inlines_the_else_branch(tmp_path: Path) -> None:
    source = (
        "from typing import TYPE_CHECKING\n"
        "\n"
        "class Model:\n"
        "    if TYPE_CHECKING:\n"
        "        b = 999\n"
        "    else:\n"
        "        b = 2\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    print(Model.b)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_constant_if_defines_a_method(tmp_path: Path) -> None:
    source = (
        "class Model:\n"
        "    if 1 + 1 == 2:\n"
        "        def fast(self) -> int:\n"
        "            return 42\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    m: Model = Model()\n"
        "    print(m.fast())\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout
