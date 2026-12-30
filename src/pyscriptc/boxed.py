"""The boxed per-definition fallback planner (issue #612, island floor Stages 2 and 3).

When a function definition hits a fence, this module decides which execution
plane the definition runs on: native (lowered to LLVM as today) or island
(exec'd inside the embedded CPython interpreter, called through
`ps_island_fn_invoke`). The fallback unit is the definition (plan Decision A):
a definition with zero fences lowers native, unchanged. The module top level
is all-or-nothing too (Decision A, Stage 3): when any module-level statement
fences the whole top level runs island-side as the island seed's body, and
when none fences it lowers native as today.

The planner reads the fence list the lowering pass already produced
(`Fence.function` names the enclosing definition, plan Decision A), so it never
lowers anything itself. Everything in this module is boxed-only code (the
ledger counts `src/pyscriptc/boxed.py` whole); branches in shared compiler
files carry `# boxed:begin` / `# boxed:end` markers.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from pyscriptc.emit._ir import _flag_of, _has, _node_name, _opt_record, _str_map
from pyscriptc.tacc import tacc, tget, thas, tset

# The execution planes of the plane map (plan Decision D).
NATIVE = "native"
ISLAND = "island"

# The entry shim `ps_island_fn_invoke` reads: the dotted name the embedded
# interpreter calls into the module namespace. One island namespace per
# compile, seeded once at init; `fn` is the plain function name inside it.
INVOKE_SYMBOL = "ps_island_fn_invoke"

# The class-side handle: a new reference to the object the island namespace
# holds under one name (issue #628). An island class is callable, so a call
# site reuses `ps_island_fn_invoke`; a class-level attribute read or a class
# taken as a value needs the object first, which this trampoline returns.
DEF_HANDLE_SYMBOL = "ps_island_def_handle"
MOD_DEF_HANDLE_SYMBOL = "ps_island_mod_def_handle"


def _annotation_is_mutable(node: ast.expr | None) -> bool:
    """Whether one parameter annotation is a mutable container (issue #674):
    `list[...]`, `dict[...]` (or bare `dict`), `set[...]` or `bytearray`.
    Scalars, `str` and `bytes` are immutable and stay on the copy-in seam.
    """
    if isinstance(node, ast.Name):
        return node.id in {"list", "dict", "set", "bytearray"}
    if isinstance(node, ast.Subscript):
        value = node.value
        return isinstance(value, ast.Name) and value.id in {"list", "dict", "set", "bytearray"}
    return False


def plane_map(
    fences: list[dict[str, Any]],
    functions: list[dict[str, Any]],
    entry: str | None,
    top_level_island: bool = False,
    demoted_by: dict[str, str] | None = None,
    tree: ast.AST | None = None,
    classes: list[dict[str, Any]] | None = None,
    island_marked: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    """The per-definition plane map from the lowered fence list.

    `fences` are the module's `as_dict()` fences; `functions` the lowered
    records (`name`, `span`); `classes` the class records (`name`, and
    `island` when the lowerer already decided, issue #628). A definition with
    any fence inside it plans island; a definition with none plans native.
    With `top_level_island` (issue #613, Decision A) the whole module body
    runs island-side: the embedded interpreter executes the module body as
    `__main__` instead of the native entry lowering it, the entry's own
    fences dropped with the top level, and every definition rides the seed.

    `island_marked` names the definitions the source marks `@island`
    (issue #1307): they plan island on purpose, per definition, and the
    plane map names the cause.

    Returns the `fallback` summary `debug.py` embeds and the receipt records:
    `{"moduleTopLevel": "native"|"island", "functions": {name: plane, ...},
    "classes": {name: plane, ...}}`.
    """

    fenced: set[str] = set()
    top_import_fences = 0
    top_fence_message = ""
    for fence in fences:
        owner = tget(fence, "function") or tget(fence, "definition")
        if owner is not None:
            fenced.add(owner)
        elif tget(fence, "code") in ("PS2001", "PS2002"):
            message = str(tget(fence, "message") or "")
            # Issue #678: an import outside the closed table island-binds
            # under the fallback tier (`island_policy` default), so the
            # lowerer's fence list never carries it and the compiler keeps
            # the top level native. The coverage pass lowers without that
            # policy and still reports the fence, so the inference must not
            # read it as a top-level trigger. A refused import keeps its
            # own PS2002 wording and still counts.
            if tget(fence, "family") != "import-table" and not thas(message, "is not in the closed import table"):
                top_import_fences += 1
                if not top_fence_message:
                    top_fence_message = message or str(tget(fence, "code") or "")

    if not top_level_island and top_import_fences > 0:
        top_level_island = True
    planes = {}
    for record in functions:
        name = _node_name(record) if isinstance(record, dict) else str(record)
        if name == entry or (name.startswith("__") and name.endswith("__")):
            continue
        tset(planes, name, ISLAND if name in fenced or top_level_island else NATIVE)

    # A class is island when its own definition fences (a decorator, class
    # keywords, a class-body statement, issue #628) or when a fence inside
    # one of its methods names it (`Class.method`). The lowerer passes the
    # decision it made for fences the collect pass never sees, so what
    # `assess` predicts and what the binary does stay one structure.
    class_planes: dict[str, str] = {}
    island_classes: set[str] = set()
    for record in classes or []:
        name = _node_name(record) if isinstance(record, dict) else str(record)
        if isinstance(record, dict) and _has(record, "island"):
            decided = _flag_of(record, "island")
        else:
            decided = None
        if decided is not None:
            is_island = bool(decided)
        else:
            is_island = top_level_island or name in fenced or any(owner.startswith(f"{name}.") for owner in fenced)
        tset(class_planes, name, ISLAND if is_island else NATIVE)
        if is_island:
            island_classes.add(name)

    demotions: dict[str, str] = dict(demoted_by or {})
    # Issue #1307: an `@island`-marked definition plans island on purpose.
    # The marker is per definition, so it routes that one definition and
    # leaves every sibling on its own plane.
    for name in island_marked or ():
        if name in planes:
            tset(planes, name, ISLAND)
            demotions.setdefault(name, "marked @island")
    if top_level_island:
        # Issue #678: an island top level demotes every definition that
        # would otherwise lower native (there is no island-to-native call
        # seam for the seed body). Record the cause per definition so
        # `assess` and the plane map name the top-level fence - usually an
        # untyped import - that collapsed the module's native share.
        reason = (
            f"module top level is island ({top_fence_message})" if top_fence_message else "module top level is island"
        )
        for name in planes:
            if name not in fenced:
                demotions.setdefault(name, reason)
    fn_nodes: dict[str, Any] = {}
    if tree is not None:
        fn_nodes = {
            node.name: node
            for node in getattr(tree, "body", [])
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
    if island_classes and not top_level_island:
        # Issue #628: cascade the island class to the functions that use it
        # (the #620 rule, one step out). The class object and its instances
        # exist only island-side, so a compiled function that names it joins
        # the island instead of crossing the seam through opaque handles.
        for name, node in fn_nodes.items():
            if planes.get(name) != NATIVE:
                continue
            used = sorted(
                child.id for child in ast.walk(node) if isinstance(child, ast.Name) and child.id in island_classes
            )
            if used:
                tset(planes, name, ISLAND)
                demotions.setdefault(name, f"island class {used[0]}")
    if tree is not None and not top_level_island:
        changed = True
        while changed:
            changed = False
            for name, node in fn_nodes.items():
                if planes.get(name) != ISLAND:
                    continue
                for child in ast.walk(node):
                    if isinstance(child, ast.Call) and isinstance(child.func, ast.Name):
                        callee = child.func.id
                        if callee in fn_nodes and planes.get(callee) == NATIVE:
                            tset(planes, callee, ISLAND)
                            if callee not in demotions:
                                tset(demotions, callee, name)
                            changed = True

        # Issue #674: the same demotion as the lowerer's `_boxed_resolve`:
        # a native caller of an island callee with a mutable container
        # parameter joins the island, so the mutation is visible to the
        # caller. The annotation on the parameter is the fact here.
        if tree is not None and not top_level_island:
            changed = True
            while changed:
                changed = False
                for name, node in fn_nodes.items():
                    if planes.get(name) != NATIVE:
                        continue
                    for child in ast.walk(node):
                        if not (isinstance(child, ast.Call) and isinstance(child.func, ast.Name)):
                            continue
                        callee_node = fn_nodes.get(child.func.id)
                        if callee_node is None or planes.get(callee_node.name) != ISLAND:
                            continue
                        if any(_annotation_is_mutable(arg.annotation) for arg in callee_node.args.args):
                            tset(planes, name, ISLAND)
                            demotions.setdefault(
                                name,
                                f"island function {callee_node.name} takes a mutable container argument",
                            )
                            changed = True
                            break

    return {
        "moduleTopLevel": ISLAND if top_level_island else NATIVE,
        "functions": planes,
        "classes": class_planes,
        "topLevelFences": 1 if top_level_island else 0,
        "demotedBy": demotions,
        "islandMarked": sorted(island_marked or ()),
    }


def island_handle_type(name: str) -> dict[str, Any]:
    """The opaque handle type of an island value (issues #553, #628)."""

    return {"kind": "class", "name": name, "handle": True, "island": True}


def island_class_type(name: str) -> dict[str, Any]:
    """The handle type of an island class's class object and its instances.

    One type for both sides of the seam (issue #628): the class taken as a
    value and the instance a call returns are the same opaque handle, so an
    annotated local, a parameter and a call site agree.
    """

    return island_handle_type(f"class {name}")


def island_names(planes: dict[str, Any]) -> list[str]:
    """The definitions the plane map routes to the island, in map order."""

    return [name for name, plane in _str_map(planes, "functions").items() if plane == ISLAND]


# boxed:begin
# The `@island` marker of the shadow annotation module (issue #1307).
# The rule is one table read by both the compile path and `assess`, so a
# definition's plane is never computed twice from two rule sets.
SHADOW_ANNOTATIONS_MODULE = "pyscriptc._annotations"
ISLAND_MARKER = "island"
# The `@specialize` marker (issue #1309): it asserts the per-call-site
# monomorphization the compiler already performs, and the specialization
# report reads the lowering's own instantiation facts against it.
SPECIALIZE_MARKER = "specialize"


def _walk_statements(tree: Any) -> Iterator[Any]:
    """Every node of the module tree, except the insides of expressions.

    Statements never nest inside expressions in the Python grammar, so a
    scan after imports or decorated definitions reads the same nodes either
    way - and a bulk-literal table's tens of thousands of constant
    expressions cost the scan nothing (issue #1922).
    """

    # A plain list with a read cursor, not a collections.deque: the stage-2
    # fixpoint compiles this file with pyscriptc itself, and the deque
    # constructor cannot slot a dynval element there.
    pending: list[Any] = [tree]
    index = 0
    while index < len(pending):
        node = pending[index]
        index += 1
        yield node
        if isinstance(node, ast.expr):
            continue
        pending.extend(ast.iter_child_nodes(node))


def island_marker_spellings(tree: Any) -> tuple[frozenset[str], frozenset[str]]:
    """The marker spellings the source's import binds: (members, modules).

    `members` holds the local names a `from pyscriptc._annotations import
    island` binds; `modules` holds the dotted spellings an
    `import pyscriptc._annotations` binds. A decorator named `island` from
    anywhere else is in neither set, so it is not the marker.
    """

    members: set[str] = set()
    modules: set[str] = set()
    for node in _walk_statements(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name != SHADOW_ANNOTATIONS_MODULE:
                    continue
                local = alias.asname or alias.name
                root = local.split(".")[0]
                modules.add(f"{root}.{ISLAND_MARKER}")
                modules.add(f"{root}.{SHADOW_ANNOTATIONS_MODULE.split('.', 1)[1]}.{ISLAND_MARKER}")
        elif isinstance(node, ast.ImportFrom):
            if node.module != SHADOW_ANNOTATIONS_MODULE or node.level:
                continue
            for alias in node.names:
                if alias.name == ISLAND_MARKER:
                    members.add(alias.asname or alias.name)
    return frozenset(members), frozenset(modules)


def island_marked_definitions(tree: Any) -> list[str]:
    """The module-level definition names the source marks `@island`.

    The marker is the shadow module's `island` decorator, so the import
    decides which spellings count: `from pyscriptc._annotations import
    island` (with any alias), `import pyscriptc._annotations` (with any
    alias) and the dotted spelling all mark, and a decorator named `island`
    from anywhere else does not.

    The unit is the module-level definition: a nested or method decorator
    marks its enclosing definition, which rides the island whole.
    """

    members, modules = island_marker_spellings(tree)
    if not members and not modules:
        return []
    marked: list[str] = []
    for node in getattr(tree, "body", []):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for dec in node.decorator_list:
            target = dec.func if isinstance(dec, ast.Call) else dec
            if isinstance(target, ast.Name) and target.id in members:
                marked.append(node.name)
                break
            if isinstance(target, ast.Attribute):
                spelling = _dotted_name(target)
                if spelling in modules:
                    marked.append(node.name)
                    break
    return marked


def _dotted_name(node: Any) -> str:
    """The dotted spelling of an attribute chain (`a.b.c`)."""

    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return ".".join(reversed(parts))
    return ""


# boxed:end


# The `@specialize` marker of the shadow annotation module (issue #1309).
# Like the `@island` table above, the spellings are read once from the
# source's own import, so the compile path and the report never disagree
# about which decorator is the marker.
def specialize_marker_spellings(tree: Any) -> tuple[frozenset[str], frozenset[str]]:
    """The `@specialize` spellings the source's import binds: (members, modules).

    Same rule as `island_marker_spellings`: a `from pyscriptc._annotations
    import specialize` binds the member names (aliases included), an
    `import pyscriptc._annotations` binds the dotted spellings, and a
    decorator named `specialize` from anywhere else is in neither set.
    """

    members: set[str] = set()
    modules: set[str] = set()
    for node in _walk_statements(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name != SHADOW_ANNOTATIONS_MODULE:
                    continue
                local = alias.asname or alias.name
                root = local.split(".")[0]
                modules.add(f"{root}.{SPECIALIZE_MARKER}")
                modules.add(f"{root}.{SHADOW_ANNOTATIONS_MODULE.split('.', 1)[1]}.{SPECIALIZE_MARKER}")
        elif isinstance(node, ast.ImportFrom):
            if node.module != SHADOW_ANNOTATIONS_MODULE or node.level:
                continue
            for alias in node.names:
                if alias.name == SPECIALIZE_MARKER:
                    members.add(alias.asname or alias.name)
    return frozenset(members), frozenset(modules)


def _spells_marker(dec: Any, members: frozenset[str], modules: frozenset[str]) -> bool:
    """True when one decorator expression spells the marker."""

    target = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(target, ast.Name):
        return target.id in members
    if isinstance(target, ast.Attribute):
        return _dotted_name(target) in modules
    return False


def specialize_marked_definitions(tree: Any) -> list[str]:
    """The module-level definition names the source marks `@specialize`.

    The unit is the module-level definition, exactly like the `@island`
    marker: a nested or method decorator marks its enclosing definition.
    """

    members, modules = specialize_marker_spellings(tree)
    if not members and not modules:
        return []
    marked: list[str] = []
    for node in getattr(tree, "body", []):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if any(_spells_marker(dec, members, modules) for dec in node.decorator_list):
            marked.append(node.name)
    return marked


def specialize_marked_nodes(tree: Any) -> dict[str, Any]:
    """The marked module-level definition nodes, name -> node.

    The compile path needs the node (its decorators, its annotations) to
    decide whether the marker's assertion holds; the report needs the
    same nodes to name the definition's line.
    """

    members, modules = specialize_marker_spellings(tree)
    if not members and not modules:
        return {}
    marked: dict[str, Any] = {}
    for node in getattr(tree, "body", []):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if any(_spells_marker(dec, members, modules) for dec in node.decorator_list):
            marked[node.name] = node
    return marked


# boxed:end


# boxed:begin
# The class-base wall (issue #1312, design note N1 step 1): the class-base
# refusals the lowerer raises, and the per-class demotion plan assess
# surfaces for them. The plan is analysis: the fences stay fences, and the
# plan names what the boxed-class ABI (N1 step 2) will route to the island.
BASE_REFUSAL_MESSAGE = "this class base is not lowered"

# The base kinds of the demotion plan, per the library-blocks design note's
# ranked table: `island-defined` (the base lives in a module the island
# owns, the row-one mass), `typing` (a Protocol/ABC/Generic/NamedTuple
# shape whose runtime structure only the island supplies), `enum` (an enum
# used as a base), `stdlib` (a synthetic stdlib type as a base) and
# `cascade` (a base that is a local class which itself refuses).
BASE_KIND_ISLAND = "island-defined"
BASE_KIND_TYPING = "typing"
BASE_KIND_ENUM = "enum"
BASE_KIND_STDLIB = "stdlib"
BASE_KIND_CASCADE = "cascade"
BASE_KIND_UNKNOWN = "unknown"

# The refusal messages of the class-base wall, one constant each: the lowerer
# folds a string constant, and the island-floor refusal names the base class
# itself, so it is matched on its prefix.
STDLIB_BASE_REFUSAL_MESSAGE = "subclassing a stdlib type is not lowered"
ENUM_BASE_REFUSAL_MESSAGE = "an enum is not a base"

_TYPING_BASE_NAMES = frozenset(
    {"Protocol", "ABC", "Generic", "NamedTuple", "TypedDict", "ABCVar", "ABCMeta", "Enum", "IntEnum", "StrEnum"}
)


def _base_spelling(node: ast.expr) -> str:
    """The source spelling of one class base (`Base`, `mod.Base`)."""

    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parts: list[str] = []
        current: ast.expr = node
        while isinstance(current, ast.Attribute):
            parts.append(current.attr)
            current = current.value
        if isinstance(current, ast.Name):
            parts.append(current.id)
            return ".".join(reversed(parts))
        return ""
    if isinstance(node, ast.Subscript):
        # `Generic[T]` and friends: the spelling is the generic's origin.
        return _base_spelling(node.value)
    return ""


def _class_base_refusal_kind(message: str) -> str | None:
    """The base kind of one class-base refusal message, or None.

    None means the message is not a class-base refusal: the plan covers the
    class-base wall only.
    """

    if message == BASE_REFUSAL_MESSAGE:
        return BASE_KIND_UNKNOWN
    if message == STDLIB_BASE_REFUSAL_MESSAGE:
        return BASE_KIND_STDLIB
    if message == ENUM_BASE_REFUSAL_MESSAGE:
        return BASE_KIND_ENUM
    if message.startswith("class ") and thas(message, "runs on the island floor of"):
        # The island-floor refusal (issue #628) already says the subclass
        # joins the island: that is the demotion this plan records.
        return BASE_KIND_ISLAND
    return None


def _class_header_lines(node: ast.AST) -> set[int]:
    """The source lines a class header covers (the class line and its bases)."""

    lines = {node.lineno}
    for base in node.bases:
        lines.add(getattr(base, "lineno", node.lineno))
    for keyword in node.keywords:
        lines.add(getattr(keyword, "lineno", node.lineno))
    return lines


def class_base_demotions(
    tree: ast.AST | None,
    fences: list[dict[str, Any]],
    file_name: str = "",
) -> list[dict[str, Any]]:
    """The per-class demotion plan the class-base refusals imply (issue #1312).

    A class whose base the lowerer refuses (the design note's N1 wall) demotes
    to the island as one class: the island holds the base and runs the body
    CPython runs, and the boxed-class ABI work rides this contract. Each plan
    entry is `{"class": name, "file": the file the class lives in, "line":
    lineno, "base": the refused base spelling, "baseKind": the demotion kind,
    "plan": the demotion sentence}`. The fence stays a fence: the plan is
    assess analysis, not a lowering change.
    """

    if tree is None:
        return []
    refused: list[tuple[int, str, str]] = []
    for fence in fences:
        message = str(tget(fence, "message", ""))
        kind = _class_base_refusal_kind(message)
        if kind is None:
            continue
        line = int(tget(fence, "line", 0) or 0)
        if line:
            refused.append((line, kind, message))
    if not refused:
        return []
    # The classes the module defines, by name: a base that names one of them
    # is a local class, so the refusal cascades from that class.
    class_nodes = [node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)]
    local_classes = {node.name for node in class_nodes}
    plans: list[dict[str, Any]] = []
    for node in class_nodes:
        header_lines = _class_header_lines(node)
        hit: tuple[int, str, str] | None = None
        for entry in refused:
            if entry[0] in header_lines:
                hit = entry
                break
        if hit is None:
            continue
        _line, kind, _message = hit
        base_node = node.bases[0] if node.bases else None
        base = _base_spelling(base_node) if base_node is not None else ""
        if kind == BASE_KIND_UNKNOWN:
            leaf = base.split(".")[-1]
            if leaf in _TYPING_BASE_NAMES:
                kind = BASE_KIND_TYPING
            elif base in local_classes:
                kind = BASE_KIND_CASCADE
            else:
                kind = BASE_KIND_ISLAND
        if kind == BASE_KIND_TYPING:
            plan = (
                f"demote class {node.name} to the island: the {base} base needs the runtime "
                "structure only the island supplies"
            )
        elif kind == BASE_KIND_CASCADE:
            plan = f"demote class {node.name} to the island: its base {base} refuses to lower too"
        elif kind == BASE_KIND_ENUM:
            plan = f"demote class {node.name} to the island: an enum is not a native base"
        elif kind == BASE_KIND_STDLIB:
            plan = f"demote class {node.name} to the island: {base} has no native class record"
        else:
            plan = f"demote class {node.name} to the island: its base {base} is island-defined under fallback routing"
        plans.append(
            {
                "class": node.name,
                "file": file_name,
                "line": node.lineno,
                "base": base,
                "baseKind": kind,
                "plan": plan,
            }
        )
    plans.sort(key=lambda item: (tacc(item, "line"), tacc(item, "class")))
    return plans


# boxed:end


# The fallback tier of the running compile, module-level like the island
# lane in `stdlib_queue.py`: the lowerer reads it per definition, the CLI
# installs it around the same lowering pass.
_DEFINITIONS_TIER = False


def definitions_tier() -> bool:
    """True when this compile runs under `--fallback=cpython`."""

    return _DEFINITIONS_TIER


@contextmanager
def boxed_definitions(on: bool) -> Iterator[None]:
    """Install the per-definition fallback tier for one lowering pass."""

    global _DEFINITIONS_TIER
    saved = _DEFINITIONS_TIER
    _DEFINITIONS_TIER = on
    try:
        yield
    finally:
        _DEFINITIONS_TIER = saved


# The whole-program island force, module-level like the tier above: when
# set, a program compile skips compile-native lowering entirely and every
# unit rides the island floor. Vendored closures the user does not control
# split across the planes statistically - some modules lower, most do not -
# and the island-to-compiled seam then refuses the compile no matter how
# small the application is (#2536). The force trades the closure's native
# speedups for a compile that always answers: the island carries the same
# semantics either way.
_FORCE_ISLAND = False


def force_island() -> bool:
    """True when this compile runs under `--force-island`."""

    return _FORCE_ISLAND


@contextmanager
def boxed_force_island(on: bool) -> Iterator[None]:
    """Install the whole-program island force for one lowering pass."""

    global _FORCE_ISLAND
    saved = _FORCE_ISLAND
    _FORCE_ISLAND = on
    try:
        yield
    finally:
        _FORCE_ISLAND = saved


def definition_spans(path: Path | str, text: str | None = None) -> list[tuple[str, int, int]]:
    """Return [(name, start_line, end_line), ...] for all definitions in the file."""
    if text is None:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError:
            return []
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError:
        return []
    defs: list[tuple[str, int, int]] = []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{child.name}"
                start = child.lineno
                end = getattr(child, "end_lineno", child.lineno) or child.lineno
                defs.append((name, start, end))
                walk(child, f"{name}.")
            else:
                walk(child, prefix)

    walk(tree, "")
    return defs


def find_enclosing_definition(defs: list[tuple[str, int, int]], line: int) -> str | None:
    """The innermost definition enclosing `line`, or None if at module top level."""
    best: tuple[str, int, int] | None = None
    for item in defs:
        name, start, end = item
        if start <= line <= end:
            if best is None or start >= best[1]:
                best = item
    return best[0] if best else None


def is_island_diagnostic(
    err: dict[str, Any],
    source_path: Path,
    plane_map: dict[str, Any],
    tmp_dir: Path | None = None,
) -> bool:
    """True when `err` is located inside an island definition or island top level."""
    err_path_str = str(tget(err, "path", ""))
    target_file: Path | None = None
    if source_path.is_file():
        target_file = source_path
    elif err_path_str:
        candidate = Path(err_path_str)
        if not candidate.is_absolute():
            # The checker prints paths relative to the compiler's working
            # directory (it runs with that CWD); the temp dir anchor is the
            # fallback for a path it relativized against its own scratch
            # config. A `..` chain past the root resolves against the CWD
            # and lands on the real file (found on yt_dlp: every one of
            # 8,379 diagnostics in a `--program` compile of a package kept
            # the whole preflight failing because the anchor was wrong).
            anchors = [Path.cwd(), *([tmp_dir] if tmp_dir is not None else [])]
            resolved = None
            for anchor in anchors:
                found = (anchor / candidate).resolve()
                if found.is_file():
                    resolved = found
                    break
            if resolved is None:
                resolved = candidate.resolve()
            candidate = resolved
        else:
            candidate = candidate.resolve()
        if candidate.is_file():
            target_file = candidate

    if target_file is None and source_path.is_file():
        target_file = source_path
    if target_file is None:
        return False

    line = int(tget(err, "line", 0) or 0)
    if line <= 0:
        return False

    top_level_island = tget(plane_map, "moduleTopLevel") == ISLAND
    defs = definition_spans(target_file)
    enclosing = find_enclosing_definition(defs, line)

    if enclosing is None:
        return top_level_island

    fns = _str_map(plane_map, "functions")
    cls = _str_map(plane_map, "classes")
    if enclosing in fns:
        return fns[enclosing] == ISLAND
    if enclosing in cls:
        return tacc(cls, enclosing) == ISLAND

    parts = enclosing.split(".")
    for i in range(len(parts), 0, -1):
        prefix = ".".join(parts[:i])
        if prefix in fns:
            return fns[prefix] == ISLAND
        if prefix in cls:
            return tacc(cls, prefix) == ISLAND

    return top_level_island


# The embedded interpreter has no installed package tree of its own, while an
# islanded module executes its original imports. Carry the small pure-Python
# compat surface in every island seed behind a lazy meta-path finder: the first
# `import pyscriptc` still happens where the user source spells it, but it now
# resolves to the same veneer modules plain CPython uses instead of failing
# before the program starts (issue #2754).
_COMPAT_SURFACE_FILES: tuple[tuple[str, str, bool], ...] = (
    ("pyscriptc", "__init__.py", True),
    ("pyscriptc._annotations", "_annotations.py", False),
    ("pyscriptc._runtime_model", "_runtime_model.py", False),
    ("pyscriptc._runtime_db", "_runtime_db.py", False),
    ("pyscriptc._runtime_pool", "_runtime_pool.py", False),
    ("pyscriptc._release", "_release.py", False),
)

_COMPAT_PRELUDE = """\
# pyscriptc embedded compat surface: lazy, exact-version veneer modules.
def _ps_install_pyscriptc_compat():
    import importlib.abc as _abc, importlib.util as _iu, sys as _sys

    if hasattr(_sys, "_pyscriptc_compat_finder"):
        return
    entries = %(modules)r

    class _PsCompatLoader(_abc.Loader):
        def create_module(self, spec):
            return None

        def exec_module(self, module):
            import base64 as _base64, zlib as _zlib

            encoded, _is_package = entries[module.__name__]
            source = _zlib.decompress(_base64.b64decode(encoded)).decode("utf-8")
            filename = "<pyscriptc-compat " + module.__name__ + ">"
            exec(compile(source, filename, "exec"), module.__dict__)

    class _PsCompatFinder(_abc.MetaPathFinder):
        def find_spec(self, name, path=None, target=None):
            found = entries.get(name)
            if found is None:
                return None
            _source, is_package = found
            loader = _PsCompatLoader()
            spec = _iu.spec_from_loader(name, loader, origin="<pyscriptc-compat>", is_package=is_package)
            if is_package:
                spec.submodule_search_locations = []
            return spec

    finder = _PsCompatFinder()
    _sys._pyscriptc_compat_finder = finder
    _sys.meta_path.insert(0, finder)


_ps_install_pyscriptc_compat()
del _ps_install_pyscriptc_compat
"""


_COMPAT_SURFACE_NAMES = frozenset(
    name
    for name, filename, _is_package in _COMPAT_SURFACE_FILES
    if filename == "_release.py" or (Path(__file__).resolve().parent / filename).is_file()
)


def _release_stamp_source() -> bytes:
    """The release stamp the package metadata implies for this compiler."""

    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as metadata_version

    try:
        version = metadata_version("pyscriptc")
    except PackageNotFoundError:
        version = "0+unknown"
    return f'VERSION = "{version}"\n'.encode()


def is_compat_surface_module(name: str) -> bool:
    """True when the embedded facade carries this `pyscriptc` module."""

    return name in _COMPAT_SURFACE_NAMES


def _compat_surface_modules() -> dict[str, tuple[str, bool]]:
    """The compat modules present in this compiler package, compressed."""

    import base64
    import zlib

    root = Path(__file__).resolve().parent
    modules: dict[str, tuple[str, bool]] = {}
    for name, filename, is_package in _COMPAT_SURFACE_FILES:
        path = root / filename
        if path.is_file():
            raw = path.read_bytes()
        elif filename == "_release.py":
            raw = _release_stamp_source()
        else:
            continue
        encoded = base64.b64encode(zlib.compress(raw, 9)).decode("ascii")
        modules[name] = (encoded, is_package)
    return modules


def island_compat_prelude() -> str:
    """Python source installing the lazy embedded compat finder once."""

    return _COMPAT_PRELUDE % {"modules": _compat_surface_modules()}


def inject_island_compat(source: str) -> str:
    """Install the compat finder inside one island seed source.

    The prelude must follow the module docstring and every `__future__`
    import: those imports are only legal before other statements, and the
    embedded interpreter compiles the seed as one module body.
    """

    prelude = island_compat_prelude()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return prelude + "\n" + source
    insert_line = 0
    index = 0
    if (
        tree.body
        and isinstance(tree.body[0], ast.Expr)
        and isinstance(tree.body[0].value, ast.Constant)
        and isinstance(tree.body[0].value.value, str)
    ):
        insert_line = tree.body[0].end_lineno or 0
        index = 1
    while index < len(tree.body):
        stmt = tree.body[index]
        if not (isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__" and not stmt.level):
            break
        insert_line = stmt.end_lineno or insert_line
        index += 1
    lines = source.splitlines(keepends=True)
    return "".join(lines[:insert_line]) + prelude + "\n" + "".join(lines[insert_line:])


# The program-wide island (Refs #641): when the fallback tier is on and any
# unit of a multi-module program needs the island, the whole program runs
# island-side. The seed is a bootstrap that registers every unit's source
# in an in-memory finder (so `import`, relative imports, cycles, `__name__`,
# `__file__` and import order are CPython's own) and execs the entry module
# as `__main__`. The per-unit plans stop at the module boundary, so a
# cross-module call between a native and an island unit has no seam to
# cross; the coarse unit is the program.
# Issue #665: the finder hands out the compile-time paths as module
# origins, so `Path(__file__).parent / "data.json"` in a relocated bundle
# reads a tree that is gone. The compiler stages the program directory's
# non-Python files beside the binary (`<binary dir>/pyscriptc-data/<program
# name>/`) and passes the pieces here, so every origin, the entry `__file__`
# and `sys.path[0]` are rebased onto the staged tree, resolved at run time
# from the running image (`sys.executable`), so a relocated output
# directory keeps working.
# Issue #782: the compiler may also embed the entry's compiled code object
# (`__pyscriptc_seedcache__.codes`, a zlib-compressed marshalled `{name:
# code}` mapping built for the exact interpreter the binary links). The
# loader validates the header (the running interpreter's magic number and
# a matching source hash); a missing, stale or invalid entry falls back to
# compiling the embedded source, so a foreign-magic binary never breaks -
# it starts slower. Issue #712: the other units ship as marshalled code
# slices in `__pyscriptc_seed__`'s index and body blobs - no source text.
_PROGRAM_BOOTSTRAP = """\
import os as _os, sys as _sys, importlib.abc as _abc, importlib.util as _iu, marshal as _ma, zlib as _zl, hashlib as _ha
_PS_SEED = _sys.modules.get('__pyscriptc_seed__')
_PS_INDEX = _ma.loads(_PS_SEED.index) if _PS_SEED is not None else {}
_PS_BODY = _PS_SEED.body if _PS_SEED is not None else b''
_PS_DATA_DIR = %(data_dir)s
_PS_PROG_NAME = %(prog_name)s
_PS_BASE = %(base)s
_PS_SELFPACK = %(selfpack)s
_PS_SELFPACK_DIR = %(selfpack_dir)s

%(compat)s


def _ps_staged():
    if _PS_DATA_DIR is None:
        return None
    exe = getattr(_sys, "executable", "") or ""
    if not exe:
        return None
    root = _os.path.dirname(_os.path.abspath(exe))
    return _os.path.join(root, _PS_DATA_DIR, _PS_PROG_NAME)


# The selfpack (issue #678 follow-up): the compiled compiler carries its own
# package data (the runtime C sources, target.json, native_packages.json,
# the vendored typeshed) as one compressed payload. The first compiler
# command materializes it under one cache directory and rewrites the module
# origins of the embedded finder onto the copy, so every
# `Path(__file__).with_name(...)` and `runtime_dir()` lookup resolves there.
def _ps_selfpack():
    if not _PS_SELFPACK:
        return None
    from io import BytesIO as _io_BytesIO
    import zipfile as _zipfile
    import base64 as _base64
    import shutil as _shutil
    import hashlib as _hashlib
    override = _os.environ.get("PYSC_SELFPACK_DIR")

    raw = _base64.b64decode(_PS_SELFPACK)
    digest = _hashlib.sha256(raw).hexdigest()[:16]
    if override:
        base = _os.path.join(override, "pyscriptc-selfpack")
    else:
        cache = _os.environ.get("PYSC_CACHE_DIR")
        if not cache:
            cache = _os.path.join(_os.path.expanduser("~"), ".cache", "pyscriptc")
        base = _os.path.join(cache, "selfpack")
    target = _os.path.join(base, digest)
    marker = _os.path.join(target, ".selfpack-complete")
    if not _os.path.isfile(marker):
        scratch = _os.path.join(base, "." + digest + ".extracting")
        _shutil.rmtree(scratch, ignore_errors=True)
        _os.makedirs(scratch, exist_ok=True)
        with _zipfile.ZipFile(_io_BytesIO(raw)) as _archive:
            _archive.extractall(scratch)
        with open(_os.path.join(scratch, ".selfpack-complete"), "w"):
            pass
        _shutil.rmtree(target, ignore_errors=True)
        _os.makedirs(base, exist_ok=True)
        _os.rename(scratch, target)
    return target


_PS_SELFPACK_ROOT = None
try:
    _PS_SELFPACK_ROOT = _ps_selfpack()
except Exception:
    _PS_SELFPACK_ROOT = None


def _ps_rebase(path):
    staged = _ps_staged()
    if staged is not None:
        if path == _PS_BASE:
            return staged
        if path.startswith(_PS_BASE + _os.sep):
            return _os.path.join(staged, path[len(_PS_BASE) + 1 :])
        parent = _os.path.dirname(_PS_BASE)
        if path == parent:
            return _os.path.dirname(staged)
    if _PS_SELFPACK_ROOT:
        # The selfpack active: every package origin resolves into the
        # extracted tree. The module bodies still come from _PS_INDEX (the
        # loader serves them from memory); only the Path(__file__) the
        # compiled code reads back resolves there, so runtime_dir(),
        # target.json and the typeshed lookups land on the extracted copy.
        if path.startswith(_PS_BASE + _os.sep):
            return _os.path.join(_PS_SELFPACK_ROOT, path[len(_PS_BASE) + 1 :])
        if path == _PS_BASE:
            return _PS_SELFPACK_ROOT
    return path


# Issue #782: the precompiled code cache the runtime registered before the
# seed ran (or None when this binary carries none). One decompress, then
# one unmarshal per module, on the module's first import.
_PS_CODES = None
try:
    import __pyscriptc_seedcache__ as _sc

    _raw = getattr(_sc, "codes", None)
    if _raw is not None:
        _PS_CODES = _ma.loads(_zl.decompress(_raw))
except Exception:
    _PS_CODES = None


def _ps_code(name, path, source):
    # The module's code object: from the embedded cache when the entry is
    # present, was built for this interpreter (the `.pyc` magic number) and
    # was built from this exact source (sha256); the source compile is the
    # fallback, never trusted blindly from a stale cache.
    entry = _PS_CODES.get(name) if _PS_CODES else None
    if entry is not None:
        try:
            magic, digest, body = entry
            if magic == _iu.MAGIC_NUMBER and digest == _ha.sha256(source.encode("utf-8")).digest():
                return _ma.loads(body)
        except Exception:
            pass
    return compile(source, path, "exec")


def _ps_seed_lookup(name):
    # `importlib.import_module("pkg.__init__")` is a real CPython shape: the
    # importer loads the package init file a second time as a non-package
    # submodule named `pkg.__init__` (issue #2524). The seed indexes the file
    # only as `pkg`, so resolve that spelling back to the parent package's
    # entry while keeping the child module's own name.
    found = _PS_INDEX.get(name)
    if found is not None:
        return found, found[1]
    if name.endswith(".__init__"):
        parent = name[:-len(".__init__")]
        found = _PS_INDEX.get(parent)
        if found is not None and found[1]:
            return found, False
    return None, False


def _ps_seed_code(name):
    # The module body is marshalled bytecode, deflated on its own: the body
    # blob stays in the binary's read-only pages and only the modules a run
    # imports are inflated and unmarshalled.
    entry, _is_pkg = _ps_seed_lookup(name)
    _origin, _entry_is_pkg, _offset, _length = entry
    _raw = bytes(_PS_BODY[_offset:_offset + _length])
    return _ma.loads(_zl.decompress(_raw))


class _PsLoader(_abc.Loader):
    def create_module(self, spec):
        return None
    def exec_module(self, module):
        exec(_ps_seed_code(module.__name__), module.__dict__)
    def get_code(self, name):
        # runpy (the `-m` emulation path) reads the code object through the
        # loader rather than executing the module itself.
        return _ps_seed_code(name)
    def get_resource_reader(self, name):
        # The payload's data files are real files in the staged tree (or the
        # extracted selfpack); the module's origin already rebases there, so a
        # plain FileReader over it gives importlib.resources full filesystem
        # semantics. Without this the reader is None and every resource lookup
        # degrades to the orphan-path adapter (certifi.where() et al fail).
        entry, _is_pkg = _ps_seed_lookup(name)
        if entry is None:
            return None
        import importlib.readers as _ir
        class _PsReaderOwner:
            def __init__(self, path):
                self.path = path
        return _ir.FileReader(_PsReaderOwner(_ps_rebase(entry[0])))
class _PsFinder(_abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        found, is_package = _ps_seed_lookup(name)
        if found is None:
            return None
        origin = _ps_rebase(found[0])
        spec = _iu.spec_from_loader(name, _PsLoader(), origin=origin, is_package=is_package)
        spec.has_location = True
        if is_package:
            spec.submodule_search_locations = [_os.path.dirname(origin)]
        return spec
_sys.meta_path.insert(0, _PsFinder())
_sys.path.insert(0, _ps_rebase(%(path0)s))
def _ps_interpreter_action(args):
    # Scan past CPython's simple interpreter flags (`-u -c` is virtualenv's
    # seeding shape, `-I -m` the isolated-mode one). Only flags that take no
    # argument value are skippable; `-W` consumes its own argument. Returns
    # (kind, operand, rest) for the first -m/-c hit, or None when the
    # arguments do not lead with interpreter usage.
    i = 0
    simple = ("-u", "-I", "-E", "-S", "-s", "-B", "-b", "-d", "-q", "-v", "-x", "-O", "-OO", "-P")
    while i < len(args):
        a = args[i]
        bundled = len(a) > 2 and a[0] == "-" and not a.startswith("--") and all(c in "uIEsSBbdqvxOP" for c in a[1:])
        if a in simple or bundled:
            i += 1
            continue
        if a == "-W" or a == "-X":
            i += 2
            continue
        if a in ("-m", "-c") and i + 1 < len(args):
            return (a, args[i + 1], args[i + 2:])
        if a == "-" and i > 0:
            # `python -W ignore -` is how hatch runs its environment probes:
            # the script arrives on stdin. Only flags consumed earlier make
            # this unambiguous - a bare leading `-` is a conventional
            # application argument (stdin data) and must fall through.
            return ("-", None, args[i + 1:])
        return None
    return None


def _ps_venv_rebase():
    # When the binary is invoked through a venv symlink (virtualenv seeds
    # venvs with sys.executable, so venv/bin/python IS this binary), the
    # embedded interpreter still reports the compile-time prefix - pip
    # would install into the wrong location or refuse under PEP 668. The
    # invocation path survives in /proc/self/cmdline on linux even though
    # sys.argv no longer carries it; a pyvenv.cfg beside it means this run
    # is the venv's interpreter, so rebase prefix and front the venv's
    # site-packages. Platforms without /proc keep the payload prefix; the
    # cross-platform answer is argv[0] capture in the C boot layer.
    try:
        raw = open("/proc/self/cmdline", "rb").read().split(bytes([0]))[0].decode()
    except (OSError, IndexError, UnicodeDecodeError):
        return False
    bindir = _os.path.dirname(raw)
    cfg = _os.path.join(bindir, "..", "pyvenv.cfg")
    if not _os.path.isfile(cfg):
        return False
    venv = _os.path.normpath(_os.path.join(bindir, ".."))
    _sys.prefix = venv
    _vi = _sys.version_info
    site = _os.path.join(venv, "lib", "python" + str(_vi[0]) + "." + str(_vi[1]), "site-packages")
    if _os.path.isdir(site) and site not in _sys.path:
        _sys.path.insert(0, site)
    return True


def _ps_payload_script(arg):
    # pip re-executes itself in build subprocesses as `python <runner>.py`
    # rather than `-m pip` - the runner path sits inside the payload's own
    # staged tree, which is the precise signal that the script is internal
    # infrastructure and not an application argument (a user script passed
    # to the application never lives inside the payload tree).
    base = _os.path.basename(arg)
    if not arg.endswith(".py") and "." in base:
        return None
    staged = _ps_staged()
    if staged is None:
        return None
    try:
        real = _os.path.realpath(arg)
    except OSError:
        return None
    root = _os.path.realpath(staged)
    if real != root and real.startswith(root + _os.path.sep):
        return real
    return None


# CPython ignores SIGPIPE at startup: writes to a closed pipe surface as
# BrokenPipeError instead of killing the process. The embedded interpreter
# inherits the default disposition, so `binary | head` was fatal (rc 141)
# where the oracle exits 1 with a python exception. Match CPython.
import signal as _ps_signal

try:
    _ps_signal.signal(_ps_signal.SIGPIPE, _ps_signal.SIG_IGN)
except (OSError, ValueError, AttributeError):
    pass

_ps_action = _ps_interpreter_action(_sys.argv[1:])
_ps_in_venv = False
if _ps_action is not None:
    _ps_in_venv = _ps_venv_rebase()
if _ps_action is not None and _ps_action[0] == "-m" and (_ps_action[1] in _PS_INDEX or _ps_in_venv):
    # Frozen-interpreter emulation: tools that probe the environment by
    # re-executing sys.executable with interpreter arguments (pip-audit's
    # `-m pip --version`, virtualenv's discovery scripts) expect a python,
    # not the application. The module check against the payload index keeps
    # the application's own `-m` arguments (naming anything not embedded)
    # routed to the application. A venv invocation widens the gate to every
    # module: the venv's python IS an interpreter for everything the venv
    # carries (pip above all, which seeds into the venv rather than riding
    # the payload), so nox-style `venv/bin/python -m pip install` must
    # emulate even when pip never entered the compiled closure.
    import runpy as _rp
    _mod = _ps_action[1]
    _sys.argv = [_mod] + _ps_action[2]
    if (_mod + ".__main__") in _PS_INDEX:
        _rp.run_module(_mod, run_name="__main__", alter_sys=True)
    elif (_mod + "._main_impl") in _PS_INDEX:
        # package __main__.py files are outside discovery (#2509); vendors
        # copy them to <pkg>/_main_impl.py, the same route-around the entry
        # shim uses.
        _rp.run_module(_mod + "._main_impl", run_name="__main__", alter_sys=True)
    else:
        _rp.run_module(_mod, run_name="__main__", alter_sys=True)
    _sys.exit(0)
def _ps_looks_like_python(text):
    try:
        compile(text, "<string>", "exec")
        return True
    except (SyntaxError, ValueError):
        return False


if _ps_action is not None and _ps_action[0] == "-c" and _ps_looks_like_python(_ps_action[1]):
    # Same emulation for `-c` probe scripts (virtualenv seeding, pybuilder's
    # marker introspection). The syntax guard keeps application uses of `-c`
    # (config paths and the like are not valid python) on the application
    # path. In-process exec is not a fresh interpreter - it answers
    # introspection correctly but shares module state, so multiprocessing's
    # re-exec protocol is still out of scope.
    _probe = _ps_action[1]
    _sys.argv = ["-c"] + _ps_action[2]
    exec(compile(_probe, "<string>", "exec"), {"__name__": "__main__"})
    _sys.exit(0)


if _ps_action is not None and _ps_action[0] == "-":
    _ps_body = _sys.stdin.read()
    if _ps_looks_like_python(_ps_body):
        _sys.argv = ["-"] + _ps_action[2]
        exec(compile(_ps_body, "<stdin>", "exec"), {"__name__": "__main__"})
        _sys.exit(0)


_ps_script = _ps_payload_script(_sys.argv[1]) if len(_sys.argv) > 1 else None
if _ps_script is not None and _ps_action is None:
    # The runner file itself is often absent from the staged tree (payload
    # data staging omits .py files), and runners like pip's __pip-runner__
    # are not importable module names, so discovery never indexed them.
    # Degrade in order: exec the file content when present; run the exact
    # dotted module when indexed; run the top-level package - pip's runner
    # exists precisely to re-run its own copy of pip, so `-m pip` semantics
    # are what the re-exec asks for.
    import runpy as _rp2
    _ps_rel = _os.path.relpath(_ps_script, _os.path.realpath(_ps_staged()))
    _ps_stem = _ps_rel[:-3] if _ps_rel.endswith(".py") else _ps_rel
    _ps_parts = _ps_stem.split(_os.path.sep)
    _ps_dotted = ".".join(_ps_parts)
    _ps_rest = _sys.argv[2:]
    if _os.path.isfile(_ps_script):
        _ps_body = open(_ps_script, "rb").read().decode("utf-8")
        if _ps_looks_like_python(_ps_body):
            _sys.argv = [_ps_script] + _ps_rest
            exec(compile(_ps_body, _ps_script, "exec"), {"__name__": "__main__"})
            _sys.exit(0)
    elif (_ps_dotted + ".__main__") in _PS_INDEX:
        # `python <dir>` executes the directory's __main__.py - pipenv's
        # dependency probes re-exec payload packages this way.
        _sys.argv = [_ps_dotted] + _ps_rest
        _rp2.run_module(_ps_dotted + ".__main__", run_name="__main__", alter_sys=True)
        _sys.exit(0)
    elif (_ps_dotted + "._main_impl") in _PS_INDEX:
        # package __main__.py files are outside discovery (#2509); vendors
        # copy them to _main_impl.py, the same route-around the -m shape uses.
        _sys.argv = [_ps_dotted] + _ps_rest
        _rp2.run_module(_ps_dotted + "._main_impl", run_name="__main__", alter_sys=True)
        _sys.exit(0)
    elif _ps_dotted in _PS_INDEX:
        _sys.argv = [_ps_dotted] + _ps_rest
        _rp2.run_module(_ps_dotted, run_name="__main__", alter_sys=True)
        _sys.exit(0)
    elif _ps_parts and _ps_parts[0] in _PS_INDEX:
        _sys.argv = [_ps_parts[0]] + _ps_rest
        if (_ps_parts[0] + ".__main__") in _PS_INDEX:
            _rp2.run_module(_ps_parts[0], run_name="__main__", alter_sys=True)
        elif (_ps_parts[0] + "._main_impl") in _PS_INDEX:
            _rp2.run_module(_ps_parts[0] + "._main_impl", run_name="__main__", alter_sys=True)
        else:
            _rp2.run_module(_ps_parts[0], run_name="__main__", alter_sys=True)
        _sys.exit(0)
__file__ = _ps_rebase(%(main_path)s)
__package__ = %(package)s
if %(package_mode)s:
    # The `python -m pkg` shape (issue #765): CPython records the entry
    # module's own path as argv[0], so argparse's default `prog` is
    # `__main__.py` and the usage line names the script, not the binary.
    # `__file__` is that path, rebased onto the staged tree when the
    # program staged data.
    if _sys.argv:
        _sys.argv[0] = __file__
    else:
        _sys.argv = [__file__]
_PS_ATTR = %(entry_attr)s
if _PS_ATTR is not None:
    # The console-script contract (project mode): CPython imports the entry
    # module and exits with the attribute's return value; the module body
    # runs at the import, never as `__main__`.
    import importlib as _ilm
    _entrymod = _ilm.import_module(%(main_name)s)
    _sys.exit(getattr(_entrymod, _PS_ATTR)())
else:
    exec(_ps_code(%(main_name)s, __file__, %(main_source)s), globals())
"""


def _module_code_entry(source: str, path: str) -> tuple[bytes, bytes, bytes] | None:
    """One cache body for a module: `(magic number, source digest, marshalled code)`.

    The marshalled code object is pinned to the compiling interpreter's
    `.pyc` magic number; the entry carries the source's sha256 so a stale
    cache (source changed after the cache was built) is refused, and the
    loader re-checks the magic at run time against the interpreter that
    actually runs the binary. None when the module does not compile.
    """
    import hashlib
    import marshal
    from importlib.util import MAGIC_NUMBER

    try:
        code = compile(source, path, "exec", dont_inherit=True)
    except ValueError:
        return None
    except SyntaxError:
        return None
    return (
        MAGIC_NUMBER,
        hashlib.sha256(source.encode("utf-8")).digest(),
        marshal.dumps(code),
    )


def code_cache_blob(entries: dict[str, tuple[bytes, bytes, bytes]]) -> bytes:
    """The zlib-compressed marshalled code cache of a program's units.

    `entries` maps each module name to its `_module_code_entry` triple (the
    magic number of the compiling interpreter and the marshalled code
    object, with the source digest inside). The outer marshal keeps the
    insertion order, so the same inputs give the same bytes; the caller
    sorts before calling when it wants a canonical order. Empty input
    returns an empty blob, which the run-time loader treats as no cache.
    """
    import marshal
    import zlib

    return zlib.compress(marshal.dumps(entries), 9)


# The island group's bootstrap (the plane split's cycle rule): one exec
# under CPython that installs a finder over the group's own module sources
# and imports every group module, so the cycle resolves the way CPython
# always resolves it. The group is closed under imports, so no group module
# reaches for a native definition of another module; the native lane reaches
# the group through the boxed seam, which reads `sys.modules` under the
# group's real names.
_ISLAND_GROUP_BOOTSTRAP = """\
import os as _os, sys as _sys, importlib.abc as _abc, importlib.util as _iu
_PS_GROUP = %(modules)s
_PSG_BASE = %(base)s
_PSG_DATA_DIR = %(data_dir)s
_PSG_PROG_NAME = %(prog_name)s

%(compat)s


def _psg_staged():
    if _PSG_DATA_DIR is None:
        return None
    exe = getattr(_sys, "executable", "") or ""
    if not exe:
        return None
    root = _os.path.dirname(_os.path.abspath(exe))
    return _os.path.join(root, _PSG_DATA_DIR, _PSG_PROG_NAME)


def _psg_rebase(path):
    # The same relocation rule as the program finder's: the group's data
    # files stage beside the binary, so a compile-time origin maps onto the
    # staged copy when the program carries one. Without it `Path(__file__)`
    # reads in group modules hit the compile-time tree, which is gone after
    # a relocation.
    staged = _psg_staged()
    if staged is not None and _PSG_BASE:
        if path == _PSG_BASE:
            return staged
        if path.startswith(_PSG_BASE + _os.sep):
            return _os.path.join(staged, path[len(_PSG_BASE) + 1 :])
    return path


def _ps_group_lookup(name):
    # The group finder has the same `pkg.__init__` spelling as the program
    # seed: CPython loads the parent's init file again as a non-package child.
    found = _PS_GROUP.get(name)
    if found is not None:
        return found, found[1]
    if name.endswith(".__init__"):
        parent = name[:-len(".__init__")]
        found = _PS_GROUP.get(parent)
        if found is not None and found[1]:
            return found, False
    return None, False


class _PsGroupLoader(_abc.Loader):
    def create_module(self, spec):
        return None
    def exec_module(self, module):
        entry, _is_pkg = _ps_group_lookup(module.__name__)
        path, _entry_is_pkg, source = entry
        exec(compile(source, path, "exec"), module.__dict__)
    def get_resource_reader(self, name):
        # Mirrors the program loader's answer: the data files are real
        # files in the staged tree, so a plain FileReader over the rebased
        # origin gives importlib.resources the filesystem semantics. The
        # orphan-path adapter otherwise fails every read.
        entry, _is_pkg = _ps_group_lookup(name)
        if entry is None:
            return None
        import importlib.readers as _ir
        class _PsGroupReaderOwner:
            def __init__(self, path):
                self.path = path
        return _ir.FileReader(_PsGroupReaderOwner(_psg_rebase(entry[0])))


class _PsGroupFinder(_abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        found, is_package = _ps_group_lookup(name)
        if found is None:
            return None
        origin = _psg_rebase(found[0])
        spec = _iu.spec_from_loader(name, _PsGroupLoader(), origin=origin, is_package=is_package)
        spec.has_location = True
        if is_package:
            spec.submodule_search_locations = [_os.path.dirname(origin)]
        return spec


_sys.meta_path.insert(0, _PsGroupFinder())
for _name in %(order)s:
    __import__(_name)
"""


def island_group_bootstrap(
    sources: dict[str, str],
    packages: dict[str, bool],
    paths: dict[str, str],
    rebase: tuple[str, str, str] | None = None,
) -> str:
    """The island group's bootstrap source: the finder plus the import order.

    `sources` maps each group module's real name to its source text,
    `packages` to whether it is a package unit, `paths` to its compile-time
    path (the origin the finder hands out). The import order is the group's
    finish order (a module after the modules it imports), so a module body
    that reads a sibling's binding finds it; a cycle member's body may read a
    partially initialized sibling, exactly as under CPython.
    """

    modules = {name: (paths[name], packages[name], sources[name]) for name in sources}
    order = sorted(sources, key=lambda n: (n.count("."), n))
    return _ISLAND_GROUP_BOOTSTRAP % {
        "modules": repr(modules),
        "order": repr(order),
        "base": repr(rebase[0] if rebase is not None else ""),
        "data_dir": repr(rebase[1] if rebase is not None else None),
        "prog_name": repr(rebase[2] if rebase is not None else None),
        "compat": island_compat_prelude(),
    }


def _seed_units_cpython_precedence(units: list[tuple[str, Path, bool]]) -> list[tuple[str, Path, bool]]:
    """Resolve duplicate module names the way CPython's path search does.

    The first import root wins across roots. Inside one root a package
    directory wins over a same-named `.py` file, regardless of the order the
    tree walk enumerated the two (issue #2523).
    """

    selected: dict[str, tuple[Path, bool, Path]] = {}
    order: list[str] = []
    for name, path, is_package in units:
        import_root = path.parent.parent if is_package else path.parent
        previous = selected.get(name)
        if previous is None:
            selected[name] = (path, is_package, import_root)
            order.append(name)
            continue
        _prev_path, prev_is_package, prev_root = previous
        if import_root == prev_root and is_package and not prev_is_package:
            selected[name] = (path, is_package, import_root)
            continue
        # Across different import roots the first unit keeps CPython's
        # sys.path precedence; a same-root package beats a same-named module,
        # while a same-root module behind that package never becomes importable.
    return [(name, *selected[name][:2]) for name in order]


def program_island_source(
    units: list[tuple[str, Path, bool]],
    *,
    entry: str,
    main_package: str,
    root: Path,
    path0: Path,
    staged_data: tuple[str, str] | None = None,
    selfpack: str = "",
    selfpack_dir: str = "",
    package_mode: bool = False,
    entry_attr: str | None = None,
) -> tuple[str, tuple[bytes, bytes], bytes | None]:
    """The island seed of a whole program: finder bootstrap plus the entry.

    Returns the `(bootstrap source, (index blob, body blob), code cache)`
    triple the binary carries. The bootstrap is a small finder program; the
    module bodies live in the two blobs as marshalled bytecode (issue #712),
    so the binary does not compile a 10 MB source blob at startup and does
    not hold the program text in memory.

    The index blob is the marshalled `{name: (origin, is_package, offset,
    length)}` table; the body blob is the concatenation of the per-module
    deflated code objects the index points into. A run inflates and
    unmarshals only the modules it imports.

    `staged_data` is the `(data directory name, program name)` pair of the
    staged data tree (issue #665), or None when the program staged nothing.
    The bootstrap resolves it against the running image, so a relocated
    output directory still finds its data files.

    `selfpack` is the base64 payload of the compiled package's own data
    files (issue #678 follow-up): the compiler embedding itself carries
    its runtime sources and tables so the binary is self-contained. The
    bootstrap extracts it once under the digest directory and rebases the
    data-file origins onto the copy.

    `code cache` (issue #782) is the zlib-compressed marshalled code cache
    of the entry unit (None when it did not compile, in which case the
    bootstrap compiles the entry's source at start exactly as before the
    cache existed); the other units need no cache, their bodies are already
    marshalled code in the body blob.
    """

    import marshal
    import zlib

    index: dict[str, tuple[str, bool, int, int]] = {}
    body = bytearray()
    main_path = ""
    main_source = ""
    for name, path, is_package in _seed_units_cpython_precedence(units):
        if name == entry:
            main_path, main_source = str(path), path.read_text(encoding="utf-8")
            if entry_attr is None:
                continue
        text = path.read_text(encoding="utf-8")
        # The optimizer level is pinned to 0 so the bytecode does not depend
        # on how the compiler itself was invoked (`python -O`).
        code = compile(text, str(path), "exec", dont_inherit=True, optimize=0)
        blob = zlib.compress(marshal.dumps(code), 9)
        tset(index, name, (str(path), is_package, len(body), len(blob)))
        body.extend(blob)
    source = _PROGRAM_BOOTSTRAP % {
        "data_dir": repr(staged_data[0] if staged_data is not None else None),
        "prog_name": repr(staged_data[1] if staged_data is not None else None),
        "base": repr(str(root.resolve())),
        "path0": repr(str(path0)),
        "main_path": repr(main_path),
        "package": repr(main_package),
        "package_mode": repr(package_mode),
        "main_source": repr(main_source),
        "selfpack": repr(selfpack),
        "selfpack_dir": repr(selfpack_dir),
        "main_name": repr(entry),
        "entry_attr": repr(entry_attr),
        "compat": island_compat_prelude(),
    }
    # The code cache covers the entry only: every other unit already ships
    # as a marshalled code slice in the body blob, so a second marshalled
    # copy under the source-digest guard would be dead bytes.
    if entry_attr is not None:
        return source, (marshal.dumps(index), bytes(body)), None
    main_built = _module_code_entry(main_source, main_path)
    cache = code_cache_blob({entry: main_built}) if main_built is not None else None
    return source, (marshal.dumps(index), bytes(body)), cache


def program_island_module(
    source: str, root: Path, seed: tuple[bytes, bytes], code_cache: bytes | None = None
) -> dict[str, Any]:
    """The merged IR module of a program-wide island: no native code at all.

    `seed` is the `(index blob, body blob)` pair of the bytecode-backed module
    table (issue #712); the IR carries it base64-encoded, the only encoding a
    JSON IR can hold bytes in.

    `code_cache` (issue #782) is the zlib-compressed marshalled code cache
    of the entry unit, or None when the running interpreter produced none;
    the emitter embeds it and registers it before the seed execs, and the
    bootstrap falls back to compiling the entry's source without it.
    """

    from base64 import b64encode

    from pyscriptc.ir import IR_VERSION, SUBSET, cpython_version

    index_blob, body_blob = seed
    module: dict[str, Any] = {
        "irVersion": IR_VERSION,
        "subset": SUBSET,
        "cpython": cpython_version(),
        "sourceFile": str(root),
        "entry": None,
        "functions": [],
        "classes": [],
        "fences": [],
        "fallback": {
            "moduleTopLevel": ISLAND,
            "functions": {},
            "classes": {},
            "topLevelFences": 1,
            "demotedBy": {},
        },
        "islandSource": source,
        "islandSeedIndex": b64encode(index_blob).decode("ascii"),
        "islandSeedBody": b64encode(body_blob).decode("ascii"),
    }
    if code_cache is not None:
        tset(module, "islandCodeCache", code_cache.hex())
    return module


def unit_needs_island(module: dict[str, Any]) -> bool:
    """True when one unit's own plan put anything on the island."""

    plan = _opt_record(module, "fallback") or {}
    return (
        tget(plan, "moduleTopLevel") == ISLAND
        or ISLAND in _str_map(plan, "functions").values()
        or ISLAND in _str_map(plan, "classes").values()
        or bool(tget(module, "islandSource"))
    )
