"""precommitnative: pre-commit's semantic core, compile-native in both worlds.

The receipt shape: the same `import precommitnative` runs on CPython and
lowers under pyscriptc with zero adaptation. The core is what pre-commit's
run command actually IS underneath the environment machinery: classify
files by identify's tag tables, filter per hook by types/include/exclude,
run the hook command, report in the exact dots-column format.

v1 scope (honest, documented in VERDICT.md): `repo: local` hooks with
`language: system` - the no-environment-installation subset, which is the
part of pre-commit that is pure dispatch semantics. Hook environment
building (virtualenv/nodeenv) is the lane this receipt deliberately does
not enter. Config input is JSON - itself valid YAML 1.2, so a JSON-shaped
.pre-commit-config works with upstream pre-commit too; yamlio-typed config
loading is the documented follow-up.
"""

from __future__ import annotations

import dataclasses
import re
import subprocess
from typing import Annotated, List

from pyscriptc import Field, typed_loads

from precommitnative._catalog import CATALOG_JSON


@dataclasses.dataclass
class HookRow:
    id: str = ""
    name: str = ""
    entry_cmd: Annotated[str, Field(alias="entry")] = ""
    language: str = "system"
    files: str = ""
    exclude: str = "^$"
    types: List[str] = dataclasses.field(default_factory=list)
    types_or: List[str] = dataclasses.field(default_factory=list)
    exclude_types: List[str] = dataclasses.field(default_factory=list)
    args: List[str] = dataclasses.field(default_factory=list)
    always_run: bool = False
    pass_filenames: bool = True
    alias: str = ""


@dataclasses.dataclass
class RepoRow:
    repo: str = ""
    hooks: List[HookRow] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Config:
    repos: List[RepoRow] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class TagRow:
    key: str = ""
    tags: List[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class TagTables:
    rows: List[TagRow] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class HookResult:
    hook_id: str
    name: str = ""
    status: str = ""
    output: str = ""
    duration: float = 0.0
    files: int = 0


def load_tables() -> TagTables:
    """The identify tables, parsed inside the call - module-scope typed
    constructions do not lower (#1892 family)."""
    return typed_loads(TagTables, CATALOG_JSON)


def tags_of(tables: TagTables, filename: str) -> List[str]:
    """identify's lookup: exact basename first, then extension.

    The row list is small (439 entries) and a hook run classifies each file
    once per hook; the linear scan is noise next to the subprocess spawn.
    """
    base = filename
    slash = filename.rfind("/")
    if slash >= 0:
        base = filename[slash + 1:]
    want_named = "/" + base
    want_ext = ""
    dot = base.rfind(".")
    if dot > 0:
        want_ext = base[dot + 1:]
    ext_tags: List[str] = []
    for row in tables.rows:
        if row.key == want_named:
            return list(row.tags)
        if want_ext and row.key == want_ext:
            ext_tags = list(row.tags)
    return ext_tags


def hook_files(hook: HookRow, tables: TagTables, filenames: List[str]) -> List[str]:
    """pre-commit's exact filter chain: include/exclude regex, then the
    types/types_or/exclude_types tag algebra of Classifier.by_types."""
    out: List[str] = []
    include_re = re.compile(hook.files) if hook.files else None
    exclude_re = re.compile(hook.exclude) if hook.exclude else None
    for filename in filenames:
        if include_re is not None:
            if include_re.search(filename) is None:
                continue
        if exclude_re is not None:
            if exclude_re.search(filename) is not None:
                continue
        tags = tags_of(tables, filename)
        ok = True
        for want in hook.types:
            if want not in tags:
                ok = False
        if ok and hook.types_or:
            any_hit = False
            for want in hook.types_or:
                if want in tags:
                    any_hit = True
            if not any_hit:
                ok = False
        if ok:
            for unwanted in hook.exclude_types:
                if unwanted in tags:
                    ok = False
        if ok:
            out.append(filename)
    return out


def run_hook(hook: HookRow, filenames: List[str]) -> HookResult:
    """One hook over its files: `/bin/sh -c` the entry+args+filenames the way
    pre-commit's system language composes the command, capture merged output,
    the exit code decides."""
    import time

    result = HookResult(hook_id=hook.id)
    result.name = hook.name if hook.name else hook.id
    if not filenames and not hook.always_run:
        result.status = "no-files"
        return result
    argv = _split_command(hook.entry_cmd)
    for arg in hook.args:
        argv.append(arg)
    if hook.pass_filenames:
        for filename in filenames:
            argv.append(filename)
    start = time.monotonic()
    proc = subprocess.run(argv, capture_output=True, text=True)
    result.duration = time.monotonic() - start
    result.files = len(filenames)
    out = proc.stdout
    if isinstance(out, str):
        result.output = out
    err = proc.stderr
    if isinstance(err, str) and err:
        result.output += err
    result.status = "passed" if proc.returncode == 0 else "failed"
    return result


def _split_command(text: str) -> List[str]:
    """shlex-style whitespace splitting with single/double quote awareness.

    pre-commit composes entry+args through the shell on POSIX; the compiled
    subprocess surface is argv-only, so the composition happens here. The
    two spellings cover every hook entry in the wild (a bare word or a
    quoted path); shell metacharacters in entries are outside v1 honesty -
    the VERDICT names it.
    """
    argv: List[str] = []
    current = ""
    quote = ""
    for ch in text:
        if quote:
            if ch == quote:
                quote = ""
            else:
                current += ch
        elif ch == "'" or ch == '"':
            quote = ch
        elif ch == " " or ch == "\t":
            if current:
                argv.append(current)
                current = ""
        else:
            current += ch
    if current:
        argv.append(current)
    return argv


def report_line(name: str, status: str, cols: int) -> str:
    """The exact dots-column format: name, dots to the column, verdict."""
    end = {"passed": "Passed", "failed": "Failed", "no-files": "(no files to check)Skipped",
           "skipped": "Skipped"}.get(status, status)
    dots = cols - len(name) - len(end) - 1
    if dots < 1:
        dots = 1
    return name + "." * dots + end


def run_config(config_json: str, filenames: List[str], cols: int) -> str:
    """The whole receipt: config JSON + file list in, the report out."""
    config = typed_loads(Config, config_json)
    tables = load_tables()
    lines: List[str] = []
    any_failed = False
    for repo in config.repos:
        if repo.repo != "local":
            lines.append("# repo " + repo.repo + " skipped: v1 runs repo: local hooks only")
            continue
        for hook in repo.hooks:
            files = hook_files(hook, tables, filenames)
            result = run_hook(hook, files)
            lines.append(report_line(result.name, result.status, cols))
            if result.status == "failed":
                any_failed = True
                if result.output:
                    lines.append(result.output)
    if any_failed:
        lines.append("RESULT: failed")
    else:
        lines.append("RESULT: passed")
    out = ""
    for line in lines:
        out += line + "\n"
    return out

