"""Island engine descriptors: schema v1, loader and validation.

An island engine descriptor is a small TOML document that describes a
pluggable engine behind the boxed island tier (the built-in engine is the
embedded CPython; issue #668 targets PyPy). `--island-engine
<name-or-path>` selects one; the selection is inert in this slice — it is
resolved, validated and recorded in the compile summary/debug output, and
no lowering or link behavior changes.

Schema v1 (see `docs/reference/island-engine.md`):

    schema_version = 1

    [engine]
    name = "pypy"            # required, non-empty
    version = "7.3.16"       # required, non-empty
    kind = "interpreter"     # required, non-empty free string

    capabilities = ["fallback", "reflection"]   # optional, open string list

    [abi]                    # optional, string -> string surface expectations
    libpython = "3.14"
    stable_abi = "no"

Forward compatibility: unknown top-level keys and unknown `[abi]` entries
are kept as-is (they are reachable on the returned descriptor), so an
older compiler can still load a newer descriptor. Only `schema_version`
is a hard fence: a descriptor written against a major version newer than
this one is rejected with a clear diagnostic, because its meaning may
have changed under the same keys.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pyscriptc.tacc import tget, tset

SCHEMA_VERSION = 1
#: The built-in engine: the embedded CPython the island tier already uses.
BUILTIN_NAME = "cpython"
#: Directories `--island-engine <name>` searches, from this env var
#: (`os.pathsep`-separated).
SEARCH_PATH_ENV = "PYSC_ISLAND_ENGINES"
#: The `kind` values that select the PyPy embedding path of the island
#: runtime's engine seam (`PS_ENGINE_START`, issue #667).
PYPY_KINDS = frozenset({"pypy-interpreter", "pypy"})
#: The `[abi]` key whose value is the PyPy include directory (relative to
#: the descriptor file or absolute), needed to compile `ps_island.c`
#: against `libpypy-c`'s embedding headers.
PYPY_INCLUDE_KEY = "include"
# boxed:begin
#: The `[abi]` key whose value names the **runtime pack** the engine links
#: against (issue #668). The value `pypy` means the pinned PyPy pack of
#: `packaging/runtime.lock.toml`: the compiler fetches it, compiles
#: `ps_island.c` against its headers and links its `libpypy<lang>-c`. The
#: pack route and the `include` route are alternatives: a descriptor that
#: names a pack does not name an include directory, and the compiler
#: refuses a descriptor that names both.
PYPY_PACK_KEY = "pack"
#: The pack name the PyPy runtime pack carries in the runtime lock.
PYPY_PACK_NAME = "pypy"
# boxed:end


class EngineError(Exception):
    """A user-facing failure of the engine descriptor path (no traceback)."""


@dataclass
class EngineDescriptor:
    """A validated island engine descriptor (schema v1)."""

    name: str
    version: str
    kind: str
    capabilities: list[str] = field(default_factory=list)
    abi: dict[str, str] = field(default_factory=dict)
    #: Unknown top-level tables/keys, kept for forward compatibility.
    extra: dict[str, object] = field(default_factory=dict)
    #: The `manifest` key of `[engine]` (issue #669): a JSON path, relative
    #: to the descriptor file, naming the engine capability manifest. None
    #: when the descriptor does not carry one.
    manifest: str | None = None
    #: Where the descriptor was loaded from (None for the built-in one).
    path: Path | None = None

    def as_summary(self) -> EngineSummary:
        """The debug-summary form of the selection."""
        return EngineSummary(
            name=self.name,
            version=self.version,
            kind=self.kind,
            capabilities=list(self.capabilities),
            abi=dict(self.abi),
            source=str(self.path) if self.path is not None else "builtin",
        )


class EngineSummary:
    """The debug-summary form of an engine selection.

    Typed rather than a plain dict so `debug.py` can use attribute access
    instead of literal IR-key reads (see `tests/test_debug.py`); the JSON
    summary serializes it with `as_dict`. Plain class, not `@dataclass`:
    the self-compile of the entry module crashed `_setattr_target` with a
    KeyError on `Debug` while the dataclass form was in place (class-body
    annotation resolution, issue #732 territory), and the plain class
    self-compiles.
    """

    name: str
    version: str
    kind: str
    capabilities: list[str]
    abi: dict[str, str]
    source: str

    def __init__(
        self,
        name: str,
        version: str,
        kind: str,
        capabilities: list[str],
        abi: dict[str, str],
        source: str,
    ) -> None:
        self.name = name
        self.version = version
        self.kind = kind
        self.capabilities = capabilities
        self.abi = abi
        self.source = source

    def as_dict(self) -> dict[str, Any]:
        """The JSON-summary form (`asdict` equivalent)."""
        return {
            "name": self.name,
            "version": self.version,
            "kind": self.kind,
            "capabilities": list(self.capabilities),
            "abi": dict(self.abi),
            "source": self.source,
        }


def builtin_descriptor() -> EngineDescriptor:
    """The built-in embedded-CPython engine, always available."""
    return EngineDescriptor(
        name=BUILTIN_NAME,
        version="builtin",
        kind="interpreter",
        capabilities=["fallback"],
        abi={"libpython": "embedded"},
    )


def _require_text(table: str, key: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EngineError(f"engine descriptor: [{table}] {key} must be a non-empty string, got {value!r}")
    return value


def parse_descriptor(data: object, *, source: Path | None = None) -> EngineDescriptor:
    """Validate an already-parsed descriptor document against schema v1."""
    if not isinstance(data, dict):
        raise EngineError("engine descriptor: top level must be a TOML table")
    version = tget(data, "schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise EngineError(f"engine descriptor: schema_version must be an integer, got {version!r}")
    if version > SCHEMA_VERSION:
        raise EngineError(
            f"engine descriptor: schema_version {version} is newer than the supported "
            f"version {SCHEMA_VERSION}; upgrade pyscriptc to load this descriptor"
        )
    engine = tget(data, "engine")
    if not isinstance(engine, dict):
        raise EngineError("engine descriptor: missing required [engine] table")
    name = _require_text("engine", "name", tget(engine, "name"))
    version_text = _require_text("engine", "version", tget(engine, "version"))
    kind = _require_text("engine", "kind", tget(engine, "kind"))
    capabilities_raw = tget(data, "capabilities", [])
    if not isinstance(capabilities_raw, list) or not all(isinstance(item, str) for item in capabilities_raw):
        raise EngineError("engine descriptor: capabilities must be a list of strings")
    abi_raw = tget(data, "abi", {})
    if not isinstance(abi_raw, dict):
        raise EngineError("engine descriptor: [abi] must be a table")
    abi: dict[str, str] = {}
    for key, value in abi_raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise EngineError(f"engine descriptor: [abi] {key!r} must map a name to a string, got {value!r}")
        tset(abi, key, value)
    known = {"schema_version", "engine", "capabilities", "abi"}
    extra = {key: value for key, value in data.items() if key not in known}
    manifest_raw = tget(engine, "manifest")
    manifest_ref: str | None = None
    if manifest_raw is not None:
        manifest_ref = _require_text("engine", "manifest", manifest_raw)
    return EngineDescriptor(
        name=name,
        version=version_text,
        kind=kind,
        capabilities=list(capabilities_raw),
        abi=abi,
        extra=extra,
        manifest=manifest_ref,
        path=source,
    )


def parse_descriptor_text(text: str, *, source: Path | None = None) -> EngineDescriptor:
    """Parse and validate descriptor TOML text."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise EngineError(f"engine descriptor: invalid TOML: {exc}") from exc
    return parse_descriptor(data, source=source)


def search_dirs() -> list[Path]:
    """The directories `--island-engine <name>` searches, in order."""
    raw = os.environ.get(SEARCH_PATH_ENV, "")
    dirs: list[Path] = []
    for part in raw.split(os.pathsep):
        if part.strip():
            dirs.append(Path(part))
    return dirs


def resolve(name_or_path: str) -> EngineDescriptor:
    """Resolve `--island-engine <name-or-path>` to a validated descriptor.

    A path (anything containing a path separator or ending in `.toml`) is
    loaded directly. A bare name is looked up as `<name>.toml` in the
    `PYSC_ISLAND_ENGINES` search dirs. The built-in `cpython` engine is
    always resolvable without any configuration.
    """
    candidate = Path(name_or_path)
    has_altsep = bool(os.altsep) and os.altsep in name_or_path
    looks_like_path = os.sep in name_or_path or has_altsep or name_or_path.endswith(".toml")
    if looks_like_path:
        if not candidate.is_file():
            raise EngineError(f"--island-engine: no descriptor file at {candidate}")
        return load_file(candidate)
    if name_or_path == BUILTIN_NAME:
        return builtin_descriptor()
    for directory in search_dirs():
        path = directory / f"{name_or_path}.toml"
        if path.is_file():
            return load_file(path)
    searched = ", ".join(str(d) for d in search_dirs()) or "(empty; set PYSC_ISLAND_ENGINES)"
    raise EngineError(
        f"--island-engine: unknown engine {name_or_path!r}; searched {searched}. "
        f"Pass a descriptor path, name the engine {BUILTIN_NAME!r}, "
        f"or point {SEARCH_PATH_ENV} at a directory of descriptors"
    )


def load_file(path: Path) -> EngineDescriptor:
    """Load and validate a descriptor file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise EngineError(f"--island-engine: cannot read {path}: {exc}") from exc
    return parse_descriptor_text(text, source=path)


def engine_defines(descriptor: EngineDescriptor) -> list[str]:
    """The `-D` flags the island runtime compiles with for this engine.

    A PyPy-kind descriptor emits `-DPS_ENGINE_PYPY` (the `PS_ENGINE_START`
    seam in `ps_island.c`) plus `-I<path>` from the descriptor's abi
    `include` entry; the path is resolved against the descriptor's own
    directory when relative. Anything else (no engine, the built-in
    `cpython`) emits nothing: the CPython path of the seam is unchanged.
    """
    if descriptor.kind not in PYPY_KINDS:
        return []
    raw = descriptor.abi.get(PYPY_INCLUDE_KEY)
    if not isinstance(raw, str) or not raw.strip():
        # Issue #668: a descriptor that names a runtime pack gets its
        # include directory from the pack (the driver resolves it), so the
        # `include` entry is only required on the by-hand route.
        if uses_pack(descriptor):
            return ["-DPS_ENGINE_PYPY"]
        raise EngineError(
            f"engine descriptor: the {descriptor.kind} engine needs an abi "
            f'{PYPY_INCLUDE_KEY} = "<dir>" entry pointing at the PyPy '
            "include directory (the headers rpython_startup_code and "
            "pypy_setup_home come from), or an abi "
            f'{PYPY_PACK_KEY} = "{PYPY_PACK_NAME}" entry naming the '
            "pinned runtime pack"
        )
    include = Path(raw)
    if not include.is_absolute() and descriptor.path is not None:
        include = descriptor.path.parent / include
    return ["-DPS_ENGINE_PYPY", "-I", str(include)]


# boxed:begin
def is_pypy(descriptor: EngineDescriptor) -> bool:
    """True when the descriptor selects the PyPy embedding path."""
    return descriptor.kind in PYPY_KINDS


def uses_pack(descriptor: EngineDescriptor) -> bool:
    """True when the descriptor names a runtime pack instead of an include dir.

    Issue #668: a PyPy descriptor may either point at an include directory
    it owns (`abi.include`) or name the pinned PyPy pack (`abi.pack`), never
    both. The pack route is the one the compiler can satisfy on its own:
    the pack is fetched, verified and staged like the CPython bundle pack.
    """
    if not is_pypy(descriptor):
        return False
    raw = descriptor.abi.get(PYPY_PACK_KEY)
    return isinstance(raw, str) and raw.strip() != ""


def engine_pack_name(descriptor: EngineDescriptor) -> str | None:
    """The runtime pack name the descriptor names, or None.

    Only the `pypy` pack is known today; any other name refuses with a
    diagnostic that names the packs the compiler can fetch, so a typo does
    not become a silent no-op.
    """
    if not uses_pack(descriptor):
        return None
    raw = descriptor.abi.get(PYPY_PACK_KEY)
    if not isinstance(raw, str) or raw.strip() == "":
        return None
    name = raw.strip()
    if name != PYPY_PACK_NAME:
        raise EngineError(
            f"engine descriptor: unknown runtime pack {name!r}; the compiler can fetch the {PYPY_PACK_NAME!r} pack"
        )
    return name


# boxed:end
