"""One config surface: PEP 723 inline script metadata and [tool.pyscriptc].

Sources, nearest-directory first:

- ``pyscriptc.toml`` in a directory at or above the source (whole-file
  ``[pyscriptc]`` table, or the root table itself).
- ``pyproject.toml`` with a ``[tool.pyscriptc]`` table at or above the source.
- The script's own PEP 723 block (``# /// script``), read for
  ``requires-python`` and ``dependencies``.

Project config wins over PEP 723 for the keys it sets; PEP 723 is the only
source for script dependency metadata. The per-import policy table maps an
import name to a lane: ``compile`` (default), ``replace``, ``extern``,
``island``, ``refuse``.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any, Dict

from pyscriptc.configmodel import CONFIG_CODE as CONFIG_CODE
from pyscriptc.configmodel import DEFAULT_LANE as DEFAULT_LANE
from pyscriptc.configmodel import Config, ConfigError, _as_tuple
from pyscriptc.configmodel import lane_for as lane_for
from pyscriptc.typinglevels import LEVELS
from pyscriptc.tacc import tacc, tget, thas, tset

PEP723_RE = re.compile(r"(?m)^# /// (?P<type>[a-zA-Z0-9-]+)$\s(?P<content>(^#(| .*)$\s)+)^# ///$")

# The named values of `dependency-source` (the dependency model, issue #1466);
# any other value is a path to a requirements or lock file.
DEPENDENCY_SOURCES: list[str] = [
    "auto",
    "pep723",
    "uv.lock",
    "pylock.toml",
    "pyproject.toml",
    "requirements.in",
    "requirements.txt",
    "none",
]

LANES: list[str] = ["compile", "replace", "extern", "island", "refuse"]

# The island is never automatic: only a per-import policy entry can select it,
# and its binary always links the host interpreter. This is the user-facing
# label coverage and binary metadata print for that lane.
ISLAND_LABEL = "requires libpython"

# The accepted value type of every config key, by name. The names are the
# runtime type names of the values TOML can hold (`str`, `list`, `dict`,
# `bool`), so the validator can compare a value's type name against them
# without reading a type object at run time.
_KEYS: Dict[str, list[str]] = {
    "entry": ["str"],
    "src": ["str", "list"],
    "checker": ["str"],
    "driver": ["str"],
    "target": ["str"],
    "fail-on": ["str"],
    "stub-path": ["str", "list"],
    "ffi": ["str", "list"],
    "trusted-backends": ["str", "list"],
    "dependency-source": ["str"],
    "imports": ["dict"],
    "typing": ["dict"],
    # boxed:begin
    "fallback": ["dict", "str", "bool"],
    "island": ["dict"],
    # boxed:end
}
_CHOICES: Dict[str, list[str]] = {
    "checker": ["pyrefly", "mypy", "pyright"],
    "driver": ["clang", "zig"],
    "fail-on": ["blockers", "any"],
}


def entry_points(pyproject: Path) -> dict[str, str]:
    """`[project.scripts]` of a pyproject.toml: console script name -> module:attr.

    An absent `[project]` or `[project.scripts]` table is an empty dict; a
    malformed table is a PS3102. Values are checked for the `module:attr`
    shape the compiler needs (PEP 621 allows any string, the lowered subset
    does not).
    """

    try:
        data: Dict[str, Any] = _toml(pyproject)
    except ConfigError:
        raise
    if not thas(data, 'project'):
        return {}
    project: Dict[str, Any] = tacc(data, 'project')
    if not isinstance(project, dict):
        raise ConfigError(f"{pyproject}: [project] must be a table")
    if not thas(project, 'scripts'):
        return {}
    scripts: Dict[str, str] = tacc(project, 'scripts')
    if not isinstance(scripts, dict):
        raise ConfigError(f"{pyproject}: [project.scripts] must be a table")
    out: dict[str, str] = {}
    for name, target in scripts.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
            raise ConfigError(f"{pyproject}: [project.scripts].{name!r} is not a valid console script name")
        if not isinstance(target, str):
            raise ConfigError(
                f"{pyproject}: [project.scripts].{name} must be 'module:attribute' (a dotted module, a function name)"
            )
        parts: list[str] = target.split(":")
        if len(parts) != 2:
            raise ConfigError(
                f"{pyproject}: [project.scripts].{name} must be 'module:attribute' (a dotted module, a function name)"
            )
        module: str = parts[0]
        attr: str = parts[1]
        if not module or not re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", module):
            raise ConfigError(f"{pyproject}: [project.scripts].{name}: {module!r} is not a module path")
        if not re.fullmatch(r"[A-Za-z_]\w*", attr):
            raise ConfigError(f"{pyproject}: [project.scripts].{name}: {attr!r} is not an attribute name")
        tset(out, name, target)
    return out


def project_roots(pyproject: Path) -> tuple[str, ...]:
    """The module roots of a pyproject project: [tool.pyscriptc] src, default 'src'.

    A configured root that exists wins. When none of them exists the project
    root itself is the root, so a flat layout (packages beside the
    pyproject) still resolves.
    """

    base: Path = pyproject.parent
    data: Dict[str, Any] = _toml(pyproject)
    table: Dict[str, Any] | None = _project_table(data, pyproject)
    roots: list[str] = []
    if table is not None and thas(table, 'src'):
        probe: str = tacc(table, 'src')
        if isinstance(probe, str):
            roots.append(probe)
        else:
            src_items: list[str] = tacc(table, 'src')
            for r in src_items:
                roots.append(r)
    if not roots:
        roots.append("src")
    present: list[str] = []
    for root in roots:
        if (base / root).is_dir():
            present.append(root)
    if not present:
        present.append(".")
    return _as_tuple(present)


def read_pep723(text: str) -> dict[str, Any] | None:
    """The parsed `# /// script` metadata block, or None when absent.

    Shared parser: PR #138 carries an identical copy in deps.py; when that
    branch lands it should import this function instead.
    """
    blocks: list[str] = []
    for m in PEP723_RE.findall(text):
        if m[0] == "script":
            blocks.append(m[1])
    if not blocks:
        return None
    if len(blocks) > 1:
        raise ConfigError("more than one `# /// script` block (PEP 723 allows one)")
    raw_content: str = blocks[0]
    lines: list[str] = raw_content.split("\n")
    last: int = len(lines) - 1
    content_parts: list[str] = []
    for index in range(len(lines)):
        line: str = lines[index]
        if line.startswith("# "):
            body: str = line[2:]
        else:
            body = line[1:]
        if index < last:
            body = body + "\n"
        content_parts.append(body)
    content: str = "".join(content_parts)
    try:
        meta: dict[str, Any] = tomllib.loads(content)
        return meta
    except ValueError as exc:
        raise ConfigError(f"invalid TOML in PEP 723 metadata: {exc}") from exc


# Policy-table lane to the lane vocabulary of the import classifier. The
# island entry is the only way an import reaches that lane: classification
# never guesses it from the package name or its metadata.
POLICY_TO_LANE: Dict[str, str] = {
    "compile": "native",
    "replace": "pack",
    "extern": "extern",
    "island": "island",
    "refuse": "refused",
}

_REQ_NAME_RE = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def requirement_name(requirement: str) -> str:
    """The distribution name of a PEP 508 requirement string."""
    match = _REQ_NAME_RE.match(requirement)
    if match is None:
        raise ConfigError(f"PEP 723 dependency {requirement!r} is not a valid requirement")
    name: str | None = match.group(1)
    if name is None:
        raise ConfigError(f"PEP 723 dependency {requirement!r} is not a valid requirement")
    return name


def dependency_lanes(dependencies: tuple[str, ...], imports: dict[str, str] | None = None) -> dict[str, str]:
    """Map each dependency to `native`, `pack`, `extern`, `island` or `refused`.

    The `imports` policy table wins (by distribution name or by the import
    name it most likely provides, `-` read as `_`); a `*` entry applies only
    when it is not the `compile` default. Otherwise the offline import
    classifier decides from the known-native data and installed metadata.
    """
    from pyscriptc.imports import classify

    if imports is not None:
        policy: Dict[str, str] = imports
    else:
        empty_policy: Dict[str, str] = {}
        policy = empty_policy
    star: str | None = tget(policy, '*')
    lanes: dict[str, str] = {}
    for requirement in dependencies:
        dist: str = requirement_name(requirement)
        module: str = dist.lower().replace("-", "_").replace(".", "_")
        chosen: str | None = None
        for k in (dist, dist.lower(), module):
            if k in policy:
                chosen = policy[k]
                break
        if chosen is None and star is not None and star != "compile":
            chosen = star
        if chosen is not None:
            tset(lanes, requirement, POLICY_TO_LANE[chosen])
            continue
        verdict = classify(module, distribution=dist)
        lane: str = verdict.lane
        tset(lanes, requirement, "native" if lane == "absent" else lane)
    return lanes


def _toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: invalid TOML: {exc}") from exc


def _where(table: str, key: str) -> str:
    return f"[{table}].{key}" if table else key


def _paths(table: Dict[str, Any], key: str) -> tuple[str, ...]:
    """The `stub-path` or `ffi` entries of a config table, as a tuple."""
    out: list[str] = []
    if key in table:
        probe: str = table[key]
        if isinstance(probe, str):
            one: str = table[key]
            out.append(one)
        else:
            entries: list[str] = table[key]
            for item in entries:
                out.append(item)
    return _as_tuple(out)


def _validate_typing(table: str, typing: Dict[str, Any]) -> None:
    """Key and type check of the `[tool.pyscriptc.typing]` subtable.

    The table holds the project default (`mode`) and one glob list per
    level; a level name the compiler does not know is a PS3102, so a typo
    never silently disables the report. The parse itself lives in
    `TypingPolicy.from_table`; this check runs at read time so a bad table
    is a config error, not a report-time one.
    """

    for key, value in typing.items():
        if key == "mode":
            if not isinstance(value, str):
                raise ConfigError(f"{table}.mode must be str, got {type(value).__name__}")
            continue
        if key not in LEVELS:
            known: list[str] = ["mode"]
            for level in LEVELS:
                known.append(level)
            raise ConfigError(f"{table}: unknown key (known: {', '.join(known)})")
        if isinstance(value, str):
            continue
        if isinstance(value, list):
            for item in value:
                if not isinstance(item, str):
                    raise ConfigError(f"{table}.{key} must be a list of strings")
            continue
        raise ConfigError(f"{table}.{key} must be a string or a list of strings")


def _validate_island(table: str, island: Dict[str, Any]) -> None:
    """Key and type check of the `[tool.pyscriptc.island]` subtable.

    This adds the `engine` key (issue #666) and `allow_host_libpython`
    (issue #1247); `embed` and `stdlib` are checked in
    `Config.island_embed` / `Config.island_stdlib`.
    """
    for key, value in island.items():
        if key not in ("embed", "stdlib", "engine", "allow_host_libpython"):
            raise ConfigError(f"{table}: unknown key (known: allow_host_libpython, embed, engine, stdlib)")
        if key == "engine" and not isinstance(value, str):
            raise ConfigError(f"{table}.engine must be str, got {type(value).__name__}")
        if key == "allow_host_libpython" and not isinstance(value, bool):
            raise ConfigError(f"{table}.allow_host_libpython must be bool, got {type(value).__name__}")


def _validate(table: str, data: Dict[str, Any]) -> Dict[str, Any]:
    for key, value in data.items():
        if key not in _KEYS:
            key_names: list[str] = []
            for known in _KEYS:
                key_names.append(known)
            joined = ", ".join(sorted(key_names))
            raise ConfigError(f"{_where(table, key)}: unknown key (known: {joined})")
        names = _KEYS[key]
        actual: str = type(value).__name__
        if actual not in names:
            want = "/".join(names)
            raise ConfigError(f"{_where(table, key)} must be {want}, got {actual}")
        if key in _CHOICES and actual == "str":
            choice_str: str = data[key]
            if not thas(_CHOICES[key], choice_str):
                choice_names: list[str] = []
                for choice in _CHOICES[key]:
                    choice_names.append(choice)
                choice_want = "|".join(choice_names)
                raise ConfigError(f"{_where(table, key)} must be one of {choice_want}, got {choice_str!r}")
    if thas(data, 'dependency-source'):
        chosen: str = tacc(data, 'dependency-source')
        if chosen not in DEPENDENCY_SOURCES and not chosen.endswith((".toml", ".txt", ".in", ".lock")):
            raise ConfigError(
                f"{_where(table, 'dependency-source')} must be one of {'|'.join(DEPENDENCY_SOURCES)} "
                f"or a path to a requirements or lock file, got {chosen!r}"
            )
    for key in ("src", "stub-path", "ffi", "trusted-backends"):
        if key in data:
            val_list: list[str] = data[key]
            for item in val_list:
                if not isinstance(item, str):
                    raise ConfigError(f"{_where(table, key)} must be a list of strings")
    if thas(data, 'trusted-backends'):
        entries: list[str] = tacc(data, 'trusted-backends')
        for item in entries:
            if not re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+=[0-9a-f]{64}", item):
                raise ConfigError(
                    f"{_where(table, 'trusted-backends')} entries must be '<capability>=<sha256>', got {item!r}"
                )
    if thas(data, 'imports'):
        imports: Dict[str, Any] = tacc(data, 'imports')
        for name, lane in imports.items():
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*|\*", name):
                raise ConfigError(f"{_where(table, 'imports')}: invalid module name {name!r}")
            if not isinstance(lane, str) or lane not in LANES:
                lane_want = "|".join(LANES)
                lane_str = str(lane)
                raise ConfigError(f"{_where(table, 'imports')}.{name} must be one of {lane_want}, got {lane_str!r}")
    return data


def _src_list(table: Dict[str, Any]) -> list[str]:
    """The `src` entries of a config table: one string or a list of strings."""
    out: list[str] = []
    if thas(table, 'src'):
        probe: str = tacc(table, 'src')
        if isinstance(probe, str):
            one: str = tacc(table, 'src')
            out.append(one)
        else:
            src: list[str] = tacc(table, 'src')
            for item in src:
                out.append(item)
    return out


def _from_table(table: dict[str, Any], origin: Path, source: str) -> Config:
    _validate("tool.pyscriptc" if source == "pyproject.toml" else "pyscriptc", table)
    entry: str | None = None
    if thas(table, 'entry'):
        entry = tacc(table, 'entry')
    checker: str | None = None
    if thas(table, 'checker'):
        checker = tacc(table, 'checker')
    driver: str | None = None
    if thas(table, 'driver'):
        driver = tacc(table, 'driver')
    target: str | None = None
    if thas(table, 'target'):
        target = tacc(table, 'target')
    fail_on: str | None = None
    if thas(table, 'fail-on'):
        fail_on = tacc(table, 'fail-on')
    fallback: Dict[str, Any] = {}
    if thas(table, 'fallback'):
        fallback = tacc(table, 'fallback')
    island: Dict[str, Any] = {}
    if thas(table, 'island'):
        island = tacc(table, 'island')
        _validate_island("tool.pyscriptc.island" if source == "pyproject.toml" else "pyscriptc.island", island)
    imports: Dict[str, str] = {}
    if thas(table, 'imports'):
        imports = tacc(table, 'imports')
    typing: Dict[str, Any] = {}
    if thas(table, 'typing'):
        typing = tacc(table, 'typing')
        _validate_typing("tool.pyscriptc.typing" if source == "pyproject.toml" else "pyscriptc.typing", typing)
    dependency_source: str | None = None
    if thas(table, 'dependency-source'):
        dependency_source = tacc(table, 'dependency-source')
    return Config(
        origin=origin,
        source=source,
        entry=entry,
        src=_as_tuple(_src_list(table)),
        checker=checker,
        driver=driver,
        target=target,
        fail_on=fail_on,
        stub_path=_paths(table, "stub-path"),
        ffi=_paths(table, "ffi"),
        trusted_backends=_paths(table, "trusted-backends"),
        imports=imports,
        typing=typing,
        # boxed:begin
        fallback=fallback,
        island=island,
        # boxed:end
        dependency_source=dependency_source,
    )


def _project_table(data: Dict[str, Any], origin: Path) -> Dict[str, Any] | None:
    if not thas(data, 'tool'):
        return None
    tool: Dict[str, Any] = tacc(data, 'tool')
    if not isinstance(tool, dict):
        raise ConfigError(f"{origin}: [tool] must be a table")
    if not thas(tool, 'pyscriptc'):
        return None
    table: Dict[str, Any] = tacc(tool, 'pyscriptc')
    if not isinstance(table, dict):
        raise ConfigError(f"{origin}: [tool.pyscriptc] must be a table")
    return table


def _deps_of(meta: Dict[str, Any]) -> tuple[str | None, tuple[str, ...]]:
    requires: str | None = None
    if thas(meta, 'requires-python'):
        req_val: str = tacc(meta, 'requires-python')
        if not isinstance(req_val, str):
            raise ConfigError("PEP 723 `requires-python` must be a string")
        requires = req_val
    if not thas(meta, 'dependencies'):
        empty_deps: list[str] = []
        return requires, tuple(empty_deps)
    deps_val: list[str] = tacc(meta, 'dependencies')
    if not isinstance(deps_val, list):
        raise ConfigError("PEP 723 `dependencies` must be a list of requirement strings")
    deps_list: list[str] = []
    for item in deps_val:
        if not isinstance(item, str):
            raise ConfigError("PEP 723 `dependencies` must be a list of requirement strings")
        deps_list.append(item)
    return requires, tuple(deps_list)


def _read_script_meta(script: Path) -> dict[str, Any]:
    parsed: dict[str, Any] | None = None
    try:
        parsed = read_pep723(script.read_text(encoding="utf-8"))
    except OSError:
        return {}
    if parsed is None:
        return {}
    return parsed


def load_config(source: Path) -> Config:
    """Resolve config for a source file or directory; never raises when absent."""
    start = source.resolve()
    start_dir = start if start.is_dir() else start.parent
    project: Config | None = None
    directory = start_dir
    while True:
        candidate = directory / "pyscriptc.toml"
        if candidate.is_file():
            data = _toml(candidate)
            if thas(data, 'pyscriptc'):
                table: dict[str, Any] = tacc(data, 'pyscriptc')
            else:
                table = data
            if not isinstance(table, dict):
                raise ConfigError(f"{candidate}: [pyscriptc] must be a table")
            project = _from_table(table, candidate, "pyscriptc.toml")
            break
        candidate = directory / "pyproject.toml"
        if candidate.is_file():
            ptable = _project_table(_toml(candidate), candidate)
            if ptable is not None:
                project = _from_table(ptable, candidate, "pyproject.toml")
                break
        if directory.parent == directory:
            break
        directory = directory.parent
    meta: dict[str, Any] = {}
    meta_source = "default"
    meta_project: Config | None = None
    if start.is_file() and start.suffix == ".py":
        meta = _read_script_meta(start)
        if meta:
            meta_source = "pep723"
            meta_table = _project_table(meta, start)
            if meta_table is not None:
                meta_project = _from_table(meta_table, start, "pep723")
    if project is None and not meta:
        return Config(origin=None, source="default")
    requires, deps = _deps_of(meta)
    if project is None and meta_project is not None:
        return Config(
            origin=meta_project.origin,
            source=meta_project.source,
            entry=meta_project.entry,
            src=meta_project.src,
            checker=meta_project.checker,
            driver=meta_project.driver,
            target=meta_project.target,
            fail_on=meta_project.fail_on,
            stub_path=meta_project.stub_path,
            ffi=meta_project.ffi,
            imports=meta_project.imports,
            typing=meta_project.typing,
            requires_python=requires,
            dependencies=deps,
            dependency_source=meta_project.dependency_source,
        )
    if project is None:
        return Config(origin=start, source=meta_source, requires_python=requires, dependencies=deps)
    if meta:
        merged_imports: dict[str, str] = {}
        if meta_project is not None:
            for k, v in meta_project.imports.items():
                tset(merged_imports, k, v)
        for k, v in project.imports.items():
            tset(merged_imports, k, v)
        merged_typing: dict[str, Any] = {}
        if meta_project is not None:
            for k, v in meta_project.typing.items():
                tset(merged_typing, k, v)
        for k, v in project.typing.items():
            tset(merged_typing, k, v)
        empty_paths: tuple[str, ...] = _as_tuple([])
        return Config(
            origin=project.origin,
            source=project.source,
            entry=project.entry or (meta_project.entry if meta_project else None),
            src=project.src or (meta_project.src if meta_project else empty_paths),
            checker=project.checker or (meta_project.checker if meta_project else None),
            driver=project.driver or (meta_project.driver if meta_project else None),
            target=project.target or (meta_project.target if meta_project else None),
            fail_on=project.fail_on or (meta_project.fail_on if meta_project else None),
            stub_path=project.stub_path or (meta_project.stub_path if meta_project else empty_paths),
            ffi=project.ffi or (meta_project.ffi if meta_project else empty_paths),
            imports=merged_imports,
            typing=merged_typing,
            requires_python=requires,
            dependencies=deps,
            dependency_source=project.dependency_source or (meta_project.dependency_source if meta_project else None),
        )
    return project


def apply_to_args(config: Config, args: Any) -> list[str]:
    """Fill unset CLI flags from config; explicit flags win.

    Returns note lines for the compile log. Mutates `args` in place.
    """
    notes: list[str] = []
    for attr, value in (
        ("checker", config.checker),
        ("driver", config.driver),
        ("target", config.target),
        ("fail_on", config.fail_on),
    ):
        if value is None or not hasattr(args, attr):
            continue
        if getattr(args, attr, None) is None:
            setattr(args, attr, value)
    if config.source != "default":
        notes.append(f"note: config from {config.origin} ({config.source})")
    if config.requires_python is not None:
        notes.append(f"note: requires-python {config.requires_python}")
    # boxed:begin
    if hasattr(args, "embed_python") and getattr(args, "embed_python", None) is None:
        island_embed = config.island_embed()
        if island_embed is not None:
            args.embed_python = island_embed
    if hasattr(args, "embed_stdlib") and getattr(args, "embed_stdlib", None) is None:
        island_stdlib = config.island_stdlib()
        if island_stdlib is not None:
            args.embed_stdlib = island_stdlib
    if hasattr(args, "island_engine") and getattr(args, "island_engine", None) is None:
        island_engine = config.island_engine()
        if island_engine is not None:
            args.island_engine = island_engine
    if hasattr(args, "allow_host_libpython") and not getattr(args, "allow_host_libpython", False):
        if config.island_allow_host_libpython():
            args.allow_host_libpython = True
    # boxed:end
    return notes
