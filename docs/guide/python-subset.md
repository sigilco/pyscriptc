---
title: "The Python subset"
description: "What pyscriptc compiles, how to write code inside the subset, and where to check the live support status."
---

pyscriptc compiles the typed subset of Python 3.14.
Code inside the subset becomes a native binary with no interpreter inside.
Code outside it either stops the build with a `PSxxxx` code that names the exact line, or runs through embedded CPython (fallback mode).
An import outside the closed import table routes to the island lane by default, with no flag; a definition the subset cannot express needs fallback mode enabled.
The compiler never guesses.

Check whether your script is inside the subset before compiling:

```bash
pyscriptc coverage script.py
```

`coverage` needs no C toolchain and reports, per line, what would stop the build.
`pyscriptc explain PSxxxx` looks up any code it prints and shows the smallest rewrite that clears it.

## What runs native and what runs on the island

A compiled program has two execution planes and every definition lands on one of them.
Definitions inside the subset lower to native machine code.
Everything else either stops the build with a `PSxxxx` code, or, when fallback mode is on, runs inside the embedded CPython island (see [Libraries and fallback mode](libraries.md)).

The split is decided per module and then propagates: a module whose top level imports something the subset cannot compile has its whole top level planned for the island, and functions in that module that name island-planned imports or unannotated values reaching them are planned there too, transitively through calls (divergence 59).
On a framework-heavy app this compounds fast: on one measured Flask-plus-LLM backend, 41% of the definitions passed the per-definition check in isolation, yet the run-time plane routed 100% of them to the island because untyped framework imports sat at the module top level of every file.
A definition that "compiles in isolation" is not a definition that runs native.

How to tell before you build:

```bash
pyscriptc imports app/        # per import: native, fenced, or island
pyscriptc assess app/         # per definition counts, refusals, and the island policy to add
pyscriptc assess app/ --json  # adds the plane map: island route per function and what demoted it
pyscriptc run --fallback=cpython --report=report.json script.py  # the executed plane map after a run
```

`assess` prints a "Path to the island" section: the exact `[tool.pyscriptc.imports]` lines that route each unsupported import to embedded CPython, each with the import site that forced it.
An import outside the closed import table needs no line there: it routes to the island lane by default, and `assess` reports it as a note.
The `--json` plane map reports, per function, `native` or `island`, plus the `demotedBy` function that pulled each island demotion.
Read the plane map, not the per-definition share: the per-definition share answers "how much of this tree is inside the subset", the plane map answers "what actually runs native", and on a framework-heavy app those differ by the whole framework boundary.

## Programs of more than one file

A single-file compile closes over the modules beside the script, the way `python main.py` resolves them: the script's own directory heads `sys.path`, so a sibling module or package the program imports at module level lowers into the same native binary instead of routing to the island.
The closure is transitive and reach-pruned: only the siblings the program's import graph reaches enter the compile, an unimported file next to the script is never read (a broken or non-importable file there cannot block the compile), and a sibling wins the name over a third-party dependency exactly the way the script's directory heads `sys.path` before site-packages.
A function-local `from sibling import x` is not an import-time edge: it binds through the island the way it always has, so hoisting the import to module level is the rewrite that moves a sibling onto the native plane.
A directory passed to `compile` already compiles as one program; this parity extends the same closure to the single-file spelling.
One exact exception: when the entry module itself falls to the island seed under the fallback tier, the closure disengages and the compile is the single-file compile the program always had - the island seed re-imports what the entry imports through real CPython, and a natively closed sibling would otherwise exist as two divergent copies.
The import policy wins over the closure: `[imports] mod = "island"` keeps a sibling on the island lane exactly as before, and the wildcard island policy excepts only the names pinned native.

## When pyscriptc fits and when it does not

pyscriptc fits typed application code: CLIs, data pipelines, file and protocol processing, parsers, simulation and math cores, background jobs.
The pattern that works is a typed core with all annotations, closed data shapes (`dataclass`, `dict[str, int]`, `list[T]`), imports from the closed stdlib table where they exist, and third-party interaction pushed to explicit boundaries (it routes to the island by default, see [Libraries and fallback mode](libraries.md)).

pyscriptc does not fit, as native code, applications whose structure is runtime reflection:

- **pydantic / attrs / dataclasses-with-validators**: these read annotations at run time to build schemas and validators. A native binary has no `typing` object and no annotation surface to read. Route the models to the island and keep the typed logic around them.
- **Flask, FastAPI and other decorator-routing frameworks**: context proxies (`request`, `g`), decorator-registered route tables and `**kwargs` dispatch are dynamic-object-model patterns the subset refuses, and the route table only exists at run time. The framework part runs on the island or stays on CPython; compile the handlers' typed cores instead.
- **Agent and plugin frameworks (dynamic registries, getattr dispatch, loosely typed message dicts)**: the dispatch is the program. There is no static call graph to lower.
- **C-extension-heavy code** (PyMuPDF, NumPy, database drivers): there is no Python source to lower; these cross the island boundary per call and pay marshalling costs.

The honest test is `pyscriptc assess` on your tree and then the plane map.
If the plane map routes your hot code to the island, pyscriptc gives you a single-file binary that embeds CPython, not a speedup.
If it routes your hot code native, the binary has no interpreter inside and the subset's guarantees hold.

## How to write code that compiles

Annotate every variable and function parameter.
The annotations are the input the compiler works from: a type-checker preflight ([pyrefly](https://pyrefly.org/)) checks them first, then the compiler uses them to build the binary.
A parameter with no annotation is not a dead end: the compiler proves the type every call site agrees on and uses that proof, so an unannotated parameter whose callers all pass the same type still lowers.
A parameter no call site agrees on keeps its `PS1001` fence, and a written annotation always wins over a proof.

```python
def sum_squares(xs: list[int]) -> int:
    total: int = 0
    for x in xs:
        total = total + x * x
    return total


def find(xs: list[str], t: str) -> str | None:
    for x in xs:
        if x == t:
            return x
    return None


def main() -> None:
    counts: dict[str, int] = {"a": 1, "b": 2}
    best: int | None = None
    for v in counts.values():
        if best is None or v > best:
            best = v
    print(sum_squares([1, 2, 3]), best, find(["x"], "x"))
```

The rules that matter most:

- Assign to annotated names.
`counts: dict[str, int] = {}` compiles; `counts = {}` stops with `PS1001`, and every later read of the name stops with `PS2002` because of it.
- Narrow optionals with `is None`.
`best: int | None = None` followed by `if best is None or v > best:` compiles, including inside loops.
- Return `T | None` instead of a sentinel value, then narrow at the call site.
- Type function values with `Callable`: `c: Callable[[int], int] = lambda v: v + 1` compiles and calls through `c` are direct native calls.
- Write generic helpers in the PEP 484 shape: `T = TypeVar("T")` at module level, then `def first(xs: list[T]) -> T`.
The helper is specialized per call-site type, including over your own classes.
- Use `if TYPE_CHECKING:` for imports that only feed annotations (for example `collections.abc` shapes or third-party types).
The branch body is skipped by the compiler and the checker still checks it.
- Prefer `from __future__ import annotations` for self-referencing classes, so annotations resolve without forward-reference refusals.
- Read schema-like data into annotated locals: `d: dict[str, int] = json.loads(s)`, then pull typed fields out of `d`.

`typing` and `typing_extensions` are annotation-only modules.
Importing them is free, but a typing name used as a value (`cast(...)`, `get_type_hints(...)`) stops the build with `PS2002`.
There is no `typing` module object in the binary.

## Annotations and idioms

| Write | What happens |
| --- | --- |
| `list[int]`, `dict[str, int]`, `set[int]`, `tuple[int, str]`, `tuple[int, ...]` | compiles; the annotation fixes the element layout |
| `T \| None`, `Optional[T]` | compiles as a tagged optional; `is None` narrowing drives the branches. `object` and bare `Any` are the exception: their dynamic sum already contains `None`, so adding `\| None` names the same type |
| a local first bound to a bare `None` (`section = None`) whose later bindings prove one type `T` | compiles as `T \| None`: the `None` names no type on its own, but the later `section = name` bindings in the same body do, and the local takes their type (issue [#1370](https://github.com/sigilco/pyscriptc/issues/1370)). The proof needs every later plain `name = v` binding to agree on one `T`: with no other typed binding, with two later bindings that disagree, or with a later binding the compiler cannot type, the `PS1001` fence stands |
| `A \| B` over class arms, `Union[A, B]` | compiles as a tagged union; `isinstance` narrowing projects the arm, and a method call whose name and signature are the same on every arm dispatches on the union tag. Missing members, signature drift, properties, static methods and class methods fence |
| `A \| B` over distinct scalar, list, dict or class arms | compiles as a closed tagged union; `isinstance` narrowing, bare `case T()` class patterns, equality, truthiness, `str`, `repr`, `len` and `bool` dispatch over the runtime arm |
| `A \| B` with an unsupported or nested union arm | compiles as an erased annotation: the slot carries the first arm's layout, and a value of another arm fences at the call site (`PS1003`) |
| `A \| B \| None`, `Union[A, B, None]` over supported arms | compiles as a tagged optional of the tagged union; `None` narrowing, `case T()` and `isinstance` narrowing compose |
| `A \| B \| None`, `Union[A, B, None]` with an unsupported or nested union arm | unsupported (`PS1102`): that optional multi-arm union has no representation |
| `Final`, `Final[int]`, `ClassVar[T]` | the inner annotation compiles; the checker enforces no reassignment. A bare `X: Final = value` takes the value's type at module and function scope and in a plain class body; in a decorated or subclassed class body (a `@dataclass` field) bare `Final` is unsupported (`PS1103`) |
| `Annotated[int, "..."]` | the first argument compiles, the rest is dropped |
| `Callable[[int], int]` | compiles over functions and lambdas; bare `Callable` is unsupported (`PS1104`) |
| `Iterator[int]`, `Iterable[int]`, `Generator[...]`, `Sequence[int]` | compiles (`Sequence[T]` reads as `list[T]`) from `typing` or `collections.abc`, imported directly, as `collections.abc.X`, or under `if TYPE_CHECKING:` |
| `Mapping[K, V]`, `MutableMapping[K, V]`, `MutableSequence[T]`, `Collection[T]`, `AbstractSet[T]`, `MutableSet[T]` | compiles as the concrete container (`dict[K, V]`, `list[T]`, `set[T]`); the argument must be that container, so a `set` passed to a `Collection[T]` parameter is refused (`PS1003`) |
| `collections.abc` or `typing` names used as values (`isinstance(v, Sequence)`, `print(Mapping)`) | unsupported (`PS2002`, or `PS2001` inside `isinstance`); they are annotation-only |
| `TypeVar("T")` generic functions and `Generic[T]` classes | compiles, specialized per call site, including `T \| None`, `Callable[[T], U]`, a TypeVar key in `dict[K, V]` or `Mapping[K, V]`, a TypeVar field of a tuple (`tuple[T, int]`) and the homogeneous `tuple[T, ...]`; a bound `TypeVar` erases to its bound, and the bound may name a user class the module declares below the TypeVar; constraints and variance flags are accepted and not enforced (as in CPython) |
| `X: TypeAlias = T` (PEP 613) | compiles as an erased annotation: the alias binds the name to the type it spells, so an annotation naming `X` lowers as that type |
| an unannotated function parameter whose call sites all agree on one type | compiles: the pin engine proves the one type every call site passes and pins the parameter to it, so the definition lowers without the source naming the annotation (issue [#1305](https://github.com/sigilco/pyscriptc/issues/1305)). The engine runs only when the compile's first pass asks for it: a tree that needs no proof lowers once with no checker server started. A written annotation always wins over a proof; a parameter the call sites disagree on, or that no call site reaches, keeps its `PS1001` fence |
| PEP 695 `def f[T]`, `ParamSpec`, `TypeVar(..., default=...)` | unsupported (`PS1106`, `PS2003`) |
| `Protocol`, `ABC`, `@abstractmethod` | the typing base and decorator erase, but declaration-only methods and properties form compile-time contracts: a Protocol or an unimplemented abstract class cannot instantiate, nominal and structural method/property implementors dispatch closed-world, and Protocol data attributes, `@runtime_checkable` and runtime class objects stay unsupported (divergence 14) |
| `@overload` | the overload declarations erase and the final implementation lowers |
| `@island`, `@specialize` (from `pyscriptc._annotations`) | compiles as a marker, then dropped: the module is annotation-only and inert on plain CPython and PyPy (each decorator returns the definition unchanged), the import is erased like a `typing` import, and a name used as a value fences (`PS2002`). Under `--fallback=cpython` the `@island` marker routes its one definition to embedded CPython on purpose and the compile and `assess` name the routing (`demoted by marked @island` in the plane map). `@specialize` asserts the per-call-site monomorphization the compiler already performs on a generic definition: the marked definition lowers to exactly the copies it would lower to undecorated, and a marked definition whose signature carries no TypeVar (whose class declares no TypeVar parameter) fences `PS1207`. `pyscriptc compile FILE --specializations` prints the report: per marked definition, the copies the compiler emitted and the TypeVar substitution each copy took |

| a base-annotated slot, parameter or return holding a nominal primary-chain subclass (`b: Base = Sub()`, `def make() -> Base: return Sub()`, `def take(b: Base)`) | compiles as the base type; instance methods, properties and instance dunders dispatch on the exact runtime layout closed-world, so added fields, reassignment across the hierarchy and factories over several subclasses work. A secondary base in multiple inheritance is not representation-compatible and stays `PS1003`; incompatible override signatures fence `PS2001` (divergence 70) |
| `class C(NamedTuple)` | compiles as a tuple record: the body's `name: T` fields are the positional fields, `name: T = v` gives a default, and construction, field reads, subscripts and unpack work. `_fields`, `_asdict` and `_replace` are unsupported (the class is not a value, and the methods are not lowered); a method or a class constant in the body is unsupported (`PS1204`) |
| `NamedTuple` as a value, `TypedDict`, `Literal[...]`, `Self` | unsupported; use a `@dataclass`, a plain `dict[K, V]`, an alias, a plain `str`, or the class name |
| `UserId = NewType("UserId", int)` and the `UserId(...)` constructor | compiles as a zero-cost phantom type: the name is a distinct type in every annotation, the representation is the base type's unchanged, and the constructor retypes its one argument at compile time with no runtime cost, the same rule CPython's identity constructor implements. The base is a scalar (`int`, `str`, `float`, `bool`, `bytes`) or another NewType declared above it in the same module, the call string must match the binding name, and a chained constructor takes the parent phantom, not the plain base. A phantom value fills a base-typed slot, a plain base value never fills a phantom slot, one phantom fills another only when its chain walks through that parent phantom, and `list`/`dict`/optional slots carry the proof. `isinstance` against the phantom name stays unsupported because the proof is compile-time metadata with no runtime type object, and a cross-module NewType import falls to the island plane like any module-level alias |
| `Any` as an annotation or container element (`x: Any`, `dict[K, Any]`, `list[Any]`) | compiles as the tagged dynamic value in the builtin and the `typing` spelling: writes box into the closed sum (`None`, `bool`, `int`, `float`, `str`, `list`, `dict`), dynamic uses dispatch on the tag, and a concrete typed read inserts a runtime tag test. A wrong payload raises `TypeError`; use `isinstance(x, T)` when the operation depends on the arm. `Any \| None` and `Optional[Any]` erase to the same sum because `None` is already an arm. A value outside the closed sum fences (`PS2002`) |
| `object` as an annotation (`x: object`, `dict[str, object]`, `list[object]`) | compiles as the same tagged dynamic value as `Any`: the sum of the lowered shapes (`None`, `bool`, `int`, `float`, `str`, `list`, `dict`), so a heterogeneous payload has a type. `object \| None` and `Optional[object]` erase to the same sum, and `isinstance(x, T)` narrows a dynamic value into `T` inside the branch (the row below) |
| `async def` and `await` | compiles; `await asyncio.gather(...)` answers `list[T]` in argument order (the coroutines must share one result type, `PS2002`), so the result annotation is a list |
| `@dataclass` (plain) and `@classmethod`/`@staticmethod` members | `@dataclass` compiles as a native record; a classmethod call (`C.m(...)`, `instance.m(...)`) delivers the defining class as the compile-time class id, so `cls.attr` resolves against that class (a subclass's own-name attribute override is not seen) and `cls.method(...)`/`cls(...)` are static calls against it; using `cls` as a value fences `PS2002` (divergence 10). `staticmethod` lowers plain |
| `dataclasses.dataclass` with no options | compiles as a native record; `frozen=True` and other decorators are unsupported (`PS1201`) |
| `dataclasses.field(default_factory=list/dict/set/callable)` | compiles as a per-instance default: each construction that omits the field calls the factory, so two instances never share a container |
| `dataclasses.field(default=<constant>)` | compiles like the bare `x: T = <constant>` spelling: the constant is the construction default. `metadata=` is accepted and dropped (it names the field for the serializer libraries, never the class's own semantics); `repr=False` and `compare=False` drop the field from the synthesized `__repr__` and `__eq__` like CPython's flags (a `True` value is the default, so it changes nothing); `init=False` takes the field out of the constructor (the generated `__init__` writes the default or calls the factory, and the field needs a default: CPython leaves a default-less field unset, which the record cannot spell); `kw_only=` and `hash=` change the generated class, so they fence (`PS2002`) |
| `dataclasses.field(default_factory=<class name>)` | compiles like the callable-factory spelling: the class is a callable, so every construction that omits the field constructs a fresh instance of it. The annotation must name that class |
| `dataclasses.asdict(instance)` | compiles: the recursion CPython runs at runtime unrolls at compile time over the statically known field list, and the answer is one dict whose values ride the dynamic value representation (the `dict[str, object]` shape). Nested dataclass fields unroll the same way; scalar and str-keyed scalar container fields copy in. Optional or union fields, containers of dataclass instances, nested concrete containers and recursive dataclass shapes fence (`PS2002`) |
| a dataclass extending a dataclass base | compiles: the base's fields lead the constructor and the child's follow, the child regenerates the synthesized `__repr__` and `__eq__` over the whole field list, and `__post_init__` resolves through the MRO (the child's own hook wins; `super().__post_init__()` calls the base's). A base field with a default followed by a required child field fences `PS2002`, CPython's own ordering rule. Any other base (a plain class, an enum) fences (`PS2002`) |
| `__post_init__` on a dataclass | compiles: the hook runs after the fields are set, reading and writing them like any method; an attribute it writes that no field declares fences `PS2001` at the write (declare the field in the class body) |
| an instance field on a plain class | compiles when the class body declares its annotation (`x: T`, optionally with a constant default); a method write to `self.x` without that declaration fences `PS2001` because the record layout is fixed |
| a class attribute a method writes (`x: T = <constant>` plus `self.x = ...` in any method) | compiles: the annotation declares the instance field, the constant seeds the slot before the first write (the CPython class-attribute fallback), and the instance field shadows the class attribute afterwards; `C.x` keeps answering the constant |
| an `Optional` class attribute (`a: int \| None = None`) a method writes | compiles: the attribute seeds the field's tagged cell with `None` or the element, and the write overwrites the cell |
| a fixed-shape tuple default (`a: tuple[int, int] = (1, 2)`) | compiles: the constant elements are stored and replayed per construction, and the shape and the element types must match the annotation (`PS2002`) |
| a fixed-shape tuple class attribute (`a: tuple[int, int] = (1, 2)`) | compiles: the class attribute holds the tuple, `C.a` and `c.a` read it, and the annotation must name the same shape (`PS2002`) |
| a class attribute, a dataclass field default or a parameter default annotated `object` | compiles: the tagged cell has no compile-time constant spelling, so the default lowers as the box call in the class's attribute initializer (and per call site for a parameter default), and `C.a`, `c.a` and the dataclass field read it back the way CPython does |
| `str(v)` and `print(v)` of a value typed `object` | compiles: the runtime's own str form of the cell (the str arm's text, every other arm's repr), the same one `print` uses |
| `v == w` and `v != w` where either side is typed `object` | compiles: numeric arms compare across `bool`/`int`/`float` the way CPython does (`True == 1`), str arms compare by text, and list and dict arms recurse; a scalar or a list/dict display on the other side boxes under the comparison, so `d.get("k") == "x"` and `v == ["./"]` compile |
| `cast(t, v)`, `get_type_hints`, `__annotations__` reads | unsupported (`PS2002`); write the type on an annotated local instead |
| `isinstance(v, list[int])` | unsupported (`PS2001`); runtime checks take scalar and class names only |
| `isinstance(x, T)` on a value typed `object` | compiles for `T` in `int`, `float`, `str`, `bool`, `list`, `dict`: the test is the runtime's tag compare, and the taken branch narrows `x` into `T`, so the value is usable as that type (`x + 1`, `len(x)`, `x.upper()`). The narrowing holds through the branch and past an early return (`if not isinstance(x, int): return 0`), and `assert isinstance(x, T)` proves the arm for the rest of the body. A class target is not an arm of the sum and keeps its `PS2001` fence; a name the branch rebinds loses the proof, and the use after the rebinding fences `PS2004` |
| quoted forward references (`"Node"`) | compiles when the module defines the name by module end; one that never resolves fences (`PS1105`) |
| a class of another module of the same tree, spelled `mod.Thing` | compiles; the qualified spelling resolves through the same export table the call path uses, so `def use(t: mod.Thing)` and `mod.Thing(...)` agree on the class |
| a class whose base does not lower (`class C(Base)` where `Base` is island-defined, typing-shaped, or unresolvable) | fences today (`PS2002 this class base is not lowered`); `assess` surfaces a per-class demotion plan per refusal: the class routes to the island as one unit, the plan names the base, its kind (`island-defined`, `typing`, `enum`, `stdlib`, `cascade`) and the demotion the boxed-class ABI routes (`demotionPlans` in `--json`, the "Class demotion plans" section in text) |

Constructs with runtime meaning beyond their annotation (pydantic models, `attrs` validators, anything that reads annotations at run time) are not typing failures: run them through embedded CPython (fallback mode), see [Libraries and fallback mode](libraries.md).

## Typing levels

Typing is a quality lane: a level says how much of the typing report a project sees, never what compiles.
The four levels are `off`, `basic`, `standard` and `strict`; the default is `standard`.

| Level | What the report shows | PEPs it reports on |
| ----- | --------------------- | ------------------- |
| `off` | no typing findings | none |
| `basic` | missing annotations (`PS1001`) as warnings | PEP 484 function annotations, PEP 526 variable annotations |
| `standard` | missing annotations as warnings, plus the coverage numbers | PEP 484, PEP 526, and the PEP 561 stub resolution the checker preflight proves |
| `strict` | missing annotations and the construct forms (`PS1103`, `PS1104`, `PS1105`, `PS1106`) as errors | PEP 484, PEP 526, PEP 561, and the PEP 585, 604, 647, 695 construct forms |

The levels are reporting emphasis, never new syntax support: a strict level reports the PEP 695 and `ParamSpec` fences more loudly, it does not lower them.

The project default and the per-path lists live in the config:

```toml
[tool.pyscriptc.typing]
mode = "standard"
strict = ["src/core/**"]
```

A file may raise its own level with a pragma comment, which is inert for CPython and for every other tool:

```python
# pyscriptc: typed=strict
```

The pragma may only raise the level over the config, never lower it, so a strict configuration holds: a file that wants less has to be taken out of the strict globs, not downgraded in place.
The findings surface in `pyscriptc infer --report` and `pyscriptc assess`; see [Config](../reference/config.md) for the table.

The report is a floor, not a replay of the compiler: it reads the shapes statically, so it names every annotation the compiler would fence and may name one the compiler later proves away (a local the compiler types from a call result, for instance).
The compiler is still the authority on what compiles; a level never changes that.

For background on the typing system itself, the upstream references are the best source and pyscriptc does not re-explain them:

- [The typing module](https://docs.python.org/3/library/typing.html) and [Type hints cheat sheet](https://mypy.readthedocs.io/en/stable/cheat_sheet_py3.html) from the mypy docs
- [PEP 484](https://peps.python.org/pep-0484/) (type hints), [PEP 526](https://peps.python.org/pep-0526/) (variable annotations), [PEP 544](https://peps.python.org/pep-0544/) (protocols), [PEP 570](https://peps.python.org/pep-0570/) (positional-only parameters), [PEP 585](https://peps.python.org/pep-0585/) (builtin generics), [PEP 604](https://peps.python.org/pep-0604/) (`X | Y` unions), [PEP 647](https://peps.python.org/pep-0647/) (type guards), [PEP 695](https://peps.python.org/pep-0695/) (type parameter syntax)

## Networked and concurrent subsets

The stdlib subsets that touch the outside world keep to a closed surface; each names its divergences in [Divergences from CPython](../reference/divergences.md).

- `selectors`: `DefaultSelector` over the compiled event loop, with `SelectorKey`, `EVENT_READ`/`EVENT_WRITE` and `register`/`unregister`/`modify`/`select`/`get_key`/`close`. `register` takes a bare int fd, not a `fileobj` (the typed socket handle is issue #229), `select()` returns `list[SelectorKey]` rather than CPython's `(key, events)` pairs, and `get_key` of an unregistered fd returns `None` where CPython raises `KeyError`.
- `http.server`: the loopback handler surface (issue #1270). `HTTPServer((host, port), Handler)` with a handler class that extends `BaseHTTPRequestHandler` and defines `do_GET`/`do_HEAD`/`do_POST`/`do_PUT`/`do_DELETE`/`do_PATCH`, plus `send_response`, `send_header`, `end_headers`, `wfile.write`, `rfile.read`, `headers.get` and `self.path`; the server answers `serve_forever`, `handle_request`, `shutdown`, `server_close`, `server_port` and `server_address`. `headers.get` answers `None` for an absent header and the empty string for a present empty one, the runtime answers no `log_message`, and `ThreadingHTTPServer`, `SimpleHTTPRequestHandler` and the `socketserver` mixins fence with `PS2001`.
- `os.kill`/`os.killpg` and `signal`: the parent-side watchdog surface (issue #1244). `os.kill(pid, sig)` and `os.killpg(pgrp, sig)` translate the errno values the way CPython does (`ProcessLookupError`, `PermissionError`); `signal` carries the POSIX constants `SIGKILL`, `SIGTERM`, `SIGINT`, `SIGCONT`, `SIGUSR1` and `SIGUSR2` as plain ints. POSIX hosts only: the wasm and Windows targets refuse the kill calls at compile time, and every handler-registration form (`signal.signal`, `signal.getsignal`, `signal.alarm`, `SIG_DFL`/`SIG_IGN`, the `Signals` enum) fences with `PS2001` because a native binary has no Python handler table.

## What stays unsupported

- Runtime reflection: `inspect.signature`, `getattr` dispatch, annotation reads.
- Typing names used as values: `cast`, `get_type_hints`, `Annotated` outside an annotation, a NewType name read as a bare value.
- Dynamic object model features: `issubclass`, `type(v)`, `vars`, `__import__`.
- Anything not covered above stops the build with a named `PSxxxx` code, never a guess.
The full divergence list is in [Divergences from CPython](../reference/divergences.md).

The dynamic-typing boundary is the design, not a gap waiting to close: annotations are what the compiler builds from. `Any` and `object` carry the closed tagged sum documented above; values outside that sum and reflection over them still stop the build.
This applies to drivers written against a C ABI as much as to application code.
Annotate every slot, carry mixed JSON-shaped data in `dict[str, object]` or `list[object]`, and bind each foreign function through a typed extern manifest with `--ffi` (see the [CLI reference](../reference/cli.md)).
An import that has no Python source, such as your own C module, does not need to be reimplemented in Python: a manifest can claim the module name and link its C sources.

## Where the live status lives

Per-construct, per-builtin, per-module and per-library support status is tracked on the [compat site]({{PYSC_COMPAT_URL}}), fed by the [nightly CI workflow](https://github.com/sigilco/pyscriptc/actions/workflows/nightly.yml), so it cannot go stale the way a page would.
This page states the rules and the known gaps only.

## Scripts as a target

pyscriptc aims at real CLI and automation scripts, and is measured against third-party scripts vendored from public repositories (`benchmarks/real_scripts/`).
A script that stops with a `PSxxxx` code is treated as a signal about the compiler, so corpus scripts are never edited to make them compile.

Common failure modes on real scripts:

- An assignment without an annotation (`files = os.listdir(d)`) stops with `PS1001`, and every later read of the name stops with `PS2002`; the first one is the cause and the rest follow from it.
- A keyword argument to a stdlib call (`shutil.copy(src, dst, follow_symlinks=False)`) stops with `PS2003`.
- An import outside the closed import table (`sqlite3`, `pickle`, third-party) no longer stops the compile: it routes to the island lane (embedded CPython) by default, and `pyscriptc assess` reports it as a note.
Run the definitions that fence instead through fallback mode, see [Libraries and fallback mode](libraries.md).

Related commands:

```bash
pyscriptc assess script.py        # what compiles, what does not, and why
pyscriptc imports script.py       # how each imported module is classified
pyscriptc verify script.py --call main   # run the binary and CPython side by side and diff the output
```
