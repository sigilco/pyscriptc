"""Compile-time class tokens in the executor's value domain (issue #1774).

A ClassToken stands for a class object at compile time so decorator bodies
touching `cls.__name__`/`cls.__qualname__` evaluate. Tokens never arise
from user spellings — a consumer synthesizes them — so the tests drive the
executor directly: hand-built IR bodies of the shape a statically applied
decorator lowers to, and direct evaluate_in probes.
"""

from __future__ import annotations

from pyscriptc.ctfe import MISSING, ClassToken, ExecEnv, evaluate_in, execute_function, materialize


def _str_const(text: str) -> dict:
    return {"kind": "const", "type": {"kind": "str"}, "value": text}


def _attr(owner: dict, name: str) -> dict:
    return {"kind": "attr", "name": name, "value": owner}


def _name(ident: str) -> dict:
    return {"kind": "name", "id": ident}


def _env_with(**bindings: object) -> ExecEnv:
    env = ExecEnv()
    env.store.update(bindings)
    return env


def test_token_name_attributes_answer_strings() -> None:
    token = ClassToken("Model", qualname="app.Model")
    env = _env_with(cls=token)
    assert evaluate_in(_attr(_name("cls"), "__name__"), env) == "Model"
    assert evaluate_in(_attr(_name("cls"), "__qualname__"), env) == "app.Model"


def test_qualname_defaults_to_the_name() -> None:
    token = ClassToken("Solo")
    assert token.qualname == "Solo"


def test_unknown_token_attributes_refuse() -> None:
    env = _env_with(cls=ClassToken("Model"))
    assert evaluate_in(_attr(_name("cls"), "__fields__"), env) is MISSING
    assert evaluate_in(_attr(_name("cls"), "anything"), env) is MISSING


def test_attr_reads_off_non_tokens_refuse() -> None:
    env = _env_with(x=5, s="text", xs=[1])
    for ident in ("x", "s", "xs"):
        assert evaluate_in(_attr(_name(ident), "__name__"), env) is MISSING


def test_token_equality_is_identity() -> None:
    one = ClassToken("Model")
    other = ClassToken("Model")
    assert one == one
    assert one != other  # same name, different tokens — identity semantics
    env = _env_with(a=one, b=one, c=other)
    node = {"kind": "compare", "op": "==", "left": _name("a"), "right": _name("b")}
    assert evaluate_in(node, env) is True
    node = {"kind": "compare", "op": "==", "left": _name("a"), "right": _name("c")}
    assert evaluate_in(node, env) is False


def test_tokens_key_registration_tables() -> None:
    token = ClassToken("Model")
    table: dict = {}
    table[token] = "handler"
    env = _env_with(registry=table, cls=token)
    node = {"kind": "subscript", "value": _name("registry"), "index": _name("cls")}
    assert evaluate_in(node, env) == "handler"


def test_tokens_are_truthy() -> None:
    env = _env_with(cls=ClassToken("Model"))
    node = {"kind": "unary", "op": "not", "operand": _name("cls")}
    assert evaluate_in(node, env) is False


def test_str_of_a_token_refuses() -> None:
    # The host repr is not the class spelling — a wrong answer is worse
    # than a refusal.
    token = ClassToken("Model")
    fns = {
        "deco": (
            ["cls"],
            [
                {
                    "kind": "return",
                    "value": {
                        "kind": "call",
                        "callee": {"kind": "builtin", "name": "str"},
                        "args": [_name("cls")],
                    },
                }
            ],
        )
    }
    assert execute_function("deco", [token], fns) is MISSING


def test_str_of_a_container_embedding_a_token_refuses() -> None:
    token = ClassToken("Model")
    fns = {
        "deco": (
            ["cls"],
            [
                {
                    "kind": "return",
                    "value": {
                        "kind": "call",
                        "callee": {"kind": "builtin", "name": "str"},
                        "args": [{"kind": "list", "elems": [_name("cls")]}],
                    },
                }
            ],
        )
    }
    assert execute_function("deco", [token], fns) is MISSING


def test_decorator_shaped_execution_end_to_end() -> None:
    # The fold's target shape: register(cls) reads cls.__name__ and keys a
    # module table with it — the mutation lands in the caller-owned globals.
    token = ClassToken("UserModel")
    fns = {
        "register": (
            ["cls"],
            [
                {
                    "kind": "setitem",
                    "container": {
                        "kind": "call",
                        "callee": {"kind": "builtin", "name": "global_get"},
                        "args": [_str_const("REGISTRY")],
                    },
                    "index": _attr(_name("cls"), "__name__"),
                    "value": _name("cls"),
                }
            ],
        )
    }
    registry: dict = {}
    globals_table = {"REGISTRY": registry}
    result = execute_function("register", [token], fns, globals_table)
    assert result is None  # fallthrough — the mutation is the point
    assert registry.get("UserModel") is token


def test_materialize_refuses_tokens_structurally() -> None:
    span = {"file": "probe.py", "line": 1, "col": 1, "endLine": 1, "endCol": 2}
    assert materialize(ClassToken("Model"), span) is MISSING
    assert materialize([1, ClassToken("Model")], span) is MISSING
    assert materialize({"k": ClassToken("Model")}, span) is MISSING
