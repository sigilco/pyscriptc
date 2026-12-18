# SPDX-License-Identifier: Apache-2.0
"""Dependency input discovery: which declared source a compile or `deps` consumes.

Every consumer of a project's dependencies starts here, so the `deps` command,
compile-from-source roots, data staging, coverage and the run cache agree on
one answer. This module only reads files: it never touches the network, never
runs uv and never runs a build backend. `deps.resolve` turns the `Selection`
it returns into a locked package list.

Inputs, by the name the `dependency-source` config key and the report use:

- `pep723`: the `# /// script` block of a script.
- `uv.lock`: uv's lock, beside the project or at its workspace root (or the
  `<script>.lock` of a PEP 723 script).
- `pylock.toml`: a standard PEP 751 lock.
- `pyproject.toml`: `[project].dependencies`.
- `requirements.in` and `requirements.txt`.

Lock artifacts win over loose manifests. Two lock artifacts, or loose manifests
that declare different sets, are ambiguous (PS3103) and never guessed between.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pyscriptc.config import ConfigError, load_config, project_roots, read_pep723
from pyscriptc.errors import SpikeError
from pyscriptc.tacc import tacc, tget, thas, tset

DEPS_CODE = "PS3101"
AMBIGUOUS_CODE = "PS3103"
STALE_CODE = "PS3104"

PEP723 = "pep723"
PYPROJECT = "pyproject.toml"
UV_LOCK = "uv.lock"
PYLOCK = "pylock.toml"
REQUIREMENTS_IN = "requirements.in"
REQUIREMENTS_TXT = "requirements.txt"
AUTO = "auto"
NONE = "none"

# Input kinds a `Selection` carries (the report's `provenance.kind`).
KIND_PEP723 = "pep723"
KIND_PYPROJECT = "pyproject"
KIND_UV_LOCK = "uv.lock"
KIND_PYLOCK = "pylock"
KIND_REQUIREMENTS = "requirements"
KIND_NONE = "none"

LOOSE_KINDS = (KIND_PEP723, KIND_PYPROJECT, KIND_REQUIREMENTS)

# Auto precedence among loose manifests that declare the same set.
LOOSE_ORDER = (PYPROJECT, REQUIREMENTS_IN, REQUIREMENTS_TXT)

NAME_RE = re.compile(r"^\s*([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)")
_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_SCHEME_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://|(git|hg|svn|bzr)\+")
_PYLOCK_RE = re.compile(r"pylock(\.[^.]+)?\.toml")
_ARCHIVE_SUFFIXES = (".whl", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz", ".zip", ".tar")
_NO_BUILD = "pyscriptc never builds from source and never runs a build backend"


class DepsError(SpikeError):
    """A dependency input, lock or wheel that cannot be used."""

    def __init__(self, message: str, code: str = DEPS_CODE) -> None:
        super().__init__(code, message)


class AmbiguousSourceError(DepsError):
    """More than one dependency source and no rule picks one (PS3103)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, AMBIGUOUS_CODE)


class StaleLockError(DepsError):
    """A lock artifact that disagrees with the manifest beside it (PS3104)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, STALE_CODE)


def normalize_name(name: str) -> str:
    """PEP 503 normalised project name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_name(requirement: str) -> str:
    match = NAME_RE.match(requirement)
    if match is None:
        raise DepsError(f"cannot read a project name from requirement {requirement!r}")
    name: str | None = match.group(1)
    if name is None:
        raise DepsError(f"cannot read a project name from requirement {requirement!r}")
    return normalize_name(name)


@dataclass(frozen=True)
class Selection:
    """The one dependency input a source resolves to, before any resolution."""

    kind: str
    origin: Path  # the file that declares the dependencies (or the lock itself)
    project_dir: Path
    script: Path | None = None  # set when the input belongs to one PEP 723 script
    manifest: Path | None = None
    lock: Path | None = None  # the lock artifact consumed; None for loose manifests
    requirements: tuple[str, ...] = ()  # declared direct requirements
    requires_python: str | None = None
    requirement_files: tuple[Path, ...] = ()  # include closure, entry file first
    package: str | None = None  # the project's own distribution name
    shadowed: tuple[str, ...] = ()  # sources present and not used
    explicit: bool = False  # the user named it (argument or config)

    def input_files(self) -> list[Path]:
        """Every file whose content decides the result, deduplicated, in order."""
        found: list[Path] = []
        for one in (self.script, self.manifest, *self.requirement_files, self.lock):
            if one is not None and one.is_file() and one not in found:
                found.append(one)
        return found


def fingerprint(selection: Selection) -> str:
    """A digest of the selected input kind and the content of its input files."""
    digest = hashlib.sha256(selection.kind.encode())
    for path in selection.input_files():
        digest.update(b"\0" + str(path).encode() + b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


# ---------------------------------------------------------------- parsing


def _load_toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise DepsError(f"{path}: cannot read: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise DepsError(f"{path}: invalid TOML: {exc}") from exc


def check_requirement(requirement: str, where: str) -> None:
    """Refuse a requirement that could only be satisfied by building from source.

    Registry requirements and `name @ https://.../x.whl` pass. Paths, VCS and
    other URLs and local archives are refused before uv sees them, so no input
    form can reach a build backend.
    """
    spec = requirement.strip()
    head = spec.split(" ;", 1)[0].split(";", 1)[0].strip()
    url = ""
    if _SCHEME_RE.match(head):
        url = head
    elif thas(head, "@"):
        url = head.split("@", 1)[1].strip()
    elif (
        head.startswith((".", "/", "~"))
        or thas(head, "/")
        or thas(head, "\\")
        or head.lower().endswith(_ARCHIVE_SUFFIXES)
    ):
        raise DepsError(f"{where}: local path requirement {spec!r} is refused; {_NO_BUILD}")
    if url:
        target = url.split("#", 1)[0]
        if not (target.startswith("https://") and target.endswith(".whl")):
            raise DepsError(
                f"{where}: direct reference {spec!r} is refused (only https wheel URLs are accepted); {_NO_BUILD}"
            )
        if url == head:
            return
    requirement_name(spec)


def _requirement_list(value: Any, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise DepsError(f"{where} must be a list of requirement strings")
    return tuple(value)


def _check_buildless(requirements: tuple[str, ...], where: str) -> None:
    """Vet a loose manifest before uv resolves it.

    A lock input is not vetted here: its source-tree entries are classified on
    the `sdist` lane and never built.
    """
    for item in requirements:
        check_requirement(item, where)


@dataclass(frozen=True)
class RequirementFile:
    """A requirements file with its `-r` and `-c` includes followed."""

    requirements: tuple[str, ...]
    constraints: tuple[str, ...]
    options: tuple[str, ...]
    files: tuple[Path, ...]


def _logical_lines(text: str) -> list[str]:
    """Lines with backslash continuations joined and comments removed."""
    joined: list[str] = []
    pending = ""
    for raw in text.splitlines():
        if raw.endswith("\\") and not raw.lstrip().startswith("#"):
            pending += raw[:-1] + " "
            continue
        line = pending + raw
        pending = ""
        line = re.sub(r"(^|\s)#.*$", "", line).strip()
        if line:
            joined.append(line)
    if pending.strip():
        joined.append(pending.strip())
    return joined


def _option(line: str, short: str, long: str) -> str | None:
    """The value of `-r X`, `-rX`, `--requirement X` or `--requirement=X`."""
    if line.startswith(long):
        rest = line[len(long) :]
        if rest and rest[0] not in " \t=":
            return None
        return rest.lstrip(" \t=").strip()
    if line.startswith(short) and not line.startswith("--"):
        return line[len(short) :].lstrip(" \t=").strip()
    return None


def _include_path(value: str, parent: Path) -> Path:
    if not value:
        raise DepsError(f"{parent}: an include option without a file name")
    if thas(value, "://"):
        raise DepsError(f"{parent}: remote include {value!r} is refused; vendor the file")

    def expand(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in os.environ:
            raise DepsError(f"{parent}: include {value!r} names the unset variable {name}")
        return os.environ[name]

    path = (parent.parent / _ENV_RE.sub(expand, value)).resolve()
    if not path.is_file():
        raise DepsError(f"{parent}: included file {value!r} not found")
    return path


def read_requirements(path: Path) -> RequirementFile:
    """Parse a requirements file and everything it includes.

    `-r` includes add requirements, `-c` includes add constraints (and an
    include inside a constraints file stays a constraint). Paths resolve
    against the including file. Editable and local installs are refused.
    Index and format options are recorded and left to uv.
    """
    requirements: list[str] = []
    constraints: list[str] = []
    options: list[str] = []
    files: list[Path] = []
    seen: set[tuple[Path, bool]] = set()

    def visit(current: Path, constraint: bool) -> None:
        if (current, constraint) in seen:
            return
        seen.add((current, constraint))
        if current not in files:
            files.append(current)
        try:
            text = current.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise DepsError(f"{current}: cannot read: {exc}") from exc
        for line in _logical_lines(text):
            include = _option(line, "-r", "--requirement")
            if include is not None:
                visit(_include_path(include, current), constraint)
                continue
            include = _option(line, "-c", "--constraint")
            if include is not None:
                visit(_include_path(include, current), True)
                continue
            if _option(line, "-e", "--editable") is not None:
                raise DepsError(f"{current}: editable requirement {line!r} is refused; {_NO_BUILD}")
            if line.startswith("-"):
                options.append(line)
                continue
            spec = re.split(r"\s+--", line, maxsplit=1)[0].strip()
            check_requirement(spec, str(current))
            (constraints if constraint else requirements).append(spec)

    visit(path.resolve(), False)
    return RequirementFile(tuple(requirements), tuple(constraints), tuple(options), tuple(files))


@dataclass(frozen=True)
class _Project:
    """What a pyproject.toml declares about dependencies."""

    path: Path
    dependencies: tuple[str, ...] | None  # None: no `[project].dependencies` key
    requires_python: str | None
    name: str | None


def _read_project(path: Path) -> _Project:
    data = _load_toml(path)
    table = tget(data, "project", {})
    if not isinstance(table, dict):
        raise DepsError(f"{path}: [project] must be a table")
    dependencies: tuple[str, ...] | None = None
    if thas(table, "dependencies"):
        dependencies = _requirement_list(tacc(table, "dependencies"), "[project].dependencies")
    wants = tget(table, "requires-python")
    name = tget(table, "name")
    return _Project(path, dependencies, wants, normalize_name(name) if isinstance(name, str) else None)


# ---------------------------------------------------------------- discovery


def _beyond_home(directory: Path) -> bool:
    home = Path.home().resolve()
    return directory == home or directory in home.parents


def find_project_dir(start: Path) -> Path | None:
    """The nearest directory at or above `start` that declares dependencies.

    `pyproject.toml`, `uv.lock` and `pylock.toml` mark a project anywhere.
    Requirements files count in `start` itself or at a repository root. The walk
    stops at a repository root and never searches the home directory or above
    it (unless `start` is that directory).
    """
    for index, directory in enumerate([start, *start.parents]):
        if index and _beyond_home(directory):
            return None
        repository = (directory / ".git").exists()
        if any((directory / name).is_file() for name in (PYPROJECT, UV_LOCK, PYLOCK)):
            return directory
        if index == 0 or repository:
            if any((directory / name).is_file() for name in (REQUIREMENTS_IN, REQUIREMENTS_TXT)):
                return directory
        if repository:
            return None
    return None


def _glob_matches(root: Path, patterns: Any, member: Path) -> bool:
    if not isinstance(patterns, list):
        return False
    for pattern in patterns:
        if not isinstance(pattern, str):
            continue
        cleaned = pattern.rstrip("/")
        if not any(ch in cleaned for ch in "*?["):
            if (root / cleaned).resolve() == member:
                return True
            continue
        if any(found.resolve() == member for found in root.glob(cleaned)):
            return True
    return False


def workspace_root(project_dir: Path) -> Path | None:
    """The root of the uv workspace `project_dir` is a member of, else None."""
    if not (project_dir / PYPROJECT).is_file():
        return None
    for parent in project_dir.parents:
        if _beyond_home(parent):
            return None
        pyproject = parent / PYPROJECT
        if pyproject.is_file():
            tool = tget(_load_toml(pyproject), "tool", {})
            uv = tget(tool, "uv", {}) if isinstance(tool, dict) else {}
            workspace = tget(uv, "workspace") if isinstance(uv, dict) else None
            if isinstance(workspace, dict):
                if _glob_matches(parent, tget(workspace, "exclude"), project_dir):
                    return None
                return parent if _glob_matches(parent, tget(workspace, "members"), project_dir) else None
        if (parent / ".git").exists():
            return None
    return None


def _uv_lock_of(project_dir: Path) -> Path | None:
    own = project_dir / UV_LOCK
    if own.is_file():
        return own
    root = workspace_root(project_dir)
    if root is not None and (root / UV_LOCK).is_file():
        return root / UV_LOCK
    return None


def _classify_file(path: Path) -> str | None:
    """The source name a file stands for, judged by its file name."""
    if path.name in (PYPROJECT, UV_LOCK):
        return path.name
    if _PYLOCK_RE.fullmatch(path.name):
        return PYLOCK
    if path.suffix == ".txt":
        return REQUIREMENTS_TXT
    if path.suffix == ".in":
        return REQUIREMENTS_IN
    return None


def _loose_key(selection: Selection) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """The declared set of a loose manifest, in a comparable spelling."""

    def canonical(items: tuple[str, ...]) -> tuple[str, ...]:
        found: set[str] = set()
        for item in items:
            compact = "".join(item.split())
            match = NAME_RE.match(compact)
            if match is not None:
                compact = normalize_name(match.group(1)) + compact[match.end(1) :]
            found.add(compact)
        return tuple(sorted(found))

    constraints: tuple[str, ...] = ()
    options: tuple[str, ...] = ()
    if selection.kind == KIND_REQUIREMENTS:
        parsed = read_requirements(selection.requirement_files[0])
        constraints, options = parsed.constraints, parsed.options
    return canonical(selection.requirements), canonical(constraints), tuple(sorted(options))


class _Candidates:
    """The dependency sources present in one project directory."""

    def __init__(self, project_dir: Path) -> None:
        self.project_dir = project_dir
        pyproject = project_dir / PYPROJECT
        self.project = _read_project(pyproject) if pyproject.is_file() else None
        self.present: list[str] = []
        self.uv_lock = _uv_lock_of(project_dir)
        if self.uv_lock is not None:
            self.present.append(UV_LOCK)
        if (project_dir / PYLOCK).is_file():
            self.present.append(PYLOCK)
        if self.project is not None and self.project.dependencies is not None:
            self.present.append(PYPROJECT)
        for name in (REQUIREMENTS_IN, REQUIREMENTS_TXT):
            if (project_dir / name).is_file():
                self.present.append(name)

    def build(self, name: str, path: Path | None = None) -> Selection:
        """The selection of source `name`, at `path` when the user named a file."""
        project = self.project
        manifest = project.path if project is not None else None
        declared = project.dependencies if project is not None and project.dependencies is not None else ()
        wants = project.requires_python if project is not None else None
        package = project.name if project is not None else None
        if name == UV_LOCK:
            lock = path or self.uv_lock
            if lock is None or not lock.is_file():
                raise DepsError(f"{self.project_dir}: no uv.lock beside the project or at its workspace root")
            if manifest is None:
                raise DepsError(f"{lock}: uv.lock needs the pyproject.toml it locks in {self.project_dir}")
            return Selection(
                KIND_UV_LOCK,
                manifest,
                self.project_dir,
                manifest=manifest,
                lock=lock,
                requirements=declared,
                requires_python=wants,
                package=package,
            )
        if name == PYLOCK:
            lock = path or self.project_dir / PYLOCK
            if not lock.is_file():
                raise DepsError(f"{lock}: not found")
            return Selection(
                KIND_PYLOCK,
                manifest or lock,
                self.project_dir,
                manifest=manifest,
                lock=lock,
                requirements=declared,
                requires_python=wants,
                package=package,
            )
        if name == PYPROJECT:
            if project is None:
                raise DepsError(f"{path or self.project_dir / PYPROJECT}: not found")
            _check_buildless(declared, "[project].dependencies")
            return Selection(
                KIND_PYPROJECT,
                project.path,
                self.project_dir,
                manifest=project.path,
                requirements=declared,
                requires_python=wants,
                package=package,
            )
        target = (path or self.project_dir / name).resolve()
        if not target.is_file():
            raise DepsError(f"{target}: not found")
        parsed = read_requirements(target)
        return Selection(
            KIND_REQUIREMENTS,
            target,
            self.project_dir,
            manifest=target,
            requirements=parsed.requirements,
            requires_python=wants,
            requirement_files=parsed.files,
            package=package,
        )

    def automatic(self) -> Selection:
        """Locks first, then loose manifests; never a guess between two."""
        locks = [name for name in self.present if name in (UV_LOCK, PYLOCK)]
        if len(locks) > 1:
            raise _ambiguous(self.project_dir, locks, "lock artifacts")
        if locks:
            return _with_shadowed(self.build(locks[0]), [n for n in self.present if n != locks[0]])
        loose = [name for name in LOOSE_ORDER if name in self.present]
        if not loose:
            if self.project is not None:
                return self.build(PYPROJECT)
            return Selection(KIND_NONE, self.project_dir, self.project_dir)
        built = [self.build(name) for name in loose]
        if len({_loose_key(one) for one in built}) > 1:
            raise _ambiguous(self.project_dir, loose, "manifests declaring different dependencies")
        return _with_shadowed(built[0], loose[1:])


def _ambiguous(project_dir: Path, names: list[str], what: str) -> AmbiguousSourceError:
    return AmbiguousSourceError(
        f"{project_dir}: ambiguous dependency sources: {', '.join(names)} are {what}; "
        f'pick one with `dependency-source = "{names[0]}"` in [tool.pyscriptc] (or pyscriptc.toml)'
    )


def _with_shadowed(selection: Selection, shadowed: list[str]) -> Selection:
    values = dict(vars(selection))
    tset(values, "shadowed", tuple(shadowed))
    return Selection(**values)


def _as_explicit(selection: Selection) -> Selection:
    values = dict(vars(selection))
    tset(values, "explicit", True)
    return Selection(**values)


def _select_project(start: Path, override: str | None, base: Path | None) -> Selection:
    """The selection of the project that owns directory `start`."""
    if override == NONE:
        return Selection(KIND_NONE, start, start, explicit=True)
    project_dir = find_project_dir(start)
    candidates = _Candidates(project_dir or start)
    if override is None or override == AUTO:
        if project_dir is None:
            return Selection(KIND_NONE, start, start)
        return candidates.automatic()
    if override == PEP723:
        raise DepsError(f"dependency-source = {override!r}, but {start} has no PEP 723 script block to read")
    used = override
    if override in (UV_LOCK, PYLOCK, PYPROJECT, REQUIREMENTS_IN, REQUIREMENTS_TXT):
        if override not in candidates.present and override != PYPROJECT:
            raise DepsError(f"dependency-source = {override!r}, but {candidates.project_dir} has no {override}")
        chosen = candidates.build(override)
    else:
        path = ((base or candidates.project_dir) / override).resolve()
        name = _classify_file(path)
        if name is None or not path.is_file():
            raise DepsError(f"dependency-source = {override!r}: {path} is not a dependency file")
        if name in (UV_LOCK, PYPROJECT):
            candidates = _Candidates(path.parent)
        chosen = candidates.build(name, path)
        used = path.name if path.parent == candidates.project_dir else ""
    others = [n for n in candidates.present if n != used]
    return _as_explicit(_with_shadowed(chosen, others))


def script_block(source: Path) -> dict[str, Any] | None:
    """The PEP 723 block of a script file, None when it has none."""
    try:
        text = source.read_text(encoding="utf-8")
        return read_pep723(text)
    except (OSError, UnicodeDecodeError) as exc:
        raise DepsError(f"{source}: cannot read: {exc}") from exc
    except ConfigError as exc:
        raise DepsError(str(exc)) from exc


def _block_override(block: dict[str, Any]) -> str | None:
    tool = tget(block, "tool", {})
    table = tget(tool, "pyscriptc", {}) if isinstance(tool, dict) else {}
    value = tget(table, "dependency-source") if isinstance(table, dict) else None
    return value if isinstance(value, str) else None


def configured_override(source: Path) -> tuple[str | None, Path | None]:
    """The project config's `dependency-source` and the directory it is relative to."""
    config = load_config(source)
    base = config.origin.parent if config.origin is not None else None
    return config.dependency_source, base


def discover(source: Path) -> Selection:
    """The dependency selection of a script, a directory, a manifest or a lock.

    A file the user names (a requirements file, a pylock or uv.lock) is its own
    selection. A script with a PEP 723 block stands alone, as PEP 723 says:
    project dependencies and the project's `dependency-source` do not apply to
    it. Everything else resolves through the owning project directory.
    """
    source = source.resolve()
    if source.is_dir():
        override, base = configured_override(source)
        return _select_project(source, override, base)
    if not source.is_file():
        raise DepsError(f"{source}: not found (expected a script, a project directory or a dependency file)")
    if source.suffix != ".py":
        if source.name == PYPROJECT:
            override, base = configured_override(source)
            if override is None or override == AUTO:
                return _Candidates(source.parent).automatic()
            return _select_project(source.parent, override, base)
        name = _classify_file(source)
        if name is not None:
            return _as_explicit(_Candidates(source.parent).build(name, source))
    block = script_block(source)
    if block is None:
        override, base = configured_override(source)
        found = _select_project(source.parent, override, base)
        if found.kind == KIND_NONE and not found.explicit:
            return Selection(KIND_NONE, source, source.parent, script=source)
        return found
    own = _block_override(block)
    if own is not None and own not in (AUTO, PEP723):
        return _select_project(source.parent, own, source.parent)
    requirements = _requirement_list(tget(block, "dependencies"), "PEP 723 `dependencies`")
    lock = source.with_name(source.name + ".lock")
    if not lock.is_file():
        _check_buildless(requirements, "PEP 723 `dependencies`")
    return Selection(
        KIND_UV_LOCK if lock.is_file() else KIND_PEP723,
        source,
        source.parent,
        script=source,
        manifest=source,
        lock=lock if lock.is_file() else None,
        requirements=requirements,
        requires_python=tget(block, "requires-python"),
    )


# ---------------------------------------------------------------- activation


def _local_roots(source: Path) -> list[Path]:
    start = source if source.is_dir() else source.parent
    project_dir = find_project_dir(start)
    roots: list[Path] = [start]
    if project_dir is not None:
        for directory in start.parents:
            if directory == project_dir or project_dir in directory.parents:
                roots.append(directory)
        pyproject = project_dir / PYPROJECT
        if pyproject.is_file():
            roots.extend(project_dir / name for name in project_roots(pyproject))
    return roots


def _compat_only_import(statement: str) -> bool:
    """The statement is a from-import of `pyscriptc` carrying only the compat
    spellings (parse, dump, Field, AfterValidator)."""
    match = re.match(r"^from pyscriptc import (.+)$", statement)
    if not match:
        return False
    members = [part.strip().split(" as ")[0].strip() for part in match.group(1).split(",")]
    compat = {"parse", "dump", "Field", "AfterValidator"}
    return bool(members) and all(member in compat for member in members)


def imports_external_modules(source: Path) -> bool:
    """True when the program, followed through its local modules, imports one it does not ship.

    The stdlib and modules found beside the source or under the project's
    module roots are local. Anything else can only come from a dependency.
    """
    from pyscriptc.imports import collect_imports

    source = source.resolve()
    roots = _local_roots(source)
    queue: list[Path] = [source]
    seen: set[Path] = set()
    while queue:
        current = queue.pop()
        if current in seen:
            continue
        seen.add(current)
        for site in collect_imports(current):
            name: str = tacc(site, "name")
            if tacc(site, "level") > 0:
                if current.is_file():
                    queue.extend(sorted(current.parent.glob("*.py")))
                continue
            top = name.split(".", 1)[0]
            if not top or top in sys.stdlib_module_names:
                continue
            if top == "pyscriptc" and _compat_only_import(tacc(site, "statement")):
                # The compat spellings are intrinsic to the compiler — the
                # import the program carries for CPython's sake drops in the
                # lowering, so it is no dependency.
                continue
            from pyscriptc.stdlib_queue import PACK_MODULES

            if top in PACK_MODULES or name in PACK_MODULES:
                continue
            found = False
            for root in roots:
                module = root / f"{top}.py"
                package = root / top
                if module.is_file():
                    queue.append(module)
                    found = True
                    break
                if package.is_dir() and next(package.rglob("*.py"), None) is not None:
                    queue.append(package)
                    found = True
                    break
            if not found:
                return True
    return False


def activation(source: Path) -> Selection | None:
    """The selection a compile of `source` must resolve, None when it needs none.

    A PEP 723 script resolves what its block declares. A project source resolves
    only when the program imports something it does not ship, so a stdlib-only
    compile never reads a lock, runs uv or reports an ambiguity. The
    `dependency-source` key picks the source; it does not force a resolution.
    """
    source = source.resolve()
    block: dict[str, Any] | None = None
    if source.is_file():
        if source.suffix != ".py":
            return None
        block = script_block(source)
    elif not source.is_dir():
        return None
    if block is not None:
        own = _block_override(block)
        if own is None or own in (AUTO, PEP723):
            selection = discover(source)
            return selection if selection.requirements else None
    else:
        own = configured_override(source)[0]
    if own == NONE or not imports_external_modules(source):
        return None
    selection = discover(source)
    if selection.kind == KIND_NONE:
        return None
    if selection.kind in LOOSE_KINDS and not selection.requirements:
        return None
    return selection
