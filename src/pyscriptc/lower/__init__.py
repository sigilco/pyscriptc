"""Lower CPython's ast into the spike IR.

Three gates are lowered: a closed import table and calls, containers
(`list`, `dict`, `str`/`bytes` methods, `for`, exceptions), and annotated
classes. `for` is desugared to `while` so the iterator is consumed once and
a write to the loop target does not affect the next step. The codec wave
(`re`, `json`, `urllib.parse`, `base64`, `hashlib`, `struct`) lowers a
closed set of calls. Unknown syntax and queued stdlib modules stay fences.
"""

from __future__ import annotations

import ast
import time
from pathlib import Path
from typing import Any, NoReturn

from pyscriptc import _irnode as _ir

# boxed:begin
from pyscriptc.boxed import DEF_HANDLE_SYMBOL  # boxed:end
from pyscriptc.builtins import EXCEPTIONS, USER_EXC_BASE
from pyscriptc.classids import ClassIdTable
from pyscriptc.coro import CoroMixin
from pyscriptc.errors import format_diagnostic, span_of
from pyscriptc.ffitypes import is_handle_type  # noqa: F401  # moved-verbatim import
from pyscriptc.ir import IR_VERSION, SUBSET, cpython_version, types_equal
from pyscriptc.lower._annotations import _type
from pyscriptc.lower._boxed_resolve import BoxedResolveMixin
from pyscriptc.lower._cache_expand import expand_cache_decorators
from pyscriptc.lower._calls import CallsMixin
from pyscriptc.lower._classes import ClassesMixin
from pyscriptc.lower._closures import ClosuresMixin
from pyscriptc.lower._core import (
    _TRUTHY,
    Binding,
    Fence,
    _any_accepts,
    _attr,
    _body_bound_names,
    _compare,
    _const_bool,
    _const_has_name,
    _const_none,
    _const_pure,
    _const_str,
    _declared_globals,
    _has_typevar,  # noqa: F401  # moved-verbatim import
    _maybe_type_kind,
    _node_kind,
    _node_type_kind,
    _show,
    _type_kind,
    _type_rt,
    _uses_temp_names,
    global_after_use_violation,
    module_needs_slot,
)
from pyscriptc.lower._coro_adapter import coro_module  # noqa: F401  # moved-verbatim import
from pyscriptc.lower._decfold import fold_class_decorators
from pyscriptc.lower._entry import EntryMixin
from pyscriptc.lower._expr import ExprMixin
from pyscriptc.lower._infer import TypeInferMixin
from pyscriptc.lower._misc_emit import MiscEmitMixin
from pyscriptc.lower._module_driver import ModuleDriverMixin
from pyscriptc.lower._protocols import ProtocolsMixin
from pyscriptc.lower._specialize import SpecializeMixin
from pyscriptc.lower._stdlib import StdlibDispatchMixin
from pyscriptc.lower._stmt import (
    StmtMixin,
    _always_returns,
    _ast_exits,
    _is_docstring,
    _stmt_breaks_this_loop,
    _stmt_continues_this_loop,
)
from pyscriptc.roots import RootSet
from pyscriptc.stdlib_queue import (
    PACK_MODULES,
    canonical_module,
    dependency_lanes,
    ffi_modules,
    module_status,
    staged_resources,
)
from pyscriptc.stdmore import PTR_CLASSES, member_callable, module_constant
from pyscriptc.tacc import tacc, tget, thas, tmerge, tset
from pyscriptc.targetfamilies import is_mobile_target_name
from pyscriptc.tirserde import dict_to_node, dict_to_type
from pyscriptc.tirserde import dict_to_span as dict_to_span_local

WHOLE_TABLE = "*"


def _null_lanes() -> Any:
    """A no-op dependency lane report (the outer one stands)."""
    from contextlib import nullcontext

    return nullcontext()


def _mk_span(span: dict[str, Any]) -> Any:
    """The Span record the dict-IR span spells."""

    return dict_to_span_local(span)


def _mk_type(typ: dict[str, Any]) -> Any:
    """The T record the dict-IR type spells; union-carrying types stay raw."""
    from pyscriptc.lower._core import _carries_union

    if isinstance(typ, dict) and _carries_union(typ):
        return typ
    return dict_to_type(typ)


def _call_node(callee: dict[str, Any], args: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]) -> Any:
    """The call node one dict-IR call spells."""

    return _ir.call(
        dict_to_node(callee), [dict_to_node(arg) for arg in args], _mk_type(typ), _mk_span(span), "", "", -1
    )


def _function_call(name: str, args: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]) -> Any:
    """The call to a lowered function."""

    return _call_node({"kind": "function", "name": name}, args, typ, span)


def _builtin_call(name: str, args: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]) -> Any:
    """The call to a builtin."""

    return _call_node({"kind": "builtin", "name": name}, args, typ, span)


def _expr_node(expr: dict[str, Any], span: dict[str, Any]) -> Any:
    """The expression statement node."""

    # The direct dict shape: the expression tree embeds unchanged either
    # way, so inflating it only to re-serialize is pure cost - worst on the
    # bulk-literal module statements, where the tree is the table itself
    # (issue #1922).
    return {"kind": "expr", "expr": expr, "span": span}


def _unary_not_node(operand: dict[str, Any], span: dict[str, Any]) -> Any:
    """The `not operand` node with the bool type."""

    return _ir.unary("not", dict_to_node(operand), _ir.t_leaf("bool"), _mk_span(span))


def _closure_node(name: str, params: list[dict[str, Any]], ret: dict[str, Any], span: dict[str, Any]) -> Any:
    """The closure node with the empty environment."""

    return _ir.closure(
        name, [], _ir.t_func([dict_to_type(tacc(p, "type")) for p in params], dict_to_type(ret)), _mk_span(span)
    )


def _maybe_node_kind(node: dict[str, Any]) -> str | None:
    """The kind tag of an IR node, or None when the record carries none."""

    if not thas(node, "kind"):
        return None
    return _node_kind(node)


def _record_kind(record: dict[str, Any]) -> str:
    """The kind tag of a record the typed layer cannot carry.

    A package export row (`func`, `const`, `class`, `module`) is not IR and
    has no typed record, so its tag reads off the plain dict in one place.
    """
    kind: str = tacc(record, "kind")
    return kind


def _base_spelling(node: ast.expr) -> str:
    """The source spelling of a class base, for the census (issue #1313).

    The spelling is what the user wrote: the dotted name, the name with its
    subscript (`Generic[T]`), or the call the base names. It is the fallback
    label of a base that resolves to nothing, so the census can still name
    the expression it refused.
    """

    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover - ast.unparse handles every node
        return ""


def _census_row(node: ast.expr, module: str, kind: str) -> dict[str, str]:
    """One class-base census record: the spelling, the module, the kind."""

    return {
        "expression": _base_spelling(node),
        "module": module,
        "kind": kind,
    }


def _dotted_prefix(node: ast.expr) -> str:
    """The module path an attribute expression names, without the member.

    `sqlalchemy.orm.DeclarativeBase` names the module `sqlalchemy.orm` and
    the member `DeclarativeBase`. An expression that is not a dotted path
    names no module.
    """

    parts: list[str] = []
    current: ast.AST = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not parts or not isinstance(current, ast.Name):
        return ""
    parts.reverse()
    return ".".join([current.id, *parts[:-1]])


_FINAL_MODULES = frozenset({"typing", "typing_extensions"})


def _erase_bare_final(tree: ast.Module) -> None:
    """Rewrite `X: Final = value` (bare `Final`, a value) to `X = value` in place.

    Issue #417: PEP 591's bare `Final` asks the checker to infer the type
    from the value, so the annotation names no type the IR could carry. The
    rewrite covers module and function scopes and the body of a plain class
    (no decorator, base or keyword); any other class body keeps its
    annotation, since a dataclass or a NamedTuple reads it as a field. Only the
    `typing`/`typing_extensions` spellings match: a local class named
    `Final` is not the qualifier.
    """
    names: set[str] = set()
    modules: set[str] = set()
    for stmt in ast.walk(tree):
        if isinstance(stmt, ast.ImportFrom) and stmt.module in _FINAL_MODULES and stmt.level == 0:
            names.update(alias.asname or alias.name for alias in stmt.names if alias.name == "Final")
        elif isinstance(stmt, ast.Import):
            modules.update(alias.asname or alias.name for alias in stmt.names if alias.name in _FINAL_MODULES)
    if not names and not modules:
        return

    def bare_final(node: ast.expr) -> bool:
        if isinstance(node, ast.Name):
            return node.id in names
        if not (isinstance(node, ast.Attribute) and node.attr == "Final"):
            return False
        return isinstance(node.value, ast.Name) and node.value.id in modules

    def rewrite(body: list[ast.stmt]) -> None:
        for i, stmt in enumerate(body):
            if (
                isinstance(stmt, ast.AnnAssign)
                and stmt.value is not None
                and isinstance(stmt.target, ast.Name)
                and bare_final(stmt.annotation)
            ):
                target = ast.Name(id=stmt.target.id, ctx=ast.Store())
                ast.copy_location(target, stmt.target)
                tset(body, i, ast.copy_location(ast.Assign(targets=[target], value=stmt.value), stmt))
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                rewrite(stmt.body)
            elif isinstance(stmt, ast.ClassDef):
                if not stmt.decorator_list and not stmt.bases and not stmt.keywords:
                    # A plain class: `FROZEN: Final = 0` is a class constant.
                    rewrite(stmt.body)
                    continue
                for inner in stmt.body:
                    if isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        rewrite(inner.body)
            elif isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)):
                for field in ("body", "orelse", "finalbody"):
                    rewrite(getattr(stmt, field, []))
                for handler in getattr(stmt, "handlers", []):
                    rewrite(handler.body)

    rewrite(tree.body)


class Lowerer(
    CoroMixin,
    StdlibDispatchMixin,
    ProtocolsMixin,
    ExprMixin,
    StmtMixin,
    CallsMixin,
    ClassesMixin,
    ClosuresMixin,
    TypeInferMixin,
    EntryMixin,
    BoxedResolveMixin,
    MiscEmitMixin,
    SpecializeMixin,
    ModuleDriverMixin,
):
    def __init__(self, filename: str, source: str, target: str | None = None, config: Any = None) -> None:
        self.filename = filename
        self.source = source
        # The compile target triple, None on desktop compiles. Mobile targets
        # turn the surfaces whose runtime the archive excludes into fences.
        self.target = target
        self.config = config
        if self.config is None and filename != "<stdin>":
            try:
                from pyscriptc.config import load_config

                p = Path(filename)
                if p.exists() or (p.parent and p.parent.exists()):
                    self.config = load_config(p)
            except Exception:
                self.config = None
        if self.config is None and thas(source, "# /// script"):
            try:
                from pyscriptc.config import _from_table, _project_table, read_pep723

                meta = read_pep723(source)
                if meta:
                    meta_table = _project_table(meta, Path(filename))
                    if meta_table is not None:
                        self.config = _from_table(meta_table, Path(filename), "pep723")
            except Exception:
                pass
        self.function: str | None = None
        # D3 (issue #436): set while a `__setattr__` body lowers, so a write
        # to `self.<field>` inside the hook stores straight to the field
        # instead of re-entering the hook (the issue's "writes inside the
        # hook bypass it" contract).
        self.in_setattr_hook: bool = False
        self.sigs: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = {}
        self.locals: dict[str, dict[str, Any]] = {}
        self.bindings: dict[str, Binding] = {}
        # The stdlib members a `from <module> import <name>` brought in that
        # the compiler does not lower as a value (issue #732). A decorator
        # spelled that way still names the stdlib member, so the
        # behavior-synthesizing guard can see it.
        self.stdlib_imports: dict[str, tuple[str, str]] = {}
        # The `from <module> import <name>` spellings whose module the closed
        # import table refused (issue #1313): the name still says where it
        # came from, so a class base spelled with it census-names the library
        # it belongs to. Module -> name pairs, keyed by the local name.
        self.refused_imports: dict[str, str] = {}
        self.classes: dict[str, dict[str, Any]] = {}
        # The compile-time class-id enum (issue #447): one id per lowered
        # class, baked into classmethod call sites and re-read by the
        # classmethod body's `cls` uses.
        self._class_ids = ClassIdTable()
        # The class whose classmethod body is lowering, None outside one:
        # `cls` reads the compile-time class id while it is set.
        self.cls_class: str | None = None
        # The names the module already spells as an enum subclass (issue
        # #1314): the second definition fences, the first renames. The
        # map holds each subclass's base members, so the subclass keeps
        # the members the base spelled.
        self.enum_subclasses: set[str] = set()
        self.enum_base_members: dict[str, dict[str, int | str]] = {}
        # The enum class each enum subclass extends, keyed by the subclass
        # name: the subclass starts from the base's members.
        self.enum_parent_of: dict[str, str] = {}
        # The methods and properties each enum class body spells (issue
        # #451): the collected defs, keyed by the enum class name.
        self._enum_methods: dict[str, list[tuple[ast.FunctionDef, str]]] = {}
        self.declared: set[str] = set()
        self.known_classes: set[str] = set()
        self.synthetics: set[str] = set()
        # The handler class of each http.server value (issue #1270): the
        # construction call records the class name under the local the
        # server was bound to, and serve_forever reads it back to build
        # the dispatch the loop runs.
        self.httpsrv_handlers: dict[str, str] = {}
        # The callback frame class of each asyncio server value (issue
        # #1281, slice 2): the construction call records the frame class
        # under the local the server was bound to, and serve_forever reads
        # it back to type the frame the callback call answers.
        self.server_callbacks: dict[str, str] = {}
        self.temp_n = 0
        self.caught: list[Fence] = []
        # The method bodies a class lowering tolerated (the fenced body
        # dropped out of the record instead of dropping the class): the
        # (class, method) pairs, recorded for the caller's diagnostic.
        self._tolerated_methods: list[tuple[str, str]] = []
        # The fence each tolerated (signature-fenced) method raised: the
        # module keeps them out of its fence list, because the compile is
        # not refused by a method the class record drops (the same rule a
        # fenced module function follows: its fence does not refuse the
        # module when nothing reaches the call site).
        self._tolerated_method_fences: list[Any] = []
        self.prelude: list[dict[str, Any]] = []
        # The loop-target zero pre-binds one function lowering collects:
        # drained into the body's first statements at the assembly point,
        # so a zero-iteration loop leaves the never-bound target readable
        # without re-zeroing (and leaking a fresh empty container) at every
        # loop execution.
        self.entry_zeros: list[dict[str, Any]] = []
        self._loop_zero_names: set[str] = set()
        self._loop_zero_skip: set[str] = set()
        # Synthetic zero-argument functions that build one module container
        # inside a scope of their own: a container display whose nested
        # tuples need temporary statements cannot construct at module scope,
        # so the construction moves into a function the module init calls.
        self.synth_container_inits: list[dict[str, Any]] = []
        self.constants: dict[str, dict[str, Any]] = {}
        self._module_frozen_paths: dict[str, str] = {}
        self._module_assign_exprs: dict[str, ast.expr] = {}
        self.type_aliases: dict[str, str] = {}
        # Erased names imported only under `if TYPE_CHECKING:` (issue #412).
        self.checking_aliases: dict[str, str] = {}
        self.comp_elt: ast.expr | None = None
        self.comp_key: ast.expr | None = None
        self.comp_kind = "list"
        self.comp_gens: list[ast.comprehension] = []
        self.comp_ifs: list[ast.expr] = []
        self.comp_dest: str | None = None
        self.comp_init: dict[str, Any] | None = None
        self.comp_expect: dict[str, Any] | None = None
        self.comp_ready = False
        # `all`/`any` over a comprehension fuses the loop into a bool
        # accumulator instead of materializing the element list: the pair
        # is (result name, want_all). None means the comp builds its list.
        self.comp_pred: tuple[str, bool] | None = None
        # The inference peek (issue #500): while True, `_expr` is running
        # speculatively to learn a value's type; the emitted IR and the
        # temp counter are discarded, and any fence becomes the inference
        # refusal (`PS1001` with a hint), never the inner diagnostic.
        self.inf_peek = False
        self.inf_depth = 0
        # The expected type the caller of the peek wants for an empty
        # display: None inside the peek (ambiguity is a fence, never a
        # guess), the annotation's type on the real pass.
        self.peek_infer: dict[str, Any] | None = None
        self.break_flag: str | None = None
        self.continue_flag: str | None = None
        self.broke_flag = None
        # Active except handlers: bound name, or a bare-raise temp once made.
        self.exc_stack: list[str] = []
        # `except ... as name` deletes the name at handler end (CPython del).
        self.dead_names: set[str] = set()
        # Manifest handle ownership (issue #224): local name -> the handle
        # type it carries. A consumed name moves here-then-out: `_ffi_call`
        # removes the entry on consume so a later read is a fence, and the
        # function-end pass frees what is still owned.
        self.handle_locals: dict[str, dict[str, Any]] = {}
        # Names a consuming call killed. A later read of one fences with
        # PS4010 (use after consume).
        self.consumed_handles: set[str] = set()
        # Handle names this function returned. A returned handle belongs to
        # the caller, so the scope exit does not free it (issue #224).
        self.returned_handles: set[str] = set()
        # Names holding a borrowed handle: the function got it from its caller
        # (a handle-typed parameter, or an alias of one) and must hand it back
        # alive, so the scope exit never frees it (issue #224).
        self.borrowed_handles: set[str] = set()
        # boxed:begin
        # Island module name -> the hidden local that owns its handle
        # (issue #553). Reset per function scope, like `handle_locals`.
        self.island_modules: dict[str, str] = {}
        # boxed:begin
        # Type peeks outside a lowering scope (the boxed top-level probe,
        # the call-site pin pass, issues #650 and #643) set this while they
        # infer: an island call peeked there cannot import a module handle,
        # so `_island_module_handle` returns an isolated handle node instead
        # of binding one.
        self.peeking = False
        # boxed:end
        # The boxed per-definition fallback tier (issue #612): when true, a
        # definition whose body fences is planned for the island instead of
        # refusing the compile. Set by `--fallback=cpython`
        # through `boxed_definitions`.
        from pyscriptc.boxed import definitions_tier

        self.fallback_definitions = definitions_tier()
        # Names this compile plans for the island, from the fence list.
        self.island_fns: set[str] = set()
        # Class definitions planned for the island (issue #628): the island
        # seed defines them in CPython and compiled callers reach the class
        # object through a handle.
        self.island_classes: set[str] = set()
        # Class name -> the hidden local that owns its island handle, reset
        # per function scope like `island_modules`.
        self.island_class_handles: dict[str, str] = {}
        # boxed:begin
        # The per-module plane split: another module's island classes this
        # module imported (`from other import Cls` where `Cls` rides that
        # module's island floor). Name -> (defining module, class name); the
        # handle, the call and the base-class refusal all go through the
        # namespaced seam (`ps_island_mod_def_handle`).
        self.island_floor_classes: dict[str, tuple[str, str]] = {}
        # boxed:end
        # The per-definition probe state: the definition list to probe and
        # the names the probe fenced.
        self._boxed_functions: list[ast.FunctionDef] = []
        self._boxed_island: set[str] = set()
        self._boxed_demoted_by: dict[str, str] = {}
        # Issue #1307: the module-level definitions the source marks
        # `@island`. The marker is per definition: it routes that one
        # definition to the island lane and nothing else. The spellings
        # tuple holds the import-bound names the marker decorator may
        # spell, for the island seed's decorator strip.
        self._island_marked: set[str] = set()
        self._island_marked_spellings: tuple[frozenset[str], frozenset[str]] = (frozenset(), frozenset())
        # Issue #1309: the module-level definitions the source marks
        # `@specialize`. The marker asserts the per-call-site
        # monomorphization the compiler already performs, and the
        # specialization report reads the lowering's own instantiation
        # facts against it. The spellings tuple holds the import-bound
        # names the marker decorator may spell.
        self._specialize_marked: set[str] = set()
        self._specialize_marked_spellings: tuple[frozenset[str], frozenset[str]] = (frozenset(), frozenset())
        # The marked definition nodes, name -> node (the check's spans and
        # the report's lines read them).
        self._specialize_marked_nodes: dict[str, Any] = {}
        # The specialization report's rows: one per marked definition, read
        # from the lowering's own instantiation bookkeeping (issue #1309).
        self.specialization_rows: list[dict[str, Any]] = []
        # Refs #641: the cross-module island-refusal fences, parked so the
        # module's own island planning never drops them.
        self._boxed_sibling_fences: list[Fence] = []
        # Refs #641: the module-level island refusals (a cross-package import
        # of a definition the other module planned for the island). They
        # belong to no definition and survive the island planning, so the
        # package merge adds them to the unit's fence list.
        self._boxed_module_fences: list[Fence] = []
        # The island top level (issue #613): the entry body is probed like a
        # definition, and a fenced probe plans the whole module top level for
        # the island (Decision A). `entry_fn_name` then names the entry whose
        # fences drop with the top level.
        self._boxed_top_island = False
        # The per-module plane split: a program compile keeps the native lane
        # and the island lane side by side, so a call into another module's
        # island floor crosses the boundary instead of refusing.
        self._boxed_plane_split = False
        # The island group (the plane split's cycle rule): this unit rides
        # the island floor whole-module. The merge sets it from the program
        # plan's cycle members before the catalog pass, so the export table
        # agrees on which definitions the unit keeps.
        self._boxed_island_unit = False
        # The island group's own module-level fences drop with its top
        # level: the group's bootstrap execs the real body, so a lambda the
        # checker refuses or an empty container literal is CPython's own
        # there, exactly as under the whole-program island.
        self._boxed_island_unit_drops_module_fences = False
        # The island group's member names (the cycle rule's closed set). The
        # group bootstrap installs every member in `sys.modules` before the
        # per-module seeds run, so a seed import of a group member resolves
        # against that namespace even when the member's own exports carry no
        # island flag.
        self._boxed_island_group: set[str] = set()
        # boxed:end
        self.module_name = ""
        self.is_package = False
        self.cataloguing = False
        # A program directory: sibling modules are imported by their plain
        # names and `__main__.py` is the entry point.
        self.program = False
        # A program module whose body runs at import time (every program
        # module except `__main__`): it synthesizes `<module>.__init__`.
        self.module_init = False
        # Project mode: the entry module keeps its dotted name but plays the
        # `__main__` role (its script body is the program's entry).
        self.entry_module = False
        # The program root package name, when the tree is a program. It is the
        # prefix for the program's own package-style names.
        self.program_root = ""
        # The native-plane data rebase (issue #1635): when a program compile
        # stages sibling data files, `__file__` and the module constants
        # folded from it emit a `ps_data_rebase` call against this
        # compile-time program root instead of the bare frozen path, so the
        # staged `pyscriptc-data` tree answers after a relocation. Empty
        # means no staging: the frozen constant is the whole story
        # (divergence 46).
        self.data_rebase_root = ""
        self.data_rebase_name = ""
        # The top-level names of the dependency source roots (issue #398):
        # a program module may import them by their plain names, the way
        # `sys.path` resolves an unpacked wheel's packages.
        self.program_roots: set[str] = set()
        # The module-root seam (issue #403): the roots this compile resolves
        # import names against. `package.lower_directory` fills it; nothing
        # reads it yet.
        self.roots: RootSet = RootSet()
        self.package: dict[str, dict[str, dict[str, Any]]] | None = None
        self.pkg_funcs: dict[str, dict[str, Any]] = {}
        self.class_aliases: dict[str, str] = {}
        self.global_slots: dict[str, dict[str, Any]] = {}
        self.fn_globals: set[str] = set()
        # `nonlocal` declarations for the function being lowered.
        self.fn_nonlocals: set[str] = set()
        # Env-bound names for the function being lowered (its captured outer
        # slots). Top-level functions have none.
        self.captures: dict[str, dict[str, Any]] = {}
        # Env-first nested functions collected while lowering a module.
        self.nested_fns: list[dict[str, Any]] = []
        self.nested_n = 0
        # The module's own function definitions, name -> def, so a call site
        # can queue a frame-specialized copy of the callee (issue #441).
        self.module_fns: dict[str, ast.FunctionDef] = {}
        self.fn_return_types: dict[str, dict[str, Any]] = {}
        self.fn_gen_frames: dict[str, str] = {}
        self.scan_fn_defs: dict[str, ast.FunctionDef] = {}
        # (class, method) -> def, the same registry for a frame-specialized
        # method copy (issue #441).
        self.method_nodes: dict[tuple[str, str], ast.FunctionDef] = {}
        # (class, method, slot, type_key) -> emitted method-copy name.
        self.frame_method_fns: dict[tuple[str, str, int, str], str] = {}
        # Queued frame-specialized method copies: (class, owner, method,
        # emitted name, def, slot, frame type).
        self.frame_method_queue: list[tuple[str, str, str, str, ast.FunctionDef, int, dict[str, Any]]] = []
        # `name = const` initializers for active global slots, emitted at the
        # top of main as ps_global_set_* calls.
        self.global_inits: list[dict[str, Any]] = []
        # Class keywords awaiting the `__init_subclass__` emission pass
        # (issue #1709): the subclass name maps to the keyword list of its
        # class statement, and the validated hook calls join the module's
        # global initializers after every other init.
        self.initsub_class_keywords: dict[str, list[ast.keyword]] = {}
        self.initsub_inits: list[dict[str, Any]] = []
        # Module assignments and decorated definitions whose value may be a
        # callable: they need every function signature, which does not exist
        # during `_split_entry`, so they bind after the sigs pass, in source
        # order.
        self.deferred_module: list[ast.stmt] = []
        # Advisory notes the lowering wants on stderr (`note: ...`): the
        # erased class decorators (divergence 52) and any future
        # compile-and-run-anyway seam. The CLI prints them from
        # `module["_notes"]` and they never gate the compile.
        self.module_notes: list[str] = []
        # Re-entrancy guard: `_bind_module_assign` defers candidates unless a
        # deferred bind is replaying it.
        self._deferring = False
        # Names of the current function's locals boxed into heap cells because
        # a nested callable captures them by pointer.
        self.boxed_names: set[str] = set()
        # Line of the first true script statement; global inits before it may
        # hoist, later ones lower inside the entry to keep source order.
        self._script_line: int | None = None
        # Ids of the live statements that came out of a `__main__` guard of
        # the main module: their assigns are script text even when
        # `_script_line` stays None (a guard whose body is the module's only
        # non-definition text). Populated by `_live_statements`.
        self._guard_stmts: set[int] = set()
        # Name of the synthesized entry function (`main`/`__entry__`), if any.
        self.entry_fn_name: str | None = None
        # `global` declarations per function body, cached by body-list identity:
        # the scan pass and the lowering pass would otherwise walk each function
        # tree twice for the same `ast.Global` nodes. Bodies are not mutated
        # after parsing, so identity is a stable key within one lower_file run.
        self._globals_cache: dict[int, frozenset[str]] = {}
        # `global X` names a function assigns from a function-local import
        # (`from pyscriptc import assess as _assess` then `assess = _assess`):
        # X resolves at module scope exactly like the top-level import would.
        # The record carries what the replayed import bound so the write can
        # prove it is the alias init and not some other store. Populated by
        # `_scan_global_aliases` before any body lowers.
        self.global_aliases: dict[str, dict[str, Any]] = {}
        # The function body being lowered, so `del name` can see a later load.
        self.fn_body: list[ast.stmt] = []
        # Names bound to frozenset(...). The value is still the set list. .add and
        # .remove on these names stay fenced. A plain set name is not in this set.
        self.frozen_names: set[str] = set()
        # `if x is not None:` narrowing on a tagged optional: inside the taken
        # branch a read of the name lowers to its `_val` field. name -> opt typ.
        self.opt_unwrap: dict[str, dict[str, Any]] = {}
        # `if isinstance(x, T):` narrowing on a tagged dynamic value (issue
        # #1280): inside the taken branch a read of the name lowers to the
        # arm's projection off the same cell. name -> arm type.
        self.dyn_narrow: dict[str, dict[str, Any]] = {}
        # `if isinstance(x, Cat):` narrowing on a discriminated union (issue
        # #1677): inside the taken branch a read of x projects the payload
        # out of the tagged cell typed as the arm. name -> arm type.
        self.union_narrow: dict[str, dict[str, Any]] = {}
        # Zero-cost int refinements proved by guards in the current flow:
        # a name in this set carries the phantom nonzero fact and no runtime
        # representation changes.
        self.nonzero_ints: set[str] = set()
        # Proven element types of Any-container reads (issue #781), keyed by
        # the read node's (line, col): the emitter loads the proven LLVM
        # shape out of the unresolved cell.
        self._any_proven: dict[tuple[int, int], dict[str, Any]] = {}
        # Full signatures (names, defaults, keyword-only flags) of nested defs,
        # keyed by the identity of the local's func type, so a call through
        # that local binds keywords like a call to a module-level def. A
        # rebound local carries a different type object and loses the entry.
        self.local_sigs: dict[int, tuple[dict[str, Any], list[dict[str, Any]]]] = {}
        # The value a module-level type alias spells (issue #413): the name
        # a `X: TypeAlias = T` statement binds, and the annotation syntax an
        # annotation that names `X` lowers as. The value is the syntax, not
        # the lowered type, so an alias may name a class collected later.
        self.type_alias_types: dict[str, ast.expr] = {}
        # The aliases being resolved right now (issue #413): a cycle in the
        # alias chain fences instead of recursing forever.
        self.type_alias_stack: set[str] = set()
        # `UserId = NewType("UserId", int)` binds a phantom type: the name is
        # a distinct type in every annotation, its representation is the
        # base type's unchanged, and the constructor call is the zero-cost
        # retyping of its one argument. The value is the base type node,
        # itself phantom-marked when the chain spells NewType over NewType.
        self.newtypes: dict[str, dict[str, Any]] = {}
        # User exception classes take codes after the builtin table (1–8).
        self.exc_n = USER_EXC_BASE
        # TypeVar erasure (tier-2): name -> bound type or None when unbound.
        # Annotations on an unbound TypeVar produce {"kind": "typevar"}
        # placeholders that only ever live in signatures/field tables;
        # call sites monomorphize them into concrete instantiations.
        self.typevars: dict[str, dict[str, Any] | None] = {}
        # The `bound=` annotation node of each TypeVar, resolved on first
        # read (issue #412): the bound may name a class the module declares
        # below the TypeVar, so it cannot lower at declaration time.
        self.typevar_bounds: dict[str, ast.expr | None] = {}
        # Active substitution while lowering one instantiation.
        self.tv_subst: dict[str, dict[str, Any]] = {}
        # Functions whose signature carries placeholders, name -> def.
        self.generic_fns: dict[str, ast.FunctionDef] = {}
        # (fn, ((typevar, type_key), ...)) -> emitted name, plus the queue
        # of instantiations still to lower (fn, emitted name, mapping).
        self.inst_fns: dict[tuple[str, tuple[tuple[str, str], ...]], str] = {}
        self.inst_queue: list[tuple[str, str, dict[str, dict[str, Any]]]] = []
        # Frame-parameter specializations (issue #441): a generator frame
        # passed into an Iterator[T]-shaped parameter queues one copy of the
        # callee whose parameter type is the frame. (fn, slot, type_key) ->
        # emitted name, plus the queue of (fn, emitted name, slot, frame
        # type) copies still to lower.
        self.frame_fns: dict[tuple[str, int, str], str] = {}
        self.frame_queue: list[tuple[ast.FunctionDef, str, int, dict[str, Any]]] = []
        # (class, (type_key, ...)) -> emitted class name, plus queued
        # (base ClassDef, emitted name, mapping) class instantiations.
        self.class_insts: dict[tuple[str, tuple[str, ...]], str] = {}
        self.class_queue: list[tuple[ast.ClassDef, str, dict[str, dict[str, Any]]]] = []
        # The substituted (params, ret) while an instantiation lowers.
        self.inst_sig: tuple[list[dict[str, Any]], dict[str, Any]] | None = None
        # The original (params, ret) while a frame-specialized copy lowers
        # (issue #441): the copy's emitted name is not in `sigs`.
        self.frame_sig: tuple[list[dict[str, Any]], dict[str, Any]] | None = None
        # Optional checker bridge (issue #87): a `CheckerBridge` that answers
        # "what type did the checker infer here" with the checker's own
        # inferred-type map. None means no bridge: lowering keeps every
        # inference fence exactly as before.
        self.bridge: Any = None
        # Cross-module parameter pinning (issue #87, `pyscriptc infer`):
        # the checker's call-site facts, keyed by module stem and qualified
        # name, with the source line/col of each call. Set by `pyscriptc
        # infer`; None means the compiler's own same-module pin stands.
        self.call_site_facts: Any = None
        # Every fact the checker proved and the lowerer accepted this run,
        # for `compile --debug` and `pyscriptc infer`. A record carries the
        # module, qualified name, the accepted IR type and a render of the
        # checker's proof. The bridge owns the list when one is wired, so
        # a package compile gathers every file's records in one place.
        self.infer_records: list[dict[str, Any]] = []
        # The pin-pass caller caches (issue #500, per pin round): the
        # def-independent facts of each caller, reused across the pending
        # defs of one `_pin_call_site_params` run. The calls list is the
        # caller's Name-callee call nodes (a pure AST walk); the locals
        # table is what `_call_site_locals` derives, keyed by the pin epoch
        # so a pin landing mid-round (a new caller-parameter annotation, a
        # new signature) recomputes the callers it can now see differently.
        # Both reset at the start of every pin pass.
        self._pin_epoch: int = 0
        self._pin_caller_calls: dict[int, list[ast.Call]] = {}
        self._pin_caller_locals: dict[tuple[int, int], dict[str, dict[str, Any]]] = {}
        # The export-table reads this run made (issue #424, the catalog
        # fixpoint): (module, member) pairs, or (module, None) for a
        # module-presence check. The catalog memo compares exactly these
        # entries between rounds, so a unit whose imports did not change
        # reuses its previous round's result instead of re-lowering.
        self._export_reads: set[tuple[str, str | None]] = set()

    def fail(self, node: ast.AST, code: str, message: str) -> NoReturn:
        raise Fence(code, message, span_of(node, self.filename), self.function)

    def fail_base(self, node: ast.AST, code: str, message: str, base: ast.expr) -> NoReturn:
        """Fence a class base, recording the base it refused (issue #1313).

        The class-base census needs the resolved base expression and its
        kind on the fence, so the coverage report can count the bases by
        kind instead of estimating them. The resolution lives here, where
        the import bindings are known; the naming lives in
        `pyscriptc.classbase`.
        """
        raise Fence(
            code,
            message,
            span_of(node, self.filename),
            self.function,
            self._resolve_base_census(base),
        )

    def _resolve_base_census(self, node: ast.expr) -> dict[str, str]:
        """The resolved base expression and its census kind (issue #1313).

        The resolution answers three questions: what the base spells, which
        module it came from, and whether it is an exception or an enum. A
        base that resolves to nothing (a name the lowering never saw) has
        no module, and the census kind is then `other`.
        """
        from pyscriptc import classbase

        member = ""
        module = ""
        is_exception = False
        is_enum = False
        target = node
        if isinstance(target, ast.Subscript):
            target = target.value
        if isinstance(target, ast.Name):
            if target.id in EXCEPTIONS:
                is_exception = True
                member = target.id
            alias = self.type_aliases.get(target.id)
            if alias is not None:
                member = alias
            member_module = self.stdlib_imports.get(target.id)
            if member_module is not None:
                # A `from enum import StrEnum` whose member is outside the
                # lowered subset records where the name came from (issue
                # #732), so the census reads the module off that record.
                module = member_module[0]
                member = member_module[1]
            refused = self.refused_imports.get(target.id)
            if refused is not None:
                # A `from sqlalchemy.orm import DeclarativeBase` whose module
                # the closed table refused: the name still says which
                # library it came from.
                module = refused
                member = target.id
            binding = self.bindings.get(target.id)
            if binding is not None:
                module = binding.module
                member = binding.attr or member
                if binding.kind == "island_floor_class":
                    module = binding.module
            known = self.classes.get(target.id)
            if known is not None and tget(known, "enum"):
                is_enum = True
            if not member and target.id not in self.bindings and target.id not in self.classes:
                # A name nothing in the tree binds: the base is a builtin
                # (`class C(list)`) or a name the lowering never saw. The
                # builtin kinds are named from the name itself; the rest
                # stays the `other` kind.
                member = target.id
        elif isinstance(target, ast.Attribute):
            resolved = self._resolve_module(target)
            if resolved is not None:
                module = resolved[1]
                member = resolved[2]
            else:
                # The base names a module the tree does not bind: the import
                # itself already fenced (a closed-table import), so the
                # dotted prefix is the only module the base names.
                module = _dotted_prefix(target)
                member = target.attr
                if not self._is_module_like_root(module):
                    module = ""
                    member = ""
        if member and not is_exception:
            kind = classbase.typing_base_kind(member)
            if kind is not None:
                return _census_row(node, module, kind)
            kind = classbase.enum_base_kind(member)
            if kind is not None:
                return _census_row(node, module, classbase.KIND_ENUM)
            kind = classbase.builtin_base_kind(member)
            if kind is not None:
                return _census_row(node, module, kind)
        kind = classbase.kind_of(
            member=member,
            module=module,
            is_exception=is_exception,
            is_enum=is_enum,
        )
        return _census_row(node, module, kind)

    def _is_module_like_root(self, dotted: str) -> bool:
        """True when the root name of a dotted base is a module name.

        A base the import did not bind (`import sqlalchemy.orm` fenced at
        the import) still names its module in the dotted spelling, but a
        base on a local value (`value.attr.Base`) does not. The root is a
        module when nothing local owns the name: no binding, no class, no
        function, no constant.
        """

        root = dotted.split(".", 1)[0]
        if not root:
            return False
        return not (
            root in self.bindings
            or root in self.classes
            or root in self.sigs
            or root in self.constants
            or root in self.declared
            or root in self.locals
        )

    def mobile_guard(self, node: ast.AST, surface: str, key: str) -> None:
        """Fence a surface a mobile target cannot carry.

        `surface` is the call as the user wrote it (`subprocess.run`), `key`
        the excluded runtime it needs (`subprocess`, `osfd`). On a mobile
        triple the archive leaves that runtime file out, so lowering it would
        link an undefined symbol. The fence keeps the same code the desktop
        build gives and adds the mobile reason.
        """
        if not is_mobile_target_name(self.target):
            return
        from pyscriptc.mobile import mobile_fence_hint

        hint = mobile_fence_hint(key)
        if hint is None:
            return
        self.fail(node, "PS2001", f"{surface} is not lowered on a mobile target: {hint}")

    def mobile_symbol_guard(self, node: ast.AST, symbol: str) -> None:
        """Fence a lowered call whose runtime symbol the mobile archive drops.

        The symbol table is the whole truth here: every runtime file the
        mobile archive leaves out defines a known set of symbols, so a call
        that names one of them cannot link, whatever the surface is called.
        """
        if not is_mobile_target_name(self.target):
            return
        from pyscriptc.mobile import MOBILE_EXCLUDED_SYMBOLS, mobile_fence_hint

        surface = MOBILE_EXCLUDED_SYMBOLS.get(symbol)
        if surface is None:
            return
        hint = mobile_fence_hint(surface)
        assert hint is not None
        self.fail(node, "PS2001", f"{symbol} is not lowered on a mobile target: {hint}")

    def _desugar(self, tree: ast.Module) -> ast.Module:
        """Pre-lowering syntax pass. Runs once, before any statement is
        lowered (called from `module`).

        A desugar pass receives the parsed module tree and returns the tree
        to lower: a replacement `ast.Module` whose statements the lowering
        below accepts. It must not lower anything itself, touch IR state
        (`self.bindings`, `self.prelude`, `self.sigs`, ...), or collect
        fences; those belong to the lowering passes that run after it.

        Today lowering happens inline (`for` becomes `while` inside
        `_for`/`_for_range`, not before it). The one rewrite here is the
        bare `Final` qualifier (issue #417): `X: Final = value` carries no
        type, so it lowers as the plain `X = value` the checker infers from.
        """
        _erase_bare_final(tree)
        from pyscriptc.lower._parse import rewrite_compat_imports, scan_compat_imports
        from pyscriptc.lower._service import rewrite_serve

        tree = rewrite_serve(tree, self.filename)
        # The serve splice's generated handlers carry the compat spellings
        # themselves; the user-tree scan ran before the splice, so their
        # names bind here, before the rewrite drops the generated import.
        generated, _drops = scan_compat_imports(tree)
        if generated:
            names = getattr(self, "parse_names", None) or {}
            names.update(generated)
            self.parse_names = names
        # The db veneer desugars before the compat imports drop: the rewrite
        # reads the same binding table and extends it for the synthesized
        # helpers' parse spelling (issue #1872).
        from pyscriptc.lower._dbquery import rewrite_db_queries

        db_names = getattr(self, "parse_names", None) or {}
        tree, _added_json = rewrite_db_queries(tree, db_names)
        self.parse_names = db_names
        return rewrite_compat_imports(tree)

    def _ir_name(self, name: str) -> str:
        if self.module_name:
            return f"{self.module_name}.{name}"
        return name

    def _drain_instances(
        self,
        lowered: list[dict[str, Any]],
        lowered_classes: list[dict[str, Any]],
        fences: list[Fence],
    ) -> None:
        """Lower every queued TypeVar instantiation to a concrete copy.

        Call sites discover specializations while ordinary bodies lower;
        each queued entry is lowered here with `self.tv_subst` holding its
        TypeVar mapping so annotations inside the copy resolve concretely.
        New specializations found inside a copy just extend the queues.
        """
        while self.inst_queue or self.class_queue:
            while self.class_queue:
                node, emit_name, mapping = self.class_queue.pop(0)
                self.function = emit_name
                self.caught = []
                self.tv_subst = mapping
                try:
                    record = self._lower_class(node, emit_name)
                    if record is not None and not self.caught:
                        lowered_classes.append(record)
                    fences.extend(self.caught)
                except Fence as exc:
                    fences.append(exc)
                    fences.extend(self.caught)
                finally:
                    self.tv_subst = {}
            while self.inst_queue:
                fn_name, emit_name, mapping = self.inst_queue.pop(0)
                fn = self.generic_fns[fn_name]
                self.function = emit_name
                self.temp_n = 0
                self.prelude = []
                # boxed:begin
                self.island_modules = {}
                self.island_class_handles = {}
                # boxed:end
                self.caught = []
                self.fn_globals = self._globals_for(fn.body)
                self.fn_nonlocals = set()
                self.captures = {}
                params, ret = self.sigs[fn_name]
                params = [tmerge(param, {"type": self._subst(tacc(param, "type"), mapping, fn)}) for param in params]
                ret = self._subst(ret, mapping, fn)
                # A param whose TypeVar resolved to none takes no runtime
                # slot (void is not a value); it drops from the signature
                # and binds as the `None` constant for the body.
                dropped = {tacc(param, "name") for param in params if _type_kind(tacc(param, "type")) == "none"}
                params = [param for param in params if tacc(param, "name") not in dropped]
                self.locals = {tacc(param, "name"): tacc(param, "type") for param in params}
                saved_consts = {name: self.constants.get(name) for name in dropped}
                for name in dropped:
                    tset(self.constants, name, {"kind": "const", "value": None, "type": _type_rt({"kind": "none"})})
                self.frozen_names = set()
                self.opt_unwrap = {}
                self.nonzero_ints = set()
                self.boxed_names = set()
                self.fn_body = list(fn.body)
                self.tv_subst = mapping
                self.inst_sig = (params, ret)
                saved_bindings = dict(self.bindings)
                saved_aliases = dict(self.type_aliases)
                saved_declared = set(self.declared)
                saved_typevars = dict(self.typevars)
                saved_bounds = dict(self.typevar_bounds)
                saved_zeros = self.entry_zeros
                saved_zero_names = self._loop_zero_names
                saved_zero_skip = self._loop_zero_skip
                self.entry_zeros = []
                self._loop_zero_names = set()
                self._loop_zero_skip = self._unobservable_loop_zeros(list(fn.body))
                try:
                    body = self._body(list(fn.body))
                    if self.caught:
                        fences.extend(self.caught)
                        continue
                    if _type_kind(ret) != "none" and not _always_returns(body):
                        self.fail(fn, "PS1004", f"{fn.name} can fall off the end and return None")
                    record = {
                        "name": self._ir_name(emit_name),
                        "params": params,
                        "returnType": ret,
                        "locals": [{"name": name, "type": typ} for name, typ in self.locals.items()],
                        "body": [*self.entry_zeros, *body],
                        "span": span_of(fn, self.filename),
                    }
                    if self.boxed_names:
                        tset(record, "boxed", sorted(self.boxed_names))
                    lowered.append(record)
                except Fence as exc:
                    fences.append(exc)
                finally:
                    self.bindings = saved_bindings
                    self.type_aliases = saved_aliases
                    self.declared = saved_declared
                    self.typevars = saved_typevars
                    self.typevar_bounds = saved_bounds
                    self.entry_zeros = saved_zeros
                    self._loop_zero_names = saved_zero_names
                    self._loop_zero_skip = saved_zero_skip
                    self.tv_subst = {}
                    self.inst_sig = None
                    for name, prev in saved_consts.items():
                        if prev is None:
                            self.constants.pop(name, None)
                        else:
                            tset(self.constants, name, prev)

    def _drain_frames(self, lowered: list[dict[str, Any]], fences: list[Fence]) -> None:
        """Lower every queued frame-specialized copy of a function.

        A generator frame passed into an iterator-shaped parameter needs
        the callee's own slot to carry the frame's layout, not the
        synthetic `iter_` cursor ({seq, idx}): the cursor read as a frame
        dereferences the frame's fields as a list cell and segfaults
        (issue #441). The copy is the same body with one parameter's type
        replaced by the frame type, so the copied body's `for`/`next()`
        dispatch on the frame's real `__iter__`/`__next__` methods.

        The copy lowers under its own emitted name, so the original
        callee keeps its own signature and the two coexist: a call site
        that passes a frame calls the copy, every other call site calls
        the original.
        """
        while self.frame_queue:
            fn, emit_name, slot, frame_t = self.frame_queue.pop(0)
            self.function = emit_name
            self.temp_n = 0
            self.prelude = []
            # boxed:begin
            self.island_modules = {}
            self.island_class_handles = {}
            # boxed:end
            self.caught = []
            self.fn_globals = self._globals_for(fn.body)
            self.fn_nonlocals = set()
            self.captures = {}
            params, ret = self._coro_body_sig(fn.name)
            params = [dict(param) for param in params]
            self.frame_sig = (params, ret)
            if slot >= len(params):
                fences.append(Fence("PS2002", "the frame parameter is gone", span_of(fn, self.filename), fn.name))
                continue
            tset(params[slot], "type", frame_t)
            if _type_kind(frame_t) == "func":
                # The callable crossing (G3b, issue #442): the copy's
                # parameter is the frame-returning callable, so the body
                # call answers the frame. The copy's own return type
                # narrows with it: the body hands the frame back, and the
                # caller reads it as the frame (the annotation's cursor
                # would make the call site's `for` read the frame's fields
                # as a list cell).
                ret = self._callable_frame_return(frame_t, ret)
            self.locals = {tacc(param, "name"): tacc(param, "type") for param in params}
            self.frozen_names = set()
            self.opt_unwrap = {}
            self.nonzero_ints = set()
            self.boxed_names = set()
            self.fn_body = list(fn.body)
            saved_bindings = dict(self.bindings)
            saved_aliases = dict(self.type_aliases)
            saved_declared = set(self.declared)
            saved_typevars = dict(self.typevars)
            saved_bounds = dict(self.typevar_bounds)
            saved_zeros = self.entry_zeros
            saved_zero_names = self._loop_zero_names
            saved_zero_skip = self._loop_zero_skip
            self.entry_zeros = []
            self._loop_zero_names = set()
            self._loop_zero_skip = self._unobservable_loop_zeros(list(fn.body))
            try:
                body = self._body(list(fn.body))
                if self.caught:
                    fences.extend(self.caught)
                    continue
                if _type_kind(ret) != "none" and not _always_returns(body):
                    self.fail(fn, "PS1004", f"{fn.name} can fall off the end and return None")
                lowered.append(
                    {
                        "name": emit_name,
                        "params": params,
                        "returnType": ret,
                        "locals": [{"name": name, "type": typ} for name, typ in self.locals.items()],
                        "body": [*self.entry_zeros, *body],
                        "span": span_of(fn, self.filename),
                    }
                )
            except Fence as exc:
                fences.append(exc)
            finally:
                self.bindings = saved_bindings
                self.type_aliases = saved_aliases
                self.declared = saved_declared
                self.typevars = saved_typevars
                self.typevar_bounds = saved_bounds
                self.entry_zeros = saved_zeros
                self._loop_zero_names = saved_zero_names
                self._loop_zero_skip = saved_zero_skip
                self.frame_sig = None

    def _bind_star(self, module: str, stmt: ast.AST, fences: list[Fence]) -> None:
        """Bind the names `from module import *` brings in.

        CPython binds the module's `__all__` when it has one and every
        public name otherwise. The export table records the module's
        `__all__` under the `__all__` key, so the star binds the same set.
        A name the table does not carry is skipped: the star import only
        brings in what the module exports.
        """

        exported = self._export_lookup(module, None)
        if exported is None:
            fences.append(
                Fence(
                    "PS2002",
                    f"{module} is not a module in this package",
                    span_of(stmt, self.filename),
                    None,
                )
            )
            return
        declared = tget(exported, "__all__")
        names = tget(declared, "names") if isinstance(declared, dict) else None
        for name in sorted(exported):
            if name == "__all__":
                continue
            if names is not None:
                if name not in names:
                    continue
            elif name.startswith("_"):
                continue
            self._bind_one_export(module, name, name, stmt, fences)

    def _export_lookup(self, module: str, member: str | None) -> dict[str, Any] | None:
        """One export-table read, recorded for the catalog memo.

        Every read the lowerer makes goes through here (or through the
        helpers that call it), so the catalog memo can compare exactly the
        entries a unit consumed: when they are unchanged, the unit's
        lowering is unchanged and the previous round's result stands.
        """

        package = self.package or {}
        self._export_reads.add((module, member))
        bucket = package.get(module)
        if bucket is None:
            return None
        return bucket if member is None else bucket.get(member)

    def _export_table(self) -> dict[str, dict[str, dict[str, Any]]]:
        """The whole export table, recorded as one table-wide read.

        A scan over every bucket sees everything, so the catalog memo
        invalidates the unit when any part of the table changes.
        """

        self._export_reads.add((WHOLE_TABLE, None))
        return self.package or {}

    def _bind_one_export(self, module: str, name: str, local: str, stmt: ast.AST, fences: list[Fence]) -> None:
        item = self._export_lookup(module, name)
        if item is None:
            fences.append(
                Fence(
                    "PS2002",
                    f"{module}.{name} is not exported by this package",
                    span_of(stmt, self.filename),
                    None,
                )
            )
            return
        if local in self.bindings or local in self.constants or local in self.declared or local in self.sigs:
            # The one idempotent rebind (issue #1942): the signature and
            # field priming installs the class shapes an export reaches
            # into the consumer before the consumer's own import spells
            # them, and the install marks the name declared. An explicit
            # import of the very same class is not a collision - it is the
            # binding the prime anticipated. The shape install is the
            # only writer of the class alias namespace, so an alias match
            # against an imported record of the same canonical name is
            # proof the declaration came from the prime; anything else is
            # the genuine double binding the fence names.
            alias = self.class_aliases.get(local)
            primed = (
                local not in self.bindings
                and local not in self.constants
                and local not in self.sigs
                and alias is not None
                and _record_kind(item) == "class"
                and str(tget(item, "name")) == alias
                and bool(tget(self.classes.get(alias, {}), "imported"))
            )
            if not primed:
                fences.append(Fence("PS2002", f"{local} is already bound", span_of(stmt, self.filename), None))
                return
        if _record_kind(item) == "const":
            tset(self.constants, local, tacc(item, "value"))
            self.declared.add(local)
            return
        if _record_kind(item) == "func":
            # boxed:begin
            # Refs #641: the defining module planned the function for the
            # island, so the merged module emits no body for it. The runtime
            # keeps one island namespace per binary, so a call across a
            # package boundary into another module's island floor has no
            # seam to cross: the import refuses here, at module level, where
            # the fence survives the module's own island planning.
            if tget(item, "island"):
                # The per-module plane split: the defining module planned the
                # definition for its own island floor, and a program compile
                # keeps the two planes side by side. The call crosses the
                # boundary through the boxed seam, namespaced by the
                # defining module (`ps_island_mod_fn_invoke`). A package
                # compile (no program) has no per-module seed to cross
                # into, so it refuses as before.
                if self.program and self._boxed_cross_module_island():
                    tset(self.bindings, local, Binding("island_floor", module, name, False, tacc(item, "return")))
                    self.declared.add(local)
                    return
                fence = Fence(
                    "PS2002",
                    f"{module}.{name} runs on the island floor of its own module, and importing it "
                    "crosses a package boundary into it. Compile the tree as a program "
                    "(--program --fallback=cpython) so the whole program runs island-side, "
                    "or make the definition lower natively.",
                    span_of(stmt, self.filename),
                    None,
                )
                fences.append(fence)
                self._boxed_module_fences.append(fence)
                return
            # boxed:end
            tset(self.pkg_funcs, local, item)
            tset(self.bindings, local, Binding("pyfunc", module, name, False, tacc(item, "return")))
            self.declared.add(local)
            self._install_return_class(module, tacc(item, "return"), stmt, fences)
            return
        if _record_kind(item) == "class":
            # boxed:begin
            # The defining module planned the class for its own island floor
            # (issue #628): no native body exists, so the import cannot
            # install a lowered class record. Binding the name as a
            # cross-module island class keeps the import from fencing the
            # module level: the uses that need the class natively (a base
            # class, an `except` clause) fence their own definition instead
            # of the whole module, and the uses that only call or pass it
            # cross the boundary through the boxed seam.
            if tget(item, "island"):
                if self.program and self._boxed_cross_module_island():
                    # The class object lives in the *defining* module's island
                    # namespace, which is not always the module the import
                    # names: a package re-exports it (`from ._utils import
                    # *`), so the entry carries the owner.
                    owner = str(tget(item, "module") or module)
                    tset(self.bindings, local, Binding("island_floor_class", owner, name, False))
                    tset(self.island_floor_classes, local, (owner, name))
                    self.declared.add(local)
                    return
                fence = Fence(
                    "PS2002",
                    f"{module}.{name} runs on the island floor of its own module, and importing it "
                    "crosses a package boundary into it. Compile the tree as a program "
                    "(--program --fallback=cpython) so the whole program runs island-side, "
                    "or make the class lower natively.",
                    span_of(stmt, self.filename),
                    None,
                )
                fences.append(fence)
                self._boxed_module_fences.append(fence)
                return
            # boxed:end
            self._install_class_export(local, item, stmt, fences, module)
            return
        if _record_kind(item) == "module":
            # A module re-exported by the package (`from . import core` in
            # `pkg/__init__.py`, issue #405): the name binds the submodule.
            self._bind_pkg_module(local, str(tacc(item, "module")), stmt, fences)
            return
        if tacc(item, "kind") == "global":
            # A module-level global that lives in a runtime slot in the
            # defining module. The consumer reads it through the defining
            # module's qualified key, so the slot is installed locally with
            # a foreign key and no initializer: the defining module's own
            # `ps_global_set_*` runs in its module init.
            tset(
                self.global_slots,
                local,
                {
                    "type": dict(tacc(item, "type")),
                    "active": True,
                    "foreign_key": f"{tacc(item, 'module')}.{tacc(item, 'name')}",
                },
            )
            self.declared.add(local)
            return
        fences.append(
            Fence("PS2002", f"{module}.{name} is not a function or constant", span_of(stmt, self.filename), None)
        )

    def _install_return_class(self, module: str, typ: dict[str, Any], stmt: ast.AST, fences: list[Fence]) -> None:
        """Install a function export's class result alongside the function.

        A generator function's outward type is its frame class (`gen.<name>`,
        with `__iter__`/`__next__`), so consuming the function needs the
        class shape even when the user never names the class. The defining
        module still emits it; the consumer sees it imported, like any other
        class export.

        A synthetic tuple class (`tuple_2_dict_str__dict_str__str_...`, the
        return type of a function that answers a pair) is not an export:
        synthetic classes never enter the table (package.py). Its shape is
        the field list the tuple label spells, so the consumer declares the
        record here the way `_tuple_type` would have — the defining module
        still emits its own, and the two agree by name.
        """
        if _maybe_type_kind(typ) != "class" or tacc(typ, "name") in self.classes:
            return
        item = self._export_lookup(module, tacc(typ, "name"))
        if item is not None and _record_kind(item) == "class":
            self._install_class_export(tacc(typ, "name"), item, stmt, fences, module)
            return
        self._install_synthetic_tuple(typ, stmt)

    def _install_synthetic_tuple(self, typ: dict[str, Any], stmt: ast.AST) -> bool:
        """Declare the consumer-side record of an exported function's tuple
        return, or False when the type is not one.

        The label is the shape contract: `tuple[dict[str, dict[str, str]],
        dict[tuple[str, str | None], int]]` spells the field types in
        order. The slug name must already agree (the export's return type
        was lowered from the same annotation), so the record the consumer
        builds from the label is byte-identical to the defining module's.
        """
        name = str(tget(typ, "name") or "")
        label = str(tget(typ, "label") or "")
        if not name.startswith("tuple_") or not label.startswith("tuple[") or not label.endswith("]"):
            return False
        fields = self._tuple_fields_from_label(label[len("tuple[") : -1], stmt)
        if fields is None:
            return False
        tset(
            self.classes,
            name,
            {
                "fields": [{"name": f"_{index}", "type": field} for index, field in enumerate(fields)],
                "methods": {},
                "synthetic": True,
                "tuple": True,
            },
        )
        self.declared.add(name)
        return True

    def _tuple_fields_from_label(self, text: str, stmt: ast.AST) -> list[dict[str, Any]] | None:
        """The field types a tuple label spells, or None when it does not parse.

        The label is the `_show` spelling of the field types, comma
        separated at the top level. Nested brackets (`dict[str, str]`,
        `tuple[str, str | None]`) stay inside one field, so the split
        tracks depth.
        """
        parts: list[str] = []
        depth = 0
        current: list[str] = []
        for ch in text:
            if ch in "[(":
                depth += 1
            elif ch in "])":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append("".join(current).strip())
                current = []
                continue
            current.append(ch)
        parts.append("".join(current).strip())
        if any(not part for part in parts):
            return None
        fields = [self._parse_type_label(part, stmt) for part in parts]
        if any(field is None for field in fields):
            return None
        return fields

    def _parse_type_label(self, text: str, stmt: ast.AST) -> dict[str, Any] | None:
        """The type dict one label piece names, or None.

        The label grammar is the `_show` surface: the scalar kinds, the
        container shapes with brackets, and the `X | None` optional. A
        piece outside the surface (a class the consumer has not installed
        yet, a callable) refuses: the tuple stays uninstalled and the
        call site keeps its fence.
        """
        text = text.strip()
        if text.endswith(" | None"):
            elem = self._parse_type_label(text[: -len(" | None")], stmt)
            if elem is None:
                return None
            return self._opt_type(elem, stmt)
        if text in {"str", "int", "float", "bool", "bytes", "none"}:
            return _type({"kind": text})
        if text.endswith("]") and thas(text, "["):
            head, _, inner = text[:-1].partition("[")
            head = head.strip()
            inner_parts = self._tuple_fields_from_label(inner, stmt)
            if inner_parts is None:
                return None
            if head in {"list", "List"}:
                if len(inner_parts) != 1:
                    return None
                return _type({"kind": "list", "elem": inner_parts[0]})
            if head in {"dict", "Dict", "Mapping", "MutableMapping"}:
                if len(inner_parts) != 2:
                    return None
                return _type({"kind": "dict", "key": inner_parts[0], "value": inner_parts[1]})
            if head in {"tuple", "Tuple"}:
                return self._tuple_type(inner_parts, stmt)
        return None

    def _package_root(self) -> str | None:
        if self.package is None or not self.module_name:
            return None
        return self.module_name.split(".", 1)[0]

    def _is_own_package(self, module: str | None) -> bool:
        root = self._package_root()
        if root is None or not module:
            return False
        return module == root or module.startswith(root + ".")

    def _pkg_item(self, node: ast.AST, module: str, member: str) -> dict[str, Any]:
        item = self._export_lookup(module, member)
        if item is None:
            self.fail(node, "PS2001", f"{module}.{member} is not exported by this package")
        return item

    def _pkg_export(self, node: ast.AST, module: str, member: str) -> dict[str, Any]:
        item = self._pkg_item(node, module, member)
        if _record_kind(item) not in {"func", "const"}:
            self.fail(node, "PS2001", f"{module}.{member} is not exported by this package")
        return item

    def _linked_call(
        self,
        node: ast.Call,
        span: dict[str, Any],
        item: dict[str, Any],
        what: str,
        expect: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if _record_kind(item) != "func":
            self.fail(node, "PS2002", f"{what} is not a function")
        # boxed:begin
        # Refs #641: the defining module planned the callee for the island,
        # so the merged module emits no body for it. The runtime keeps one
        # island namespace per binary, so a call across a package boundary
        # into another module's island floor has no seam to cross: a named
        # refusal instead of a crash in the emitter.
        #
        # The refusal is a module-level fence (it belongs to no
        # definition), so it survives the module's own island planning.
        if tget(item, "island"):
            # The plane split (see `_bind_one_export`): in a program compile
            # the call crosses into the defining module's island floor
            # through the boxed seam instead of refusing. The actual
            # argument values marshal (the island side receives them
            # untyped); the result unboxes through the call site's
            # expectation.
            if self.program and self._boxed_cross_module_island():
                name = tacc(item, "ir_name").rsplit(".", 1)[1]
                return self._island_floor_call(node, span, tacc(item, "ir_name").rsplit(".", 1)[0], name, expect)
            fence = Fence(
                "PS2002",
                f"{what} runs on the island floor of its own module, and this call crosses a "
                "package boundary into it. Compile the tree as a program "
                "(--program --fallback=cpython) so the whole program runs island-side, "
                "or make the definition lower natively.",
                span,
                None,
            )
            self._boxed_module_fences.append(fence)
            raise fence
        # boxed:end
        args = self._fill_args(node, tacc(item, "params"), what)
        return _function_call(tacc(item, "ir_name"), args, tacc(item, "return"), span)

    def _body(self, statements: list[ast.stmt]) -> list[dict[str, Any]]:
        body: list[dict[str, Any]] = []
        saved_unwrap = dict(self.opt_unwrap)
        saved_dyn = dict(self.dyn_narrow)
        saved_union = dict(self.union_narrow)
        saved_nonzero = set(self.nonzero_ints)
        try:
            for index, stmt in enumerate(statements):
                if _is_docstring(stmt):
                    continue
                try:
                    lowered = self._stmt(stmt)
                except Fence as exc:
                    self.caught.append(exc)
                    continue
                body.extend(lowered)
                # A rebinding drops the dynamic-value proof from here on
                # (issue #1280): the name holds a fresh value, so the
                # narrowed projection would read the wrong cell. The rule is
                # per statement, not per scope: a rebinding after the read
                # keeps the proof for the statements before it, the ones
                # this loop already lowered.
                for name in list(self.dyn_narrow):
                    if self._stmt_rebinds(stmt, name):
                        self.dyn_narrow.pop(name)
                for name in list(self.union_narrow):
                    if self._stmt_rebinds(stmt, name):
                        self.union_narrow.pop(name)
                for name in list(self.nonzero_ints):
                    if self._stmt_rebinds(stmt, name):
                        self.nonzero_ints.discard(name)
                # `if x is None: <arm always exits>` (or any test that proves
                # x set when the other arm is the only one left) narrows x to
                # its tagged value for the rest of this body, unless a later
                # statement rebinds the name.
                if isinstance(stmt, ast.If):
                    when_true, when_false = self._narrow_names(stmt.test)
                    then_exits = _ast_exits(stmt.body) or (
                        len(lowered) == 1
                        and _node_kind(lowered[0]) == "if"
                        and _always_returns(tacc(lowered[0], "then"))
                    )
                    else_exits = bool(stmt.orelse) and _ast_exits(stmt.orelse)
                    proven = when_false if then_exits and not else_exits else when_true if else_exits else set()
                    rest = statements[index + 1 :]
                    for name in proven:
                        opt = self._narrow_opt_type(name)
                        if opt is not None and not self._key_rebinds(name, rest):
                            tset(self.opt_unwrap, name, opt)
                    # The same rule for the dynamic-value narrowing (issue
                    # #1280): `if not isinstance(x, T): <arm always exits>`
                    # leaves x a T for the rest of this body.
                    dyn_true, dyn_false = self._narrow_dyn_names(stmt.test)
                    dyn_proven = dyn_false if then_exits and not else_exits else dyn_true if else_exits else {}
                    for name, arm in dyn_proven.items():
                        if not self._key_rebinds(name, rest):
                            tset(self.dyn_narrow, name, arm)
                    uni_true, uni_false = self._narrow_union_names(stmt.test)
                    uni_proven = uni_false if then_exits and not else_exits else uni_true if else_exits else {}
                    for name, arm in uni_proven.items():
                        if not self._key_rebinds(name, rest):
                            tset(self.union_narrow, name, arm)
                    nz_true, nz_false = self._nonzero_names(stmt.test)
                    nz_proven = nz_false if then_exits and not else_exits else nz_true if else_exits else set()
                    for name in nz_proven:
                        if self._nonzero_local(name) and not self._key_rebinds(name, rest):
                            self.nonzero_ints.add(name)
                    # `if x is None: x = <str>` (the arm assigns a concrete
                    # value, the test proves the None arm was the only way
                    # x stayed unset) narrows x to the assigned type for the
                    # rest of this body. The rule covers the iniconfig
                    # `if data is None: data = fp.read()` shape: the
                    # assignment's type is the fact, and the test's None
                    # arm is the only path that did not already hold a str.
                    if not else_exits and not then_exits:
                        for name in when_false:
                            assigned = self._narrow_assigned_type(stmt.body, name)
                            if assigned is not None and not self._key_rebinds(name, rest):
                                tset(self.opt_unwrap, name, assigned)
                elif isinstance(stmt, ast.Assert):
                    # `assert x is not None` proves x set for the rest of
                    # this body, the same rule the if-exit arm applies.
                    proven, _ = self._narrow_names(stmt.test)
                    rest = statements[index + 1 :]
                    for name in proven:
                        opt = self._narrow_opt_type(name)
                        if opt is not None and not self._key_rebinds(name, rest):
                            tset(self.opt_unwrap, name, opt)
                    # `assert isinstance(x, T)` proves x a T for the rest of
                    # this body (issue #1280).
                    dyn_true, _ = self._narrow_dyn_names(stmt.test)
                    for name, arm in dyn_true.items():
                        if not self._key_rebinds(name, rest):
                            tset(self.dyn_narrow, name, arm)
                    uni_true, _ = self._narrow_union_names(stmt.test)
                    for name, arm in uni_true.items():
                        if not self._key_rebinds(name, rest):
                            tset(self.union_narrow, name, arm)
                    nz_true, _ = self._nonzero_names(stmt.test)
                    for name in nz_true:
                        if self._nonzero_local(name) and not self._key_rebinds(name, rest):
                            self.nonzero_ints.add(name)
                skips = (self.break_flag is not None and _stmt_breaks_this_loop(stmt)) or (
                    self.continue_flag is not None and _stmt_continues_this_loop(stmt)
                )
                if skips:
                    rest = self._body(statements[index + 1 :])
                    if rest:
                        body.append(self._skip_rest(rest, span_of(stmt, self.filename)))
                    return body
            return body
        finally:
            self.opt_unwrap = saved_unwrap
            self.dyn_narrow = saved_dyn
            self.union_narrow = saved_union
            self.nonzero_ints = saved_nonzero

    def _bool_cond(self, node: ast.expr) -> dict[str, Any]:
        if isinstance(node, ast.BoolOp):
            cond = self._boolop(node, span_of(node, self.filename), as_cond=True)
        else:
            cond = self._expr(node)
        kind = _node_type_kind(cond)
        if kind == "bool":
            return cond
        if kind == "class" and not tget(tacc(cond, "type"), "optional") and not tget(tacc(cond, "type"), "island"):
            dispatched = self._truthy_dispatch(node, cond, span_of(node, self.filename))
            if dispatched is not None:
                return dispatched
            return _const_bool(True, span_of(node, self.filename))
        if kind in _TRUTHY or kind in {"dynval", "union"} or tget(tacc(cond, "type"), "optional"):
            return self._truthy(cond, span_of(node, self.filename))
        self.fail(node, "PS2004", "condition must be a bool, not a truthy value")
        raise AssertionError("unreachable")

    def _expect_return(self, node: ast.AST, got: dict[str, Any], want: dict[str, Any]) -> None:
        """The strict return check: the signature's type is the contract.

        Primary-chain nominal subclasses satisfy the base contract because
        their layout carries the base as a prefix and dispatch reads the
        exact runtime layout. The remaining mismatch is the strict fence.
        """

        if (
            types_equal(got, want)
            or _any_accepts(want, got)
            or self._accepts_protocol(want, got)
            or self._accepts_nominal(want, got)
            or self._accepts_phantom(want, got)
        ):
            return
        added = self._nominal_subclass_field(want, got)
        if added is not None:
            self.fail(
                node,
                "PS1003",
                f"return is {_show(got)}, annotation says {_show(want)}: "
                f"{_show(got)} adds field {added} and the slot keeps the annotation's layout",
            )
        self.fail(node, "PS1003", f"return is {_show(got)}, annotation says {_show(want)}")

    def _expect(self, node: ast.AST, got: dict[str, Any], want: dict[str, Any], what: str) -> None:
        if (
            types_equal(got, want)
            or _any_accepts(want, got)
            or self._accepts_protocol(want, got)
            or self._accepts_nominal(want, got)
            or self._accepts_phantom(want, got)
        ):
            return
        added = self._nominal_subclass_field(want, got)
        if added is not None:
            # A secondary-base view can still name the wider layout that
            # makes the substitution representation-unsafe.
            self.fail(
                node,
                "PS1003",
                f"{what} is {_show(got)}, annotation says {_show(want)}: "
                f"{_show(got)} adds field {added} and the slot keeps the annotation's layout",
            )
        self.fail(node, "PS1003", f"{what} is {_show(got)}, annotation says {_show(want)}")

    def _use_status(self, module: str) -> str:
        if canonical_module(module) in PACK_MODULES:
            return "lowered"
        status = module_status(module)
        if status == "lowered":
            return "lowered"
        if status == "queued":
            return "queued"
        parts = module.split(".")
        for index in range(len(parts) - 1, 0, -1):
            parent = ".".join(parts[:index])
            parent_status = module_status(parent)
            if parent_status == "queued":
                return "queued"
            if parent_status == "lowered":
                return "missing"
        return "missing"

    def _finish_resolve(self, dotted: str, module: str, member: str, status: str) -> tuple[str, str, str, str]:
        # Aliased spellings (os.path -> posixpath) resolve against the
        # canonical module table; `dotted` keeps the user's spelling for
        # fence messages.
        module = canonical_module(module)
        if status != "missing":
            return dotted, module, member, status
        parts = module.split(".")
        best = 0
        for index in range(1, len(parts) + 1):
            parent = ".".join(parts[:index])
            if module_status(parent) == "lowered":
                best = index
        if best == 0:
            return dotted, module, member, status
        parent = canonical_module(".".join(parts[:best]))
        rest = parts[best:]
        if member:
            rest.append(member)
        joined = ".".join(rest)
        if not joined:
            return dotted, parent, "", "value"
        if member_callable(parent, joined) or module_constant(parent, joined) is not None:
            return dotted, parent, joined, "lowered"
        return dotted, parent, joined, "missing"

    def _store_constant(self, name: str, value: dict[str, Any], node: ast.AST) -> None:
        if name in self.bindings or name in self.declared or name in self.constants or name in self.type_aliases:
            self.fail(node, "PS2002", f"{name} is already bound")
        tset(self.constants, name, value)
        self.declared.add(name)
        if not _const_pure(value) and not _const_has_name(value):
            # A stored constant reifies at each read and emits no runtime
            # initializer, so an initializer the fold declined — a division,
            # a subscript, anything potentially raising — would vanish with
            # its effects when the name is never read (#1655). CPython runs
            # the module body at import: the expression evaluates once at
            # module init whether or not anything reads the name. Pure
            # literals owe nothing; they cannot raise. A tree still carrying
            # a name is a cross-module reference the sibling module's own
            # initializer already evaluates once, so it owes nothing either.
            self.global_inits.append(value)

    def _bind_threading_global(self, name: str, value: dict[str, Any], typ: dict[str, Any], node: ast.AST) -> None:
        """A module-level record with identity binds a global slot.

        The value is a runtime pointer: a stored constant would re-emit the
        constructor at every read, so the record's identity would not hold.
        Threading and queue records need it, and so does any list or dict
        (#512): the elements live on the heap, and every read must be the
        same object. The slot keeps one pointer for the life of the process.
        """
        slot = self.global_slots.get(name)
        if slot is not None:
            if tget(slot, "type") is not None and not types_equal(tacc(slot, "type"), typ):
                self.fail(node, "PS2002", f"global {name} is already bound")
            tset(slot, "type", typ)
        else:
            tset(self.global_slots, name, {"type": typ, "active": False})
        self._activate_slot(name, node)
        span = span_of(node, self.filename)
        if self.prelude:
            temps = {str(tget(stmt, "target")) for stmt in self.prelude if tget(stmt, "kind") == "assign"}
            uses_temps = _uses_temp_names(value, temps)
            prelude = self.prelude
            self.prelude = []
            if uses_temps:
                # A container display whose nested tuples materialize through
                # temporary statements cannot construct at module scope: the
                # temps have no home there. The construction moves into a
                # synthetic zero-argument function (the class-attribute
                # initializer pattern, issue #732): the prelude statements
                # and the slot write are its body, the temps are its locals,
                # and the module initializer list carries the call at the
                # position the write itself used to occupy, so the
                # construction order is exactly CPython's module order.
                from pyscriptc.lower._classes import _function_call

                referenced: set[str] = set()

                def _collect(node: Any) -> None:
                    if (
                        node is not None
                        and not isinstance(node, (str, int, float, bool))
                        and hasattr(node, "kind")
                        or isinstance(node, dict)
                    ):
                        if tget(node, "kind") == "name" and str(tget(node, "id", "")).startswith(".ps_"):
                            referenced.add(str(tacc(node, "id")))
                        for child in node.values():
                            _collect(child)
                    elif isinstance(node, list):
                        for item in node:
                            _collect(item)

                for stmt in prelude:
                    _collect(stmt)
                    target = tget(stmt, "target")
                    if isinstance(target, str) and target.startswith(".ps_"):
                        referenced.add(target)
                _collect(value)
                fn_name = f"__modinit_{name}"
                ir_name = self._ir_name(fn_name)
                init = self._global_set(name, value, span)
                record = {
                    "name": ir_name,
                    "params": [],
                    "returnType": {"kind": "none"},
                    "locals": [
                        {"name": local, "type": self.locals[local]}
                        for local in sorted(referenced)
                        if local in self.locals
                    ],
                    "body": prelude + [init],
                    "span": span,
                }
                self.synth_container_inits.append(record)
                self.global_inits.append(_function_call(ir_name, [], {"kind": "none"}, span))
                return
        init = self._global_set(name, value, span)
        self.global_inits.append(tacc(init, "expr"))

    def _bind_call_slot(self, name: str, value: dict[str, Any], node: ast.AST) -> None:
        """A definition-only module call result binds one slot (#502).

        `_bind_threading_global` runs at walk time, before the signature
        pass signs the callee, so a call assign routed there cannot type
        its slot and the body read fails name resolution. The slot
        registers early (`_scan_module_call_assigns`), and the deferred
        pass after sigs fills it: the slot holds one lowered call result
        that every read reuses, instead of a stored constant re-running
        the call at each read.
        """
        typ = tacc(value, "type")
        slot = self.global_slots.get(name)
        if slot is None:
            slot = self.global_slots[name] = {"type": typ, "active": False}
        else:
            existing = tget(slot, "type")
            if existing is not None and not types_equal(existing, typ):
                self.fail(node, "PS2002", f"global {name} is already bound")
            tset(slot, "type", typ)
        self._activate_slot(name, node)
        # A folded frozenset literal keeps its frozen marker on the slot
        # read: `.add`/`.remove` on the name must stay fenced (#1183
        # follow-up), and the marker lives on the stored value.
        if tget(value, "frozen"):
            tset(slot, "frozen", True)
        init = self._global_set(name, value, span_of(node, self.filename))
        self.global_inits.append(tacc(init, "expr"))

    def _activate_slot(self, name: str, node: ast.AST) -> None:
        slot = self.global_slots[name]
        if tget(slot, "conflict") or tget(slot, "type") is None:
            self.fail(node, "PS1001", f"{name} needs a type")
        if name in self.bindings or name in self.declared or name in self.constants or name in self.type_aliases:
            self.fail(node, "PS2002", f"{name} is already bound")
        tset(slot, "active", True)
        self.declared.add(name)

    def _assign_global(self, stmt: ast.Assign, target: str, span: dict[str, Any]) -> list[dict[str, Any]]:
        slot = self.global_slots.get(target)
        if slot is None or not tget(slot, "active"):
            if self._global_alias_write(stmt, target):
                return [{"kind": "pass", "span": span}]
            self.fail(stmt, "PS2002", f"global {target} is not a module slot")
        value = self._expr(stmt.value, tacc(slot, "type"))
        self._expect(stmt, tacc(value, "type"), tacc(slot, "type"), target)
        return [self._global_set(target, value, span)]

    def _global_alias_write(self, stmt: ast.Assign, target: str) -> bool:
        """`global X` + `X = <name>` where `<name>` is the import the scan aliased.

        The write needs no runtime code: X already resolves through the
        module-scope binding the alias installed, so the statement lowers to
        a pass. Any other store to the name keeps the module-slot fence.
        """
        rec = self.global_aliases.get(target)
        if rec is None or not isinstance(stmt.value, ast.Name) or stmt.value.id == target:
            return False
        rhs = stmt.value.id
        if tacc(rec, "kind") == "binding":
            want = tacc(rec, "binding")
            found = self.bindings.get(rhs)
            return (
                found is not None
                and found.kind == want.kind
                and found.module == want.module
                and found.attr == want.attr
            )
        if tacc(rec, "kind") == "class":
            return self.class_aliases.get(rhs) == tacc(rec, "class")
        return self.constants.get(rhs) is tacc(rec, "const")

    def _slot_key(self, name: str) -> str:
        if self.module_name:
            return f"{self.module_name}.{name}"
        return name

    def _global_get(self, name: str, span: dict[str, Any]) -> dict[str, Any]:
        slot = self.global_slots[name]
        typ = tacc(slot, "type")
        # A slot imported from another module reads the defining module's
        # qualified key: the runtime registry is process-wide and the
        # defining module's init wrote the value there.
        key = _text_ir(tget(slot, "foreign_key") or self._slot_key(name), "str", span)
        # boxed:begin
        # The island top level (issue #613): a global the island bound is a
        # read of the once-unboxed shadow slot, under the island-prefixed key.
        if tget(slot, "island"):
            key = _text_ir(self._slot_island_key(name), "str", span)
        # boxed:end
        if _type_kind(typ) == "str":
            return self._abi_call("builtins", "global_get", [key], typ, "ps_global_get_str", span)
        if _type_kind(typ) == "int":
            return self._abi_call("builtins", "global_get", [key], typ, "ps_global_get_i64", span)
        if _type_kind(typ) == "class" and tget(typ, "name") == "Path":
            return self._abi_call("builtins", "global_get", [key], typ, "ps_global_get_path", span)
        if _type_kind(typ) == "func":
            return self._abi_call("builtins", "global_get", [key], typ, "ps_global_get_ptr", span)
        if _type_kind(typ) == "class" and (tget(typ, "name") in PTR_CLASSES or tget(typ, "name") in self.classes):
            # A user-class instance is a heap pointer the way the threading
            # and queue records are: every read must be the same object or
            # a mutation through one reader is invisible to the others
            # (#1715).
            return self._abi_call("builtins", "global_get", [key], typ, "ps_global_get_ptr", span)
        # boxed:begin
        if tget(typ, "handle"):
            # An island handle in a module slot (issue #webfw): the slot holds
            # the opaque pointer to the island object.
            return self._abi_call("builtins", "global_get", [key], typ, "ps_global_get_ptr", span)
        # boxed:end
        if _type_kind(typ) in {"list", "dict", "union"}:
            return self._abi_call("builtins", "global_get", [key], typ, "ps_global_get_ptr", span)
        if _type_kind(typ) == "float":
            return self._abi_call("builtins", "global_get", [key], typ, "ps_global_get_f64", span)
        self.fail(ast.Pass(), "PS2002", f"global {name} of {_show(typ)} is not lowered")
        raise AssertionError("unreachable")

    def _global_set(self, name: str, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        slot_type = tget(self.global_slots.get(name, {}), "type")
        if isinstance(slot_type, dict) and tget(slot_type, "union") and not tget(tacc(value, "type"), "union"):
            index = self._union_arm_index(slot_type, tacc(value, "type"))
            if index is not None:
                value = self._union_box(value, slot_type, index, span)
        typ = tacc(value, "type")
        # boxed:begin
        # The island top level (issue #613, Decision E): a global the island
        # owns is unbox-once into the native shadow slot. A native write
        # would either vanish (the island never re-reads it) or surprise the
        # island, so it fences with the named diagnostic.
        slot = self.global_slots.get(name)
        if slot is not None and tget(slot, "island"):
            self.fail(
                ast.Pass(),
                "PS2002",
                f"{name} is owned by the island top level and cannot be written from compiled code: "
                "write it in a function that runs on the island, or annotate the global so it lowers native",
            )
        # boxed:end
        key = _text_ir(tget(slot, "foreign_key") or self._slot_key(name), "str", span)
        if _type_kind(typ) == "str":
            symbol = "ps_global_set_str"
        elif _type_kind(typ) == "int":
            symbol = "ps_global_set_i64"
        elif _type_kind(typ) == "class" and tget(typ, "name") == "Path":
            symbol = "ps_global_set_path"
        elif _type_kind(typ) == "func":
            symbol = "ps_global_set_ptr"
        elif _type_kind(typ) == "class" and (tget(typ, "name") in PTR_CLASSES or tget(typ, "name") in self.classes):
            symbol = "ps_global_set_ptr"
        # boxed:begin
        elif tget(typ, "handle"):
            # An island handle in a module slot (issue #webfw).
            symbol = "ps_global_set_ptr"
        # boxed:end
        elif _type_kind(typ) in {"list", "dict", "union"}:
            symbol = "ps_global_set_ptr"
        elif _type_kind(typ) == "float":
            symbol = "ps_global_set_f64"
        else:
            self.fail(ast.Pass(), "PS2002", f"global {name} of {_show(typ)} is not lowered")
        return _expr_node(
            self._abi_call("builtins", "global_set", [key, value], {"kind": "none"}, symbol, span),
            span,
        )

    def _global_is_set(self, name: str, span: dict[str, Any]) -> dict[str, Any]:
        slot = self.global_slots.get(name, {})
        key = _text_ir(tget(slot, "foreign_key") or self._slot_key(name), "str", span)
        return self._abi_call("builtins", "global_is_set", [key], {"kind": "bool"}, "ps_global_is_set", span)

    def _bind_entry_init_slot(self, name: str, stmt: ast.stmt) -> None:
        """Type and activate the slot of an entry-sequenced module call
        assign (#1715), without emitting the constructor.

        The constructor must run at the assignment's textual position
        relative to the script's other statements, so nothing hoists into
        `global_inits`: the entry lowering evaluates the call there and
        writes the slot through `_global_set`. What a body reader needs
        earlier is only the type — the signature pass has signed the
        callee by now, so the constructor call types exactly the way the
        hoisted path's does.
        """
        value = stmt.value
        assert isinstance(value, ast.Call)
        # Erased typing constructs never produce a runtime slot: the call
        # scan cannot always tell them apart from a constructor call (the
        # import scan may not have run yet), so the erasure repeats here
        # where the deferred pass would otherwise evaluate the constructor
        # as a value.
        target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
        if isinstance(target, ast.Name):
            tv_call = self._typevar_call(value)
            if tv_call is not None:
                if target.id not in self.typevars:
                    self._declare_typevar(target.id, tv_call, stmt)
                return
            nt_call = self._namedtuple_call(value)
            if nt_call is not None:
                if target.id not in self.classes:
                    self._namedtuple_decl(target.id, nt_call, stmt)
                return
        expect = None
        if isinstance(stmt, ast.AnnAssign) and stmt.annotation is not None:
            expect = self._annotation(stmt.annotation)
        typed = self._expr(value, expect)
        if self.prelude:
            # Prelude temps have no home at module scope; the entry lowering
            # owns them, but the slot type must still pin here, so a prelude
            # shape keeps the ordinary fence instead of typing twice.
            self.prelude = []
            self.fail(stmt, "PS2002", "a module assignment with temporary values is not lowered")
        if expect is not None:
            self._expect(stmt, tacc(typed, "type"), expect, name)
        slot = self.global_slots[name]
        existing = tget(slot, "type")
        if existing is not None and not types_equal(existing, tacc(typed, "type")):
            self.fail(stmt, "PS2002", f"global {name} is already bound")
        tset(slot, "type", tacc(typed, "type"))
        self._activate_slot(name, stmt)

    def _bind_deferred_module(self, fences: list[Fence]) -> None:
        """Module assigns and decorated defs whose value may be a callable,
        bound after the signature pass. A callable value becomes an active
        global slot (`h = f` reads it via `ps_global_get_ptr`); anything else
        replays the constant-binding path so its fences stay identical."""
        saved = (self.locals, self.captures, self.prelude, self.function)
        self.locals = {}
        self.captures = {}
        self.prelude = []
        self.function = "__module__"
        try:
            # Slot typing and deferred binds interleave in source order: a
            # slot's value may read another module slot (the scan's
            # dependency propagation, issue #1866), so the bind that types
            # the dependency must run before the dependent's typing reads
            # it. Independent slots are order-insensitive either way.
            work: list[tuple[int, str, Any]] = []
            for name, slot in self.global_slots.items():
                if tget(slot, "entry_init") and tget(slot, "entry_stmt") is not None:
                    stmt = tacc(slot, "entry_stmt")
                    work.append((stmt.lineno, "entry_init", (name, stmt)))
            for stmt in self.deferred_module:
                work.append((stmt.lineno, "deferred", stmt))
            work.sort(key=lambda item: item[0])
            for _lineno, kind, payload in work:
                try:
                    if kind == "entry_init":
                        name, stmt = payload
                        self._bind_entry_init_slot(name, stmt)
                    else:
                        self._bind_callable_global(payload, fences)
                except Fence as exc:
                    fences.append(exc)
                fences.extend(self.caught)
                self.caught = []
        finally:
            self.locals, self.captures, self.prelude, self.function = saved
            self._deferring = False

    def _bind_callable_global(self, stmt: ast.stmt, fences: list[Fence]) -> None:
        span = span_of(stmt, self.filename)
        self.caught = []
        value: dict[str, Any] | None = None
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            target = stmt.name
            sig = self.sigs.get(stmt.name)
            if sig is None:
                return  # the signature pass already recorded its fence
            params, ret = sig
            value = _closure_node(
                self._ir_name(stmt.name),
                params,
                ret,
                span,
            )
            # boxed:begin
            # Issue #2908: an island-routed def's module binding is the
            # island's own object - the seed runs the real definition,
            # decorators included (issue #676 planned it there). Emitting
            # the decoration application native-side would build a closure
            # cell pointing at a symbol the native records dropped (the
            # emit_closure KeyError crash), and re-running the decoration
            # would fork the object identity either way. The slot reads the
            # island object through the def-handle trampoline instead, the
            # same adoption a module-level island value already takes.
            if self.fallback_definitions and (stmt.name in self.island_fns or stmt.name in self._boxed_island):
                return
            # boxed:end
            try:
                for dec in reversed(stmt.decorator_list):
                    value = self._apply_decorator(dec, value, span)
            except Fence as exc:
                # boxed:begin
                # Issue #676: a decorator fence from the deferred pass used
                # to carry no function owner, so it surfaced as a top-level
                # refusal even under the fallback tier. Name the decorated
                # function: the planner drops the fence with the definition,
                # which the island seed plans for the decorator.
                if self.fallback_definitions:
                    exc.function = stmt.name
                    self.caught.append(exc)
                elif self._has_synthesis_deco(stmt):
                    # A stack that carries a behavior-synthesizing decorator
                    # (`functools.lru_cache`, `cache`, `wraps`,
                    # `singledispatchmethod`) never takes the erase: the def
                    # lowers undecorated, so the synthesis would be lost with
                    # it. The fence stands.
                    exc.function = stmt.name
                    self.caught.append(exc)
                else:
                    # A decorator the wrap pass cannot apply takes the
                    # advisory erase (divergence 54, issue #732): the def
                    # lowers undecorated and the wrap never runs. A wrap
                    # that applies (a typed callable returning a callable)
                    # keeps lowering as before.
                    self.caught = []
                    self._erase_module_decorators(stmt)
                    value = _closure_node(self._ir_name(stmt.name), params, ret, span)
                    self._bind_callable_slot(target, value, span, stmt)
                    return
                # boxed:end
            if self.caught:
                fences.extend(self.caught)
                self.caught = []
                return
        else:
            target = stmt.target.id if isinstance(stmt, ast.AnnAssign) else stmt.targets[0].id
            try:
                if isinstance(stmt, ast.AnnAssign):
                    expect = self._annotation(stmt.annotation)
                    value = self._expr(stmt.value, expect)
                    self._expect(stmt, tacc(value, "type"), expect, target)
                else:
                    # An unannotated empty container display types from the
                    # item writes the module's functions make, the same
                    # accumulated scan a function-local display gets: without
                    # it the untyped value falls to the script-body constant
                    # replay and every function reader fences PS2002.
                    accumulated = self._infer_accumulated_type(stmt)
                    value = self._expr(stmt.value, accumulated)
                if (
                    isinstance(stmt, (ast.Assign, ast.AnnAssign))
                    and isinstance(stmt.value, ast.Call)
                    and self.prelude
                    and not self.fallback_definitions
                ):
                    # A call whose arguments materialize through temporary
                    # statements (a tuple literal argument, say) has the same
                    # module-scope temps problem as the nested-tuple container
                    # displays: the temps have no home at module scope. The
                    # whole construction moves into a synthetic zero-argument
                    # function (the #2021 relocation pattern): the prelude
                    # statements and the slot write are its body, the temps
                    # are its locals, and the module initializer list carries
                    # the call at the position the write itself used to
                    # occupy.
                    from pyscriptc.lower._classes import _function_call

                    temps = {str(tget(s, "target")) for s in self.prelude if tget(s, "kind") == "assign"}
                    prelude = self.prelude
                    self.prelude = []
                    referenced: set[str] = set()

                    def _collect_temps(node: Any) -> None:
                        if (
                            node is not None and not isinstance(node, (str, int, float, bool)) and hasattr(node, "kind")
                        ) or isinstance(node, dict):
                            if tget(node, "kind") == "name" and str(tget(node, "id", "")).startswith(".ps_"):
                                referenced.add(str(tacc(node, "id")))
                            for child in node.values():
                                _collect_temps(child)
                        elif isinstance(node, list):
                            for item in node:
                                _collect_temps(item)

                    for s in prelude:
                        _collect_temps(s)
                        tgt = tget(s, "target")
                        if isinstance(tgt, str) and tgt.startswith(".ps_"):
                            referenced.add(tgt)
                    _collect_temps(value)
                    if not _uses_temp_names(value, temps) and not any(_uses_temp_names(s, temps) for s in prelude):
                        self.prelude = prelude
                    else:
                        typ = tacc(value, "type")
                        slot = self.global_slots.get(target)
                        if slot is None:
                            slot = self.global_slots[target] = {"type": typ, "active": False}
                        else:
                            existing = tget(slot, "type")
                            if existing is not None and not types_equal(existing, typ):
                                self.fail(stmt, "PS2002", f"global {target} is already bound")
                            tset(slot, "type", typ)
                        self._activate_slot(target, stmt)
                        fn_name = f"__modinit_{target}"
                        ir_name = self._ir_name(fn_name)
                        init = self._global_set(target, value, span)
                        record = {
                            "name": ir_name,
                            "params": [],
                            "returnType": {"kind": "none"},
                            "locals": [
                                {"name": local, "type": self.locals[local]}
                                for local in sorted(referenced)
                                if local in self.locals
                            ],
                            "body": prelude + [init],
                            "span": span,
                        }
                        self.synth_container_inits.append(record)
                        self.global_inits.append(_function_call(ir_name, [], {"kind": "none"}, span))
                        return
                if (
                    isinstance(stmt, (ast.Assign, ast.AnnAssign))
                    and isinstance(stmt.value, ast.Call)
                    and not self.prelude
                    # Under the fallback tier the island seed owns the call:
                    # lowering it here would marshal its arguments the
                    # native way and fence what the seed runs fine
                    # (`pickle.dumps(square)` carrying a func). The
                    # constant-binding replay below keeps the fence set the
                    # island plan consumes.
                    and not self.fallback_definitions
                ):
                    # A definition-only module call result keeps one object
                    # for the process through the slot (#502): a stored
                    # constant would re-run the call at every read.
                    self._bind_call_slot(target, value, stmt)
                    return
                if _node_type_kind(value) != "func" and not self.prelude and module_needs_slot(value):
                    # A container or parser at plain-assign scope keeps its
                    # identity through the slot (#512), so it does not fall
                    # through to the constant replay below.
                    self._bind_callable_slot(target, value, span, stmt)
                    return
            except Fence as exc:
                self.caught.append(exc)
            if value is None or self.caught or _node_type_kind(value) != "func" or self.prelude:
                if self.caught and isinstance(stmt, (ast.Assign, ast.AnnAssign)) and isinstance(stmt.value, ast.Call):
                    # A module call result cannot replay as a stored
                    # constant: the call would re-run at every read, so the
                    # effects multiply and no identity holds (#502, #1715).
                    # The slot's own fence - an unrepresentable type, say -
                    # is the honest verdict.
                    fences.extend(self.caught)
                    self.caught = []
                    return
                # Not a lowered callable (or one needing prelude temps, which
                # have no home at module scope): replay the ordinary binding
                # path so constants still bind and fences stay identical.
                self.caught = []
                self._deferring = True
                try:
                    self._bind_module_assign(stmt)
                finally:
                    self._deferring = False
                fences.extend(self.caught)
                self.caught = []
                return
        self._bind_callable_slot(target, value, span, stmt)

    def _bind_island_global(self, name: str, value: dict[str, Any], node: ast.AST) -> None:
        """A module-level name bound to an island value adopts the island's object.

        The seed already ran the statement island-side (Stage 2 carries the
        literal and deterministic-initializer module values), so the object
        exists exactly once, in the island namespace. A native re-run of the
        call would create a second object and the two halves of the program
        would disagree (a Flask app with no routes served the second app).
        The global slot's initializer is the def-handle trampoline: one read
        of the island object at init, then every read is that pointer.
        """
        typ = tacc(value, "type")
        slot = self.global_slots.get(name)
        if slot is None:
            slot = {"type": typ, "active": False}
            tset(self.global_slots, name, slot)
        else:
            existing = tget(slot, "type")
            if existing is not None and not types_equal(existing, typ):
                self.fail(node, "PS2002", f"global {name} is already bound")
            tset(slot, "type", typ)
        if not tget(slot, "active"):
            self._activate_slot(name, node)
        call = self._abi_call(
            "island",
            name,
            [],
            typ,
            DEF_HANDLE_SYMBOL,
            span_of(node, self.filename),
        )
        tset(call, "island", {"name": name})
        tset(call, "island_def", {"name": name})
        init = self._global_set(name, call, span_of(node, self.filename))
        self.global_inits.append(tacc(init, "expr"))

    def _bind_callable_slot(self, name: str, value: dict[str, Any], span: dict[str, Any], node: ast.AST) -> None:
        slot = self.global_slots.get(name)
        if slot is not None:
            typ = tget(slot, "type")
            if typ is not None and not types_equal(typ, tacc(value, "type")):
                self.fail(node, "PS2002", f"global {name} is already bound")
            tset(slot, "type", tacc(value, "type"))
            if not tget(slot, "active"):
                self._activate_slot(name, node)
        else:
            tset(self.global_slots, name, {"type": tacc(value, "type"), "active": False})
            self._activate_slot(name, node)
        init = self._global_set(name, value, span)
        self.global_inits.append(tacc(init, "expr"))

    def _slot_is_unset(self, name: str, span: dict[str, Any], negated: bool) -> dict[str, Any]:
        flag = self._global_is_set(name, span)
        if negated:
            return flag
        return _unary_not_node(flag, span)

    def _compare_none(
        self,
        node: ast.AST,
        value: dict[str, Any],
        negated: bool,
        span: dict[str, Any],
        *,
        none_on_left: bool,
    ) -> dict[str, Any]:
        kind = _node_type_kind(value)
        if kind == "class" and tget(tacc(value, "type"), "optional"):
            tag = _attr(value, "_tag", {"kind": "bool"}, span)
            if negated:
                return tag
            return _unary_not_node(tag, span)
        if kind == "dynval":
            # A dynamic value's None arm is the runtime tag (issue #1343):
            # the tagged cell of a SQL NULL is the none arm, so `v is None`
            # is the tag test the isinstance narrowing uses. `PS_DYN_NONE`
            # is arm 0 in ps_rt.h.
            is_none = self._abi_call("builtins", "dyn.is", [value], {"kind": "bool"}, "ps_dyn_is:0", span)
            return _unary_not_node(is_none, span) if negated else is_none
        if kind not in {"none", "int", "float", "bool", "str", "bytes"}:
            if not tget(tacc(value, "type"), "optional"):
                # A non-optional heap value is never the None singleton, so
                # `x is None` is the constant; optional containers keep the
                # fence because the tag test is not lowered for them.
                return _const_bool(negated, span)
            self.fail(node, "PS2004", f"{_show(tacc(value, 'type'))} cannot compare with None")
        none = _const_none(span)
        op = "!=" if negated else "=="
        left, right = (none, value) if none_on_left else (value, none)
        return _compare(op, left, right, span)

    def _globals_for(self, body: list[ast.stmt]) -> frozenset[str]:
        """`global`-declared names for one function body, walked once.

        `_scan_global_slots` and the per-function lowering pass see the same
        body objects, so the result is cached by body-list identity. Bodies
        are immutable after parsing, so identity is a stable key within one
        `lower_file` run; the cache lives on the `Lowerer` and dies with it.
        """
        key = id(body)
        cached = self._globals_cache.get(key)
        if cached is None:
            cached = frozenset(_declared_globals(list(body)))
            tset(self._globals_cache, key, cached)
        return cached

    def _ctor_literal_type(self, value: ast.Call) -> dict[str, Any] | None:
        """The container type a constructor call over a literal display
        provably produces, or None when the shape is not provable.

        `set([1, 2])` can only evaluate to a set of ints: the constructor is
        the builtin, the argument is a literal display, and every element is
        a scalar constant of one homogeneous kind - the same homogeneity bar
        the constant table already holds literals to. This is inference, not
        evaluation: nothing about the runtime values changes the answer, so
        the type is visible at scan time, before the deferred pass types the
        slot itself (issue #1890). The element kinds mirror exactly what the
        constructor lowerings accept - int/str for set and frozenset,
        int/str/float/bytes for list - so the derivation never claims a type
        for a shape the lowering itself refuses. Anything outside the shape
        returns None and the slot keeps its deferred typing.
        """

        def scalar_kind(elts: list[ast.expr]) -> str | None:
            if not elts:
                return None
            kinds: set[str] = set()
            for elt in elts:
                if not isinstance(elt, ast.Constant):
                    return None
                val = elt.value
                if isinstance(val, bool):
                    kinds.add("bool")
                elif isinstance(val, int):
                    kinds.add("int")
                elif isinstance(val, float):
                    kinds.add("float")
                elif isinstance(val, str):
                    kinds.add("str")
                elif isinstance(val, bytes):
                    kinds.add("bytes")
                else:
                    return None
            if len(kinds) != 1:
                return None
            return next(iter(kinds))

        if not isinstance(value.func, ast.Name) or value.keywords or len(value.args) != 1:
            return None
        name = value.func.id
        if name not in {"set", "frozenset", "list"}:
            return None
        arg = value.args[0]
        if not isinstance(arg, (ast.List, ast.Set)):
            return None
        scalar = scalar_kind(list(arg.elts))
        if scalar is None:
            return None
        if name == "frozenset":
            # There is no frozenset kind in the type system: the frozenness
            # rides the value/slot records, not the type, so a field typed
            # from this derivation could not keep the mutation fence. Better
            # the deferred typing than a field that compiles .add on a
            # frozen value.
            return None
        if name == "set":
            if scalar not in {"int", "str"}:
                return None
            return {"kind": "list", "elem": {"kind": scalar}, "set": True}
        if scalar == "bool":
            return None
        return {"kind": "list", "elem": {"kind": scalar}}

    def _scan_module_call_assigns(self, statements: list[ast.stmt]) -> None:
        """Pre-register the slot of every hoisted module call assign (#502).

        The definition-only binding path raises the module-constant fence
        before any function body lowers, so a body read would fail name
        resolution even when the slot lands later in the deferred pass.
        Naming the slot here lets a function body read it through
        `ps_global_get_*`; the slot itself binds in the deferred pass.

        The scan marks an assign only when a definition body reads the
        name: that read is what a module slot serves (one object for the
        process, #502). An entry-only call assign - the E1 script shape -
        keeps master's path untouched: the assign joins the entry with
        every other reader in source order, no slot and no deferral.
        """
        script_line = self._script_line

        def _mark(stmt: ast.stmt, entry_init: bool) -> None:
            target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
            name = target.id
            slot = self.global_slots.get(name)
            if slot is None:
                # The `call` marker tells the ordinary binding path that
                # this slot belongs to a module call assign: the slot is
                # filled by the deferred pass, so the `global`-slot branch
                # (which only accepts a str or int constant) must not
                # claim it.
                slot = self.global_slots[name] = {"type": None, "active": False, "call": True}
            elif not tget(slot, "type"):
                tset(slot, "call", True)
            if tget(slot, "ctor_type") is None and isinstance(stmt.value, ast.Call):
                ctor = self._ctor_literal_type(stmt.value)
                if ctor is not None:
                    tset(slot, "ctor_type", ctor)
            if entry_init:
                # The entry-init marker carries the statement so the
                # deferred pass can type and activate the slot without the
                # constructor hoist: the entry lowering writes the slot at
                # the textual position instead (#1715).
                tset(slot, "entry_init", True)
                tset(slot, "entry_stmt", stmt)

        call_assigns: dict[str, ast.stmt] = {}
        for stmt in statements:
            if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                continue
            target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
            if isinstance(target, ast.Name) and isinstance(stmt.value, ast.Call):
                call_assigns.setdefault(target.id, stmt)
        for stmt in statements:
            if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                continue
            target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
            if not isinstance(target, ast.Name) or not isinstance(stmt.value, ast.Call):
                continue
            entry_init = False
            if (script_line is not None and stmt.lineno >= script_line) or id(stmt) in self._guard_stmts:
                # The assignment lowers inside the entry like any script
                # statement: a `__main__` guard's body is script text of the
                # main module even when no other script statement exists,
                # and any statement at or after the first script one keeps
                # source order inside the entry. A body read still needs the
                # one object for the process (#1715): the slot registers
                # with the entry-init marker, the deferred pass types and
                # activates it without hoisting the constructor, and the
                # entry lowering writes the slot at the textual position.
                entry_init = True
            if not self._call_assign_has_body_read(target.id, statements):
                # Entry-only readers: the assign lowers inside the entry
                # (E1) and every read sees it in source order. Deferring it
                # would move its fences behind `_split_entry`'s retraction
                # window and break the script rollback.
                continue
            if _is_re_compile_pattern(stmt.value):
                # `PAT = re.compile(...)` binds a stored Pattern constant,
                # re-emitted at each read (the R16 engine). It is not a
                # runtime slot: the Pattern has no runtime state, and the
                # constant path already carries it.
                continue
            _mark(stmt, entry_init)

        # Dependency transitivity (issue #1866): a slot-bound assign's value
        # evaluates in the deferred pass, where the entry's locals do not
        # exist. Every module-level call assign its right-hand side reads
        # must take the slot path as well, or the dependency never binds
        # anywhere the read can resolve - silently, no fence at its own
        # binding site - and the first visible fence is the use-site symptom
        # "X is not a local or parameter". `parser = argparse.ArgumentParser()`
        # read by the slot-bound `args = parser.parse_args()` is the
        # mass-market shape. The propagation iterates to a fixed point so
        # chains (`c` reads `b`, `b` reads `a`) mark every link.
        changed = True
        while changed:
            changed = False
            for stmt in statements:
                if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                    continue
                target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
                if not isinstance(target, ast.Name):
                    continue
                slot = self.global_slots.get(target.id)
                if slot is None or not tget(slot, "call") or stmt.value is None:
                    continue
                for node in ast.walk(stmt.value):
                    if not (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)):
                        continue
                    if node.id == target.id:
                        continue
                    dep = call_assigns.get(node.id)
                    if dep is None or not isinstance(dep.value, ast.Call):
                        continue
                    if _is_re_compile_pattern(dep.value):
                        continue
                    dep_slot = self.global_slots.get(node.id)
                    if dep_slot is not None and tget(dep_slot, "call"):
                        continue
                    dep_entry_init = (script_line is not None and dep.lineno >= script_line) or id(
                        dep
                    ) in self._guard_stmts
                    _mark(dep, dep_entry_init)
                    changed = True

    def _call_assign_has_body_read(self, name: str, statements: list[ast.stmt]) -> bool:
        """True when a function or class body reads `name` (loaded, not stored).

        The `call` marker and the slot only exist for those readers: a
        definition body read of a module call result is the #502 case, and
        the slot gives it one object for the process. A script whose reads
        all sit in the entry keeps the E1 path: the assign lowers there
        with its readers in source order.

        A name the body binds itself is not a read of the module global: a
        parameter (`def use(t: mod.Thing)`) or a local assignment shadows
        the module name inside the body, so the module slot would serve a
        reader that does not exist. The scan skips the names a body binds,
        the way CPython's own scoping does.
        """
        for stmt in statements:
            if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if thas(_body_bound_names(stmt), name):
                continue
            for node in ast.walk(stmt):
                if isinstance(node, ast.Name) and node.id == name:
                    if isinstance(node.ctx, ast.Load):
                        return True
                    if isinstance(node.ctx, (ast.Store, ast.Del)):
                        # A store the bound-names scan did not exclude is a
                        # write through the module global (`global r` plus
                        # `r = ...`): the slot serves the write the way it
                        # serves a read, or the entry would keep the name
                        # local and the write would have no home.
                        return True
        return False

    def _scan_global_slots(self, statements: list[ast.stmt]) -> dict[str, dict[str, Any]]:
        slots: dict[str, dict[str, Any]] = {}
        for stmt in statements:
            if not isinstance(stmt, ast.FunctionDef):
                continue
            declared: set[str] = set()
            assigns: list[ast.Assign] = []
            for node in ast.walk(stmt):
                if isinstance(node, ast.Global):
                    declared.update(node.names)
                elif isinstance(node, ast.Assign):
                    assigns.append(node)
            for name in declared:
                slots.setdefault(name, {"type": None, "active": False})
            # Prime the lowering-time cache: `declared` equals
            # `_declared_globals(list(stmt.body))` because a `global` statement
            # can only appear in a body, and this walk covers the same body.
            self._globals_cache[id(stmt.body)] = frozenset(declared)
            for node in assigns:
                if len(node.targets) != 1:
                    continue
                target = node.targets[0]
                if not isinstance(target, ast.Name) or target.id not in declared:
                    continue
                typ = self._infer_slot_type(node.value)
                if typ is None:
                    continue
                existing = tacc(slots[target.id], "type")
                if existing is not None and not types_equal(existing, typ):
                    tset(slots[target.id], "conflict", True)
                else:
                    tset(slots[target.id], "type", typ)
        return slots

    def _infer_slot_type(self, node: ast.expr) -> dict[str, Any] | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return _type_rt({"kind": "str"})
        if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
            return _type_rt({"kind": "int"})
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "str":
            return _type_rt({"kind": "str"})
        if self._is_mod(node, "importlib.resources", "as_file"):
            return _type_rt({"kind": "class", "name": "Path"})
        # Checker bridge: the checker inferred the slot's type from the
        # initializer expression; the literal rules above stay the fast path
        # and everything else consults the map when a bridge is wired.
        return self._bridge_type(node)

    def _scan_global_aliases(self, functions: list[ast.FunctionDef]) -> None:
        """Promote `global X` + `X = <imported name>` writes to module bindings.

        The lazy-loader idiom (`def _load(): global assess; from pyscriptc
        import assess as _assess; assess = _assess`) writes a module global
        from inside a function. For the subset the write is a no-op: X takes
        exactly the binding the function-local import produced, so every
        reader resolves it like a top-level import of the same name. The
        scan replays each body's import statements through the real bind
        pass on a scratch state (restored afterwards), so the alias carries
        the binding the import would really have made. A name promotes only
        when every store to it in every body is that alias shape resolving
        to the same target; anything else keeps today's fences.
        """
        records: dict[str, dict[str, Any]] = {}
        bad: set[str] = set()

        def store_names(target: ast.expr) -> list[str]:
            if isinstance(target, ast.Name):
                return [target.id]
            if isinstance(target, (ast.Tuple, ast.List)):
                return [name for elt in target.elts for name in store_names(elt)]
            if isinstance(target, ast.Starred):
                return store_names(target.value)
            return []

        saved = (
            dict(self.bindings),
            dict(self.type_aliases),
            dict(self.constants),
            set(self.declared),
            dict(self.typevars),
            dict(self.classes),
            dict(self.class_aliases),
            set(self.known_classes),
            dict(self.pkg_funcs),
            set(self.synthetics),
        )
        try:
            for fn in functions:
                declared = self._globals_for(fn.body)
                if not declared:
                    continue
                stores: dict[str, list[ast.expr | None]] = {name: [] for name in declared}
                for node in ast.walk(ast.Module(body=list(fn.body), type_ignores=[])):
                    if isinstance(node, ast.Import):
                        try:
                            self._bind_import(node, [])
                        except Fence:
                            pass
                    elif isinstance(node, ast.ImportFrom):
                        try:
                            self._bind_from(node, [])
                        except Fence:
                            pass
                    elif isinstance(node, ast.Assign):
                        for target in node.targets:
                            for name in store_names(target):
                                if name in stores:
                                    stores[name].append(node.value)
                    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                        for name in store_names(node.target):
                            if name in stores:
                                stores[name].append(None)
                for name, values in stores.items():
                    if name in bad or not values:
                        continue
                    found: dict[str, Any] | None = None
                    ok = True
                    for value in values:
                        rec = self._alias_record(value)
                        if rec is None or (found is not None and tacc(rec, "key") != tacc(found, "key")):
                            ok = False
                            break
                        found = rec
                    if not ok or found is None:
                        bad.add(name)
                        records.pop(name, None)
                    else:
                        tset(records, name, found)
        finally:
            (
                self.bindings,
                self.type_aliases,
                self.constants,
                self.declared,
                self.typevars,
                self.classes,
                self.class_aliases,
                self.known_classes,
                self.pkg_funcs,
                self.synthetics,
            ) = (
                saved[0],
                saved[1],
                saved[2],
                saved[3],
                saved[4],
                saved[5],
                saved[6],
                saved[7],
                saved[8],
                saved[9],
            )
        for name, rec in records.items():
            if name in bad:
                continue
            # An island-member alias (`global X; X = _X` where the import
            # bound X to a module member riding the island lane) carries no
            # lowered record for the name's own kind: a class member gives
            # the promoted name a class annotation resolution with no
            # `classes` entry, and the first attribute write on a value of
            # that annotation crashes `_setattr_target` with a KeyError.
            # The alias promotion is for binding writes (`X = _assess`
            # installs the function binding); a name whose member is a
            # class keeps the pre-promotion fences instead.
            if tacc(rec, "kind") == "binding" and tacc(rec, "binding").kind == "island_member":
                continue
            tset(self.global_aliases, name, rec)
            if tacc(rec, "kind") == "binding":
                want = tacc(rec, "binding")
                tset(
                    self.bindings, name, Binding(want.kind, want.module, want.attr, want.queued, want.type, want.rooted)
                )
                if want.kind == "island_floor_class":
                    # A promoted cross-module island class takes the floor
                    # record under the promoted name too: the annotation
                    # resolves the alias to a plain class name, and the
                    # setattr on a value of that annotation reads the floor
                    # entry, not the source's `_`-prefixed one. The floor
                    # dict keys by local, so find the entry this binding
                    # came from: same owner module and class name.
                    floor = next(
                        (
                            (owner, cls)
                            for local, (owner, cls) in self.island_floor_classes.items()
                            if owner == want.module and cls == want.attr
                        ),
                        None,
                    )
                    if floor is not None:
                        tset(self.island_floor_classes, name, floor)
                if want.kind == "pyfunc" and tget(rec, "item") is not None:
                    tset(self.pkg_funcs, name, tacc(rec, "item"))
                self.declared.add(name)
            elif tacc(rec, "kind") == "class":
                tset(self.class_aliases, name, tacc(rec, "class"))
                self.known_classes.add(name)
                self.declared.add(name)
            else:
                tset(self.constants, name, tacc(rec, "const"))
                self.declared.add(name)

    def _alias_record(self, value: ast.expr | None) -> dict[str, Any] | None:
        """The alias a `global X = <name>` store would install, else None."""
        if not isinstance(value, ast.Name):
            return None
        rhs = value.id
        found = self.bindings.get(rhs)
        if found is not None:
            return {
                "kind": "binding",
                "key": ("binding", found.kind, found.module, found.attr),
                "binding": found,
                "item": self.pkg_funcs.get(rhs),
            }
        if rhs in self.class_aliases:
            return {"kind": "class", "key": ("class", self.class_aliases[rhs]), "class": self.class_aliases[rhs]}
        if rhs in self.constants:
            return {"kind": "const", "key": ("const", id(self.constants[rhs])), "const": self.constants[rhs]}
        return None


def lower_source(
    source: str,
    filename: str = "<stdin>",
    bridge: Any = None,
    timings: dict[str, float] | None = None,
    ffi: list[Any] | None = None,
    target: str | None = None,
    dep_lane_report: dict[str, dict[str, str]] | None = None,
    resource_root: str = "",
    config: Any = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    tree = ast.parse(source, filename=filename)
    # The memoization synthesis: `@cache`/`@lru_cache` expand into the
    # ordinary-python memoization the pipeline already lowers, ahead of
    # every other concern (`_cache_expand` documents the shape).
    expand_cache_decorators(tree)
    # The statically-applied class-decorator fold: compile-time execution
    # of registration decorators, ahead of the lowering so the mutations
    # splice as ordinary module-init statements (issue #1774).
    fold_class_decorators(tree)
    # `global` after use: CPython raises SyntaxError, so the native pipeline
    # refuses the program instead of statically resolving the name (issue
    # #1871). One ordered scan per function body, before any lowering.
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            violation = global_after_use_violation(list(node.body))
            if violation is not None:
                name, global_node, kind = violation
                raise Fence(
                    "PS2002",
                    f"name '{name}' is {kind}: a SyntaxError in CPython",
                    span_of(global_node, filename),
                    node.name,
                )
    if timings is not None:
        tset(timings, "parse", round((time.perf_counter() - started) * 1000.0, 3))
    # boxed:begin
    # The dependency lane report: the caller's own report wins; without
    # one the report already installed around this call stands, so an
    # outer caller (the coverage pass) keeps the lane hints it set up.
    lanes_ctx = dependency_lanes(dep_lane_report) if dep_lane_report is not None else _null_lanes()
    # boxed:end
    with lanes_ctx, staged_resources(resource_root):
        if ffi:
            # The FFI table is a module-level registry the caller may have
            # installed already; only replace it when this call brings its
            # own manifests.
            with ffi_modules(ffi):
                lowerer = Lowerer(filename, source, target=target, config=config)
                lowerer.bridge = bridge
                return lowerer.module(tree)
        lowerer = Lowerer(filename, source, target=target, config=config)
        lowerer.bridge = bridge
        return lowerer.module(tree)


def lower_file(
    path: str,
    bridge: Any = None,
    timings: dict[str, float] | None = None,
    ffi: list[Any] | None = None,
    target: str | None = None,
    dep_roots: list[Path] | None = None,
    dep_lane_report: dict[str, dict[str, str]] | None = None,
    resource_root: str = "",
    config: Any = None,
    staged_data: list[tuple[Path, bytes]] | None = None,
    bridged: bool = False,
) -> tuple[dict[str, Any], str]:
    """Lower one script file, with the dependency roots as extra modules.

    ``dep_roots`` (issue #398) lower into the same module the script does:
    their plain names join the shared export table, so `import certifi`
    binds the way a sibling module would. The script stays the entry module
    and the dependency modules never synthesize entries.
    """

    if config is None:
        try:
            from pyscriptc.config import load_config

            config = load_config(Path(path))
        except Exception:
            config = None

    text = open(path, encoding="utf-8").read()

    from pyscriptc.package import (
        _catalogued_note,
        _discover_dep_roots,
        _discover_sibling_units,
        _lower_units,
        _prune_unreached,
        _pruned_note,
    )

    script = Path(path)
    # sys.path[0] parity: the interpreter resolves the modules and packages
    # beside the script as plain imports, so a single-file compile closes
    # over them exactly the way a dependency root does. Siblings win the
    # name collision over a wheel root, the way the script's directory
    # heads `sys.path` before site-packages.
    sibling_units = _discover_sibling_units(script)
    # The import policy wins over the closure: a sibling the config routes
    # to the island lane stays invisible to the compile graph exactly the
    # way it was before the closure existed, so `[imports] mod = "island"`
    # keeps meaning what it always meant. The wildcard island policy
    # excepts only the names the user pinned native.
    if config is not None:
        island_names = set(config.island_imports())
        if island_names or config.wildcard_island():
            native_names = set(config.native_pinned_imports())
            filtered: list[tuple[str, Any, bool]] = []
            for unit in sibling_units:
                head = unit[0].split(".", 1)[0]
                if head in island_names:
                    continue
                if config.wildcard_island() and head not in native_names:
                    continue
                filtered.append(unit)
            sibling_units = filtered
    dep_units = list(sibling_units)
    dep_fences: list[dict[str, Any]] = []
    if dep_roots:
        root_units, dep_fences = _discover_dep_roots(dep_roots)
        sibling_names = {name for name, _p, _ip in sibling_units}
        for unit in root_units:
            if unit[0] not in sibling_names:
                dep_units.append(unit)
    if not dep_units:
        return lower_source(
            text, path, bridge, timings, ffi, target, dep_lane_report, resource_root, config=config
        ), text
    if dep_fences:
        return (
            {
                "irVersion": IR_VERSION,
                "subset": SUBSET,
                "cpython": cpython_version(),
                "sourceFile": path,
                "entry": None,
                "functions": [],
                "classes": [],
                "fences": dep_fences,
            },
            text,
        )
    kept, catalogued, pruned = _prune_unreached(
        [("__main__", script, False)], dep_units, program=True, entry="__main__"
    )
    # The multi-unit path lowers the entry through the program machinery,
    # which is not byte-identical to the single-file lowering. It engages
    # only when the closure is real: a wheel root was declared (the shape
    # issue #398 already shipped), or the import graph genuinely reaches a
    # sibling. Anything else is the compile the file always had, byte for
    # byte - an unimported file beside the script costs a directory scan
    # and nothing else.
    reached_sibling = any(
        (unit_name, unit_path) in {(n, p) for n, p, _ip in sibling_units} for unit_name, unit_path, _ipk in kept
    )
    if not dep_roots and not reached_sibling:
        return lower_source(
            text, path, bridge, timings, ffi, target, dep_lane_report, resource_root, config=config
        ), text
    merged, unit_notes = _lower_units(
        [("__main__", script, False), *kept],
        script,
        program=True,
        entry="__main__",
        bridge=bridge,
        ffi=ffi,
        target=target,
        dep_names={name for name, _p, _ip in kept},
        dep_lane_report=dep_lane_report,
        catalog_units=catalogued,
        resource_root=resource_root,
        config=config,
        path0=script.parent,
        staged_data=staged_data or [],
        payload_root=script.parent if staged_data else None,
        bridged=bridged,
    )
    # Island-seed divergence guard: when the entry module itself falls to
    # the island seed under the fallback tier, the seed re-imports whatever
    # the entry imports through real CPython - a sibling closed natively
    # would exist twice (one native copy, one island-seed copy) and object
    # identity splits across them (the shape issue #2234's program-mode
    # builds already carry for wheel roots). The single-file compile never
    # had the sibling, so the correct fallback compile is exactly the one
    # the file always had: re-lower with the sibling closure dropped. The
    # wheel roots keep their pre-existing behavior; only the new closure
    # is guarded here. A fully native entry never re-lowers, so the common
    # case pays one pass.
    sibling_kept = [unit for unit in kept if (unit[0], unit[1]) in {(n, p) for n, p, _ip in sibling_units}]
    if sibling_kept and "__main__" in (tget(merged, "islandModules") or {}):
        kept = [unit for unit in kept if unit not in sibling_kept]
        catalogued = [*catalogued, *sibling_kept]
        if not kept and not dep_roots:
            return lower_source(
                text, path, bridge, timings, ffi, target, dep_lane_report, resource_root, config=config
            ), text
        merged, unit_notes = _lower_units(
            [("__main__", script, False), *kept],
            script,
            program=True,
            entry="__main__",
            bridge=bridge,
            ffi=ffi,
            target=target,
            dep_names={name for name, _p, _ip in kept},
            dep_lane_report=dep_lane_report,
            catalog_units=catalogued,
            resource_root=resource_root,
            config=config,
            path0=script.parent,
            staged_data=staged_data or [],
            payload_root=script.parent if staged_data else None,
            bridged=bridged,
        )
    tset(merged, "sourceFile", str(script))
    # The prune and catalogue notes explain a wheel dependency's fences; a
    # sibling file the program never imports is ordinary silence, exactly
    # the way the interpreter never mentions it.
    sibling_paths = {unit_path for _n, unit_path, _ip in sibling_units}
    notes = [
        *unit_notes,
        *[_pruned_note(name, dep_path) for name, dep_path, _is_package in pruned if dep_path not in sibling_paths],
        *[
            _catalogued_note(name, dep_path)
            for name, dep_path, _is_package in catalogued
            if dep_path not in sibling_paths
        ],
    ]
    if notes:
        tset(merged, "_notes", notes)
    return merged, text


def _partition_cascade(
    fences: list[dict[str, Any]], read_source: Any
) -> list[tuple[dict[str, Any], list[dict[str, Any]], set[str]]]:
    """Partition fences into roots and the consequences that follow from them
    (issue #1866). A fence attaches to an earlier root when the names it
    resolves through intersect the names the root stopped. The matching is
    file-scoped: a consequence only attaches to a root raised in the same
    file, since a same-named binding in another module is a different name
    resolution entirely. `read_source` maps a span file (or None) to its
    text, so both the single-compile render path and the coverage pass share
    the one partition."""
    import re

    # The name lookups index each file in one walk: a fence cascade over a
    # large tree otherwise pays a full ast.walk per fence per lookup, which
    # is quadratic in the coverage pass that partitions thousands of fences
    # across hundreds of modules.
    index_cache: dict[str, Any] = {}

    def _get_index(file_path: str | None) -> Any:
        key: str = file_path or ""
        if key not in index_cache:
            try:
                tree = ast.parse(read_source(file_path))
            except Exception:
                tree = None
            targets_by_line: dict[int, set[str]] = {}
            rhs_by_line: dict[int, set[str]] = {}
            defs_by_line: dict[int, str] = {}
            if tree is not None:
                # One role-tracked pass replaces the walk-per-assign shape:
                # the old index paid a full ast.walk of every assign's
                # target/value subtree on top of the outer walk, doubling the
                # node visits over a literal-heavy module. Expressions never
                # contain statements, so a Name belongs to at most one
                # assign's bucket and the role can ride the descent.
                stack: list[tuple[ast.AST, tuple[int, str] | None]] = [(tree, None)]
                while stack:
                    node, role = stack.pop()
                    if isinstance(node, ast.Name) and role is not None:
                        line_key, side = role
                        bucket = targets_by_line if side == "target" else rhs_by_line
                        bucket.setdefault(line_key, set()).add(node.id)
                    line = getattr(node, "lineno", None)
                    if isinstance(node, (ast.Assign, ast.AnnAssign)):
                        if line is not None:
                            targets_by_line.setdefault(line, set())
                            target_nodes = node.targets if isinstance(node, ast.Assign) else [node.target]
                            for target_node in target_nodes:
                                stack.append((target_node, (line, "target")))
                            if node.value is not None:
                                rhs_by_line.setdefault(line, set())
                                stack.append((node.value, (line, "value")))
                        continue
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        if line is not None:
                            tset(defs_by_line, line, node.name)
                    for child in ast.iter_child_nodes(node):
                        stack.append((child, role))
            tset(index_cache, key, (targets_by_line, rhs_by_line, defs_by_line))
        return index_cache[key]

    def _assign_targets(file_path: str | None, line: int) -> set[str]:
        targets_by_line, _rhs, _defs = _get_index(file_path)
        return targets_by_line.get(line, set())

    def _assign_rhs_names(file_path: str | None, line: int) -> set[str]:
        _targets, rhs_by_line, _defs = _get_index(file_path)
        return rhs_by_line.get(line, set())

    def _def_at(file_path: str | None, line: int) -> str | None:
        _targets, _rhs, defs_by_line = _get_index(file_path)
        return defs_by_line.get(line)

    def _stopped_names(fence: dict[str, Any]) -> set[str]:
        msg: str = tacc(fence, "message") if thas(fence, "message") else ""
        span: dict[str, Any] = tacc(fence, "span") if thas(fence, "span") else {}
        line: int = tacc(span, "line") if thas(span, "line") else 0
        file_path: str | None = tacc(span, "file") if thas(span, "file") else None

        names: set[str] = set()
        m = re.search(r"^([a-zA-Z_]\w*)\s+needs an annotation before use", msg)
        if m:
            names.add(str(m.group(1)))
        m = re.search(r"^parameter\s+([a-zA-Z_]\w*)\s+needs an annotation", msg)
        if m:
            names.add(str(m.group(1)))
        m = re.search(r"^([a-zA-Z_]\w*)\s+needs an initial value", msg)
        if m:
            names.add(str(m.group(1)))

        names |= _assign_targets(file_path, line)
        def_name = _def_at(file_path, line)
        if def_name:
            names.add(def_name)
        return names

    from pyscriptc.fencefamilies import family_of

    def _resolves_to(fence: dict[str, Any]) -> set[str]:
        msg: str = tacc(fence, "message") if thas(fence, "message") else ""
        code: str = tacc(fence, "code") if thas(fence, "code") else ""
        fam = family_of(code, msg)

        res: set[str] = set()
        m = re.search(r"^([a-zA-Z_]\w*)\s+is not a local or parameter", msg)
        if m:
            res.add(str(m.group(1)))
        m = re.search(r"^call to ([a-zA-Z_]\w*)\s+is not lowered", msg)
        if m:
            res.add(str(m.group(1)))
        m = re.search(r"^this class ([a-zA-Z_]\w*)\s+is not lowered", msg)
        if m:
            res.add(str(m.group(1)))
        m = re.search(r"^([a-zA-Z_]\w*)\s+is not exported", msg)
        if m:
            res.add(str(m.group(1)))
        m = re.search(r"cannot re-export unlowered ([a-zA-Z_]\w*)", msg)
        if m:
            res.add(str(m.group(1)))

        if fam in ("export-cascade", "class-cascade"):
            words = set(re.findall(r"\b[a-zA-Z_]\w*\b", msg))
            res |= words

        span: dict[str, Any] = tacc(fence, "span") if thas(fence, "span") else {}
        line: int = tacc(span, "line") if thas(span, "line") else 0
        file_path: str | None = tacc(span, "file") if thas(span, "file") else None
        res |= _assign_rhs_names(file_path, line)
        return res

    def _file_of(fence: dict[str, Any]) -> str | None:
        span: dict[str, Any] = tacc(fence, "span") if thas(fence, "span") else {}
        return tacc(span, "file") if thas(span, "file") else None

    root_fences: list[tuple[dict[str, Any], list[dict[str, Any]], set[str]]] = []

    for fence in fences:
        target_names = _resolves_to(fence)
        matched_root: tuple[dict[str, Any], list[dict[str, Any]], set[str]] | None = None

        if target_names:
            for item in root_fences:
                _rf, _cons, s_names = item
                if _file_of(_rf) != _file_of(fence):
                    continue
                if target_names & s_names:
                    matched_root = item
                    break

        if matched_root is not None:
            consequences = matched_root[1]
            consequences.append(fence)
            stopped = matched_root[2]
            span: dict[str, Any] = tacc(fence, "span") if thas(fence, "span") else {}
            line: int = tacc(span, "line") if thas(span, "line") else 0
            file_path: str | None = tacc(span, "file") if thas(span, "file") else None
            stopped |= _assign_targets(file_path, line)
            stopped |= _stopped_names(fence)
        else:
            s_names = _stopped_names(fence)
            consequences_list: list[dict[str, Any]] = []
            root_fences.append((fence, consequences_list, s_names))

    return root_fences


def render_fences(module: dict[str, Any], source: str) -> str:
    raw_fences: list[dict[str, Any]] = tacc(module, "fences") if thas(module, "fences") else []
    if not raw_fences:
        return ""

    # Deduplicate fences while preserving lowering order.
    seen: set[str] = set()
    fences: list[dict[str, Any]] = []
    for f in raw_fences:
        span0: dict[str, Any] = tacc(f, "span") if thas(f, "span") else {}
        if not span0:
            span0 = {}
        key: str = str(
            (
                tacc(f, "code") if thas(f, "code") else None,
                tacc(span0, "file") if thas(span0, "file") else None,
                tacc(span0, "line") if thas(span0, "line") else None,
                tacc(span0, "col") if thas(span0, "col") else None,
                tacc(f, "message") if thas(f, "message") else None,
            )
        )
        if key in seen:
            continue
        seen.add(key)
        fences.append(f)

    def _source_for(f: dict[str, Any]) -> str:
        span: dict[str, Any] = tacc(f, "span") if thas(f, "span") else {}
        path: str | None = tacc(span, "file") if thas(span, "file") else None
        src_file: str = tacc(module, "sourceFile") if thas(module, "sourceFile") else ""
        if path is not None and path != "" and path != src_file:
            try:
                return open(path, encoding="utf-8").read()
            except OSError:
                return source
        return source

    if len(fences) <= 1:
        fence: dict[str, Any] = fences[0] if fences else raw_fences[0]
        return format_diagnostic(fence, _source_for(fence))

    def _read_source(file_path: str | None) -> str:
        return _source_for({"span": {"file": file_path or ""}})

    root_fences = _partition_cascade(fences, _read_source)

    parts: list[str] = []
    printed_roots = root_fences[:3]
    for r_fence, consequences, _ in printed_roots:
        text = _source_for(r_fence)
        parts.append(format_diagnostic(r_fence, text))
        count = len(consequences)
        if count == 1:
            parts.append("(and 1 more fence that follows from it)")
        elif count > 1:
            parts.append(f"(and {count} more fences that follow from it)")

    if len(root_fences) > 3:
        rem = sum(1 + len(cons) for _fence_item, cons, _name_set in root_fences[3:])
        if rem == 1:
            parts.append("(and 1 more fence)")
        elif rem > 1:
            parts.append(f"(and {rem} more fences)")

    return "\n".join(parts)


# Issue #587: the deepest AST nesting the recursive lowering passes handle.
# Measured against the interpreter's own recursion limit: a chain around 250
# levels already grazes it, so the fence fires well before the crash while
# leaving every realistic program native. CPython 3.14's parser only bounds
# parenthesis nesting, not attribute or operator chains, so a source that
# parses can still be too deep to lower.
MAX_LOWER_DEPTH = 200


def _ast_depth(tree: ast.AST) -> int:
    """The maximum AST depth (edges from the root), iteratively.

    Iterative on purpose: `ast.walk`-style recursion on a pathological tree
    is exactly what this guard exists to fence.
    """
    deepest = 0
    stack: list[tuple[ast.AST, int]] = [(tree, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > deepest:
            deepest = depth
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    return deepest


def _deepest_node(tree: ast.AST) -> ast.AST:
    """The first node at the maximum depth: the fence span points there."""
    best: ast.AST = tree
    best_depth = 0
    stack: list[tuple[ast.AST, int]] = [(tree, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > best_depth:
            best, best_depth = node, depth
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    return best


def _const_str_join(parts: list[dict[str, Any]], span: dict[str, Any]) -> dict[str, Any] | None:
    """Module-level f-string pieces that are already str constants are one str constant."""

    if any(_maybe_node_kind(part) != "const" or _maybe_type_kind(tget(part, "type", {})) != "str" for part in parts):
        return None
    text = "".join(str(tacc(part, "value")) for part in parts)
    return _const_str(text, span)


def _concat_str(parts: list[dict[str, Any]], span: dict[str, Any]) -> dict[str, Any]:
    if not parts:
        return _const_str("", span)
    acc = parts[0]
    for part in parts[1:]:
        acc = _ir.binary("+", dict_to_node(acc), dict_to_node(part), _ir.t_leaf("str"), _mk_span(span))
    return acc


def _const_list_concat(left: dict[str, Any], right: dict[str, Any], span: dict[str, Any]) -> dict[str, Any] | None:
    """Two constant lists of one element type are one list. A runtime list stays fenced."""

    if _maybe_node_kind(left) != "list" or _maybe_node_kind(right) != "list":
        return None
    if _type_kind(tacc(left, "type")) != "list" or _type_kind(tacc(right, "type")) != "list":
        return None
    if tget(tacc(left, "type"), "set") or tget(tacc(right, "type"), "set"):
        return None
    if not types_equal(tacc(tacc(left, "type"), "elem"), tacc(tacc(right, "type"), "elem")):
        return None
    return _ir.list_lit(
        [dict_to_node(elem) for elem in [*tacc(left, "elems"), *tacc(right, "elems")]],
        _ir.t_list(dict_to_type(tacc(tacc(left, "type"), "elem"))),
        _mk_span(span),
    )


def _static_int(expr: dict[str, Any]) -> int | None:
    if _maybe_node_kind(expr) == "const" and thas(expr, "type") and _maybe_type_kind(tacc(expr, "type")) == "int":
        if thas(expr, "value"):
            value: str = tacc(expr, "value")
            if isinstance(value, str) and _int_text(value):
                return int(value)
    if (
        _maybe_node_kind(expr) == "unary"
        and thas(expr, "op")
        and tacc(expr, "op") == "-"
        and thas(expr, "operand")
        and tacc(expr, "operand") is not None
        and not isinstance(tacc(expr, "operand"), (str, int, bool, list))
    ):
        inner = _static_int(tacc(expr, "operand"))
        if inner is not None:
            return -inner
    return None


def _int_text(value: str) -> bool:
    body = value[1:] if value.startswith("-") else value
    return bool(body) and body.isdigit()


def _text_ir(value: str, kind: str, span: dict[str, Any]) -> dict[str, Any]:
    ptag = {"str": _ir.P_STR, "int": _ir.P_INT, "float": _ir.P_FLOAT, "bytes": _ir.P_BYTES}[kind]
    return _ir.const_node(ptag, value, _ir.t_leaf(kind), _mk_span(span))


def _plain_const_kind(node: ast.expr) -> str | None:
    """A str constant or an int constant. Bool is not an int here."""
    if not isinstance(node, ast.Constant) or isinstance(node.value, bool):
        return None
    if isinstance(node.value, str):
        return "str"
    if isinstance(node.value, int):
        return "int"
    return None


def _is_re_compile_pattern(node: ast.expr) -> bool:
    """True for `re.compile(<pattern>, <flags?>)` the constant path serves.

    That call binds a stored Pattern constant, re-emitted at each read
    (the R16 engine; R27 folds the flag argument before it lands). It is
    not a runtime slot: the Pattern carries no runtime state, and the
    constant path already holds it.
    """
    if not isinstance(node, ast.Call) or len(node.args) not in {1, 2} or node.keywords:
        return False
    func = node.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "compile"
        and isinstance(func.value, ast.Name)
        and func.value.id == "re"
    )
