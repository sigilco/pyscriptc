"""Diagnostic code registry behind `pyscriptc explain`."""

from __future__ import annotations

from dataclasses import dataclass

from pyscriptc.tacc import tset


@dataclass(frozen=True)
class Trigger:
    """A message-keyed recipe inside an entry (issue #1863 v2).

    Fence codes span many constructs - PS2002 alone covers dozens - so one
    before/after pair per code is the wrong grain. `substring` matches the
    fence message; the agent loop piping the raw fence line into
    `explain --message` picks the exact recipe.
    """

    substring: str
    kind: str
    before: str
    after: str
    note: str = ""


@dataclass(frozen=True)
class Diagnostic:
    code: str
    title: str
    why: str
    fix: str
    # Recipe depth (issue #1863): `kind` classifies the rewrite the entry
    # carries - "respell" for a byte-exact rewrite of user code outside the
    # subset, "workaround" for a byte-exact alternative spelling around a
    # compiler gap, "blocked" when no recipe exists and the honest move is to
    # stop. `before`/`after` carry the validated rewrite pair.
    kind: str = ""
    before: str = ""
    after: str = ""
    triggers: tuple[Trigger, ...] = ()


_ENTRIES = (
    Diagnostic(
        "PS0001",
        "invalid input or IR",
        "The source or the generated IR failed a structural check before the backend could run.",
        "Fix the input path or syntax error named in the message.",
    ),
    Diagnostic(
        "PS0101",
        "IR type inconsistency",
        (
            "The IR mixes types the emitter cannot pair: operands of one "
            "operator disagree, a compare does not yield bool, a condition is not "
            "bool, or a returned value has another type than the function returns. "
            "Debug-mode verification reports this before the backend runs."
        ),
        "This is a compiler bug: reduce the source and report it with the debug dump.",
    ),
    Diagnostic(
        "PS0102",
        "IR name is not defined",
        (
            "A name the IR reads is not a parameter, local or env slot of its "
            "function, or a call names a function or class the module does not "
            "define. Debug-mode verification reports this before the backend runs."
        ),
        "This is a compiler bug: reduce the source and report it with the debug dump.",
    ),
    Diagnostic(
        "PS0103",
        "IR terminator missing",
        (
            "A statement follows a return or raise that ends its body, or a "
            "function with a value return type has a path that reaches the end "
            "without one. Debug-mode verification reports this before the backend runs."
        ),
        "This is a compiler bug: reduce the source and report it with the debug dump.",
    ),
    Diagnostic(
        "PS0104",
        "emitted LLVM did not verify",
        (
            "The LLVM module verifier rejected the emitted text (a missing "
            "terminator, an undefined value, a malformed instruction). Debug mode "
            "runs the verifier over the .ll it dumps."
        ),
        "This is a compiler bug: attach the --debug-dir dump when reporting it.",
    ),
    Diagnostic(
        "PS1001",
        "annotation missing or not supported",
        (
            "A parameter, return, or variable needs an annotation the subset can read, "
            "or an annotation form has no more specific code."
        ),
        (
            "Annotate the name with int, float, bool, str, bytes, list[T], dict[K, V], "
            "tuple[...], object, bare Any, or a class the compiler takes. File objects annotate as "
            "typing.TextIO; class instances as their class. Object and bare Any erase to the tagged "
            "dynamic value; Any inside a container stays an unresolved slot whose reads need proof."
        ),
        kind="respell",
        before="def process(stream, state):\n    ...",
        after="def process(stream: TextIO, state: State):\n    ...",
        triggers=(
            Trigger(
                "needs an annotation before use",
                "respell",
                'state = {"count": 0, "name": "abc", "active": True}\nstate["count"] = state["count"] + 1\n'
                'print(state["name"], state["count"])',
                "from dataclasses import dataclass\n\n@dataclass\nclass State:\n    count: int\n    name: str\n"
                '    active: bool\n\nstate = State(0, "abc", True)\nstate.count = state.count + 1\n'
                "print(state.name, state.count)",
                "Pick this when the dict is a fixed-shape record - the same keys on every path, heterogeneous "
                "value types - rather than a homogeneous table. A record cannot spell one dict[K, V] annotation "
                "because the values differ in type; the dataclass restructure is byte-exact and the field reads "
                "become typed. A homogeneous table annotates instead. Validated: the dataclass shape compiles "
                "and answers identically.",
            ),
        ),
    ),
    Diagnostic(
        "PS1003",
        "type mismatch",
        "An operation received a type the compiler does not accept for it.",
        "Convert the operand explicitly, for example int(flag) before math calls. "
        "For dict entries mixing int and float literals, unify the literals to one numeric type - "
        "1 and 1.0 multiply identically; when the int-ness matters (int division, %), convert at the use site instead.",
        kind="respell",
        before='table = {"Bytes": 1, "Kilobytes": 1 / 1024}',
        after='table = {"Bytes": 1.0, "Kilobytes": 1 / 1024}',
    ),
    Diagnostic(
        "PS1004",
        "function can fall off the end",
        "A function with a non-None return type has a path that reaches the end without a return.",
        "End every path with a return or a raise.",
    ),
    Diagnostic(
        "PS1102",
        "Optional annotation",
        "An optional of one type (`T | None`, `Optional[T]`) compiles, and so does an optional union "
        "over the supported scalar, list, dict and class arms. An optional union carrying a tuple, "
        "set, nested union or another unnarrowable arm has no representation.",
        "Use the supported scalar, list, dict and class arms, or split the function per arm.",
    ),
    Diagnostic(
        "PS1103",
        "generic alias annotation",
        (
            "A subscripted annotation such as Mapping[K, V], Sequence[T], Iterator[T], "
            "Callable[...], or type[T] is not a container the compiler takes."
        ),
        "Use list[T], dict[K, V], or tuple[...] in the signature.",
    ),
    Diagnostic(
        "PS1104",
        "dynamic or structural annotation",
        (
            "Protocol, TypeVar, Generic, Callable and ABC bases name structural "
            "shapes the IR has no slot for. object and Any compile as the tagged "
            "dynamic value. Typing names are annotation-only: they steer "
            "compilation, they are never runtime values."
        ),
        (
            "Annotate with the concrete type the function really takes, or carry "
            "the closed dynamic sum through Any/object."
        ),
    ),
    Diagnostic(
        "PS1107",
        "unresolved bare-container element",
        (
            "A bare list/dict/set element whose type the body never pins reads back "
            "as a value of no proven type. The IR cannot pick a slot or a load "
            "width for it. Assign, pass or annotate the element into a typed slot first."
        ),
        (
            "Annotate the read target with a concrete type, e.g. `x: int = d[k]`, "
            "or write dict[K, Any]/list[Any] for the tagged dynamic value."
        ),
    ),
    Diagnostic(
        "PS1105",
        "forward reference annotation",
        "A quoted annotation such as 'Node' is not resolved at compile time.",
        "Define the class before use and write the name unquoted.",
    ),
    Diagnostic(
        "PS1106",
        "annotation names a type the compiler does not take",
        "The annotation is a plain name that is not a builtin scalar, a compiled class, or a known alias.",
        "Import the concrete class, or replace the alias with the concrete type.",
    ),
    Diagnostic(
        "PS1201",
        "decorator",
        "Only a closed set of decorators compiles. Other decorators change behavior the compiler cannot see.",
        "Remove the decorator, or inline what it does.",
    ),
    Diagnostic(
        "PS1202",
        "parameter form",
        "An unannotated **kwargs parameter has no static value type for the runtime keyword mapping.",
        "Annotate it as `**kwargs: T`; the annotated form compiles as a `dict[str, T]`.",
    ),
    Diagnostic(
        "PS1203",
        "class header form",
        "Class keywords (metaclass=...) and multiple inheritance are not supported. "
        "A metaclass builds the class at run time and native code fixes the layout at compile time.",
        "Use a single base class the compiler takes and no class keywords. Write the class explicitly, "
        "or use PEP 695 generics instead of metaclass synthesis.",
    ),
    Diagnostic(
        "PS3098",
        "optional import fallback",
        (
            "An import-only `try`/`except ImportError` optional-dependency guard outside the closed "
            "import table compiles its `except` branch without probing the first module at runtime. "
            "CPython probes the environment for the first module, so the compiled program keeps the "
            "fallback binding even where that module is installed. The compile prints a note and succeeds."
        ),
        (
            "Import the module you intend directly. If the first module must be probed at runtime, run "
            "that import through embedded CPython with `--fallback=cpython`."
        ),
    ),
    Diagnostic(
        "PS3099",
        "decorator erased",
        (
            "A class decorator other than `@dataclass`, or a method/function decorator outside the closed set "
            "that does not synthesize behavior, compiles as erased: the definition lowers undecorated and the "
            "wrap never runs, where CPython applies the decorator to the object (or replaces the name). The "
            "compile prints a note and succeeds; the binary keeps the definition's own behavior. A decorator "
            "stack that carries a behavior-synthesizing member (`functools.lru_cache`, `cache`, `wraps`, "
            "`singledispatchmethod`) keeps its fence instead: the erase would drop the synthesis with it."
        ),
        (
            "Remove the decorator, or apply what it does explicitly after the definition. Under "
            "`--fallback=cpython` the decorated definition runs through embedded CPython with the decorator applied."
        ),
    ),
    Diagnostic(
        "PS1204",
        "class body statement",
        "A class body holds only annotated fields without values, method definitions, "
        "assignments whose value has a runtime form (a call, a container, a comprehension, "
        "a name bound at module scope), and assignments whose value folds to a constant.",
        "Move an assignment the compiler cannot compute into __init__, or declare the field with an annotation only.",
    ),
    Diagnostic(
        "PS1205",
        "except form",
        "`except E as name` and bare `except:` are not supported.",
        "Use a compiled exception class and drop the `as` binding.",
    ),
    Diagnostic(
        "PS1206",
        "with-as binding",
        "`with ... as name` compiles only for a closed set of context managers.",
        "Use a supported context manager without the binding, or open and close explicitly.",
    ),
    Diagnostic(
        "PS1207",
        "@specialize on a definition that is not generic",
        (
            "The `@specialize` marker of the `pyscriptc._annotations` shadow module asserts that the "
            "definition is monomorphized per call site, but this definition carries no TypeVar (a class "
            "declares no TypeVar parameter), so the compiler emits exactly one copy and there is nothing "
            "to specialize."
        ),
        (
            "Mark a generic definition (a `TypeVar` in its signature, or a `Generic[T]` class), or drop "
            "the marker. The marker never changes what the definition means; it only states the intent."
        ),
    ),
    Diagnostic(
        "PS2001",
        "stdlib name not supported",
        "The module imports, but this attribute is outside the surface the compiler takes. "
        "An attribute that reads runtime metadata (inspect.signature, __annotations__) is "
        "runtime reflection and routes the definition to embedded CPython.",
        "Use an attribute of the module the compiler takes. For reflection, use the typed idiom "
        "the message names, or compile with --fallback=cpython. "
        "Honestly blocked today: sys.stdin iteration and reads. "
        "Path.open, glob, with_suffix and with_name compile natively; print(..., file=sys.stderr) compiles - "
        "do not rewrite those.",
    ),
    Diagnostic(
        "PS2002",
        "construct not supported",
        "A statement, expression, import, or definition has no compiled form. Dynamic forms such "
        "as an annotation read at run time are runtime reflection and cannot be compiled natively.",
        "Rewrite it with the typed idiom the message names, or compile with --fallback=cpython. "
        "When the message reads `X is not a local or parameter`, do not edit the read site: find where X "
        "is assigned. If the assignment carries its own fence, fix that first - the read-site fences are "
        "symptoms and clear when the root clears. If the assignment compiles clean, X is bound in a form "
        "the subset cannot see (tuple unpacking, with...as, a for target) - rewrite it in the annotated simple form.",
        triggers=(
            Trigger(
                "func is not an arm of the dynamic value sum",
                "respell",
                'def add(a: int, b: int) -> int:\n    return a + b\n\ntable = {"add": add}\nfn = table["add"]\n'
                "print(fn(1, 2))",
                "def add(a: int, b: int) -> int:\n    return a + b\n\n"
                'def dispatch(op: str, a: int, b: int) -> int:\n    if op == "add":\n'
                '        return add(a, b)\n    return 0\n\nprint(dispatch("add", 1, 2))',
                "Function values cannot ride a dict in the subset - there is no value type for them. "
                "The byte-exact restructure is a dispatch function with one if-arm per key; the call sites "
                "trade table[key](args) for dispatch(key, args). Validated: the dispatch shape compiles and "
                "answers identically.",
            ),
        ),
    ),
    Diagnostic(
        "PS2003",
        "call arguments not supported",
        "A call has keyword arguments, or the wrong number of arguments, for the form the compiler takes.",
        "Pass positional arguments in the arity the compiler takes. "
        "input(prompt) compiles natively - the prompt writes with no newline and stdout flushes before the read. "
        "argparse usage= and metavar= compile natively, including metavar reaching the error messages. "
        "For the keyword shapes still fenced, a manual sys.argv loop compiles; keep the same "
        "usage and error strings and sys.exit codes for byte-exactness.",
        kind="workaround",
        before='parser.add_argument("--verbose", action="store_true")',
        after='verbose: bool = "--verbose" in sys.argv[1:]',
        triggers=(
            Trigger(
                "argparse.add_argument keyword",
                "workaround",
                'parser.add_argument("--level", choices=["a", "b"], required=True)\n'
                "args = parser.parse_args()\nprint(args.level)",
                'import sys\n\nlevel: str = ""\ni: int = 1\nwhile i < len(sys.argv):\n'
                '    arg: str = sys.argv[i]\n    if arg == "--level" and i + 1 < len(sys.argv):\n'
                "        level = sys.argv[i + 1]\n        i = i + 2\n    else:\n        i = i + 1\nprint(level)",
                "A manual sys.argv loop compiles today for the simple CLI shapes. Keep the same usage "
                "text, error strings and sys.exit codes for byte-exactness; the choices/required validation "
                "becomes explicit if-checks after the loop.",
            ),
        ),
    ),
    Diagnostic(
        "PS2004",
        "operator or operand not supported",
        "The operator is not supported for these operand types.",
        "Convert the operands to a supported pair of types.",
    ),
    Diagnostic(
        "PS2005",
        "string literal outside Latin-1",
        "Strings are byte sequences in the runtime, so only Latin-1 text compiles.",
        "Use Latin-1 text, or move the literal to bytes.",
    ),
    Diagnostic(
        "PS2006",
        "decorator expression is not a typed callable",
        (
            "A user decorator compiles as a direct call of a function value, so the "
            "decorator expression must be typed as a function that takes the "
            "decorated function and returns one. An expression such as "
            "`@click.command()` returns a class instance, an untyped value or an "
            "embedded-CPython value, which carries no parameter list to check the "
            "wrapped function against."
        ),
        (
            "Use a decorator typed as a function returning a function, or apply "
            "the wrapper explicitly in the function body. Under "
            "`--fallback=cpython` the decorated definition runs through embedded CPython."
        ),
    ),
    Diagnostic(
        "PS2007",
        "unit compiles on the island plane",
        (
            "The unit has no lowering fence of its own, but it rides the embedded-CPython "
            "island plane because the plane map demoted it - usually because a caller or the "
            "module top level it hangs off already islanded. Correct either way; native is faster."
        ),
        (
            "Read the fence notes above it in the compile report: compiling those units "
            "natively lifts this one with them. `--warn=-PS2007` silences exactly this family."
        ),
    ),
    Diagnostic(
        "PS2101",
        "queued stdlib module",
        "The module is planned but not compiled yet.",
        "Avoid the module, or wait for the queue entry to land.",
    ),
    Diagnostic(
        "PS3102",
        "invalid config",
        "A `pyscriptc.toml`, a `[tool.pyscriptc]` table, or PEP 723 script metadata failed schema validation.",
        "Fix the key named in the message; `pyscriptc explain` lists no other config diagnostics.",
    ),
    Diagnostic(
        "PS3001",
        "version mismatch",
        "The running interpreter is not the CPython version the subset targets.",
        "Run under the pinned CPython version; for the verify oracle that means `uv python install 3.14`.",
    ),
    Diagnostic(
        "PS4001",
        "FFI manifest unreadable",
        "The manifest passed to --ffi could not be read or is not valid TOML.",
        "Fix the file path or the TOML syntax named in the message.",
    ),
    Diagnostic(
        "PS4002",
        "FFI manifest header malformed",
        "The [manifest] section is missing, is not a table, or its module name is not a dotted identifier.",
        "Add [manifest] with a module, ps_abi and format key.",
    ),
    Diagnostic(
        "PS4003",
        "FFI manifest format unsupported",
        "The manifest's format pin is missing or names a schema version this compiler does not read.",
        "Rewrite the manifest against a supported format version.",
    ),
    Diagnostic(
        "PS4004",
        "FFI manifest ABI pin mismatch",
        "The manifest's ps_abi pin is missing or does not match the PS_ABI epoch this compiler stamps.",
        "Regenerate or update the manifest for the compiler's ps_abi epoch.",
    ),
    Diagnostic(
        "PS4005",
        "FFI manifest key malformed",
        "A manifest key is missing, has the wrong type, or is not part of the schema.",
        "Keep the manifest to the keys documented in .agents/docs/ffi/ffi-manifest.md.",
    ),
    Diagnostic(
        "PS4006",
        "FFI signature outside the subset",
        "A py signature or type in the manifest is outside the vocabulary the FFI lane marshals.",
        "Use the scalar and container types, or a declared handle, from .agents/docs/ffi/ffi-manifest.md.",
    ),
    Diagnostic(
        "PS4007",
        "FFI manifest duplicate name",
        "A name is declared twice in one manifest, or two manifests claim the same module.",
        "Give each handle, const, function and module a unique name.",
    ),
    Diagnostic(
        "PS4008",
        "FFI manifest dangling reference",
        "An ownership annotation or handle reference names something the manifest does not declare.",
        "Declare the handle, or fix the reference to a declared handle or parameter.",
    ),
    Diagnostic(
        "PS4009",
        "FFI manifest unit missing",
        "A [[source]] entry names a C file, archive or object that does not exist on disk.",
        "Point the manifest at the file that ships with the adapter, or fetch the vendored C first.",
    ),
    Diagnostic(
        "PS4010",
        "use of a consumed FFI handle",
        "A call whose manifest entry lists consumes took ownership of the handle, so the variable is "
        "dead: reading it would use a freed pointer.",
        "Do not use the handle after its consuming call. Open the resource again, or use what the "
        "consuming call returns.",
    ),
    Diagnostic(
        "PS4011",
        "FFI consume needs an owned variable",
        "The call consumes a handle, but the argument is not a handle variable this function owns (a "
        "literal, a call result, or a temporary), so the compiler cannot prove the value is dead "
        "afterwards.",
        "Bind the handle to a local variable first, then pass that variable to the consuming call.",
    ),
    Diagnostic(
        "PS4012",
        "wrong FFI handle type",
        "Two handle types are both opaque pointers at the ABI, so passing one for the other would be "
        "accepted by the link and corrupt memory.",
        "Pass the handle type the manifest signature names; open the resource with the right connect call if needed.",
    ),
    Diagnostic(
        "PS4013",
        "FFI handle has no consuming function",
        "The manifest declares a handle but no function consumes it, so a scope-exit free has no thunk "
        "to call and the handle would leak.",
        "Add a [[fn]] whose consumes names this handle (a close or finalize wrapper), or pass every "
        "handle to the consuming call explicitly.",
    ),
    Diagnostic(
        "PS4014",
        "FFI handle used as a value",
        "A manifest handle names a type, like a class name. The value is an opaque pointer that only "
        "crosses FFI calls.",
        "Annotate a variable with the handle type, or pass it to a manifest function; never use the "
        "handle name itself as a value.",
    ),
    Diagnostic(
        "PS4015",
        "FFI handle attribute access",
        "A handle is an opaque pointer at the ABI: it has no fields, and a read would be a wild "
        "access into foreign memory.",
        "Pass the handle to a manifest function instead of reading its fields; the adapter's thunk is "
        "where the C struct is touched.",
    ),
    Diagnostic(
        "PS4016",
        "FFI handle arithmetic",
        "Arithmetic on a handle is pointer arithmetic on a foreign object. The ABI passes handles as "
        "opaque tokens and never computes with them.",
        "Use the handle only as a token: pass it to manifest calls. Convert a C-side value to an int "
        "through a manifest function if you need a number.",
    ),
    Diagnostic(
        "PS4201",
        "dynamic attribute protocol refused",
        (
            "`__getattribute__` "
            "intercepts attribute access at run time. Attribute access is resolved "
            "statically to declared fields, so a hook that can intercept any name "
            "lookup has nothing to run in, and the hook would be silently "
            "dropped or silently bypassed. `__get__` and `__set__` compile on a "
            "class-body object and dispatch statically at the access site; "
            "`__setattr__` compiles only as a "
            "plain `(self, name: str, value: T) -> None` method and a "
            "`__getattr__` only as a plain `(self, name: str) -> T` one; any "
            "other spelling of either hook is refused."
        ),
        (
            "Use plain annotated fields and methods. `@property` getters compile; "
            "`__getattr__` compiles for unknown-name reads and `__setattr__` "
            "for writes in their one plain-method shape (issues #434, #436); "
            "unknown-name delegation otherwise becomes an explicit method call."
        ),
    ),
    Diagnostic(
        "PS4204",
        "__getattr__ return type does not cover the read site",
        (
            "An unknown-name read on a class with `__getattr__` compiles as a direct "
            "call of the hook with the attribute name as a compile-time constant. "
            "The hook's declared return type is what the read gets, so it must "
            "cover the read site's expected type exactly; a hook that returns "
            "`None`, `bool` or an optional cannot feed an arbitrary read."
        ),
        (
            "Narrow the hook's return annotation to one value type that "
            "every read site expects, or split the class: one `__getattr__` per "
            "return shape, or explicit methods instead of the hook."
        ),
    ),
    Diagnostic(
        "PS4202",
        "attribute deletion protocol refused",
        (
            "`__delattr__` intercepts `del obj.name`, which the compiled subset does "
            "not model: fields are fixed at compile time and never removed, so the hook "
            "would never run."
        ),
        "Use plain annotated fields. Model 'removed' with a sentinel value or a flag field.",
    ),
    Diagnostic(
        "PS4203",
        "finalizer refused",
        (
            "`__del__` is a finalizer: CPython calls it when the object is "
            "garbage-collected, and that timing is explicitly unspecified. The "
            "runtime has no GC to trigger it, so the method would be silently "
            "dropped and the cleanup would never run."
        ),
        "Use `with` and an explicit `close()` for resource lifetime.",
    ),
    Diagnostic(
        "PS4017",
        "backend capability binding invalid",
        (
            "The `[backend]` table is the pilot capability contract of a backend manifest. "
            "It must pin `abi = 0`; every other value names a contract this compiler does not implement."
        ),
        "Write the manifest against backend abi 0, or remove the backend table until the contract stabilizes.",
    ),
    Diagnostic(
        "PS4018",
        "custom backend requires an explicit trust pin",
        (
            "A `[backend]` manifest outside the curated adapter set must be pinned in the project config as "
            '`trusted-backends = ["<capability>=<manifest-sha256>"]`. The pin makes backend selection explicit, '
            "deterministic, and auditable; update it deliberately when the reviewed manifest changes."
        ),
        "Review the manifest and native inputs, then add the printed capability/hash pin to the project config.",
    ),
    Diagnostic(
        "PS4101",
        "no executable build on a mobile target",
        (
            "The target (an iOS device, the iOS simulator or Android) has no standalone "
            "executable: a mobile app links a static library, so a `--emit bin` build has "
            "nothing to run on the device."
        ),
        "Use `--emit lib --target <triple>` to produce libpyscriptc.a plus pyscriptc.h "
        "and module.modulemap, and call pyscriptc_init() from the app.",
    ),
    Diagnostic(
        "PS3002",
        "does not fit",
        "The emitted program exceeds a fixed limit of the backend.",
        "Reduce the offending size or count.",
    ),
    Diagnostic(
        "PS4303",
        "the engine's language level refuses this syntax",
        (
            "The island engine selected for this build implements an older "
            "language level than the compiler targets (PyPy 3.11 has no PEP 649 "
            "deferred annotations, no PEP 695 type parameter lists, no PEP 750 "
            "t-strings and no PEP 758 `except A, B:`), so the construct cannot "
            "run on that engine."
        ),
        (
            "Rewrite the construct in syntax the engine's level has, or build "
            "the program against the embedded CPython engine."
        ),
    ),
    Diagnostic(
        "PS4304",
        "the linked binary depends on the build host's libpython",
        (
            "The produced binary links the libpython of the interpreter that built it, by "
            "absolute path. It runs on the build machine and breaks on a target that has "
            "no such Python, and the build output says so now: the post-link audit reads "
            "the artifact's dynamic dependencies (otool -L, readelf -d) after the link."
        ),
        (
            "Rebuild with `--embed-python=bundle` to ship the pinned runtime next to the "
            "binary (relocatable), or pass `--allow-host-libpython` to accept the host link "
            "on purpose."
        ),
    ),
    Diagnostic(
        "PS4305",
        "emitted programs are not supported on a native Windows host yet",
        (
            "The emitted-program path links the compiler's C runtime, whose files need "
            "POSIX headers (`dlfcn.h`, `dirent.h`, `unistd.h`) that MinGW-w64 does not "
            "provide. The Windows tier is explain/coverage-only by decision (see "
            "packaging/TOOLCHAIN.md), so a native Windows build of a binary, object or "
            "assembly is refused before the C toolchain runs."
        ),
        (
            "Use `pyscriptc explain` or `pyscriptc coverage` to validate the workload, or "
            "cross-compile a Windows target from a macOS or Linux host with zig "
            "(`--target x86_64-windows-gnu --driver zig`)."
        ),
    ),
    Diagnostic(
        "PS4306",
        "delegate descriptor invalid",
        (
            "A foreign delegate target is a reviewed TOML contract: its schema pin, name, kind and command "
            "tables must validate before pyscriptc invokes a foreign toolchain. Unknown delegate names and "
            "malformed or unsigned command placeholders are refused here."
        ),
        "Use one of the built-in descriptors or fix the TOML contract the message names.",
    ),
    Diagnostic(
        "PS4307",
        "delegate toolchain failed",
        (
            "The selected foreign delegate could not compile or validate the handoff source: its tool is "
            "missing, cannot start, or returned a nonzero build status. pyscriptc does not silently fall "
            "back to its own compiler because that would hide which semantics the program ran under."
        ),
        "Install or fix the foreign toolchain named in the message, or remove --delegate.",
    ),
    Diagnostic(
        "PS4308",
        "delegate kernel marker invalid",
        (
            "`--kernel NAME[.loop]=DECORATOR` edits only the temporary handoff source. The target function "
            "must exist, a loop marker must find a for loop in that function, and binding-style delegates "
            "do not accept source kernel markers."
        ),
        "Spell the marker as NAME=DECORATOR or NAME.loop=DECORATOR against a function present in the source.",
    ),
    Diagnostic(
        "PS4309",
        "delegate handoff artifact invalid",
        (
            "The foreign handoff must not overwrite or masquerade as Python source, and a compile delegate "
            "must produce the artifact its descriptor declares. The `.py` collision check is deliberate: "
            "silently replacing the input module would corrupt later imports and reruns."
        ),
        "Choose a non-.py artifact path, or fix the delegate descriptor so its build writes the declared artifact.",
    ),
    Diagnostic(
        "PS4310",
        "foreign binding crosses the island boundary",
        (
            "A ctypes or foreign-language binding is a zero-island contract: the exported call and "
            "the module initialization must run without the embedded CPython plane. An island "
            "dependency there would make the host inherit interpreter lifecycle, ownership and GIL "
            "behavior it never asked for."
        ),
        (
            "Move the exported function and its transitive helpers to the native plane, or keep "
            "the island dependency outside the exported binding surface."
        ),
    ),
    Diagnostic(
        "PS3101",
        "dependency resolution failed",
        "`pyscriptc deps` could not read, resolve, download or verify a PyPI dependency "
        "(bad PEP 723 or pyproject metadata, sdist-only package, stale lock under --frozen, hash mismatch).",
        "Fix the metadata or lock as the message says; pyscriptc never builds sdists, so pick a version with a wheel.",
    ),
    Diagnostic(
        "PS3103",
        "ambiguous dependency sources",
        "A project holds two lock artifacts (uv.lock and pylock.toml), or loose manifests "
        "(`[project].dependencies`, requirements.in, requirements.txt) that declare different dependencies. "
        "pyscriptc does not guess which one is intended.",
        'Name the source with `dependency-source = "..."` in [tool.pyscriptc] or pyscriptc.toml, '
        "or remove the source you do not use.",
    ),
    Diagnostic(
        "PS3104",
        "stale dependency lock",
        "A dependency that `[project].dependencies` or a PEP 723 block declares is missing from the lock "
        "artifact that takes precedence over it.",
        "Update the lock (`uv lock`, or re-export pylock.toml), or select the manifest with `dependency-source`.",
    ),
    Diagnostic(
        "PS3105",
        "bundle target not described",
        (
            "Locked wheels for a bundle are selected against the bundle runtime, described by its "
            "runtime lock row. The row is missing or unsupported, or a dependency marker depends on "
            "something it does not declare (`platform_release`, `platform_version`)."
        ),
        (
            "Pick a platform the runtime lock describes, add the field the message names to its row, "
            "or lock a dependency set whose markers do not depend on the target's kernel release."
        ),
    ),
    Diagnostic(
        "PS3106",
        "no compatible locked wheel for the bundle target",
        (
            "A locked package that applies to the bundle target has no wheel the bundle runtime can "
            "load (interpreter, ABI, platform or OS floor), is locked from a non-wheel source, or the "
            "lock cannot be used for the target. An sdist is never built."
        ),
        "Lock a version that publishes a wheel for the target the message names.",
    ),
    Diagnostic(
        "PS3107",
        "locked wheel cannot be staged into the bundle",
        (
            "A wheel in the dependency manifest fails the bundle layout: its tag does not match the "
            "bundle target, or it carries a `.data` scheme outside `purelib`/`platlib` "
            "(headers, scripts, data or another installer-owned root) that the island site-packages "
            "has no answer for. The wheel is refused rather than staged in a wrong place."
        ),
        (
            "Pick a wheel variant the bundle target accepts, or exclude the package and provide the "
            "import another way (a host-provided or dead import covered by --bundle-exclude)."
        ),
    ),
)

DIAGNOSTICS: dict[str, Diagnostic] = {entry.code: entry for entry in _ENTRIES}


def explain(code: str) -> str | None:
    entry = DIAGNOSTICS.get(code.upper())
    if entry is None:
        return None
    text = f"{entry.code}: {entry.title}\n\nWhy: {entry.why}\n\nFix: {entry.fix}"
    if entry.before:
        label = {"respell": "Respell", "workaround": "Workaround", "blocked": "Blocked"}.get(entry.kind, "Rewrite")
        before = "\n".join("    " + line for line in entry.before.splitlines())
        after = "\n".join("    " + line for line in entry.after.splitlines())
        text += f"\n\n{label} - before:\n{before}\nAfter:\n{after}"
    return text


def explain_json(code: str) -> dict[str, object] | None:
    entry = DIAGNOSTICS.get(code.upper())
    if entry is None:
        return None
    return {
        "code": entry.code,
        "title": entry.title,
        "why": entry.why,
        "fix": entry.fix,
        "kind": entry.kind,
        "before": entry.before,
        "after": entry.after,
        "triggers": [
            {"substring": t.substring, "kind": t.kind, "before": t.before, "after": t.after, "note": t.note}
            for t in entry.triggers
        ],
    }


def match_trigger(entry: Diagnostic, message: str) -> Trigger | None:
    """The trigger whose substring the fence message carries, if any."""
    for trigger in entry.triggers:
        if trigger.substring in message:
            return trigger
    return None


def explain_message(code: str, message: str) -> dict[str, object] | None:
    """The entry overlaid with the recipe the fence message selects.

    The agent loop pipes the raw fence line in; the entry's base pair is
    the answer when no trigger matches. None when the code is unknown.
    """
    entry = DIAGNOSTICS.get(code.upper())
    if entry is None:
        return None
    out = explain_json(code)
    assert out is not None
    trigger = match_trigger(entry, message)
    if trigger is not None:
        tset(out, "kind", trigger.kind)
        tset(out, "before", trigger.before)
        tset(out, "after", trigger.after)
        tset(out, "note", trigger.note)
        tset(out, "matched_trigger", trigger.substring)
    return out


@dataclass(frozen=True)
class ExplainView:
    """The typed read of an explain payload for the text renderer - the cli
    module keeps raw string-keyed dict reads out of its body."""

    code: str
    title: str
    why: str
    fix: str
    kind: str
    before: str
    after: str
    note: str


def explain_view(entry: dict[str, object]) -> ExplainView:
    def _s(key: str) -> str:
        value = entry.get(key)
        return str(value) if value is not None else ""

    return ExplainView(
        code=_s("code"),
        title=_s("title"),
        why=_s("why"),
        fix=_s("fix"),
        kind=_s("kind"),
        before=_s("before"),
        after=_s("after"),
        note=_s("note"),
    )
