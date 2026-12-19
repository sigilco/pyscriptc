"""Report and inspection subcommands: coverage, imports, config, reduce, explain, logs.

Split out of `cli.py` by subcommand family (module-size plan, slice 2). Each
command still resolves the compiler modules through `cli._load_compiler`, so
startup cost and behavior are unchanged.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pyscriptc.config import entry_points, load_config
from pyscriptc.log import get_logger, tail
from pyscriptc.tacc import tacc, tget, tset
from pyscriptc.typinglevels import TypingPolicy

if TYPE_CHECKING:
    import argparse

    from pyscriptc.engine_manifest import EngineManifest

log = get_logger()


def _cli() -> Any:
    from pyscriptc import cli

    return cli


def audit_cmd(args: argparse.Namespace) -> int:
    """`pyscriptc audit PATH`: the analysis surface of the consolidated CLI
    (issue #2280) - one JSON envelope carrying every requested section.

    No selector flag means the assess report alone, the broadest analysis.
    Each selector adds its section: `--coverage` the fence census,
    `--imports` the import lanes, `--config` the resolved configuration,
    `--infer` what the checker's pins prove. The envelope keys the sections
    by name so a reader never guesses which report it holds.
    """

    _cli()._load_compiler()
    source = Path(args.source)
    selectors = {
        "assess": args.assess or not (args.coverage or args.imports or args.config or args.infer),
        "coverage": args.coverage,
        "imports": args.imports,
        "config": args.config,
        "infer": args.infer,
    }
    envelope: dict[str, Any] = {}
    if selectors["assess"]:
        from pyscriptc import assess

        envelope["assess"] = assess.assess(
            source,
            bench=args.bench,
            verify_diff=args.verify,
            run_argv=args.run_argv,
            stdin_path=args.input,
            call=args.call,
            call_args=_parse_audit_args(args.args) if args.call else [],
            timeout=args.timeout,
            compile_args=None,
            exclude=frozenset((source / item).resolve() for item in (args.exclude or ())) or None,
        )
    if selectors["coverage"]:
        envelope["coverage"] = _cli().build_report(source)
    if selectors["imports"]:
        envelope["imports"] = imports_report_data(source)
    if selectors["config"]:
        envelope["config"] = config_report_data(source)
    if selectors["infer"]:
        from pyscriptc.infercoverage import coverage_report
        from pyscriptc.inferrunner import build_facts

        envelope["infer"] = coverage_report(source, build_facts(source), policy=_typing_policy(source))
    if args.json or len(envelope) != 1:
        print(json.dumps(envelope, indent=2, default=str))
    else:
        section, report = next(iter(envelope.items()))
        if section == "assess":
            print(
                _cli().assess.render_text(report)
                if hasattr(_cli(), "assess")
                else json.dumps(report, indent=2, default=str)
            )
        elif section == "coverage":
            print(_cli().render_text(report))
        elif section == "imports":
            print(_cli().render_import_text(report))
        elif section == "config":
            _render_config_text(report)
        elif section == "infer":
            from pyscriptc.infercoverage import render_coverage_text

            print(render_coverage_text(report))
    log.info("audit.report", source=args.source, sections=sorted(envelope))
    return 0


def _parse_audit_args(raw: str) -> list[Any]:
    import ast as _ast

    try:
        value = _ast.literal_eval(raw)
    except (ValueError, SyntaxError):
        return []
    return list(value) if isinstance(value, list) else []


def coverage_cmd(args: argparse.Namespace) -> int:
    _cli()._load_compiler()
    report = _cli().build_report(Path(args.source))
    log.info("coverage.report", source=args.source)
    print(json.dumps(report, indent=2) if args.json else _cli().render_text(report))
    summary = tacc(report, "summary")
    _cli().telemetry.track("coverage.reported", _cli().telemetry.coverage_properties(summary))
    mode = args.fail_on
    if mode is None:
        config = load_config(Path(args.source))
        mode = config.fail_on
    rc = 0
    if mode == "any" and tacc(summary, "fences"):
        rc = 1
    elif mode == "blockers" and tacc(summary, "rootFences"):
        rc = 1
    _cli().telemetry.track("win.explain", _cli().telemetry.win_explain_properties(outcome="fences" if rc else "ok"))
    return rc


def _family_fences(by_family: dict[str, dict[str, int]]) -> dict[str, int]:
    """The fence count of every family row in a coverage summary."""

    return {family: tacc(row, "fences") for family, row in by_family.items()}


def _fence_deltas(base: dict[str, int], inferred: dict[str, int]) -> dict[str, dict[str, int]]:
    """Per-key fence counts, baseline against inferred, with the delta.

    The coverage report keys its fences two ways: `byFamily` (a family row
    with a `fences` count) and `byCode` (a bare count). Both are keyed the
    same way here, so a run answers "how much does inference help
    `param-inference` fences specifically" without a second pass. A key
    missing from one side counts as zero, so a family that disappears
    under inference reads as a negative delta rather than vanishing.
    """

    deltas: dict[str, dict[str, int]] = {}
    keys: list[str] = []
    for key in base:
        keys.append(key)
    for key in inferred:
        if key not in base:
            keys.append(key)
    for key in sorted(keys):
        base_count = base.get(key, 0)
        inferred_count = inferred.get(key, 0)
        tset(
            deltas,
            key,
            {
                "baseline": base_count,
                "inferred": inferred_count,
                "delta": inferred_count - base_count,
            },
        )
    return deltas


def _typing_policy_data(config: Any) -> dict[str, Any]:
    """The typing policy of a resolved config, as plain data for the report.

    The `pyscriptc config` report is JSON when asked for, so the policy
    goes out as the mode and the per-level glob lists, not as the object.
    """

    try:
        policy = config.typing_policy()
    except Exception:
        policy = TypingPolicy()
    return {"mode": policy.mode, "globs": policy.globs}


def _typing_policy(source: Path) -> TypingPolicy:
    """The typing policy of the project above a source (issue #1315).

    The policy is the `[tool.pyscriptc.typing]` table: the project mode
    and the per-level glob lists. A project without the table gets the
    default policy, so the report is unchanged for a project that
    configures nothing. A malformed table falls back to the default
    policy rather than failing the report: the table is validated where
    it is read (`config.typing_policy`), and the report lanes read the
    default config when no project config exists.
    """

    try:
        config = load_config(source)
    except Exception:
        return TypingPolicy()
    try:
        return config.typing_policy()
    except Exception:
        return TypingPolicy()


def infer_cmd(args: argparse.Namespace) -> int:
    """`pyscriptc infer`: what the checker proves for a package, and what lowering gains.

    The command is a report first: it runs the checker over the tree,
    reduces the call sites to the pins every caller agrees on, lowers
    with the pins and the bridge applied, and prints the per-lever delta
    (native definitions with and without inference). `--overlay` writes
    the accepted annotations as a sidecar; the report never edits the
    source.
    """
    from pyscriptc.coverage import build_report
    from pyscriptc.inferrunner import build_facts

    source = Path(args.source)
    own = args.bridge == "own"
    started = time.perf_counter()
    if own:
        from pyscriptc.owninfer import build_own_result

        result = build_own_result(source)
        facts = result.facts
        facts_by_file = result.per_file
        pinned_seconds = 0.0
    else:
        facts = build_facts(source)
    fact_seconds = time.perf_counter() - started

    if args.report:
        # The coverage report reads the pin facts only: no baseline pass,
        # no lowering pass, no bridge. The report is the measurement
        # instrument, so it stays cheap enough to run on a big tree.
        from pyscriptc.infercoverage import coverage_report, render_coverage_text

        report = coverage_report(source, facts, policy=_typing_policy(source))
        print(json.dumps(report, indent=2) if args.json else render_coverage_text(report))
        return 0

    # Baseline: the package as it lowers today, no inference.
    started = time.perf_counter()
    base_report = build_report(source)
    base_seconds = time.perf_counter() - started
    base_summary = tacc(base_report, "summary")

    # With inference: the pins lower through `_checker_pin_type`, the
    # bridge (per file) proves returns and locals the checker types. The
    # bridge facts come from a pinned re-check: the checker's own return
    # inference reads the pinned parameters, so its answer is consistent
    # with what the lowerer will apply.
    from pyscriptc.factsbridge import BridgeProvider, CheckerBridge
    from pyscriptc.inferrunner import facts_as_pins, pinned_facts
    from pyscriptc.lower import _record_kind

    pin_map = facts_as_pins(facts)
    if own:
        provider = BridgeProvider("own", strict=False, pins=pin_map, pinned=facts_by_file)
    else:
        started = time.perf_counter()
        facts_by_file = pinned_facts(source, facts)
        pinned_seconds = time.perf_counter() - started

        class _ProviderWithPins(BridgeProvider):
            def for_file(self, path: Path):  # noqa: ANN202 - matches the base shape
                found = facts_by_file.get(path.resolve())
                if found is not None:
                    bridge = CheckerBridge(found, provider.records)
                else:
                    bridge = super().for_file(path)
                bridge.call_site_facts = pin_map
                return bridge

        provider = _ProviderWithPins(args.bridge, strict=False)
    # The pyrefly arm's shared `tsp` server serves the whole tree: the
    # per-file bridge builds reuse it instead of spawning a server per
    # file. The own arm has no server; `open` is a no-op there.
    provider.open()
    try:
        started = time.perf_counter()
        inferred_report = build_report(source, bridge=provider)
        infer_seconds = time.perf_counter() - started
    finally:
        provider.close()
    inferred_summary = tacc(inferred_report, "summary")

    # The records the lowerer accepted, gathered through the provider.
    # The catalog passes lower a unit more than once, so the same fact is
    # recorded per pass; dedupe by the record's identity.
    seen_records: set[tuple[Any, ...]] = set()
    records = []
    for record in provider.records:
        key = (_record_kind(record), tacc(record, "module"), tacc(record, "name"), tacc(record, "type"))
        if key in seen_records:
            continue
        seen_records.add(key)
        records.append(record)
    pins = facts.pins
    summary = {
        "source": str(source),
        "provider": facts.provider,
        "checker_seconds": round(fact_seconds, 2),
        "pinned_facts_seconds": round(pinned_seconds, 2),
        "baseline_seconds": round(base_seconds, 2),
        "inferred_seconds": round(infer_seconds, 2),
        "pins": facts.pin_summary(),
        "native_baseline": tacc(base_summary, "nativeDefinitions"),
        "native_inferred": tacc(inferred_summary, "nativeDefinitions"),
        "native_delta": tacc(inferred_summary, "nativeDefinitions") - tacc(base_summary, "nativeDefinitions"),
        "fences_baseline": tacc(base_summary, "fences"),
        "fences_inferred": tacc(inferred_summary, "fences"),
        "fences_delta": tacc(inferred_summary, "fences") - tacc(base_summary, "fences"),
        "fences_by_family": _fence_deltas(
            _family_fences(tacc(base_summary, "byFamily")), _family_fences(tacc(inferred_summary, "byFamily"))
        ),
        "fences_by_code": _fence_deltas(tacc(base_summary, "byCode"), tacc(inferred_summary, "byCode")),
        "definitions": tacc(base_summary, "definitions"),
        "pinned_params": sorted({f"{callee}.{param}" for callee, param in pins}),
        "records": len(records),
        "records_detail": records,
    }
    if args.overlay:
        lines = ["# pyscriptc inferred overlay: checker-proved, package-wide pins."]
        lines.append("# Apply by hand; a pin the checker proved at every call site is sound")
        lines.append("# only while those call sites stay the same.")
        for callee, param in sorted(pins):
            pin = pins[(callee, param)]
            lines.append(f"# {callee}: {param}: {pin.kind} ({pin.sites} call site(s))")
        Path(args.overlay).write_text("\n".join(lines) + "\n", encoding="utf-8")
        tset(summary, "overlay", args.overlay)
    if args.json:
        print(json.dumps(summary, indent=2))
        return 0
    print(f"source: {tacc(summary, 'source')}")
    print(f"provider: {tacc(summary, 'provider')} ({tacc(summary, 'checker_seconds'):.2f}s to collect facts)")
    print(f"call sites resolved: {tacc(tacc(summary, 'pins'), 'call_sites')}")
    print(f"parameters pinned: {tacc(tacc(summary, 'pins'), 'pinned_params')}")
    print(
        f"native definitions: {tacc(summary, 'native_baseline')} -> {tacc(summary, 'native_inferred')}"
        f" ({tacc(summary, 'native_delta'):+d}) of {tacc(summary, 'definitions')}"
    )
    print(
        f"fences: {tacc(summary, 'fences_baseline')} -> {tacc(summary, 'fences_inferred')}"
        f" ({tacc(summary, 'fences_delta'):+d})"
    )
    if tacc(summary, "pinned_params"):
        print("pinned parameters:")
        for item in tacc(summary, "pinned_params"):
            print(f"  {item}")
    return 0


def _engine_selection(args: argparse.Namespace, config: Any) -> str | None:
    """The engine selection for a report command: explicit flag, then config."""
    flag = getattr(args, "island_engine", None)
    if flag:
        return flag
    try:
        return config.island_engine()
    except Exception:
        return None


def _resolve_manifest(source: Path, engine: str | None) -> EngineManifest | None:
    """The capability manifest of the selected engine, or None without one.

    Reads the  key of the engine descriptor (a JSON path, relative
    to the descriptor file); a bare  has no
    descriptor file and therefore no manifest. An engine that does not
    resolve is not a report failure (the manifest is additive); a manifest
    that does not parse warns and falls back to native-only.
    """
    if not engine or engine == "cpython":
        return None
    from pyscriptc import engine_manifest, island_engine

    try:
        descriptor = island_engine.resolve(engine)
    except island_engine.EngineError:
        return None
    manifest_ref = descriptor.manifest
    if not isinstance(manifest_ref, str) or not manifest_ref.strip():
        return None
    manifest_path = Path(manifest_ref)
    if not manifest_path.is_absolute() and descriptor.path is not None:
        manifest_path = descriptor.path.parent / manifest_path
    try:
        return engine_manifest.load_manifest_file(manifest_path)
    except engine_manifest.ManifestError as exc:
        print(f"warning: {exc}", file=sys.stderr)
        return None


def _annotate_with_manifest(report: dict[str, Any], manifest: EngineManifest) -> None:
    """Additive per-import engine availability against a manifest (issue #669).

    Unknown stdlib names (third party) stay : existence in the
    manifest is not loadability, packages need their own wheel/ABI check.
    """
    rows = tget(report, "imports")
    if not isinstance(rows, list):
        return
    for item in rows:
        if not isinstance(item, dict):
            continue
        name = tget(item, "name")
        if not isinstance(name, str) or not name:
            continue
        root = name.split(".")[0]
        tset(item, "engine", {"stdlib": manifest.stdlib_status(root)})


def _engine_note(manifest: EngineManifest) -> str:
    """One-line engine capability note for text reports."""
    stdlib = manifest.stdlib_available
    missing = manifest.stdlib_missing
    return (
        f"engine: {manifest.name} {manifest.version} "
        f"(python {manifest.language_level}, platform {manifest.platform}, "
        f"stdlib {len(stdlib)} available, {len(missing)} missing)"
    )


def imports_report_data(source: Path, engine: Any = None) -> dict[str, Any]:
    """The `imports` section of an audit, as plain data (issue #2280)."""

    _cli()._load_compiler()
    config = load_config(source)
    manifest = _resolve_manifest(source, engine)
    report = _cli().build_import_report(source, policy=config.imports)
    if manifest is not None:
        _annotate_with_manifest(report, manifest)
        tset(report, "engine", manifest.as_dict())
    return report


def imports_cmd(args: argparse.Namespace) -> int:
    _cli()._load_compiler()
    source = Path(args.source)
    config = load_config(source)
    engine = _engine_selection(args, config)
    manifest = _resolve_manifest(source, engine)
    report = imports_report_data(source, engine)
    log.info("imports.report", source=args.source)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        text = _cli().render_import_text(report)
        if manifest is not None:
            text = text + "\n" + _engine_note(manifest)
        print(text)
    if args.reach:
        payload = _cli().export_reach(report, Path(args.reach))
        share = tacc(payload, "boxed_only_reach")[-1]
        log.info("imports.reach", path=args.reach, reach=share)
        print(f"island reach {share:.4f} appended to {args.reach}", file=sys.stderr)
    return 0


def config_report_data(source: Path) -> dict[str, Any]:
    """The `config` section of an audit, as plain data (issue #2280)."""

    config = load_config(source)
    scripts = _scripts_of(source)
    return _config_data(config, scripts)


def _config_data(config: Any, scripts: dict[str, str]) -> dict[str, Any]:
    data = {
        "source": config.source,
        "origin": str(config.origin) if config.origin else None,
        "entry": config.entry,
        "src": list(config.src),
        "checker": config.checker,
        "driver": config.driver,
        "target": config.target,
        "fail-on": config.fail_on,
        "requires-python": config.requires_python,
        "dependencies": list(config.dependencies),
        "dependency-source": config.dependency_source,
        "stub-path": list(config.stub_path),
        "ffi": list(config.ffi),
        "dependency-lanes": config.dependency_lanes(),
        "imports": {name: config.lane_for(name)[0] for name in sorted(config.imports)},
        "typing": _typing_policy_data(config),
        "scripts": scripts,
    }
    return data


def _render_config_text(data: dict[str, Any]) -> None:
    print(f"source: {tacc(data, 'source')}")
    if tacc(data, "origin"):
        print(f"origin: {tacc(data, 'origin')}")
    for key in ("entry", "checker", "driver", "target", "fail-on", "requires-python", "dependency-source"):
        if data[key] is not None:
            print(f"{key}: {data[key]}")
    if tacc(data, "src"):
        print(f"src: {', '.join(tacc(data, 'src'))}")
    for key in ("stub-path", "ffi"):
        if data[key]:
            print(f"{key}: {', '.join(data[key])}")
    if tacc(data, "dependencies"):
        print(f"dependencies: {', '.join(tacc(data, 'dependencies'))}")
        for req, lane in tacc(data, "dependency-lanes").items():
            print(f"  {req}: {lane}")
    for name, lane in tacc(data, "imports").items():
        print(f"import {name}: {lane}")
    typing: dict[str, Any] = tacc(data, "typing")
    print(f"typing mode: {tacc(typing, 'mode')}")
    for level, patterns in sorted(tacc(typing, "globs").items()):
        print(f"typing {level}: {', '.join(patterns)}")
    if tacc(data, "scripts"):
        print("scripts:")
        for name, target in tacc(data, "scripts").items():
            print(f"  {name}: {target}")


def config_cmd(args: argparse.Namespace) -> int:
    data = config_report_data(Path(args.source))
    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    _render_config_text(data)
    return 0


def _scripts_of(source: Path) -> dict[str, str]:
    """The console scripts of the pyproject above `source`, if any."""

    from pyscriptc import project

    pyproject: Path | None = None
    try:
        pyproject = project.discover_pyproject(source)
    except project.ProjectError:
        return {}
    if pyproject is None:
        return {}
    try:
        return entry_points(pyproject)
    except Exception:
        return {}


def _reduce_predicate(args: argparse.Namespace) -> _cli().reduce.Predicate:
    """The predicate the reducer checks on every candidate."""
    if args.predicate:
        source = Path(args.source)
        return _cli().reduce.CommandPredicate(
            args.predicate,
            directory=source.parent if source.parent.is_dir() else Path.cwd(),
            suffix=source.suffix or ".py",
            timeout=args.timeout,
        )
    if args.fence:
        return _cli().reduce.FencePredicate(args.fence)
    return _cli().reduce.CrashPredicate()


def reduce_cmd(args: argparse.Namespace) -> int:
    """`pyscriptc _cli().reduce FILE`: shrink FILE to a minimal reproducer."""
    _cli()._load_compiler()
    predicate = _reduce_predicate(args)
    out_path = Path(args.source).with_name(f"{Path(args.source).stem}.min.py")
    target = out_path if not args.print and not args.json else None
    result = _cli().reduce.reduce_file(args.source, predicate, output=target, max_steps=args.steps)
    kept = sum(1 for step in result.steps if step.kept)
    log.info(
        "_cli().reduce.done",
        source=args.source,
        candidates=result.candidates,
        kept=kept,
        verdict=str(result.verdict),
    )
    _cli().telemetry.track(
        "_cli().reduce.finished",
        {
            "candidates": result.candidates,
            "steps": len(result.steps),
            "kept": kept,
            "changed": result.changed,
            "mode": "predicate" if args.predicate else "fence" if args.fence else "crash",
        },
    )
    if args.json:
        print(json.dumps(result.as_dict(), indent=2))
    elif args.print:
        print(result.source, end="")
    else:
        print(f"predicate: {result.predicate}")
        print(f"{result.candidates} candidates, {len(result.steps)} steps, {kept} kept")
        print(f"wrote {out_path} ({'changed' if result.changed else 'no reduction found'})")
        print(f"verdict: {result.verdict}")
    return 0 if result.verdict.holds else 1


def _render_explain(entry: dict) -> str:
    """The text form of an explain payload, including a matched trigger's pair."""
    from pyscriptc.diagnostics import explain_view

    view = explain_view(entry)
    text = f"{view.code}: {view.title}\n\nWhy: {view.why}\n\nFix: {view.fix}"
    if view.before:
        label = {"respell": "Respell", "workaround": "Workaround", "blocked": "Blocked"}.get(view.kind, "Rewrite")
        before = "\n".join("    " + line for line in view.before.splitlines())
        after = "\n".join("    " + line for line in view.after.splitlines())
        text += f"\n\n{label} - before:\n{before}\nAfter:\n{after}"
        if view.note:
            text += f"\n\nNote: {view.note}"
    return text


def explain_cmd(args: argparse.Namespace) -> int:
    _cli()._load_compiler()
    text = _cli().explain(args.code)
    log.info("_cli().explain.lookup", code=args.code, known=text is not None)
    if text is None:
        print(f"unknown diagnostic code: {args.code}", file=sys.stderr)
        _cli().telemetry.track("win.explain", _cli().telemetry.win_explain_properties(outcome="unknown-code"))
        return 2
    message = getattr(args, "message", None)
    if getattr(args, "json", False):
        import json as _json

        payload = _cli().explain_message(args.code, message) if message else _cli().explain_json(args.code)
        print(_json.dumps(payload, indent=2))
    elif message:
        overlaid = _cli().explain_message(args.code, message)
        assert overlaid is not None
        print(_render_explain(overlaid))
    else:
        print(text)
    _cli().telemetry.track("win.explain", _cli().telemetry.win_explain_properties(outcome="ok"))
    return 0


def logs_cmd(args: argparse.Namespace) -> int:
    tail()
    return 0
