"""Typed extern manifest: parser and validator for the C library lane.

A manifest is a hand-written TOML file that binds a Python-visible module
surface to C ABI symbols. The schema and the design are `.agents/docs/ffi/ffi-manifest.md`.

This module is the F0 gate of the FFI epic: it parses a manifest, checks
every pin and every reference between sections, and reports failures with
stable diagnostic codes. It does not lower anything and it does not emit
code. The lowering and the linker consume the dataclasses below once the V2
track lands.

Layout of a manifest:

    [manifest]
    module = "pyscriptc_sqlite"
    ps_abi = 1
    format = 1

    [[source]]
    path = "vendor/sqlite3.c"

    [[handle]]
    name = "Connection"
    c_type = "sqlite3 *"
    frees = "sqlite3_close_v2"

    [[const]]
    name = "OK"
    type = "int"
    value = 0

    [[fn]]
    name = "connect"
    py = "(path: str) -> Connection"
    c_symbol = "sqlite3_open_v2"
    abi = "ps_ffi_sqlite_connect"

The parser is deliberately strict. A manifest is a contract reviewed like a
C header, so an unknown key, a missing pin, a dangling handle reference or
an unsupported type is an error with a code, never a warning. The compiler
refuses a manifest before lowering starts, the same fail-closed posture the
`ps_abi` pin requires (`.agents/docs/ffi/abi-strategy.md`).

Diagnostic codes, all in the `PS4xxx` block that belongs to the FFI lane:

| code | meaning |
|---|---|
| `PS4001` | the manifest file could not be read or is not valid TOML |
| `PS4002` | the `[manifest]` header is missing or malformed |
| `PS4003` | the `format` pin is unknown or unsupported |
| `PS4004` | the `ps_abi` pin is missing or does not match the compiler |
| `PS4005` | a manifest key is unknown, malformed or has the wrong type |
| `PS4006` | a signature or type in the manifest is outside the lowered vocabulary |
| `PS4007` | a name is declared twice, or two manifests claim the same module |
| `PS4008` | a reference names a symbol, handle or constant that does not exist |
| `PS4009` | a declared source or object path does not exist on disk |
"""

from __future__ import annotations

import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pyscriptc.ffitypes import FfiManifestError, _split_optional, _split_params
from pyscriptc.ffitypes import handle_type as handle_type
from pyscriptc.ffitypes import is_handle_type as is_handle_type
from pyscriptc.ffitypes import type_ir as type_ir
from pyscriptc.tacc import tacc, tget, thas, tset

# The manifest schema version this compiler understands. A manifest with a
# different `format` is refused, never guessed at: the schema is append-only
# inside an epoch (`.agents/docs/ffi/ffi-manifest.md` section 6).
SUPPORTED_FORMATS = frozenset({1})

# The `PS_ABI` epoch this compiler stamps. A manifest pins the epoch it was
# written against and the compiler refuses a mismatch before lowering
# (`.agents/docs/ffi/abi-strategy.md`, "Single PS_ABI integer").
CURRENT_PS_ABI: int = 1

# The scalar types that map onto a machine value with no runtime object.
SCALAR_TYPES = frozenset({"int", "float", "bool", "str", "bytes"})

# Container types the subset lowers. `list` and `dict` cross the boundary as
# a `ptr` to the runtime layout, so a manifest may name them only when the
# adapter's thunk builds the value itself.
CONTAINER_TYPES = frozenset({"list", "dict"})

# The type names a manifest may use in a `py` signature. Everything else is
# refused: the vocabulary is the lowered subset's, so the emitter never has
# to inspect a value at runtime. `object` is the tagged dynamic value
# (issue #1343): the C side marshals int/float/str/None arms through the
# `PsDyn` cell the JSON codec and the `Any` floor already use, so a
# parameter or a returned cell can hold one arm of that sum.
ALLOWED_TYPE_NAMES = frozenset({"int", "float", "bool", "str", "bytes", "list", "dict", "object"})

# The C types a `[[const]]` may hold.
CONST_TYPES = frozenset({"int", "float", "str"})

# The keys each section accepts. Anything else is `PS4005`.
_MANIFEST_KEYS = frozenset(
    {
        "module",
        "aliases",
        "ps_abi",
        "format",
        "libs",
        "lib_dirs",
        "include_dirs",
        "frameworks",
        "framework_dirs",
        "msvc_libs",
    }
)
_SOURCE_KEYS = frozenset({"path", "objects", "depends"})
_HANDLE_KEYS = frozenset({"name", "c_type", "frees"})
_CONST_KEYS = frozenset({"name", "type", "value"})
_FN_KEYS = frozenset({"name", "py", "c_symbol", "abi", "borrows", "consumes", "probe"})
# A method on a handle (issue #1343): the same row as a `[[fn]]` plus the
# handle the method hangs off. The receiver rides the ABI as argument 0,
# so the `py` signature spells the declared arguments only.
_METHOD_KEYS = frozenset(
    {"name", "handle", "py", "c_symbol", "abi", "borrows", "consumes", "consumes_receiver", "probe"}
)
# An attribute of a handle (issue #1343): the value is a getter thunk's
# return, so the row names the handle, the attribute's type and the abi.
_ATTR_KEYS = frozenset({"name", "handle", "type", "abi", "probe"})
_BACKEND_KEYS = frozenset({"name", "capability", "version", "abi"})
_LINK_TARGET_KEYS = frozenset({"libs", "lib_dirs", "frameworks", "framework_dirs", "msvc_libs"})
# A Python identifier, the only name shape the manifest accepts.
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# A dotted module name, `pyscriptc_sqlite` or `pkg.mod`.
_MODULE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")

# A C identifier, the shape of a symbol or a thunk name.
_C_SYMBOL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# A system library soname: the `z` of `-lz`. Dashes, pluses and underscores
# are allowed (`stdc++`, `foo-1`); a dot is not (`libz.so` means the author
# wrote the file name where `-l` wants the bare name).
_LIB_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_+-]*$")

# A target selector: an OS family (`macos`, `ios`, `linux`, `android`,
# `windows` or `wasm`) or an exact zig-style triple. Dots are part of exact
# triples such as `aarch64-linux-gnu.2.39`.
_TARGET_SELECTOR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_+.-]*$")


def _target_family(target: str | None) -> str:
    """The OS-family selector for a compile target, or the host when unspecified."""
    if target is None:
        if sys.platform == "darwin":
            return "macos"
        if sys.platform == "linux":
            return "linux"
        if sys.platform in {"win32", "cygwin"}:
            return "windows"
        return ""
    lowered = target.lower()
    if lowered.startswith("wasm") or "wasi" in lowered:
        return "wasm"
    if "apple-ios" in lowered or "-ios" in lowered:
        return "ios"
    if "android" in lowered:
        return "android"
    if "macos" in lowered or "apple-darwin" in lowered:
        return "macos"
    if "linux" in lowered:
        return "linux"
    if "windows" in lowered or "mingw" in lowered:
        return "windows"
    return ""


# A C type spelling for a handle, `sqlite3 *` or `struct foo *`.
_C_TYPE = re.compile(r"^[A-Za-z_][A-Za-z0-9_ ]*\*$|^[A-Za-z_][A-Za-z0-9_]*$")

# A typed container annotation, `list[str]` or `dict[str, str]`. The inner
# types are validated separately; a dict inside a list (`list[dict[K, V]]`,
# the sqlite row shape) is the one nesting the lane allows (issue #236).
_CONTAINER = re.compile(r"^(list|dict)\[(.+)\]$")

# A `py` signature: `(a: int, b: str) -> int`. Optional `->` return is
# allowed and means `None`.
_SIGNATURE = re.compile(r"^\((?P<params>[^()]*)\)\s*(?:->\s*(?P<ret>[^()]+))?$")

# A parameter inside a signature: `name: type`, with an optional default.
# Numbered groups: `Match.group("name")` does not lower (the group order is
# fixed by the pattern above). The type body stops at a top-level `,` or `=`
# only: a comma inside `dict[str, object]` or a `=` inside brackets is part
# of the type, so the scan walks the bracket depth instead of a character
# class (issue #1343's `dict[str, object]` row shape needs the depth walk).
_PARAM = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.+)$")


@dataclass(frozen=True)
class ManifestSource:
    """A C unit or archive that the link line gains.

    `path` names one C source the target cc compiles; `objects` names
    prebuilt archives or objects that go straight on the link line. The two
    are mutually exclusive (the validator refuses both or neither).
    """

    path: str
    objects: tuple[str, ...]
    depends: tuple[str, ...] = ()

    def resolved(self, base: Path) -> list[Path]:
        """The paths of this source, resolved relative to the manifest file."""
        if self.path:
            return [base / self.path]
        return [base / obj for obj in self.objects]

    @property
    def is_compile_unit(self) -> bool:
        """True when the target cc compiles this unit; False for prebuilt objects."""
        return bool(self.path)


@dataclass(frozen=True)
class ManifestHandle:
    """An opaque pointer that crosses the boundary as a token."""

    name: str
    c_type: str
    frees: str = ""


@dataclass(frozen=True)
class ManifestMethod:
    """A method on a handle (issue #1343).

    The receiver is the handle the method hangs off; it rides the ABI as
    argument 0, so the `py` signature spells the declared arguments only.
    The ownership annotations name the declared parameters, exactly as a
    `[[fn]]`'s do.
    """

    name: str
    handle: str
    py: str
    c_symbol: str
    abi: str
    params: tuple[ManifestParam, ...]
    returns: str
    borrows: tuple[HandleRef, ...]
    consumes: tuple[HandleRef, ...]
    handle_names: set[str]
    consumes_receiver: bool = False
    probe: str = ""

    @property
    def arity(self) -> int:
        return len(self.params)

    @property
    def required_arity(self) -> int:
        return sum(1 for param in self.params if param.required)

    def borrowed_params(self) -> set[str]:
        """The parameter names this call borrows: the handle stays alive."""
        return {ref.param for ref in self.borrows}

    def consumed_params(self) -> set[str]:
        """The parameter names this call consumes: the handle dies here."""
        return {ref.param for ref in self.consumes}

    def returns_handle(self) -> str | None:
        """The handle type this method returns, if the return is a handle."""
        return self.returns if self.returns in self.handle_names else None

    def handles_consumption(self, handle: str) -> bool:
        """Whether consuming the receiving handle rides this method.

        The receiver is not a declared parameter, so the ownership
        annotations cannot name it. The `consumes_receiver` row key says
        the receiver dies at this method (issue #1343 spells it `close`),
        and the handle's `frees` symbol is what the free thunk calls.
        """
        return self.consumes_receiver and self.handle == handle


@dataclass(frozen=True)
class ManifestAttr:
    """A read-only attribute of a handle (issue #1343).

    The read is one getter thunk call whose only argument is the receiver:
    `abi(receiver) -> type`. The type is a manifest type name, so it may
    spell a container or another handle as well as a scalar.
    """

    name: str
    handle: str
    type: str
    abi: str
    probe: str = ""


@dataclass(frozen=True)
class ManifestConst:
    """A compile-time constant exposed on the module."""

    name: str
    type: str
    value: int | float | str


@dataclass(frozen=True)
class ManifestParam:
    """One parameter of a `py` signature."""

    name: str
    type: str
    default: str | None = None

    @property
    def required(self) -> bool:
        return self.default is None


@dataclass(frozen=True)
class HandleRef:
    """One ownership annotation: a parameter that carries a handle.

    `param` is the argument name in the `py` signature, `handle` is the
    handle type it carries. Ownership is per-argument, not per-call, so two
    parameters of the same handle type are distinct references.
    """

    param: str
    handle: str


@dataclass(frozen=True)
class ManifestFunction:
    """A Python-visible function bound to a C ABI thunk."""

    name: str
    py: str
    c_symbol: str
    abi: str
    params: tuple[ManifestParam, ...]
    returns: str
    borrows: tuple[HandleRef, ...]
    consumes: tuple[HandleRef, ...]
    handle_names: set[str]
    probe: str = ""

    @property
    def arity(self) -> int:
        return len(self.params)

    @property
    def required_arity(self) -> int:
        return sum(1 for param in self.params if param.required)

    def borrowed_params(self) -> set[str]:
        """The parameter names this call borrows: the handle stays alive."""
        return {ref.param for ref in self.borrows}

    def consumed_params(self) -> set[str]:
        """The parameter names this call consumes: the handle dies here."""
        return {ref.param for ref in self.consumes}

    def returns_handle(self) -> str | None:
        """The handle type this function returns, if the return is a handle.

        A returned handle transfers ownership to the caller: the callee does
        not free it, the caller does.
        """
        return self.returns if self.returns in self.handle_names else None

    def param_handle(self, param: str) -> str | None:
        """The handle type a parameter carries, if it carries one."""
        for declared in self.params:
            if declared.name == param:
                return declared.type if declared.type in self.handle_names else None
        return None


@dataclass(frozen=True)
class BackendBinding:
    """The unstable backend-capability identity of one manifest.

    This is the pilot contract, not a public plugin ABI: `abi` is 0 and the
    compiler is free to change the schema until the sqlite, curl and crypto
    lanes prove it.
    """

    name: str
    capability: str
    version: str
    abi: int


@dataclass(frozen=True)
class TargetLink:
    """The link inputs selected by one `[link.<target>]` table.

    `libs` is tri-state: `None` leaves the library list untouched, while a
    tuple (including the empty tuple) replaces the default library list for
    the selected target. The other vectors are additive.
    """

    selector: str
    libs: tuple[str, ...] | None
    lib_dirs: tuple[str, ...]
    frameworks: tuple[str, ...]
    framework_dirs: tuple[str, ...]
    msvc_libs: tuple[str, ...]


@dataclass(frozen=True)
class FfiManifest:
    """A validated manifest: the module surface plus the link inputs.

    `libs` and `lib_dirs` are the per-manifest system-library flags: each
    `libs` entry becomes one `-l` argument and each `lib_dirs` entry one
    `-L` argument, emitted only when the manifest declares them (a manifest
    that vendors its C adds nothing to the default `-lm` tail). macOS
    frameworks use the same bare-name contract: `framework_dirs` becomes
    `-F` search paths and each `frameworks` entry becomes one
    `-framework <name>` pair. `msvc_libs` entries are the MSVC spelling:
    each bare name becomes one `<name>.lib` link input. `[link.<target>]`
    tables select the same vectors for an OS family or an exact target
    triple; a selected `libs` row replaces the default library list, while
    search directories, frameworks and MSVC inputs are additive.
    """

    module: str
    ps_abi: int
    format: int
    path: Path
    sources: tuple[ManifestSource, ...]
    handles: tuple[ManifestHandle, ...]
    consts: tuple[ManifestConst, ...]
    functions: tuple[ManifestFunction, ...]
    handle_names: set[str]
    libs: tuple[str, ...]
    lib_dirs: tuple[str, ...]
    include_dirs: tuple[str, ...] = ()
    frameworks: tuple[str, ...] = ()
    framework_dirs: tuple[str, ...] = ()
    msvc_libs: tuple[str, ...] = ()
    target_links: tuple[TargetLink, ...] = ()
    methods: tuple[ManifestMethod, ...] = ()
    attrs: tuple[ManifestAttr, ...] = ()
    aliases: tuple[str, ...] = ()
    backend: BackendBinding | None = None

    def claims(self, module: str) -> bool:
        """Whether this manifest answers to the import name `module`.

        The claimed name and the declared aliases both bind the same
        surface (issue #1343): the sqlite3 manifest claims `sqlite3` and
        keeps `pyscriptc_sqlite` as an alias, so a v1 program compiles
        unchanged.
        """
        return module == self.module or module in self.aliases

    def function(self, name: str) -> ManifestFunction | None:
        """The function bound to a Python-visible name, if any."""
        for fn in self.functions:
            if fn.name == name:
                return fn
        return None

    def attrs_of(self, handle: str) -> dict[str, ManifestAttr]:
        """The attribute table of one handle, keyed by the attribute name."""
        table: dict[str, ManifestAttr] = {}
        for attr in self.attrs:
            if attr.handle == handle:
                table[attr.name] = attr
        return table

    def methods_of(self, handle: str) -> dict[str, ManifestMethod]:
        """The method table of one handle, keyed by the method name.

        Two handles may carry methods of the same name (a Connection and a
        Cursor both spell `execute`), so the table is per handle, and a
        name declared twice on one handle is a manifest error.
        """
        table: dict[str, ManifestMethod] = {}
        for method in self.methods:
            if method.handle == handle:
                table[method.name] = method
        return table

    def handle(self, name: str) -> ManifestHandle | None:
        """The handle bound to a Python-visible name, if any."""
        for handle in self.handles:
            if handle.name == name:
                return handle
        return None

    def frees_symbol(self, handle: str) -> str:
        """The C symbol that releases a handle, or the empty string."""
        found = self.handle(handle)
        return found.frees if found is not None else ""

    def const(self, name: str) -> ManifestConst | None:
        """The constant bound to a Python-visible name, if any."""
        for const in self.consts:
            if const.name == name:
                return const
        return None

    def unit_paths(self) -> list[Path]:
        """Every C unit and archive the manifest adds to the link line.

        Flat and order-preserving. The linker itself wants the two lists
        apart, so it calls `compile_units()` and `link_units()` instead.
        """
        base = self.path.parent
        units: list[Path] = []
        for source in self.sources:
            resolved_units = source.resolved(base)
            for unit_index in range(len(resolved_units)):
                units.append(resolved_units[unit_index])
        return units

    def compile_units(self) -> list[Path]:
        """The C sources the target cc compiles, resolved against the manifest file."""
        base = self.path.parent
        units: list[Path] = []
        for source in self.sources:
            if source.is_compile_unit:
                resolved_units = source.resolved(base)
                for unit_index in range(len(resolved_units)):
                    units.append(resolved_units[unit_index])
        return units

    def link_units(self) -> list[Path]:
        """The prebuilt archives and objects that go straight on the link line."""
        base = self.path.parent
        units: list[Path] = []
        for source in self.sources:
            if not source.is_compile_unit:
                resolved_units = source.resolved(base)
                for unit_index in range(len(resolved_units)):
                    units.append(resolved_units[unit_index])
        return units

    def _matching_target_links(self, target: str | None) -> list[TargetLink]:
        """The target link rows that select `target`, family rows before exact rows."""
        family: str = _target_family(target)
        selected: list[TargetLink] = []
        exact: list[TargetLink] = []
        for row in self.target_links:
            if row.selector == family:
                selected.append(row)
            elif target is not None and row.selector == target:
                exact.append(row)
        for row in exact:
            selected.append(row)
        return selected

    def selected_link_inputs(
        self, target: str | None = None
    ) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
        """The effective link vectors for `target`, after target-row selection.

        The tuple order is libs, library search directories, frameworks,
        framework search directories and MSVC libraries. Omitting `target`
        means the host target, matching the compile driver's own default.
        """
        libs: list[str] = list(self.libs)
        lib_dirs: list[str] = list(self.lib_dirs)
        frameworks: list[str] = list(self.frameworks)
        framework_dirs: list[str] = list(self.framework_dirs)
        msvc_libs: list[str] = list(self.msvc_libs)
        for row in self._matching_target_links(target):
            if row.libs is not None:
                libs = list(row.libs)
            lib_dirs.extend(row.lib_dirs)
            frameworks.extend(row.frameworks)
            framework_dirs.extend(row.framework_dirs)
            msvc_libs.extend(row.msvc_libs)
        return libs, lib_dirs, frameworks, framework_dirs, msvc_libs

    def link_flags(self, target: str | None = None) -> list[str]:
        """The `-L` and `-l` arguments this manifest adds, in that order.

        A manifest that vendors its C contributes nothing here, so the link
        line of a manifest-free build stays exactly the shape it had before
        the FFI gate.
        """
        libs, lib_dirs, frameworks, framework_dirs, msvc_libs = self.selected_link_inputs(target)
        flags: list[str] = []
        for directory in lib_dirs:
            flags.append(f"-L{directory}")
        for library in libs:
            flags.append(f"-l{library}")
        base = self.path.parent
        for directory in framework_dirs:
            search = Path(directory)
            if not search.is_absolute():
                search = base / search
            flags.append(f"-F{search}")
        for framework in frameworks:
            flags.extend(["-framework", framework])
        for library in msvc_libs:
            flags.append(f"{library}.lib")
        return flags

    def include_dir_list(self) -> list[Path]:
        """The extra include directories this manifest's units compile against.

        The manifest's own directory is always on the include path (the
        vendored headers live next to the manifest). A manifest that ships
        a header tree in a subdirectory (the nanoarrow bundle's
        `vendor/` and the flatcc headers under it) names that directory in
        `include_dirs`; the entries are relative to the manifest file.
        """
        base = self.path.parent
        directories = [base]
        for entry in self.include_dirs:
            directories.append(base / entry)
        return directories


def parse_manifest_text(text: str, *, path: Path | None = None, ps_abi: int = CURRENT_PS_ABI) -> FfiManifest:
    """Parse and validate a manifest from TOML text.

    `ps_abi` is the epoch the running compiler stamps; a manifest pinning a
    different epoch is refused.
    """
    data: dict[str, Any] = {}
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise FfiManifestError("PS4001", f"the manifest is not valid TOML: {exc}", path, "") from exc
    return _build(data, path=path, ps_abi=ps_abi)


def load_manifest(path: Path | str, *, ps_abi: int = CURRENT_PS_ABI) -> FfiManifest:
    """Read, parse and validate a manifest file."""
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise FfiManifestError(
            "PS4001", f"the manifest could not be read: {exc.strerror or exc}", file_path, ""
        ) from exc
    except UnicodeDecodeError as exc:
        raise FfiManifestError("PS4001", "the manifest is not valid UTF-8 text", file_path, "") from exc
    return parse_manifest_text(text, path=file_path, ps_abi=ps_abi)


def load_manifests(paths: list[Path | str], *, ps_abi: int = CURRENT_PS_ABI) -> list[FfiManifest]:
    """Load several manifests and refuse two that claim the same module."""
    manifests = [load_manifest(path, ps_abi=ps_abi) for path in paths]
    claimed: dict[str, Path] = {}
    for manifest in manifests:
        for name in [manifest.module, *manifest.aliases]:
            owner = claimed.get(name)
            if owner is not None:
                raise FfiManifestError(
                    "PS4007",
                    f"the module {name} is already claimed by {owner}",
                    manifest.path,
                    "",
                )
            tset(claimed, name, manifest.path)
    capabilities: dict[str, Path] = {}
    for manifest in manifests:
        backend = manifest.backend
        if backend is None:
            continue
        owner = capabilities.get(backend.capability)
        if owner is not None:
            raise FfiManifestError(
                "PS4007",
                f"the backend capability {backend.capability} is already claimed by {owner}",
                manifest.path,
                "",
            )
        capabilities[backend.capability] = manifest.path
    return manifests


def _build(data: dict[str, Any], *, path: Path | None, ps_abi: int) -> FfiManifest:
    where = "[manifest]"
    if not thas(data, "manifest"):
        raise FfiManifestError("PS4002", "the manifest has no [manifest] section", path, "")
    header_val: dict[str, Any] = {}
    manifest_table: dict[str, Any] = tacc(data, "manifest")
    if isinstance(manifest_table, dict):
        header_val = manifest_table
    else:
        raise FfiManifestError("PS4002", "[manifest] is not a table", path, where)
    header = header_val
    module = _require_str(header, "module", path=path, where=where)
    if not _MODULE.match(module):
        raise FfiManifestError("PS4002", f"the module name {module!r} is not a dotted identifier", path, where)

    fmt = _require_pin_int(header, "format", code="PS4003", path=path, where=where)
    if fmt not in SUPPORTED_FORMATS:
        raise FfiManifestError(
            "PS4003",
            f"the manifest format {fmt} is not supported; this compiler reads format {sorted(SUPPORTED_FORMATS)}",
            path,
            where,
        )

    pinned = _require_pin_int(header, "ps_abi", code="PS4004", path=path, where=where)
    if pinned != ps_abi:
        raise FfiManifestError(
            "PS4004",
            f"the manifest pins ps_abi {pinned} but this compiler targets ps_abi {ps_abi}",
            path,
            where,
        )

    _reject_unknown_keys(header, _MANIFEST_KEYS, path=path, where=where)
    libs = _optional_str_list(header, "libs", path=path, where=where)
    lib_dirs = _optional_str_list(header, "lib_dirs", path=path, where=where)
    include_dirs = _optional_str_list(header, "include_dirs", path=path, where=where)
    frameworks = _optional_str_list(header, "frameworks", path=path, where=where)
    framework_dirs = _optional_str_list(header, "framework_dirs", path=path, where=where)
    msvc_libs = _optional_str_list(header, "msvc_libs", path=path, where=where)
    aliases = _optional_str_list(header, "aliases", path=path, where=where)
    for alias in aliases:
        if not _IDENT.match(alias) and not thas(alias, "."):
            raise FfiManifestError(
                "PS4005",
                f"the alias {alias!r} is not a module name",
                path,
                where,
            )
        if alias == module:
            raise FfiManifestError(
                "PS4007",
                f"the alias {alias!r} repeats the claimed module name",
                path,
                where,
            )
    for library in libs:
        _check_link_name(library, key="libs", path=path, where=where)
    for directory in lib_dirs:
        _check_lib_dir(directory, path=path, where=where)
    for directory in include_dirs:
        _check_lib_dir(directory, key="include_dirs", path=path, where=where)
    for framework in frameworks:
        _check_link_name(framework, key="frameworks", path=path, where=where)
    for directory in framework_dirs:
        _check_lib_dir(directory, key="framework_dirs", path=path, where=where)
    for library in msvc_libs:
        _check_link_name(library, key="msvc_libs", path=path, where=where)

    sources = _build_sources(data, path=path)
    handles = _build_handles(data, path=path)
    consts = _build_consts(data, path=path)
    handle_names = {handle.name for handle in handles}
    functions = _build_functions(
        data,
        path=path,
        handle_names=handle_names,
        handle_frees={handle.name: handle.frees for handle in handles},
    )
    methods = _build_methods(
        data,
        path=path,
        handle_names=handle_names,
        handle_frees={handle.name: handle.frees for handle in handles},
    )
    attrs = _build_attrs(data, path=path, handle_names=handle_names)
    _reject_name_collisions(handles, consts, functions, path=path)
    backend = _build_backend(data, path=path)
    target_links = _build_target_links(data, path=path)

    return FfiManifest(
        module,
        pinned,
        fmt,
        path if path is not None else Path("<memory>"),
        sources,
        handles,
        consts,
        functions,
        handle_names,
        libs,
        lib_dirs,
        include_dirs,
        tuple(frameworks),
        tuple(framework_dirs),
        tuple(msvc_libs),
        target_links,
        methods,
        attrs,
        tuple(aliases),
        backend=backend,
    )


def backend_index(manifests: list[FfiManifest] | tuple[FfiManifest, ...]) -> dict[str, FfiManifest]:
    """The deterministic capability-to-manifest table of a compile."""
    return {manifest.backend.capability: manifest for manifest in manifests if manifest.backend is not None}


def resolve_backend(manifests: list[FfiManifest] | tuple[FfiManifest, ...], capability: str) -> FfiManifest | None:
    """The unique manifest implementing `capability`, or None when absent."""
    return backend_index(manifests).get(capability)


def _build_backend(data: dict[str, Any], *, path: Path | None) -> BackendBinding | None:
    """Validate the optional pilot `[backend]` table."""
    if not thas(data, "backend"):
        return None
    where = "[backend]"
    table_val: dict[str, Any] = {}
    raw: Any = tacc(data, "backend")
    if isinstance(raw, dict):
        table_val = raw
    else:
        raise FfiManifestError("PS4005", "[backend] is not a table", path, where)
    table = table_val
    _reject_unknown_keys(table, _BACKEND_KEYS, path=path, where=where)
    name = _require_str(table, "name", path=path, where=where)
    capability = _require_str(table, "capability", path=path, where=where)
    version = _require_str(table, "version", path=path, where=where)
    if not re.match(r"^[a-z][a-z0-9_.-]*$", name):
        raise FfiManifestError(
            "PS4005", f"the backend name {name!r} is not a lowercase capability identifier", path, where
        )
    if not re.match(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$", capability):
        raise FfiManifestError(
            "PS4005", f"the backend capability {capability!r} is not a dotted lowercase identifier", path, where
        )
    abi_val = _require_pin_int(table, "abi", code="PS4017", path=path, where=where)
    if abi_val != 0:
        raise FfiManifestError(
            "PS4017",
            f"the backend abi {abi_val} is not supported; the pilot contract is abi 0",
            path,
            where,
        )
    return BackendBinding(name=name, capability=capability, version=version, abi=abi_val)


def _check_link_name(library: str, *, key: str, path: Path | None, where: str) -> None:
    """A library or framework entry is the bare name, never a flag or file name."""
    if not _LIB_NAME.match(library):
        raise FfiManifestError(
            "PS4005",
            f"the {key} entry {library!r} is not a bare {'framework' if key == 'frameworks' else 'library'} name",
            path,
            where,
        )


def _check_lib_dir(directory: str, *, key: str = "lib_dirs", path: Path | None, where: str) -> None:
    """A library, include or framework search directory is a bare path, not a flag."""
    if directory.startswith("-") or not directory.strip():
        raise FfiManifestError(
            "PS4005",
            f"the {key} entry {directory!r} is not a bare directory path",
            path,
            where,
        )


def _build_target_links(data: dict[str, Any], *, path: Path | None) -> tuple[TargetLink, ...]:
    """Validate the optional `[link.<target>]` tables."""
    if "link" not in data:
        return ()
    raw: Any = data["link"]
    if not isinstance(raw, dict):
        raise FfiManifestError("PS4005", "[link] is not a table", path, "[link]")
    rows: list[TargetLink] = []
    for selector, entry_raw in raw.items():
        where = f"[link.{selector}]"
        if not isinstance(selector, str) or not _TARGET_SELECTOR.match(selector):
            raise FfiManifestError("PS4005", f"the target selector {selector!r} is not a target name", path, where)
        if not isinstance(entry_raw, dict):
            raise FfiManifestError("PS4005", "a target link entry is not a table", path, where)
        table: dict[str, Any] = entry_raw
        _reject_unknown_keys(table, _LINK_TARGET_KEYS, path=path, where=where)
        libs: tuple[str, ...] | None = None
        if "libs" in table:
            libs = _optional_str_list(table, "libs", path=path, where=where)
        lib_dirs = _optional_str_list(table, "lib_dirs", path=path, where=where)
        frameworks = _optional_str_list(table, "frameworks", path=path, where=where)
        framework_dirs = _optional_str_list(table, "framework_dirs", path=path, where=where)
        msvc_libs = _optional_str_list(table, "msvc_libs", path=path, where=where)
        if libs is None and not lib_dirs and not frameworks and not framework_dirs and not msvc_libs:
            raise FfiManifestError("PS4005", "a target link entry declares no link inputs", path, where)
        if libs is not None:
            for library in libs:
                _check_link_name(library, key="libs", path=path, where=where)
        for directory in lib_dirs:
            _check_lib_dir(directory, path=path, where=where)
        for framework in frameworks:
            _check_link_name(framework, key="frameworks", path=path, where=where)
        for directory in framework_dirs:
            _check_lib_dir(directory, key="framework_dirs", path=path, where=where)
        for library in msvc_libs:
            _check_link_name(library, key="msvc_libs", path=path, where=where)
        rows.append(
            TargetLink(
                selector=selector,
                libs=libs,
                lib_dirs=lib_dirs,
                frameworks=frameworks,
                framework_dirs=framework_dirs,
                msvc_libs=msvc_libs,
            )
        )
    return tuple(rows)


def _table_list(data: dict[str, Any], key: str) -> list[Any]:
    """The array-of-tables entry `key`, or [] when the manifest omits it."""

    entries: list[Any] = []
    if key in data:
        entries = data[key]
    return entries


def _build_sources(data: dict[str, Any], *, path: Path | None) -> tuple[ManifestSource, ...]:
    entries = _table_list(data, "source")
    if not isinstance(entries, list):
        raise FfiManifestError("PS4005", "[[source]] is not an array of tables", path, "[[source]]")
    sources: list[ManifestSource] = []
    index: int = 0
    for entry in entries:
        where = f"[[source]] #{index + 1}"
        index += 1
        if not isinstance(entry, dict):
            raise FfiManifestError("PS4005", "a source entry is not a table", path, where)
        _reject_unknown_keys(entry, _SOURCE_KEYS, path=path, where=where)
        source_path = _optional_str(entry, "path", path=path, where=where)
        objects = _optional_str_list(entry, "objects", path=path, where=where)
        depends = _optional_str_list(entry, "depends", path=path, where=where)
        if not source_path and not objects:
            raise FfiManifestError("PS4005", "a source entry has neither path nor objects", path, where)
        if source_path and objects:
            raise FfiManifestError("PS4005", "a source entry has both path and objects", path, where)
        if source_path and not _is_relative_path(source_path):
            raise FfiManifestError(
                "PS4005",
                f"the source path {source_path!r} must be relative to the manifest file",
                path,
                where,
            )
        for dep in depends:
            if not _is_relative_path(dep):
                raise FfiManifestError(
                    "PS4005",
                    f"the dependency path {dep!r} must be relative to the manifest file",
                    path,
                    where,
                )
        for obj in objects:
            if not _is_relative_path(obj):
                raise FfiManifestError(
                    "PS4005",
                    f"the object path {obj!r} must be relative to the manifest file",
                    path,
                    where,
                )
        sources.append(ManifestSource(source_path or "", objects, depends))
    return tuple(sources)


def _build_handles(data: dict[str, Any], *, path: Path | None) -> tuple[ManifestHandle, ...]:
    entries = _table_list(data, "handle")
    if not isinstance(entries, list):
        raise FfiManifestError("PS4005", "[[handle]] is not an array of tables", path, "[[handle]]")
    handles: list[ManifestHandle] = []
    seen: set[str] = set()
    index: int = 0
    for entry in entries:
        where = f"[[handle]] #{index + 1}"
        index += 1
        if not isinstance(entry, dict):
            raise FfiManifestError("PS4005", "a handle entry is not a table", path, where)
        _reject_unknown_keys(entry, _HANDLE_KEYS, path=path, where=where)
        name = _require_str(entry, "name", path=path, where=where)
        if not _IDENT.match(name):
            raise FfiManifestError("PS4005", f"the handle name {name!r} is not an identifier", path, where)
        if name in seen:
            raise FfiManifestError("PS4007", f"the handle {name} is declared twice", path, where)
        seen.add(name)
        c_type = _require_str(entry, "c_type", path=path, where=where)
        if not _C_TYPE.match(c_type):
            raise FfiManifestError(
                "PS4005",
                f"the c_type {c_type!r} is not a C type spelling",
                path,
                where,
            )
        frees = _optional_str(entry, "frees", path=path, where=where)
        if frees and not _C_SYMBOL.match(frees):
            raise FfiManifestError(
                "PS4005",
                f"the frees symbol {frees!r} is not a C identifier",
                path,
                where,
            )
        handles.append(ManifestHandle(name, c_type, frees))
    return tuple(handles)


def _build_consts(data: dict[str, Any], *, path: Path | None) -> tuple[ManifestConst, ...]:
    entries = _table_list(data, "const")
    if not isinstance(entries, list):
        raise FfiManifestError("PS4005", "[[const]] is not an array of tables", path, "[[const]]")
    consts: list[ManifestConst] = []
    seen: set[str] = set()
    index: int = 0
    for entry in entries:
        where = f"[[const]] #{index + 1}"
        index += 1
        if not isinstance(entry, dict):
            raise FfiManifestError("PS4005", "a const entry is not a table", path, where)
        _reject_unknown_keys(entry, _CONST_KEYS, path=path, where=where)
        name = _require_str(entry, "name", path=path, where=where)
        if not _IDENT.match(name):
            raise FfiManifestError("PS4005", f"the const name {name!r} is not an identifier", path, where)
        if name in seen:
            raise FfiManifestError("PS4007", f"the constant {name} is declared twice", path, where)
        seen.add(name)
        const_type = _require_str(entry, "type", path=path, where=where)
        if const_type not in CONST_TYPES:
            raise FfiManifestError(
                "PS4005",
                f"the const type {const_type!r} is not one of {sorted(CONST_TYPES)}",
                path,
                where,
            )
        if not thas(entry, "value"):
            raise FfiManifestError("PS4005", "a const entry has no value", path, where)
        value = tacc(entry, "value")
        if const_type == "int":
            if not isinstance(value, int) or isinstance(value, bool):
                raise FfiManifestError("PS4005", "an int const needs an integer value", path, where)
        elif const_type == "float":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise FfiManifestError("PS4005", "a float const needs a numeric value", path, where)
            value = float(value)
        else:
            if not isinstance(value, str):
                raise FfiManifestError("PS4005", "a str const needs a string value", path, where)
        consts.append(ManifestConst(name, const_type, value))
    return tuple(consts)


def _build_functions(
    data: dict[str, Any],
    *,
    path: Path | None,
    handle_names: set[str],
    handle_frees: dict[str, str],
) -> tuple[ManifestFunction, ...]:
    entries = _table_list(data, "fn")
    if not isinstance(entries, list):
        raise FfiManifestError("PS4005", "[[fn]] is not an array of tables", path, "[[fn]]")
    functions: list[ManifestFunction] = []
    seen: set[str] = set()
    index: int = 0
    for entry in entries:
        where = f"[[fn]] #{index + 1}"
        index += 1
        if not isinstance(entry, dict):
            raise FfiManifestError("PS4005", "a fn entry is not a table", path, where)
        _reject_unknown_keys(entry, _FN_KEYS, path=path, where=where)
        name = _require_str(entry, "name", path=path, where=where)
        if not _IDENT.match(name):
            raise FfiManifestError("PS4005", f"the function name {name!r} is not an identifier", path, where)
        if name in seen:
            raise FfiManifestError("PS4007", f"the function {name} is declared twice", path, where)
        seen.add(name)
        py = _require_str(entry, "py", path=path, where=where)
        # `c_symbol` is review documentation of what the thunk targets; the
        # docs pilot spells composite bodies like "sqlite3_exec COMMIT", so it
        # stays free-form. `abi` is the binding symbol and must be exact.
        c_symbol = _require_str(entry, "c_symbol", path=path, where=where)
        abi = _require_str(entry, "abi", path=path, where=where)
        if not _C_SYMBOL.match(abi):
            raise FfiManifestError(
                "PS4005",
                f"the abi thunk {abi!r} is not a C identifier",
                path,
                where,
            )
        params, returns = _parse_signature(py, path=path, where=where, handle_names=handle_names)
        borrows = _optional_str_list(entry, "borrows", path=path, where=where)
        consumes = _optional_str_list(entry, "consumes", path=path, where=where)
        resolved_borrows = _resolve_handle_refs(borrows, params, handle_names, path=path, where=where, key="borrows")
        resolved_consumes = _resolve_handle_refs(consumes, params, handle_names, path=path, where=where, key="consumes")
        borrowed_params = {ref.param for ref in resolved_borrows}
        consumed_params = {ref.param for ref in resolved_consumes}
        overlap = sorted(borrowed_params & consumed_params)
        if overlap:
            raise FfiManifestError(
                "PS4008",
                f"the argument {overlap[0]} is both borrowed and consumed",
                path,
                where,
            )
        for owner in resolved_consumes:
            if not handle_frees.get(owner.handle):
                raise FfiManifestError(
                    "PS4008",
                    f"the handle {owner.handle} is consumed but declares no frees symbol",
                    path,
                    where,
                )
        probe = _optional_str(entry, "probe", path=path, where=where) or ""
        if probe and not _C_SYMBOL.match(probe):
            raise FfiManifestError(
                "PS4005",
                f"the probe thunk {probe!r} is not a C identifier",
                path,
                where,
            )
        functions.append(
            ManifestFunction(
                name,
                py,
                c_symbol,
                abi,
                params,
                returns,
                resolved_borrows,
                resolved_consumes,
                handle_names,
                probe,
            )
        )
    return tuple(functions)


def _build_methods(
    data: dict[str, Any],
    *,
    path: Path | None,
    handle_names: set[str],
    handle_frees: dict[str, str],
) -> tuple[ManifestMethod, ...]:
    """The `[[method]]` rows: a method on a handle (issue #1343).

    The row shape is the `[[fn]]` shape plus the `handle` the method hangs
    off. The receiver is not a declared parameter: it rides the ABI as
    argument 0, so the `py` signature spells the declared arguments only
    and the ownership annotations name the declared parameters.
    """
    entries = _table_list(data, "method")
    if not isinstance(entries, list):
        raise FfiManifestError("PS4005", "[[method]] is not an array of tables", path, "[[method]]")
    methods: list[ManifestMethod] = []
    seen: set[tuple[str, str]] = set()
    index: int = 0
    for entry in entries:
        where = f"[[method]] #{index + 1}"
        index += 1
        if not isinstance(entry, dict):
            raise FfiManifestError("PS4005", "a method entry is not a table", path, where)
        _reject_unknown_keys(entry, _METHOD_KEYS, path=path, where=where)
        name = _require_str(entry, "name", path=path, where=where)
        if not _IDENT.match(name):
            raise FfiManifestError("PS4005", f"the method name {name!r} is not an identifier", path, where)
        handle = _require_str(entry, "handle", path=path, where=where)
        if handle not in handle_names:
            raise FfiManifestError(
                "PS4008",
                f"the method {name!r} hangs off the handle {handle!r}, which is not declared",
                path,
                where,
            )
        key = (handle, name)
        if key in seen:
            raise FfiManifestError(
                "PS4007",
                f"the method {name!r} is declared twice on the handle {handle!r}",
                path,
                where,
            )
        seen.add(key)
        py = _require_str(entry, "py", path=path, where=where)
        c_symbol = _require_str(entry, "c_symbol", path=path, where=where)
        abi = _require_str(entry, "abi", path=path, where=where)
        if not _C_SYMBOL.match(abi):
            raise FfiManifestError(
                "PS4005",
                f"the abi thunk {abi!r} is not a C identifier",
                path,
                where,
            )
        params, returns = _parse_signature(py, path=path, where=where, handle_names=handle_names)
        borrows = _optional_str_list(entry, "borrows", path=path, where=where)
        consumes = _optional_str_list(entry, "consumes", path=path, where=where)
        resolved_borrows = _resolve_handle_refs(borrows, params, handle_names, path=path, where=where, key="borrows")
        resolved_consumes = _resolve_handle_refs(consumes, params, handle_names, path=path, where=where, key="consumes")
        overlap = sorted({ref.param for ref in resolved_borrows} & {ref.param for ref in resolved_consumes})
        if overlap:
            raise FfiManifestError(
                "PS4008",
                f"the argument {overlap[0]} is both borrowed and consumed",
                path,
                where,
            )
        for owner in resolved_consumes:
            if not handle_frees.get(owner.handle):
                raise FfiManifestError(
                    "PS4008",
                    f"the handle {owner.handle} is consumed but declares no frees symbol",
                    path,
                    where,
                )
        consumes_receiver = bool(tget(entry, "consumes_receiver", False))
        probe = _optional_str(entry, "probe", path=path, where=where) or ""
        if probe and not _C_SYMBOL.match(probe):
            raise FfiManifestError(
                "PS4005",
                f"the probe thunk {probe!r} is not a C identifier",
                path,
                where,
            )
        if consumes_receiver and not handle_frees.get(handle):
            raise FfiManifestError(
                "PS4008",
                f"the method {name!r} consumes its receiver but the handle {handle!r} declares no frees symbol",
                path,
                where,
            )
        methods.append(
            ManifestMethod(
                name,
                handle,
                py,
                c_symbol,
                abi,
                params,
                returns,
                resolved_borrows,
                resolved_consumes,
                handle_names,
                consumes_receiver,
                probe,
            )
        )
    return tuple(methods)


def _build_attrs(
    data: dict[str, Any],
    *,
    path: Path | None,
    handle_names: set[str],
) -> tuple[ManifestAttr, ...]:
    """The `[[attr]]` rows: a read-only getter on a handle (issue #1343)."""
    entries = _table_list(data, "attr")
    if not isinstance(entries, list):
        raise FfiManifestError("PS4005", "[[attr]] is not an array of tables", path, "[[attr]]")
    attrs: list[ManifestAttr] = []
    seen: set[tuple[str, str]] = set()
    index: int = 0
    for entry in entries:
        where = f"[[attr]] #{index + 1}"
        index += 1
        if not isinstance(entry, dict):
            raise FfiManifestError("PS4005", "an attr entry is not a table", path, where)
        _reject_unknown_keys(entry, _ATTR_KEYS, path=path, where=where)
        name = _require_str(entry, "name", path=path, where=where)
        if not _IDENT.match(name):
            raise FfiManifestError("PS4005", f"the attribute name {name!r} is not an identifier", path, where)
        handle = _require_str(entry, "handle", path=path, where=where)
        if handle not in handle_names:
            raise FfiManifestError(
                "PS4008",
                f"the attribute {name!r} hangs off the handle {handle!r}, which is not declared",
                path,
                where,
            )
        key = (handle, name)
        if key in seen:
            raise FfiManifestError(
                "PS4007",
                f"the attribute {name!r} is declared twice on the handle {handle!r}",
                path,
                where,
            )
        seen.add(key)
        type_name = _require_str(entry, "type", path=path, where=where)
        # An attr read is a return position: an optional type is fine there.
        _check_type(type_name, path=path, where=where, handle_names=handle_names, allow_none=True)
        abi = _require_str(entry, "abi", path=path, where=where)
        if not _C_SYMBOL.match(abi):
            raise FfiManifestError("PS4005", f"the abi thunk {abi!r} is not a C identifier", path, where)
        probe = _optional_str(entry, "probe", path=path, where=where) or ""
        if probe and not _C_SYMBOL.match(probe):
            raise FfiManifestError(
                "PS4005",
                f"the probe thunk {probe!r} is not a C identifier",
                path,
                where,
            )
        attrs.append(ManifestAttr(name, handle, type_name, abi, probe))
    return tuple(attrs)


def _resolve_handle_refs(
    refs: tuple[str, ...],
    params: tuple[ManifestParam, ...],
    handle_names: set[str],
    *,
    path: Path | None,
    where: str,
    key: str,
) -> tuple[HandleRef, ...]:
    """Map ownership annotations onto argument-level handle references.

    An annotation names either the parameter that carries the handle (`db`)
    or the handle type itself (`Connection`). The parameter form is the
    common one, and it is the one that distinguishes two arguments of the
    same handle type.
    """
    resolved: list[HandleRef] = []
    by_name = {param.name: param for param in params}
    for ref in refs:
        if ref in by_name:
            param: ManifestParam = by_name[ref]
            if param.type not in handle_names:
                raise FfiManifestError(
                    "PS4008",
                    f"the {key} entry {ref!r} names the parameter {ref}, which is not a handle",
                    path,
                    where,
                )
            resolved.append(HandleRef(ref, param.type))
            continue
        if ref not in handle_names:
            raise FfiManifestError(
                "PS4008",
                f"the {key} entry {ref!r} is neither a declared handle nor a parameter of this function",
                path,
                where,
            )
        carriers = [param.name for param in params if param.type == ref]
        if not carriers:
            raise FfiManifestError(
                "PS4008",
                f"the {key} entry {ref!r} names a handle that no parameter carries",
                path,
                where,
            )
        resolved.append(HandleRef(carriers[0], ref))
    return tuple(resolved)


def _parse_signature(
    py: str,
    *,
    path: Path | None,
    where: str,
    handle_names: set[str],
) -> tuple[tuple[ManifestParam, ...], str]:
    """Parse a `.pyi`-shaped signature into parameters and a return type."""
    match = _SIGNATURE.match(py.strip())
    if match is None:
        raise FfiManifestError(
            "PS4006",
            f"the signature {py!r} is not of the form (name: type, ...) -> type",
            path,
            where,
        )
    raw_params = match.group(1)
    if raw_params is None:
        raise FfiManifestError(
            "PS4006",
            f"the signature {py!r} is not of the form (name: type, ...) -> type",
            path,
            where,
        )
    raw = raw_params.strip()
    params: list[ManifestParam] = []
    names: set[str] = set()
    if raw:
        for piece in _split_params(raw):
            param_match = _PARAM.match(piece.strip())
            if param_match is None:
                raise FfiManifestError(
                    "PS4006",
                    f"the parameter {piece.strip()!r} is not of the form name: type",
                    path,
                    where,
                )
            name = param_match.group(1)
            declared = param_match.group(2)
            if name is None or declared is None:
                raise FfiManifestError(
                    "PS4006",
                    f"the parameter {piece.strip()!r} is not of the form name: type",
                    path,
                    where,
                )
            if name in names:
                raise FfiManifestError(
                    "PS4007",
                    f"the parameter {name} is declared twice",
                    path,
                    where,
                )
            names.add(name)
            type_name, default = _split_type_default(declared)
            _check_type(type_name, path=path, where=where, handle_names=handle_names)
            params.append(ManifestParam(name, type_name, default.strip() if default else None))
    ret = match.group(2)
    if ret is None:
        returns = "None"
    else:
        returns = ret.strip()
    _check_type(returns, path=path, where=where, handle_names=handle_names, allow_none=True)
    return tuple(params), returns


def _check_container(
    name: str,
    *,
    path: Path | None,
    where: str,
    handle_names: set[str],
) -> None:
    """Validate a `list[T]`, `dict[K, V]` or `list[dict[K, V]]` annotation.

    Scalars and one container inside a list are the shapes the lane
    marshals: `list[str]` is a returned column and `list[dict[str, str]]`
    is the sqlite row shape. Anything deeper, a container with a handle
    inside, or a typed dict value that is itself a container, is refused.
    """
    match = _CONTAINER.match(name)
    if match is None:
        raise FfiManifestError(
            "PS4006",
            f"the container type {name!r} is not of the form list[T] or dict[K, V]",
            path,
            where,
        )
    head = match.group(1)
    raw_inner = match.group(2)
    if head is None or raw_inner is None:
        raise FfiManifestError(
            "PS4006",
            f"the container type {name!r} is not of the form list[T] or dict[K, V]",
            path,
            where,
        )
    inner = raw_inner.strip()
    if head == "list":
        nested = _CONTAINER.match(inner)
        if nested is not None:
            # The allowed nestings: `list[dict[K, V]]` and `list[list[object]]`.
            # A list of records is the sqlite row shape; a list of parameter
            # rows is the batch shape (issue #1343's executemany). A list of
            # lists of scalars has no subset element type (a list value is a
            # pointer, not a scalar the runtime slot can hold).
            if nested.group(1) == "dict":
                _check_type(inner, path=path, where=where, handle_names=handle_names)
                return
            if nested.group(1) == "list" and nested.group(2).strip() == "object":
                # The batch rows: a list of tagged cells. The inner list's
                # element type is the object sum, so the leaf is one cell.
                return
            raise FfiManifestError(
                "PS4006",
                f"the type {name!r} nests a list; the lane marshals list of scalars or records",
                path,
                where,
            )
        if thas(inner, ",") and not _inside_brackets(inner):
            raise FfiManifestError(
                "PS4006",
                f"the type {name!r} takes one element type",
                path,
                where,
            )
        if inner in {"list", "dict"}:
            raise FfiManifestError(
                "PS4006",
                f"the type {name!r} nests a bare container; spell the inner types, list[dict[K, V]]",
                path,
                where,
            )
        if inner in handle_names:
            raise FfiManifestError(
                "PS4006",
                f"the type {name!r} holds the handle {inner}; a handle has no subset element type "
                "(the value would be a bare ptr the subset cannot touch)",
                path,
                where,
            )
        _check_type(inner, path=path, where=where, handle_names=handle_names)
        return
    pieces = _split_params(inner)
    if len(pieces) != 2:
        raise FfiManifestError(
            "PS4006",
            f"the type {name!r} takes exactly two type arguments, key and value",
            path,
            where,
        )
    for piece in pieces:
        piece = piece.strip()
        if piece in {"list", "dict"}:
            raise FfiManifestError(
                "PS4006",
                f"the type {name!r} nests a container; the lane marshals scalar rows only",
                path,
                where,
            )
        if _CONTAINER.match(piece):
            raise FfiManifestError(
                "PS4006",
                f"the type {name!r} nests a container; the lane marshals scalar rows only",
                path,
                where,
            )
        if piece in handle_names:
            raise FfiManifestError(
                "PS4006",
                f"the type {name!r} holds the handle {piece}; a handle has no subset element type "
                "(the value would be a bare ptr the subset cannot touch)",
                path,
                where,
            )
        _check_type(piece, path=path, where=where, handle_names=handle_names)


def _inside_brackets(text: str) -> bool:
    depth = 0
    for char in text:
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
        elif char == "," and depth > 0:
            return True
    return False


def _split_type_default(declared: str) -> tuple[str, str | None]:
    """The type and the optional default of one declared parameter.

    The split walks the bracket depth: a comma inside `dict[str, object]`
    and an `=` inside a bracketed type are part of the type, not the
    parameter's own punctuation (issue #1343's row shape needs this).
    """
    depth = 0
    for index, char in enumerate(declared):
        if char in "[(":
            depth += 1
        elif char in "])":
            depth -= 1
        elif char == "=" and depth == 0:
            return declared[:index].strip(), declared[index + 1 :].strip()
    return declared.strip(), None


def _check_type(
    type_name: str,
    *,
    path: Path | None,
    where: str,
    handle_names: set[str],
    allow_none: bool = False,
) -> None:
    """Refuse a type outside the lowered vocabulary."""
    name = type_name.strip()
    if name in ALLOWED_TYPE_NAMES:
        return
    if name in handle_names:
        return
    optional = _split_optional(name)
    if optional is not None:
        # `T | None` (issue #1343): the fetchone shape. Only a return may be
        # optional; a parameter of that spelling is refused below.
        if not allow_none:
            raise FfiManifestError(
                "PS4006",
                f"the optional type {name!r} is only a return type, never a parameter type",
                path,
                where,
            )
        _check_type(optional[0], path=path, where=where, handle_names=handle_names)
        return
    if name == "None":
        if allow_none:
            return
        raise FfiManifestError(
            "PS4006",
            "None is only a return type, never a parameter type",
            path,
            where,
        )
    if name.startswith("list[") or name.startswith("dict["):
        _check_container(name, path=path, where=where, handle_names=handle_names)
        return
    if name in {"Any", "object", "NoneType"}:
        raise FfiManifestError(
            "PS4006",
            f"the type {name!r} has no marshalling in the FFI lane",
            path,
            where,
        )
    raise FfiManifestError(
        "PS4006",
        f"the type {name!r} is not in the FFI vocabulary {sorted(ALLOWED_TYPE_NAMES)} and is not a declared handle",
        path,
        where,
    )


def _reject_name_collisions(
    handles: tuple[ManifestHandle, ...],
    consts: tuple[ManifestConst, ...],
    functions: tuple[ManifestFunction, ...],
    *,
    path: Path | None,
) -> None:
    """One module has one namespace: a name may not be declared twice."""
    seen: dict[str, str] = {}
    for kind, names in (
        ("handle", [handle.name for handle in handles]),
        ("const", [const.name for const in consts]),
        ("function", [fn.name for fn in functions]),
    ):
        for name in names:
            owner = seen.get(name)
            if owner is not None:
                raise FfiManifestError(
                    "PS4007",
                    f"the name {name} is declared as both a {owner} and a {kind}",
                    path,
                    "",
                )
            tset(seen, name, kind)


def _reject_unknown_keys(table: dict[str, Any], allowed: set[str], *, path: Path | None, where: str) -> None:
    unknown = sorted(key for key in table if key not in allowed)
    if unknown:
        raise FfiManifestError(
            "PS4005",
            f"unknown key {unknown[0]!r}; this section accepts {sorted(allowed)}",
            path,
            where,
        )


def _require_str(table: dict[str, Any], key: str, *, path: Path | None, where: str) -> str:
    if key not in table:
        raise FfiManifestError("PS4005", f"the key {key!r} is required", path, where)
    raw: str = table[key]
    if not isinstance(raw, str) or not raw:
        raise FfiManifestError("PS4005", f"the key {key!r} must be a non-empty string", path, where)
    value: str = raw
    return value


def _optional_str(table: dict[str, Any], key: str, *, path: Path | None, where: str) -> str:
    if key not in table:
        return ""
    raw: str = table[key]
    if not isinstance(raw, str) or not raw:
        raise FfiManifestError("PS4005", f"the key {key!r} must be a non-empty string", path, where)
    value: str = raw
    return value


def _optional_str_list(table: dict[str, Any], key: str, *, path: Path | None, where: str) -> tuple[str, ...]:
    if key not in table:
        return ()
    raw: list[Any] = table[key]
    if not isinstance(raw, list):
        raise FfiManifestError("PS4005", f"the key {key!r} must be a list of strings", path, where)
    value_list: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item:
            raise FfiManifestError("PS4005", f"the key {key!r} must be a list of strings", path, where)
        val_str: str = item
        value_list.append(val_str)
    return tuple(value_list)


def _require_int(table: dict[str, Any], key: str, *, path: Path | None, where: str) -> int:
    if key not in table:
        raise FfiManifestError("PS4005", f"the key {key!r} is required", path, where)
    raw: int = table[key]
    if not isinstance(raw, int) or isinstance(raw, bool):
        raise FfiManifestError("PS4005", f"the key {key!r} must be an integer", path, where)
    value: int = raw
    return value


def _require_pin_int(table: dict[str, Any], key: str, *, code: str, path: Path | None, where: str) -> int:
    """Read a version pin. A missing or malformed pin gets the pin's own code."""
    if key not in table:
        raise FfiManifestError(code, f"the pin {key!r} is required", path, where)
    raw: int = table[key]
    if not isinstance(raw, int) or isinstance(raw, bool):
        raise FfiManifestError(code, f"the pin {key!r} must be an integer", path, where)
    value: int = raw
    return value


def _is_relative_path(candidate: str) -> bool:
    path = Path(candidate)
    return not path.is_absolute() and not thas(path.parts, "..")
