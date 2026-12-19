"""argparse lowering: the script subset of the command-line parser.

The subset covers the shape a script uses: one `ArgumentParser`, a few
`add_argument` calls, and `parse_args`. The parser keeps its options in a
list of encoded spec strings; `parse_args` walks the process argv and fills
a `Namespace` whose fields are declared in registration order.

The spec string is `dest|action|const|default|flags|required|slot|nargs`. `dest` is the
attribute the namespace carries, `action` is `store`, `store_true`,
`store_false` or `store_const`, `const` is the value a `store_const`
action sets, `default` is the value the option keeps when it does not
appear, `flags` is the comma-separated list of option spellings (empty
for positional arguments), `required` is "1" or "0", and `slot` is the index of
the namespace field the value lands in (several parsers share one namespace),
and `nargs` is empty, `?`, `*`, `+`, `R` (REMAINDER) or a count. A list-valued
nargs (`*`, `+`, `R`, a count) declares a `list[T]` namespace field.

`add_subparsers` and `add_parser(name, ...)` add a level: each subcommand parser
keeps its own spec rows, and the runtime hands the token the subcommand action
consumes, and everything after it, to the subcommand the first token names. A
subcommand parser takes its own `add_subparsers`, so the levels nest. The
subcommand action is a positional of nargs PARSER, ordered among the positional
specs of its parser by registration.

The keyword set is the closed one scripts use: `dest`, `action`, `const`,
`default`, `type`, `required`, `nargs`, `metavar` and `help`, plus `choices`
as a constant tuple of str for a store-typed-str argument. `type` accepts `int`, `float`
and `str`. `add_subparsers` takes `dest`, `required`, `title`, `description`,
`metavar`, `help` and `parser_class=argparse.ArgumentParser`; `add_parser` takes
`help`, `aliases`, `description` and `epilog`.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.ctfe import MISSING, evaluate_ast
from pyscriptc.ir import types_equal
from pyscriptc.lower._core import _assign, _attr, _name
from pyscriptc.reflection import kwargs_call_note
from pyscriptc.restlower._shared import (
    _class,
    _const_int,
    _const_text,
    _if_stmt,
    _list_lit,
    _node_type,
    _node_type_kind,
    _t_leaf,
    _t_list,
)
from pyscriptc.tacc import tacc, tget, tset

# The kind codes the runtime reads off the kind table.
_KIND_STR = 0
_KIND_INT = 1
_KIND_BOOL = 2
_KIND_FLOAT = 3

_ACTIONS = {"store", "store_true", "store_false", "store_const"}


def _choose_from_spelling(choices: list[str]) -> str:
    """The `(choose from ...)` payload in the host's own spelling.

    CPython changed the invalid-choice message across versions (bare values
    on 3.12, repr-quoted on 3.13+), so the compile probes the host argparse
    with the choices themselves instead of guessing a version boundary.
    """
    import argparse as _c_argparse
    import contextlib
    import io

    probe = _c_argparse.ArgumentParser(prog="probe")
    probe.add_argument("--probe", choices=tuple(choices))
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            probe.parse_args(["--probe", "\x00never-a-choice"])
        except SystemExit:
            pass
    text = err.getvalue()
    marker = "(choose from "
    at = text.find(marker)
    if at >= 0:
        end = text.find(")", at)
        if end > at:
            return text[at + len(marker) : end]
    return ", ".join(choices)


_SUBS_KEYWORDS = {"dest", "required", "title", "description", "metavar", "help", "parser_class"}
_PARSER_KEYWORDS = {"help", "aliases", "description", "epilog"}


def _text(node: ast.AST) -> str | None:
    """The text of a str constant, else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _number(node: ast.AST) -> str | None:
    """The text of an int or float constant, else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        if isinstance(node.value, bool):
            return None
        return repr(node.value) if isinstance(node.value, float) else str(node.value)
    return None


def _bool_const(node: ast.AST) -> str | None:
    """The text of a bool constant ('1' or '0'), else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        return "1" if node.value else "0"
    return None


_NARGS_NAMES = {"?": "?", "*": "*", "+": "+", "...": "R"}
_NARGS_CONSTANTS = {"OPTIONAL": "?", "ZERO_OR_MORE": "*", "ONE_OR_MORE": "+", "REMAINDER": "R"}
# The element kind of a list-valued nargs is the kind code plus this.
_KIND_LIST = 4


def _nargs_code(lo: Any, node: ast.expr) -> str | None:
    """The spec code of an `nargs=` value, or None when it is outside the lowered set.

    `""` is the default (one value). `?`, `*` and `+` are themselves, `R` is
    REMAINDER (`...`), and a count is its digits. The values spelled through
    the `argparse` constants resolve to the same codes. PARSER (`A...`) and
    SUPPRESS are not lowered.
    """
    if isinstance(node, ast.Constant):
        value = node.value
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return str(value) if value >= 1 else None
        if isinstance(value, str):
            return _NARGS_NAMES.get(value)
        return None
    if isinstance(node, ast.Name):
        binding = lo.bindings.get(node.id)
        if binding is not None and binding.module == "argparse":
            return _NARGS_CONSTANTS.get(binding.attr)
        return None
    if isinstance(node, ast.Attribute):
        resolved = lo._resolve_module(node)
        if resolved is not None and resolved[1] == "argparse":
            return _NARGS_CONSTANTS.get(resolved[2])
    return None


def _is_list_nargs(code: str) -> bool:
    return code in {"*", "+", "R"} or code.isdigit()


def _const_scalar(found: dict[str, Any]) -> Any:
    """The Python scalar a module constant entry encodes, or MISSING."""
    kind = _node_type_kind(found)
    value = tget(found, "value")
    if kind == "str" and isinstance(value, str):
        return value
    if kind == "bool":
        return value in {True, "1", "True", "true"}
    if kind == "int":
        return int(value)
    if kind == "float":
        return float(value)
    return MISSING


def _folded_constant(lo: Any, node: ast.expr) -> ast.expr:
    """A constant expression read as the literal it folds to, else the node itself.

    Bare names resolve through the module constants exactly as they always
    have; operator expressions over them share the compile-time evaluator's
    algebra (issue #1773), so `default=BASE + 1` folds under the same
    semantics the other fold positions use. Anything the evaluator refuses
    keeps the node — and the position's existing fence.
    """
    if isinstance(node, ast.Name):
        found = lo.constants.get(node.id)
        if found is None or tget(found, "kind") != "const":
            return node
        value = _const_scalar(found)
        if value is MISSING:
            return node
        return ast.Constant(value=value)

    def resolve(scope_node: ast.expr) -> Any:
        if isinstance(scope_node, ast.Name):
            found = lo.constants.get(scope_node.id)
            if found is not None and tget(found, "kind") == "const":
                return _const_scalar(found)
        return MISSING

    value = evaluate_ast(node, resolve=resolve)
    if value is MISSING or not isinstance(value, (bool, int, float, str)):
        return node
    return ast.Constant(value=value)


def _is_path_class(lo: Any, node: ast.expr) -> bool:
    """`Path` or `pathlib.Path` as an argparse `type=`."""
    if isinstance(node, ast.Name):
        binding = lo.bindings.get(node.id)
        return binding is not None and binding.module == "pathlib" and binding.attr == "Path"
    if isinstance(node, ast.Attribute):
        resolved = lo._resolve_module(node)
        return resolved is not None and resolved[1] == "pathlib" and resolved[2] == "Path"
    return False


def path_attribute(
    lo: Any, value: dict[str, Any], attr: str, read: dict[str, Any], span: dict[str, Any]
) -> dict[str, Any]:
    """A `type=Path` namespace field is stored as str; reading it builds the Path."""
    state = getattr(lo, "argparse_state", None)
    if state is None or attr not in state.path_dests or tget(_node_type(value), "name") != "Namespace":
        return read
    return lo._abi_call("pathlib", "Path", [read], _class("Path"), "ps_path_new", span)


def peek_namespace_fields(lo: Any, body: list[ast.stmt]) -> list[dict[str, Any]] | None:
    """The Namespace fields the `add_argument` calls in `body` register, or None.

    The call-site pin pass runs before any body lowers, so an argument that
    is a namespace attribute (`batch_rename(args.work_dir, ...)`) needs the
    field types before the real `add_argument` lowering registers them. This
    reads the same closed keyword set the real handler accepts, purely from
    the AST: no lowering runs, no state mutates, and anything the real
    handler would fence (a non-constant name, an unknown keyword) returns
    None, so the pin refuses rather than guessing. `nargs="*"` positional
    lists are the one shape the runtime stores as a list; the pin reads the
    element type for them, exactly like the runtime fills it.

    The walk is breadth first, so the field order is the order of the
    statements of the scanned bodies, which is the order the real lowering
    registers them in: the namespace slot layout must not diverge between
    the two. `add_subparsers(dest=)` registers its dest field in that walk.
    """

    fields: list[dict[str, Any]] = []
    seen: set[str] = set()
    for node in ast.walk(ast.Module(body=body, type_ignores=[])):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr == "add_subparsers":
            # The subcommand name is a str field, registered where the call
            # lowers; the walk visits it in the same program order as the
            # add_argument calls around it, so the slot layout agrees.
            sub_dest: str | None = None
            for keyword in node.keywords:
                if keyword.arg == "dest":
                    sub_dest = _text(keyword.value)
                    if sub_dest is None or not sub_dest.isidentifier():
                        return None
                elif keyword.arg not in _SUBS_KEYWORDS:
                    return None
            if node.args:
                return None
            if sub_dest is not None and sub_dest not in seen:
                seen.add(sub_dest)
                fields.append({"name": sub_dest, "type": _t_leaf("str")})
            continue
        if node.func.attr != "add_argument" or not node.args:
            continue
        first = _text(node.args[0])
        if first is None:
            return None
        flags: list[str] = []
        is_positional = not first.startswith("-")
        if is_positional:
            if len(node.args) != 1 or not first.isidentifier():
                return None
            dest: str | None = first
        else:
            dest = None
            for arg_node in node.args:
                text = _text(arg_node)
                if text is None or not text.startswith("-"):
                    return None
                flags.append(text)
        type_name = "str"
        action = "store"
        nargs = ""
        for keyword in node.keywords:
            name = keyword.arg
            if name == "nargs":
                code = _nargs_code(lo, keyword.value)
                if code is None:
                    return None
                nargs = code
            elif name == "dest" and not is_positional:
                text = _text(keyword.value)
                if text is None or not text.isidentifier():
                    return None
                dest = text
            elif name == "action" and not is_positional:
                text = _text(keyword.value)
                if text is None or text not in _ACTIONS:
                    return None
                action = text
            elif name == "type":
                if _is_path_class(lo, keyword.value):
                    type_name = "Path"
                elif isinstance(keyword.value, ast.Name) and keyword.value.id in {"str", "int", "float"}:
                    type_name = keyword.value.id
                else:
                    return None
            elif name == "default":
                if not isinstance(keyword.value, ast.Constant):
                    return None
            elif name in {"const", "required", "help", "choices", "metavar"}:
                pass
            else:
                return None
        if dest is None:
            dest = _dest_from_flags(flags)
        if dest is None:
            return None
        if action in {"store_true", "store_false"}:
            field_type: dict[str, Any] = _t_leaf("bool")
        elif type_name == "int":
            field_type = _t_leaf("int")
        elif type_name == "float":
            field_type = _t_leaf("float")
        elif type_name == "Path":
            field_type = _class("Path")
        else:
            field_type = _t_leaf("str")
        if _is_list_nargs(nargs):
            field_type = _t_list(field_type)
        # A dest a parent and a subcommand (or two sibling subcommands) both
        # register is one namespace attribute, as in CPython, so the walk
        # keeps the first registration's slot and the real lowering reuses
        # it the same way.
        if dest in seen:
            continue
        seen.add(dest)
        fields.append({"name": dest, "type": field_type})
    return fields or None


def _dest_from_flags(flags: list[str]) -> str | None:
    """The dest argparse derives from the option spellings.

    The first long option wins; a short-only option uses its single letter.
    A dash inside the name becomes an underscore.
    """
    for flag in flags:
        if flag.startswith("--"):
            name = flag[2:]
            if name:
                return name.replace("-", "_")
    for flag in flags:
        if flag.startswith("-") and len(flag) == 2:
            return flag[1]
    return None


class ArgGroup:
    """The arguments one parser level registers, for the help replay.

    `parent` is the group of the parser whose `add_subparsers` holder this
    level hangs from (None for the top parser). `holder` is the subcommand
    action this level registered, if any.
    """

    def __init__(self, name: str, help_text: str | None, parent: int | None = None) -> None:
        self.name = name
        self.help = help_text
        self.parent = parent
        self.aliases: list[str] = []
        self.description: str | None = None
        self.epilog: str | None = None
        self.args: list[dict[str, Any]] = []
        self.holder: dict[str, Any] | None = None


class ArgparseState:
    """The parser state one module keeps while lowering.

    The namespace fields are declared as the arguments are registered, so
    the class layout is known before the emitter runs.
    """

    def __init__(self) -> None:
        self.specs: list[str] = []
        self.kinds: list[int] = []
        self.fields: list[dict[str, Any]] = []
        self.dests: dict[str, int] = {}
        # Dests declared type=Path: stored as str, read back as a Path.
        self.path_dests: set[str] = set()
        self.registered_args: list[dict[str, Any]] = []
        self.parser_name: str | None = None
        self.prog: str = ""
        self.description: str = ""
        self.epilog: str = ""
        self.usage: str = ""
        # Group 0 is the top parser; each add_parser call adds one child.
        self.groups: list[ArgGroup] = [ArgGroup("", None)]
        # Which group a call or a binding name stands for, so add_argument
        # reaches the right parser level when the help text is replayed.
        self.group_by_pos: dict[tuple[int, int], int] = {}
        self.group_of_name: dict[str, int] = {}

    def add(self, dest: str, field: dict[str, Any], kind: int, arg_meta: dict[str, Any], group: int = 0) -> int:
        """Register one argument, reusing the slot a dest already owns.

        CPython's namespace holds one attribute per dest name, so a dest that
        a parent parser and a subcommand (or two sibling subcommands) both
        register is one attribute, not two. The slot is the attribute's index
        in the namespace, so the second registration reuses the first one's
        slot and the attribute read finds the value the chosen subcommand
        wrote. A dest that is already registered keeps its first field type
        and kind; the two registrations must agree on them, which the
        `dest_kind_conflict` fence checks.
        """
        slot = self.dests.get(dest)
        if slot is None:
            slot = len(self.fields)
            tset(self.dests, dest, slot)
            self.fields.append(field)
            self.kinds.append(kind)
        self.registered_args.append(arg_meta)
        self.groups[group].args.append(arg_meta)
        return slot

    def dest_index(self, dest: str) -> int | None:
        return self.dests.get(dest)

    def dest_kind(self, dest: str) -> int | None:
        """The kind a dest's slot already carries, or None before it registers."""
        slot = self.dests.get(dest)
        return self.kinds[slot] if slot is not None else None


def _assign_targets(lo: Any) -> dict[tuple[int, int], str]:
    """The name each `name = call(...)` statement binds, keyed by the call position.

    The lowerer binds a parser in several places (a local, a module slot, an
    annotated name), so the receiver of a later `add_argument` is mapped back
    to its parser level through the name the call was assigned to.
    """
    cached: dict[tuple[int, int], str] | None = getattr(lo, "_argparse_targets", None)
    if cached is not None:
        return cached
    found: dict[tuple[int, int], str] = {}
    try:
        tree = ast.parse(lo.source)
    except SyntaxError:
        tree = ast.Module(body=[], type_ignores=[])
    for node in ast.walk(tree):
        target: ast.expr | None = None
        value: ast.expr | None = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        if isinstance(target, ast.Name) and isinstance(value, ast.Call):
            found[(value.lineno, value.col_offset)] = target.id
    lo._argparse_targets = found
    return found


def _bind_group(lo: Any, node: ast.Call, group: int) -> None:
    state = _state(lo)
    key = (node.lineno, node.col_offset)
    tset(state.group_by_pos, key, group)
    target = _assign_targets(lo).get(key)
    if target is not None:
        tset(state.group_of_name, target, group)


def _receiver_group(lo: Any, node: ast.Call) -> int:
    """The parser level `node.func.value` stands for; the top parser when unknown."""
    state = _state(lo)
    base = node.func.value if isinstance(node.func, ast.Attribute) else None
    if isinstance(base, ast.Name):
        return state.group_of_name.get(base.id, 0)
    if isinstance(base, ast.Call):
        return state.group_by_pos.get((base.lineno, base.col_offset), 0)
    return 0


def _probe_type(type_name: str) -> Any:
    """The callable argparse's `type=` takes for a spec's type name."""
    if type_name == "int":
        return int
    if type_name == "float":
        return float
    if type_name == "str":
        return str
    return None


def _state(lo: Any) -> ArgparseState:
    state = getattr(lo, "argparse_state", None)
    if state is None:
        state = ArgparseState()
        lo.argparse_state = state
    return state


def _install_classes(lo: Any) -> None:
    """Declare the parser and namespace classes once the module imports argparse.

    The import path already declares them through `MODULE_CLASSES`; this
    covers the `from argparse import ...` spelling, where the import binds
    the class name directly.
    """
    info = tget(lo.classes, "ArgParser")
    if info is None:
        fields = [
            {"name": "_specs", "type": _t_list(_t_leaf("str"))},
            {"name": "_subs", "type": _t_list(_t_leaf("str"))},
        ]
        tset(
            lo.classes,
            "ArgParser",
            {
                "fields": fields,
                "own_fields": list(fields),
                "methods": {},
                "method_kind": {},
                "method_owner": {},
                "synthetic": True,
                "base": None,
            },
        )
        lo.declared.add("ArgParser")
    if tget(lo.classes, "SubParsers") is None:
        sub_fields = [
            {"name": "_parent", "type": _t_list(_t_leaf("str"))},
            {"name": "_dest", "type": _t_leaf("int")},
            {"name": "_required", "type": _t_leaf("int")},
        ]
        tset(
            lo.classes,
            "SubParsers",
            {
                "fields": sub_fields,
                "own_fields": list(sub_fields),
                "methods": {},
                "method_kind": {},
                "method_owner": {},
                "synthetic": True,
                "base": None,
            },
        )
        lo.declared.add("SubParsers")
    namespace = tget(lo.classes, "Namespace")
    if namespace is None:
        tset(
            lo.classes,
            "Namespace",
            {
                "fields": [],
                "own_fields": [],
                "methods": {},
                "method_kind": {},
                "method_owner": {},
                "synthetic": True,
                "deferred": True,
                "base": None,
            },
        )
        lo.declared.add("Namespace")


def _parser(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`argparse.ArgumentParser(prog=..., description=...)`.

    The prog name is the program name the usage line prints; the default
    is the script name, which the runtime takes from argv.
    """
    prog = ""
    description = ""
    epilog = ""
    usage = ""
    for keyword in node.keywords:
        if keyword.arg is None:
            lo.fail(node, "PS2002", kwargs_call_note())
        if keyword.arg not in {"prog", "description", "epilog", "usage"}:
            lo.fail(node, "PS2003", f"argparse.ArgumentParser keyword {keyword.arg} is not lowered")
        if keyword.arg == "prog":
            text = _text(keyword.value)
            if text is None:
                lo.fail(node, "PS2003", "argparse.ArgumentParser prog is a str constant")
            prog = text
        elif keyword.arg == "description":
            text = _text(keyword.value)
            if text is None:
                lo.fail(node, "PS2003", "argparse.ArgumentParser description is a str constant")
            description = text
        elif keyword.arg == "epilog":
            text = _text(keyword.value)
            if text is None:
                lo.fail(node, "PS2003", "argparse.ArgumentParser epilog is a str constant")
            epilog = text
        elif keyword.arg == "usage":
            text = _text(keyword.value)
            if text is None:
                lo.fail(node, "PS2003", "argparse.ArgumentParser usage is a str constant")
            usage = text
    if node.args:
        if len(node.args) != 1:
            lo.fail(node, "PS2003", "argparse.ArgumentParser expects 0 or 1 argument(s)")
        text = _text(node.args[0])
        if text is None:
            lo.fail(node, "PS2003", "argparse.ArgumentParser prog is a str constant")
        prog = text
    _install_classes(lo)
    state = _state(lo)
    state.prog = prog
    state.description = description
    state.epilog = epilog
    state.usage = usage
    expr = lo._abi_call(
        "argparse",
        "ArgumentParser",
        [],
        _class("ArgParser"),
        "ps_argparse_new",
        span,
    )
    # The parser keeps runtime state, so a module-level binding must not
    # re-emit the constructor on every read.
    tset(expr, "identity", True)
    _bind_group(lo, node, 0)
    return expr


def _add_argument(lo: Any, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
    """`parser.add_argument(...)`: register one argument or option.

    Positional arguments take a name without a leading dash. Options start
    with a dash. The closed keyword set covers type, default, action,
    required, dest and help.
    """
    if tget(_node_type(receiver), "name") != "ArgParser":
        lo.fail(node, "PS2001", "add_argument needs an argparse parser")
    if any(keyword.arg is None for keyword in node.keywords):
        lo.fail(node, "PS2002", kwargs_call_note())
    if not node.args:
        lo.fail(node, "PS2003", "argparse.add_argument needs an argument or option name")

    first_arg = _text(node.args[0])
    if first_arg is None:
        lo.fail(node, "PS2003", "argparse argument names are str constants")

    flags: list[str] = []
    if not first_arg.startswith("-"):
        if len(node.args) != 1:
            lo.fail(node, "PS2003", "argparse positional argument takes exactly one name")
        if not first_arg.isidentifier():
            lo.fail(node, "PS2003", "argparse positional argument name is an identifier")
        is_positional = True
        dest: str | None = first_arg
    else:
        is_positional = False
        dest = None
        for arg_node in node.args:
            text = _text(arg_node)
            if text is None:
                lo.fail(node, "PS2003", "argparse option names are str constants")
            if not text.startswith("-"):
                lo.fail(node, "PS2003", "argparse option names start with a dash")
            flags.append(text)

    action = "store"
    const = ""
    default = ""
    raw_default: Any = None
    type_name = "str"
    required = is_positional
    help_text: str | None = None
    metavar: str | None = None
    nargs = ""
    raw_const: Any = None
    has_default = False
    has_const = False
    choices: list[str] = []

    for keyword in node.keywords:
        name = keyword.arg
        if name == "nargs":
            code = _nargs_code(lo, keyword.value)
            if code is None:
                lo.fail(node, "PS2003", "argparse nargs is an int count, '?', '*', '+' or argparse.REMAINDER")
            nargs = code
        elif name == "dest":
            if is_positional:
                lo.fail(node, "PS2003", "argparse positional argument does not take dest")
            text = _text(keyword.value)
            if text is None or not text.isidentifier():
                lo.fail(node, "PS2003", "argparse dest is an identifier")
            dest = text
        elif name == "action":
            if is_positional:
                lo.fail(node, "PS2003", "argparse positional argument does not take action")
            text = _text(keyword.value)
            if text is None or text not in _ACTIONS:
                lo.fail(node, "PS2003", "argparse action is store, store_true, store_false or store_const")
            action = text
        elif name == "const":
            has_const = True
            text = _text(keyword.value)
            number = _number(_folded_constant(lo, keyword.value))
            if text is not None:
                const = text
                raw_const = text
            elif number is not None:
                # A numeric const is read by nargs='?' (checked below); store_const stays a str.
                const = number
                raw_const = ast.literal_eval(number)
            else:
                lo.fail(node, "PS2003", "argparse const is a str constant")
        elif name == "default":
            has_default = True
            value_node = _folded_constant(lo, keyword.value)
            text = _text(value_node)
            number = _number(value_node)
            bconst = _bool_const(value_node)
            if text is None and number is None and bconst is None:
                lo.fail(node, "PS2003", "argparse default is a str, int, float or bool constant")
            default = text if text is not None else (number if number is not None else (bconst or ""))
            raw_default = value_node.value if isinstance(value_node, ast.Constant) else default
        elif name == "type":
            if _is_path_class(lo, keyword.value):
                type_name = "Path"
            elif isinstance(keyword.value, ast.Name) and keyword.value.id in {"str", "int", "float"}:
                type_name = keyword.value.id
            else:
                text = _text(keyword.value)
                if text is None or text not in {"str", "int", "float"}:
                    lo.fail(node, "PS2003", "argparse type is str, int or float")
                type_name = text
        elif name == "required":
            if is_positional:
                lo.fail(node, "PS2003", "argparse positional argument does not take required")
            if not isinstance(keyword.value, ast.Constant) or not isinstance(keyword.value.value, bool):
                lo.fail(node, "PS2003", "argparse required is a bool constant")
            required = keyword.value.value
        elif name == "help":
            text = _text(keyword.value)
            if text is None:
                lo.fail(node, "PS2003", "argparse help is a str constant")
            help_text = text
        elif name == "metavar":
            text = _text(keyword.value)
            if text is None:
                lo.fail(node, "PS2003", "argparse metavar is a str constant")
            metavar = text
        elif name == "choices":
            folded = _folded_constant(lo, keyword.value)
            if not isinstance(folded, (ast.Tuple, ast.List)):
                lo.fail(node, "PS2003", "argparse choices is a constant tuple or list")
            for elt in folded.elts:
                if not isinstance(elt, ast.Constant) or not isinstance(elt.value, str):
                    lo.fail(node, "PS2003", "argparse choices entries are str constants")
                if "|" in elt.value or "\x1e" in elt.value or "'" in elt.value:
                    lo.fail(node, "PS2003", "argparse choices entries spell no pipe, quote or control bytes")
            choices = [str(elt.value) for elt in folded.elts]
        else:
            lo.fail(node, "PS2003", f"argparse.add_argument keyword {name} is not lowered")

    list_valued = _is_list_nargs(nargs)
    if nargs:
        if action != "store":
            lo.fail(node, "PS2003", "argparse nargs takes the store action")
        if type_name == "Path":
            lo.fail(node, "PS2003", "argparse type=Path does not take nargs")
        if list_valued and has_default:
            lo.fail(node, "PS2003", "argparse nargs list arguments take no default")
        if nargs == "?":
            if not has_default:
                # An absent value is None in CPython, and the namespace has no None slot.
                lo.fail(node, "PS2003", "argparse nargs='?' needs a default")
            if not is_positional and not has_const:
                lo.fail(node, "PS2003", "argparse nargs='?' option needs a const")
        if is_positional and nargs in {"?", "*", "R"}:
            required = False
    if has_const and action != "store_const" and nargs != "?":
        lo.fail(node, "PS2003", "argparse const takes the store_const action or nargs='?'")
    if action == "store_const" and raw_const is not None and not isinstance(raw_const, str):
        lo.fail(node, "PS2003", "argparse const is a str constant")

    if dest is None:
        dest = _dest_from_flags(flags)
    if dest is None:
        lo.fail(node, "PS2003", "argparse.add_argument needs a dest")
    if type_name == "Path" and action != "store":
        lo.fail(node, "PS2003", "argparse type=Path takes the store action")
    if type_name == "Path" and not required and not default:
        # An absent option is None in CPython, and the namespace has no None slot.
        lo.fail(node, "PS2003", "argparse type=Path needs required=True or a str default")

    if action in {"store_true", "store_false"}:
        kind = _KIND_BOOL
        field_type = _t_leaf("bool")
        if default == "":
            default = "0" if action == "store_true" else "1"
    elif type_name == "int":
        kind = _KIND_INT
        field_type = _t_leaf("int")
    elif type_name == "float":
        kind = _KIND_FLOAT
        field_type = _t_leaf("float")
    else:
        kind = _KIND_STR
        field_type = _t_leaf("str")

    state = _state(lo)
    _install_classes(lo)
    req_str = "1" if required else "0"
    if list_valued:
        kind += _KIND_LIST
        field_type = _t_list(field_type)
    # A dest a parent and a subcommand (or two sibling subcommands) both
    # register is one namespace attribute, as in CPython: the second
    # registration reuses the first one's slot. The two kinds must agree,
    # because the kind table is indexed by slot (issue #1346).
    known_kind = state.dest_kind(dest)
    if known_kind is not None and known_kind != kind:
        lo.fail(node, "PS2003", f"argparse dest {dest} is registered twice with different types")
    arg_meta = {
        "dest": dest,
        "flags": flags,
        "is_positional": is_positional,
        "action": action,
        "const": const,
        "raw_default": raw_default,
        "type_name": type_name,
        "required": required,
        "help": help_text,
        "metavar": metavar,
        "nargs": nargs,
        "raw_const": raw_const,
        "choices": choices,
    }
    slot = state.add(dest, {"name": dest, "type": field_type}, kind, arg_meta, _receiver_group(lo, node))
    if choices:
        if type_name != "str":
            lo.fail(node, "PS2003", "argparse choices takes the str type")
        if action != "store":
            lo.fail(node, "PS2003", "argparse choices takes the store action")
        if nargs:
            lo.fail(node, "PS2003", "argparse choices with nargs is not lowered")
    spec = "|".join(
        [
            dest,
            action,
            const,
            default,
            ",".join(flags),
            req_str,
            str(slot),
            nargs,
            metavar or "",
            "\x1e".join(choices),
            _choose_from_spelling(choices) if choices else "",
        ]
    )
    if type_name == "Path":
        state.path_dests.add(dest)
    tset(tacc(lo.classes, "Namespace"), "fields", list(state.fields))
    tset(tacc(lo.classes, "Namespace"), "own_fields", list(state.fields))
    spec_expr = _const_text(spec, "str", span)
    return lo._abi_call(
        "argparse",
        "add_argument",
        [receiver, spec_expr],
        _t_leaf("none"),
        "ps_argparse_add",
        span,
    )


def _add_subparsers(lo: Any, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
    """`parser.add_subparsers(dest=, required=, ...)`: the subcommand holder.

    The holder keeps the slot of the namespace field the chosen subcommand
    name lands in (`-1` without a dest), whether a subcommand is required and
    its metavar. A parser takes one holder (CPython refuses a second one on
    the same parser); each subcommand parser takes its own, so the levels
    nest. `title`, `description` and `help` only shape the help text.
    """
    if tget(_node_type(receiver), "name") != "ArgParser":
        lo.fail(node, "PS2001", "add_subparsers needs an argparse parser")
    if any(keyword.arg is None for keyword in node.keywords):
        lo.fail(node, "PS2002", kwargs_call_note())
    if node.args:
        lo.fail(node, "PS2003", "argparse.add_subparsers takes keyword arguments only")
    dest: str | None = None
    required = False
    texts: dict[str, str] = {}
    for keyword in node.keywords:
        if keyword.arg == "dest":
            text = _text(keyword.value)
            if text is None or not text.isidentifier():
                lo.fail(node, "PS2003", "argparse.add_subparsers dest is an identifier")
            dest = text
        elif keyword.arg == "required":
            if not isinstance(keyword.value, ast.Constant) or not isinstance(keyword.value.value, bool):
                lo.fail(node, "PS2003", "argparse.add_subparsers required is a bool constant")
            required = keyword.value.value
        elif keyword.arg in {"title", "description", "metavar", "help"}:
            text = _text(keyword.value)
            if text is None or (keyword.arg == "metavar" and not text):
                lo.fail(node, "PS2003", f"argparse.add_subparsers {keyword.arg} is a str constant")
            texts[keyword.arg] = text
        elif keyword.arg == "parser_class":
            if not _is_argument_parser_class(lo, keyword.value):
                lo.fail(node, "PS2003", "argparse.add_subparsers parser_class is argparse.ArgumentParser")
        else:
            lo.fail(node, "PS2003", f"argparse.add_subparsers keyword {keyword.arg} is not lowered")
    state = _state(lo)
    _install_classes(lo)
    key = (node.lineno, node.col_offset)
    group = _receiver_group(lo, node)
    holder = state.groups[group].holder
    if holder is not None and tacc(holder, "pos") != key:
        lo.fail(node, "PS2003", "argparse takes one add_subparsers call per parser")
    slot = -1
    if dest is not None:
        known = state.dests.get(dest) if holder is not None else None
        if known is not None:
            slot = known
        else:
            slot = len(state.fields)
            tset(state.dests, dest, slot)
            state.fields.append({"name": dest, "type": _t_leaf("str")})
            state.kinds.append(_KIND_STR)
            tset(tacc(lo.classes, "Namespace"), "fields", list(state.fields))
            tset(tacc(lo.classes, "Namespace"), "own_fields", list(state.fields))
    after = len(state.groups[group].args) if holder is None else tacc(holder, "after")
    state.groups[group].holder = {"pos": key, "dest": dest, "required": required, "after": after, **texts}
    _bind_group(lo, node, group)
    expr = lo._abi_call(
        "argparse",
        "add_subparsers",
        [
            receiver,
            _const_int(slot, span),
            _const_int(1 if required else 0, span),
            _const_text(dest or "", "str", span),
            _const_text(tget(texts, "metavar", ""), "str", span),
        ],
        _class("SubParsers"),
        "ps_argparse_subs",
        span,
    )
    tset(expr, "identity", True)
    return expr


def _is_argument_parser_class(lo: Any, node: ast.expr) -> bool:
    """`ArgumentParser` or `argparse.ArgumentParser` as a `parser_class=`."""
    if isinstance(node, ast.Name):
        binding = lo.bindings.get(node.id)
        return binding is not None and binding.module == "argparse" and binding.attr == "ArgumentParser"
    if isinstance(node, ast.Attribute):
        resolved = lo._resolve_module(node)
        return resolved is not None and resolved[1] == "argparse" and resolved[2] == "ArgumentParser"
    return False


def _add_parser(lo: Any, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
    """`sub.add_parser(name, help=, aliases=, description=, epilog=)`: one subcommand parser.

    The returned parser takes `add_argument` and `add_subparsers` and nothing
    else of the ArgumentParser surface that is not already lowered; `help` is
    the line the parent's help lists beside the name, and each alias is one
    more name the subcommand answers to.
    """
    if tget(_node_type(receiver), "name") != "SubParsers":
        lo.fail(node, "PS2001", "add_parser needs the result of add_subparsers")
    if any(keyword.arg is None for keyword in node.keywords):
        lo.fail(node, "PS2002", kwargs_call_note())
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "argparse.add_parser takes exactly one name")
    name = _text(node.args[0])
    if name is None or not _is_subcommand_name(name):
        lo.fail(node, "PS2003", "argparse.add_parser name is a str constant without dashes or spaces")
    help_text: str | None = None
    description: str | None = None
    epilog: str | None = None
    aliases: list[str] = []
    for keyword in node.keywords:
        if keyword.arg not in _PARSER_KEYWORDS:
            lo.fail(node, "PS2003", f"argparse.add_parser keyword {keyword.arg} is not lowered")
        if keyword.arg == "aliases":
            if not isinstance(keyword.value, (ast.List, ast.Tuple)):
                lo.fail(node, "PS2003", "argparse.add_parser aliases is a list or tuple of str constants")
            for element in keyword.value.elts:
                alias = _text(element)
                if alias is None or not _is_subcommand_name(alias):
                    lo.fail(node, "PS2003", "argparse.add_parser aliases are str constants without dashes or spaces")
                aliases.append(alias)
            continue
        text = _text(keyword.value)
        if text is None:
            lo.fail(node, "PS2003", f"argparse.add_parser {keyword.arg} is a str constant")
        if keyword.arg == "help":
            help_text = text
        elif keyword.arg == "description":
            description = text
        else:
            epilog = text
    state = _state(lo)
    _install_classes(lo)
    key = (node.lineno, node.col_offset)
    parent = _receiver_group(lo, node)
    group = state.group_by_pos.get(key)
    if group is None:
        taken = {
            label
            for existing in state.groups
            if existing.parent == parent
            for label in (existing.name, *existing.aliases)
        }
        for label in (name, *aliases):
            if label in taken:
                lo.fail(node, "PS2003", f"argparse.add_parser name {label} is already registered")
        child = ArgGroup(name, help_text, parent)
        child.aliases = aliases
        child.description = description
        child.epilog = epilog
        state.groups.append(child)
        group = len(state.groups) - 1
        _bind_group(lo, node, group)
    expr = lo._abi_call(
        "argparse",
        "add_parser",
        [receiver, _const_text(name, "str", span), _const_text(" ".join(aliases), "str", span)],
        _class("ArgParser"),
        "ps_argparse_add_parser",
        span,
    )
    tset(expr, "identity", True)
    return expr


def _is_subcommand_name(name: str) -> bool:
    return bool(name) and not name.startswith("-") and not any(ch.isspace() or ch in "\x1e\x1f" for ch in name)


def _probe_nargs(code: str) -> Any:
    """The value argparse's `nargs=` takes for a spec's nargs code."""
    import argparse as _c_argparse

    if code == "R":
        return _c_argparse.REMAINDER
    return int(code) if code.isdigit() else code


def _replay(hp: Any, args: list[dict[str, Any]]) -> None:
    """Register `args` into the CPython parser `hp`, each option string at most once.

    Registration can run more than once for the same call (a call site is
    pinned before it lowers for real), so `args` may list one option several
    times; replaying it verbatim makes argparse raise
    `ArgumentError: conflicting option string` and crash the compile
    (#710). The probe is best-effort metadata: each option string and
    positional dest is replayed at most once, and a residual conflict
    skips the argument instead of failing the build.
    """
    import argparse as _c_argparse

    seen_strings: set[str] = set()
    for arg in args:
        names = tacc(arg, "flags") if not tacc(arg, "is_positional") else [tacc(arg, "dest")]
        if any(name in seen_strings for name in names):
            continue
        kwargs: dict[str, Any] = {}
        if tacc(arg, "help") is not None:
            tset(kwargs, "help", tacc(arg, "help"))
        if tacc(arg, "nargs"):
            tset(kwargs, "nargs", _probe_nargs(tacc(arg, "nargs")))
        if tacc(arg, "choices"):
            tset(kwargs, "choices", list(tacc(arg, "choices")))
        if tacc(arg, "nargs") == "?" and not tacc(arg, "is_positional"):
            tset(kwargs, "const", tacc(arg, "raw_const"))
        if tacc(arg, "is_positional"):
            probe_type = _probe_type(tacc(arg, "type_name"))
            if probe_type is not None:
                kwargs.update({"type": probe_type})
            if tacc(arg, "raw_default") is not None:
                tset(kwargs, "default", tacc(arg, "raw_default"))
            if tget(arg, "metavar"):
                tset(kwargs, "metavar", tacc(arg, "metavar"))
            try:
                hp.add_argument(tacc(arg, "dest"), **kwargs)
            except _c_argparse.ArgumentError:
                continue
        else:
            if tacc(arg, "action") in {"store_true", "store_false"}:
                tset(kwargs, "action", tacc(arg, "action"))
            elif tacc(arg, "action") == "store_const":
                tset(kwargs, "action", "store_const")
                tset(kwargs, "const", tacc(arg, "const"))
            else:
                probe_type = _probe_type(tacc(arg, "type_name"))
                if probe_type is not None:
                    kwargs.update({"type": probe_type})
            if tacc(arg, "dest") != _dest_from_flags(tacc(arg, "flags")):
                tset(kwargs, "dest", tacc(arg, "dest"))
            if tacc(arg, "required"):
                tset(kwargs, "required", True)
            if tacc(arg, "raw_default") is not None:
                tset(kwargs, "default", tacc(arg, "raw_default"))
            if tget(arg, "metavar"):
                tset(kwargs, "metavar", tacc(arg, "metavar"))
            try:
                hp.add_argument(*tacc(arg, "flags"), **kwargs)
            except _c_argparse.ArgumentError:
                continue
        seen_strings.update(names)


def _build_levels(state: ArgparseState, index: int, hp: Any, parsers: dict[int, Any]) -> None:
    """Replay one level's arguments and its subcommand tree into the CPython parser `hp`."""
    group = state.groups[index]
    if group.holder is None:
        _replay(hp, group.args)
        return
    # The subcommand action sits among the arguments where add_subparsers was
    # called: the usage line lists positionals in registration order.
    before = tacc(group.holder, "after")
    _replay(hp, group.args[:before])
    _add_holder(state, index, hp, parsers)
    _replay(hp, group.args[before:])


def _add_holder(state: ArgparseState, index: int, hp: Any, parsers: dict[int, Any]) -> None:
    group = state.groups[index]
    assert group.holder is not None
    holder_kwargs: dict[str, Any] = {}
    for key in ("dest", "title", "description", "metavar", "help"):
        if group.holder.get(key):
            tset(holder_kwargs, key, group.holder[key])
    if tacc(group.holder, "required"):
        tset(holder_kwargs, "required", True)
    holder = hp.add_subparsers(**holder_kwargs)
    children = [(i, child) for i, child in enumerate(state.groups) if child.parent == index]
    for i, child in children:
        child_kwargs: dict[str, Any] = {}
        if child.help is not None:
            tset(child_kwargs, "help", child.help)
        if child.aliases:
            tset(child_kwargs, "aliases", list(child.aliases))
        if child.description is not None:
            tset(child_kwargs, "description", child.description)
        if child.epilog is not None:
            tset(child_kwargs, "epilog", child.epilog)
        tset(parsers, i, holder.add_parser(child.name, **child_kwargs))
    for i, _child in children:
        _build_levels(state, i, parsers[i], parsers)


def _emit_levels(state: ArgparseState, index: int, path: str, parsers: dict[int, Any], pieces: list[str]) -> None:
    """Append `path prog help` for a level and its subcommands, after the whole tree registered."""
    pieces += [path, parsers[index].prog, parsers[index].format_help()]
    for i, child in enumerate(state.groups):
        if child.parent == index:
            _emit_levels(state, i, f"{path} {child.name}" if path else child.name, parsers, pieces)


def _parse_args(lo: Any, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
    """`parser.parse_args()`: the namespace with one field per option."""
    lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "parse_args expects 0 or 1 argument(s)")
    given: dict[str, Any] | None = None
    if node.args and not (isinstance(node.args[0], ast.Constant) and node.args[0].value is None):
        given = lo._expr(node.args[0])
        want = _t_list(_t_leaf("str"))
        given_type = _node_type(given)
        if not types_equal(given_type, want) and not (
            tget(given_type, "optional") and types_equal(tacc(given_type, "elem"), want)
        ):
            lo.fail(node, "PS2003", "parse_args takes a list of str or None")
    if tget(_node_type(receiver), "name") != "ArgParser":
        lo.fail(node, "PS2001", "parse_args needs an argparse parser")
    state = _state(lo)
    _install_classes(lo)
    tset(tacc(lo.classes, "Namespace"), "fields", list(state.fields))
    tset(tacc(lo.classes, "Namespace"), "own_fields", list(state.fields))
    kinds = [_const_int(kind, span) for kind in state.kinds]
    kinds_expr: dict[str, Any] = _list_lit(kinds, _t_leaf("int"), span)

    import argparse as _c_argparse

    prog_sentinel = "\x1fPROG\x1f"
    hp = _c_argparse.ArgumentParser(
        prog=state.prog or prog_sentinel,
        description=state.description or None,
        epilog=state.epilog or None,
        usage=state.usage or None,
    )
    # The help probe replays each parser level's registered arguments into a
    # fresh CPython parser to synthesize the help text the runtime prints
    # (and the usage line its error paths print). One blob carries every
    # level: `path RS prog RS help` triples joined by RS (0x1e), the top
    # parser first under the empty path and a nested level under its
    # space-joined subcommand path. The runtime finds a level by path and
    # prints its help or its usage and error prefix.
    parsers: dict[int, Any] = {0: hp}
    _build_levels(state, 0, hp, parsers)
    pieces: list[str] = []
    _emit_levels(state, 0, "", parsers, pieces)
    help_expr = _const_text("\x1e".join(pieces), "str", span)

    namespace = _class("Namespace")

    def parse(args: dict[str, Any] | None) -> dict[str, Any]:
        if args is None:
            return lo._abi_call(
                "argparse", "parse_args", [receiver, kinds_expr, help_expr], namespace, "ps_argparse_parse", span
            )
        return lo._abi_call(
            "argparse", "parse_args", [receiver, kinds_expr, help_expr, args], namespace, "ps_argparse_parse_list", span
        )

    if given is None or not tget(_node_type(given), "optional"):
        return parse(given)
    # parse_args(argv) with argv a `list[str] | None`: None reads the process arguments.
    if tget(given, "kind") != "name":
        holder = lo._temp("argv")
        given_type = _node_type(given)
        tset(lo.locals, holder, given_type)
        lo.prelude.append(_assign(holder, given, span))
        given = _name(holder, given_type, span)
    result = lo._temp("ns")
    tset(lo.locals, result, namespace)
    present = parse(_attr(given, "_val", tacc(_node_type(given), "elem"), span))
    absent = parse(None)
    lo.prelude.append(
        _if_stmt(
            _attr(given, "_tag", _t_leaf("bool"), span),
            [_assign(result, present, span)],
            [_assign(result, absent, span)],
            span,
        )
    )
    return _name(result, namespace, span)
