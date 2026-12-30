"""Compiler debug mode.

`--debug` (or `PYSC_DEBUG`) prints a compact per-stage table to stderr.
`--debug timings` prints only that table (the retired `--timings` flag's
shape). `--debug-dir DIR` additionally writes the
intermediate artifacts the agent needs to inspect a compile: the lowered
module (`ir.json`), the emitted LLVM text (`out.ll`), the exact cc command
lines (`cc.sh`), and a machine-readable `summary.json` (which always carries
per-stage wall times in `timings`). Debug output never touches the IR or the
emitted text.

"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from pyscriptc.emit._ir import (
    _has,
    _items,
    _kind_or_none,
    _name_list,
    _node_name,
    _opt_int,
    _opt_span,
    _opt_str,
    _opt_str_or_none,
)
from pyscriptc.island_engine import EngineSummary
from pyscriptc.tacc import tacc, tget, thas, tset
from pyscriptc.tirserde import node_to_dict

# The `noinfer` topic takes the inference engine out of a compile (issue
# #1305). It is a developer bisect tool, not a user switch: it is not in
# `--help`, it is documented only in `.agents/docs/debug.md`, and it is
# never silent (the stages row and `summary.json` record that the engine
# was disabled). The owner direction ships no `--no-infer` option and no
# user-facing escape hatch (see
# `.agents/docs/design/inference-default-on-and-debug-switch.md`).
_NOINFER_TOPIC = "noinfer"

_TOPICS = {"stages", "timings", "fences", "cc", "paths", "verify", "mir", "all", _NOINFER_TOPIC}


def parse_topics(value: str | None) -> set[str]:
    """A `--debug`/`PYSC_DEBUG` value: empty means `stages,verify`, else a comma list."""
    if value is None or not value.strip() or value.strip() in ("1", "true", "on"):
        return {"stages", "verify"}
    topics = {topic.strip() for topic in value.split(",") if topic.strip()}
    unknown = topics - _TOPICS
    if unknown:
        raise ValueError(f"unknown debug topic(s): {', '.join(sorted(unknown))}")
    # Issue #2369: `timings` is the user spelling of the stages table, the
    # fold of the retired `--timings` flag into the --debug forms.
    if "timings" in topics:
        topics = (topics - {"timings"}) | {"stages"}
    return topics


def resolve(flag: str | None, debug_dir: str | None, timings: bool = False) -> Debug | None:
    """`--debug` wins over `PYSC_DEBUG`; `--debug-dir` alone also enables debug.

    `timings` asks for the per-stage wall-time table on its own.
    """
    value = flag if flag is not None else tget(os.environ, "PYSC_DEBUG")
    if flag is None and not value and debug_dir is None and not timings:
        return None
    topics: set[str] = parse_topics(value) if (flag is not None or (value is not None and value != "")) else set()
    if debug_dir is not None:
        # The dump is the point of `--debug-dir`: it carries the verification
        # verdicts, so the directory always turns the verifier on.
        topics.add("paths")
        topics.add("verify")
    if timings:
        topics.add("stages")
    return Debug(topics, None if debug_dir is None else Path(debug_dir))


class Debug:
    # The B11 MIR adapter record, set by the CLI only on the MIR lane:
    # lowered/adapter counts plus the per-function fallback records. The
    # bare annotation registers the field; `self.x: T = v` AnnAssigns do
    # not lower, so `__init__` assigns a plain `None`.
    mir_plan: dict[str, Any] | None
    # The island engine selection (issue #666): the validated descriptor
    # summary, or None when no engine was requested. Typed (attribute
    # access, no literal IR-key reads); serialized with `EngineSummary.as_dict`.
    engine_info: EngineSummary | None
    # The engine's language level (issue #668): the `major.minor` the
    # engine's capability manifest declares, or None when no engine with
    # a manifest was selected (the gate is then open).
    engine_level: str | None
    # The inference engine's record (issue #1317): whether the skip fast
    # path took the engine out of the compile, and how many pins and call
    # sites it produced. None when the compile ran no inference.
    infer_info: dict[str, Any] | None

    def __init__(self, topics: set[str], debug_dir: Path | None) -> None:
        self.topics = topics
        self.debug_dir = debug_dir
        # (name, milliseconds, primary): primary entries are the compile
        # stages, the others are the finer measurements inside a stage.
        self.entries: list[tuple[str, float, bool]] = []
        self.commands: list[list[str]] = []
        self._starts: list[float] = []
        # Per-stage metrics, recorded by `end` when the stage hands over the
        # module: wall ms (also in `entries`), ru_maxrss delta since the
        # previous peak, IR node count and function count.
        self.stage_stats: dict[str, dict[str, Any]] = {}
        self._rss_peak = _rss_kb()
        self._t0 = time.perf_counter()
        self.timings_map: dict[str, float] = _TimingSink(self)
        # Verification results, recorded by the compile pipeline when the
        # `verify` topic is on: the IR structural pass, the MIR structural
        # gate on the MIR lane, and the LLVM module verifier over the emitted text.
        self.ir_verifications: list[dict[str, Any]] = []
        self.mir_verifications: list[dict[str, Any]] = []
        self.llvm_verification: dict[str, Any] | None = None
        self.binding_info: dict[str, Any] | None = None
        self.mir_plan = None
        self.engine_info = None
        self.engine_level = None
        self.infer_info = None

    def set_binding(self, emitted: list[dict[str, Any]], skipped: list[tuple[str, str]]) -> None:
        self.binding_info = {
            "emitted": [_node_name(fn) for fn in emitted],
            "emittedCount": len(emitted),
            "skipped": [{"name": name, "reason": reason} for name, reason in skipped],
            "skippedCount": len(skipped),
        }

    def set_mir(self, lowered: int, records: list[dict[str, Any]]) -> None:
        # Records print sorted by module then function. `sorted(key=)`
        # does not lower on record elements, so the sort keys are plain
        # strings looked back up in a name map.
        keys: list[str] = []
        record_by_key: dict[str, dict[str, Any]] = {}
        for record in records:
            record_module: str = tacc(record, "module")
            record_fn: str = tacc(record, "function")
            key = record_module + "\x00" + record_fn
            keys.append(key)
            tset(record_by_key, key, record)
        ordered: list[dict[str, Any]] = []
        for key in sorted(keys):
            rec: dict[str, Any] = record_by_key[key]
            ordered.append(rec)
        plan: dict[str, Any] = {}
        tset(plan, "lowered", lowered)
        tset(plan, "adapter", len(ordered))
        tset(plan, "records", ordered)
        self.mir_plan = plan

    def wants(self, topic: str) -> bool:
        return thas(self.topics, "all") or topic in self.topics

    def begin(self, name: str) -> None:
        self._starts.append(time.perf_counter())

    def end(self, name: str, module: dict[str, Any] | None = None) -> None:
        ms = (time.perf_counter() - self._starts.pop()) * 1000.0
        self.entries.append((name, ms, True))
        rss = _rss_kb()
        # The node count walks the whole module IR - the largest trees of
        # the compile, counted once per stage - and only the stages render
        # and the debug-dir summary read it. A bare compile has neither
        # consumer, so the walk is skipped there (issue #1922).
        count_nodes = self.wants("stages") or self.debug_dir is not None
        tset(
            self.stage_stats,
            name,
            {
                "ms": round(ms, 3),
                "rssKb": max(rss - self._rss_peak, 0),
                "nodes": _count_nodes(module) if count_nodes else 0,
                "functions": 0 if module is None else len(_items(module, "functions")),
            },
        )
        self._rss_peak = max(self._rss_peak, rss)

    def add(self, name: str, ms: float) -> None:
        """Record a measurement taken inside a stage (parse, cc, link)."""
        self.entries.append((name, ms, False))

    def exclude(self, stage: str, inner: str) -> None:
        """Take `inner` out of `stage`, so the two do not double count.

        `lower` covers the whole lowering call; `parse` is the part of it that
        went into the Python parser. The stage keeps the remainder.
        """
        inner_ms: float | None = None
        for name, ms, primary in self.entries:
            if name == inner and not primary:
                inner_ms = ms
                break
        if inner_ms is None:
            return
        for index, (name, ms, primary) in enumerate(self.entries):
            if name == stage and primary:
                tset(self.entries, index, (name, max(ms - inner_ms, 0.0), primary))
                return

    @property
    def stages(self) -> list[tuple[str, float]]:
        """The primary stages, in order."""
        return [(name, ms) for name, ms, primary in self.entries if primary]

    def timings(self) -> dict[str, float]:
        """Stage name to wall milliseconds, in the order the stages ran."""
        return {name: round(ms, 3) for name, ms, _ in self.entries}

    def render(self, module: dict[str, Any] | None, outputs: dict[str, str]) -> str:
        lines: list[str] = []
        mir_plan = self.mir_plan
        if self.wants("stages"):
            lines.append("[debug] stage           ms    rssKB   nodes   funcs")
            for name, ms, primary in self.entries:
                stats = self.stage_stats.get(name) if primary else None
                if stats is None:
                    lines.append(f"[debug] {name:<12}{ms:>8.1f}")
                else:
                    rss = _opt_int(stats, "rssKb", 0)
                    nodes = _opt_int(stats, "nodes", 0)
                    funcs = _opt_int(stats, "functions", 0)
                    lines.append(f"[debug] {name:<12}{ms:>8.1f}{rss:>8}{nodes:>8}{funcs:>8}")
                if name == "emit_llvm" and mir_plan is not None:
                    mir_lowered: int = tacc(mir_plan, "lowered")
                    mir_adapter: int = tacc(mir_plan, "adapter")
                    lines.append(f"[debug] mir  lowered {mir_lowered}  adapter {mir_adapter}")
            total: float = (time.perf_counter() - self._t0) * 1000.0
            lines.append(f"[debug] {'total':<12}{total:>8.1f}")
        if mir_plan is not None and self.wants("mir"):
            records: list[dict[str, Any]] = tacc(mir_plan, "records")
            for record in records:
                record_module: str = tacc(record, "module")
                record_fn: str = tacc(record, "function")
                record_reason: str = tacc(record, "reason")
                lines.append(f"[debug] mir.adapter {record_module}:{record_fn}  {record_reason}")
        if module is not None and self.wants("stages"):
            lines.extend(_capability_lines(module))
        if module is not None and self.wants("fences"):
            fences = _items(module, "fences")
            lines.append(f"[debug] fences: {len(fences)}")
            for fence in fences:
                span: dict[str, Any] = {}
                span_opt = _opt_span(fence)
                if span_opt is not None:
                    span = span_opt
                lines.append(
                    f"[debug]   {_opt_str_or_none(span, 'file')}:{tget(span, 'line')}:{tget(span, 'col')}"
                    f" {tget(fence, 'code')} {tget(fence, 'message')}"
                )
        if self.commands and self.wants("cc"):
            lines.append("[debug] cc:")
            for argv in self.commands:
                lines.append(f"[debug]   {' '.join(argv)}")
        if outputs and self.wants("paths"):
            for key, value in outputs.items():
                lines.append(f"[debug] {key}: {value}")
        if self.wants("verify"):
            for entry in self.ir_verifications:
                lines.append(f"[debug] irverify: {entry}")
            for mir_entry in self.mir_verifications:
                mir_errors: list[dict[str, Any]] = tacc(mir_entry, "errors")
                if mir_errors:
                    lines.append(f"[debug] mirverify: {mir_errors[0]}")
                else:
                    lines.append(f"[debug] mirverify: ok ({tacc(mir_entry, 'functions')} functions)")
            if self.llvm_verification is not None:
                result = self.llvm_verification
                if tget(result, "ok"):
                    lines.append(f"[debug] llvmverify: ok ({tget(result, 'tool')})")
                else:
                    lines.append(f"[debug] llvmverify: {tget(result, 'tool')}: {tget(result, 'message')}")
        if self.binding_info is not None and self.wants("stages"):
            lines.append(
                f"[debug] binding: {tacc(self.binding_info, 'emittedCount')} exported, "
                f"{tacc(self.binding_info, 'skippedCount')} skipped"
            )
        if self.infer_info is not None and self.wants("stages"):
            infer = self.infer_info
            if tacc(infer, "skipped") == "disabled":
                lines.append(f"[debug] infer: disabled (noinfer) {tacc(infer, 'ms')}ms")
            elif tget(infer, "reason"):
                # The inference gate (`pyscriptc.infergate`): the plain
                # compile's fences are ones the engine could not clear, so
                # it never ran.
                lines.append(f"[debug] infer: skipped ({tacc(infer, 'reason')}) {tacc(infer, 'ms')}ms")
            elif tacc(infer, "skipped"):
                lines.append(f"[debug] infer: skipped (no unannotated parameter to prove) {tacc(infer, 'ms')}ms")
            else:
                lines.append(
                    f"[debug] infer: {tacc(infer, 'pins')} pinned,"
                    f" {tacc(infer, 'callSites')} call site(s) {tacc(infer, 'ms')}ms"
                )
        if self.engine_info is not None and self.wants("stages"):
            info = self.engine_info
            caps = ",".join(info.capabilities) or "-"
            level = f" level={self.engine_level}" if self.engine_level else ""
            lines.append(
                f"[debug] island-engine: {info.name} {info.version} "
                f"kind={info.kind} capabilities={caps} source={info.source}{level}"
            )
        return "\n".join(lines)

    def summary(self, module: dict[str, Any] | None, outputs: dict[str, str], status: str) -> dict[str, Any]:
        res: dict[str, Any] = {
            "stages": [{"name": name, "ms": round(ms, 3)} for name, ms in self.stages],
            "stageStats": [
                {"name": name, **self.stage_stats[name]}
                for name, _, primary in self.entries
                if primary and name in self.stage_stats
            ],
            "timings": self.timings(),
            "totalMs": round((time.perf_counter() - self._t0) * 1000.0, 3),
            "fences": [] if module is None else _items(module, "fences"),
            "functions": 0 if module is None else len(_items(module, "functions")),
            "capabilities": {} if module is None else _capability_report(module),
            "commands": self.commands,
            "outputs": outputs,
            "status": status,
            "verify": {
                "ir": self.ir_verifications,
                "mir": self.mir_verifications,
                "llvm": self.llvm_verification,
            },
        }
        if self.binding_info is not None:
            tset(res, "binding", self.binding_info)
            if tget(self.binding_info, "skippedCount", 0) > 0:
                tset(res, "bindingSkipped", tacc(self.binding_info, "skippedCount"))
        mir_plan = self.mir_plan
        if mir_plan is not None:
            mir_records: list[dict[str, Any]] = tacc(mir_plan, "records")
            tset(res, "mirAdapter", mir_records)
        if self.engine_info is not None:
            tset(res, "islandEngine", self.engine_info.as_dict())
            if self.engine_level is not None:
                tset(tacc(res, "islandEngine"), "languageLevel", self.engine_level)
        if self.infer_info is not None:
            tset(res, "infer", self.infer_info)
        # boxed:begin
        if module is not None and _has(module, "fallback"):
            fallback: dict[str, Any] = tacc(module, "fallback")
            tset(res, "fallback", fallback)
        # boxed:end
        return res

    def write_dir(
        self,
        module: dict[str, Any] | None,
        ll_text: str | None,
        outputs: dict[str, str],
        status: str,
    ) -> None:
        if self.debug_dir is None:
            return
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        if module is not None:
            (self.debug_dir / "ir.json").write_text(json.dumps(node_to_dict(module), indent=2) + "\n", encoding="utf-8")
        if ll_text is not None:
            (self.debug_dir / "out.ll").write_text(ll_text, encoding="utf-8")
        if self.commands:
            script = "#!/bin/sh\n# exact cc invocations pyscriptc ran\n" + "\n".join(
                " ".join(argv) for argv in self.commands
            )
            (self.debug_dir / "cc.sh").write_text(script + "\n", encoding="utf-8")
        (self.debug_dir / "summary.json").write_text(
            json.dumps(self.summary(module, outputs, status), indent=2) + "\n", encoding="utf-8"
        )


def _rss_kb() -> int:
    """Peak resident set size of this process so far, in KiB.

    `resource` is a Unix module, so it is imported here and not at module
    scope: the CLI has to start on Windows, where the import would fail
    before `main()` ever runs.
    """

    try:
        import resource
    except ImportError:
        return 0

    try:
        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except (OSError, ValueError):
        return 0


def _count_nodes(module: dict[str, Any] | None) -> int:
    """Every IR node in the module: a dict with a string `kind` key."""

    if module is None:
        return 0

    def walk(value: Any) -> int:
        if isinstance(value, dict):
            count = 1 if isinstance(_kind_or_none(value), str) else 0
            return count + sum(walk(item) for item in value.values())
        if isinstance(value, list):
            return sum(walk(item) for item in value)
        return 0

    return walk(module)


def _module_files(module: dict[str, Any]) -> list[str]:
    """Every source file the lowered module mentions."""

    files: set[str] = set()
    for fence in _items(module, "fences"):
        span: dict[str, Any] = {}
        span_opt = _opt_span(fence)
        if span_opt is not None:
            span = span_opt
        path = _opt_str_or_none(span, "file")
        if path:
            files.add(str(path))
    for key in ("functions", "classes"):
        for item in _items(module, key):
            span: dict[str, Any] = {}
            span_opt = _opt_span(item)
            if span_opt is not None:
                span = span_opt
            path = _opt_str_or_none(span, "file")
            if path:
                files.add(str(path))
    file_list: list[str] = []
    for f in files:
        file_list.append(f)
    return sorted(file_list)


def _capability_report(module: dict[str, Any]) -> dict[str, Any]:
    """The per-file native, fenced and island split the audit surface prints."""

    from pyscriptc.coverage import capabilities

    return capabilities(module, _module_files(module))


def _capability_lines(module: dict[str, Any]) -> list[str]:
    report = _capability_report(module)
    totals: dict[str, Any] = tacc(report, "totals")
    lines = [
        f"[debug] capability: {_opt_int(totals, 'native', 0)} native, {_opt_int(totals, 'fenced', 0)} fenced, "
        f"{_opt_int(totals, 'island', 0)} island definitions of {_opt_int(totals, 'definitions', 0)}"
    ]
    for item in _items(report, "byFile"):
        fences_n = _opt_int(item, "fences", 0)
        defs_n = _opt_int(item, "definitions", 0)
        if not (fences_n or defs_n):
            continue
        mechs = _name_list(item, "mechanisms")
        mechanisms = f", reflection: {', '.join(mechs)}" if mechs else ""
        lines.append(
            f"[debug]   {_opt_str(item, 'file')}: {_opt_int(item, 'native', 0)} native, "
            f"{_opt_int(item, 'fenced', 0)} fenced, "
            f"{_opt_int(item, 'island', 0)} island of {defs_n} definitions, {fences_n} fences{mechanisms}"
        )
    return lines


class _TimingSink(dict):
    """A dict-like sink that forwards writes into `Debug.entries`.

    Passed to `lower_source`, `link_binary` and `compile_unit`, which only
    need a mutable mapping; each written key lands as a non-primary entry.
    """

    def __init__(self, dbg: Debug) -> None:
        super().__init__()
        self._dbg = dbg

    def __setitem__(self, name: str, ms: float) -> None:
        self._dbg.add(name, ms)
