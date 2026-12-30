# Writing idiomatic native Python for pyscriptc

Agent-facing companion of the docs guide: `docs/guide/typing.md` (the per-construct table with probed fences).
Read this before writing or editing Python that must compile with pyscriptc, and keep it current when diagnostics or erasures change (the PR checklist "docs updated if API/ABI/behavior changed" covers it).

## The rule set

1. Annotations drive lowering; they are not stripped.
Types are erased at compile time (no type objects, no annotation tables in the binary), but every annotation is read by the checker and the lowerer and decides the emitted code.
A missing annotation is a fence (`PS1001`), not an inferred `Any`.
2. `typing` and `typing_extensions` are annotation-only modules.
Importing them is free and they never appear in the binary.
Never use a typing name as a value: `cast(...)`, `get_type_hints(...)`, `Annotated[...]` outside an annotation all fence with `PS2002`. The one exception is the `NewType` declaration and constructor: `UserId = NewType("UserId", int)` binds a zero-cost phantom type over a scalar base or another NewType, and `UserId(x)` retypes its one argument at compile time; a bare NewType name read as a value still fences.
Frame it exactly that way in answers and commits: typing is how to lower, not a module that fails.
3. Annotate every binding before use.
`counts: dict[str, int] = {}` lowers, `counts = {}` fences `PS1001`.
A local first bound to a value cannot be widened later; declare the optional up front: `p: Path | None = None`.
4. Unions are closed and narrowable.
`T | None`, `Optional[T]`, `Union[T, None]` lower to a tagged optional.
`object | None` is the same type as `object`: the dynamic sum already contains `None`, so return `None` directly.
`A | B` over supported scalar, list, dict and class arms lowers to a closed tagged union; `A | B | None` wraps that union in a tagged optional. Tuple, set, nested-union and other unnarrowable arms keep the erasure or the `PS1102` optional fence.
5. Narrow with `is None` / `is not None`, and combine with `and`, `or`, early returns and loops; it all lowers.
`isinstance` narrowing lowers for closed union arms and bare class patterns, but `isinstance` still takes scalar and class names only, never generics (`isinstance(v, list[int])` fences `PS2001`).
6. Iteration shapes are erased to list forms.
`Iterator[int]`, `Iterable[int]`, `Sequence[int]`, `Generator[int, None, None]` all lower in annotations.
Spell them from `typing` or `collections.abc` in any import shape (`from`, `import collections.abc`, an alias, `if TYPE_CHECKING:`); `collections.abc` is annotation-only like `typing` (issue #412).
`Mapping[K, V]` and `MutableMapping` erase to `dict[K, V]`, `MutableSequence[T]` and `Collection[T]` to `list[T]`, `AbstractSet[T]` and `MutableSet[T]` to `set[T]`; the argument must be that concrete container.
7. Generic helpers use the PEP 484 spelling.
`T = TypeVar("T")` at module level plus `def first(xs: list[T]) -> T` monomorphizes per call site, over scalars and user classes alike.
`T | None`, `Callable[[T], U]`, a TypeVar key in `dict[K, V]` / `Mapping[K, V]`, a TypeVar field of a tuple (`tuple[T, int]`) and the homogeneous `tuple[T, ...]` monomorphize the same way; a bound `TypeVar` erases to its bound, and the bound may name a user class the module declares below the TypeVar; constraints and variance flags (`infer_variance` too) are accepted and not enforced.
PEP 695 `def f[T](...)` fences (`PS1106`); `ParamSpec` and `TypeVar(..., default=...)` fence.
A generic helper may carry the `@specialize` marker of the `pyscriptc._annotations` shadow module (`from pyscriptc._annotations import specialize`): it states the intent that the helper is monomorphized per call site, which is already what happens, and it changes nothing the definition means. The marker is checked, not ignored: marked on a definition that is not generic, it fences `PS1207`. `pyscriptc compile FILE --specializations` prints the copies the compiler emitted for the marked definitions.
8. Abstract and structural bases erase.
`class Shape(ABC)`, `@abstractmethod`, `Protocol` bases, `@overload` stubs: runtime metaclass machinery erases, while declaration-only methods and properties are compile-time contracts. Protocols and unimplemented abstract classes cannot instantiate. Nominal primary-chain subclasses and structural method/property implementors dispatch closed-world through the contract; Protocol data attributes, secondary-base views, `@runtime_checkable` and runtime class objects stay unsupported.
`NamedTuple` and `TypedDict` class bases fence (`PS2002`); use `@dataclasses.dataclass` or a plain `dict[K, V]`.
9. `Literal` and `Self` fence.
Use a plain `str` parameter for modes and the class name (quoted only inside its own body before definition is fine for classes, but prefer `from __future__ import annotations`) for fluent returns.
`Final`, `ClassVar`, `Annotated` unwrap to their inner annotation and lower; a bare `X: Final = value` takes the value's type (module, function and plain-class scope; a dataclass body fences it).
10. `TYPE_CHECKING` bodies never lower and their imports stay erased; use the guard for annotation-only imports.
`from __future__ import annotations` is accepted and avoids forward-reference fences (`PS1105`) for self-referencing classes.
Declare every plain-class instance field in the class body (`x: T`); a bare `self.x` write is not the declaration.
11. Runtime introspection is island material, not a typing failure.
`get_type_hints`, `__annotations__` reads, `inspect.signature`, `**kwargs` forwarding fence with `PS2002` naming the island lane; when a script needs them, say "this routes to the island under `--fallback=cpython`", not "typing is unsupported".
12. When a fence appears, the first fence is the cause and the rest are cascades; fix the first, then re-run `pyscriptc coverage FILE`.
`pyscriptc explain <CODE>` names the typed idiom where one exists.

## Where each fact lives (do not duplicate)

- Per-construct detail with probed fences: `docs/guide/typing.md`.
- Live per-module/per-builtin status: the compat site data (`compat/data/*.json`), never markdown tables.
- Deliberate runtime differences: `docs/reference/divergences.md` (typing-relevant: 14).
- Gap ledger: `compat/data/what_will_fail.json` (generated, never hand-edited).
- Probe definitions: `scripts/support_data.toml` (the `typing` row); the drift tests fail when the compiler moves under them.
