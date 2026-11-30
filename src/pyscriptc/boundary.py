# SPDX-License-Identifier: Apache-2.0
"""The offload-boundary report (issue #1458).

The plane map knows which imports and fences pushed each definition to the
island; it does not answer the offload question - which small set of typed
boundaries would recover the most native execution. This module reads the
per-file plane maps, the grouped fences and the assessed imports and folds
them into ranked demotion causes:

- every island-planned definition resolves to a root cause (a top-level
  island fence, a directly fenced definition, a call-chain demotion, an
  `@island` marker), so the causes rank by affected definitions and modules
  instead of listing fences one at a time;
- cascades group by the import or module boundary that forced them, and
  each group names the candidate extraction unit - the definitions a user
  could move behind a typed seam;
- `forced-island` roots (island-routed imports, reflection mechanisms,
  constructs with no typed idiom) are told apart from `accidental` roots
  (untyped config or import glue, call chains, mutable-container seams)
  and `deliberate` ones (`@island` markers).

The report is analysis only: it never changes what compiles, and it keeps
the island cascade visible instead of hiding it.
"""

from __future__ import annotations

from typing import Any

from pyscriptc.emit._ir import _str_map

BOUNDARY_SCHEMA_VERSION = 1

KIND_FORCED = "forced-island"
KIND_ACCIDENTAL = "accidental"
KIND_DELIBERATE = "deliberate"


def _unowned_fences(fences: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The fences no definition owns: the module top level's own refusals."""

    return [f for f in fences if not f.get("definition")]


def _import_in_statement(statement: str, island_roots: set[str]) -> str:
    """The island-routed import a top-level statement names, if any."""

    for name in sorted(island_roots):
        if f"{name}." in statement:
            return name
        if statement.startswith(f"import {name}") or statement.startswith(f"from {name}"):
            return name
    return ""


def _cause_entry(kind: str, cause: str, root: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": kind,
        "cause": cause,
        "root": root,
        "definitions": [],
        "files": [],
        "recoverable": 0,
    }


def _classify(
    name: str,
    rel_path: str,
    planes: dict[str, str],
    demoted_by: dict[str, str],
    marked: set[str],
    top_island: bool,
    top_fence: dict[str, Any] | None,
    fences_by_def: dict[str, dict[str, Any]],
    island_roots: set[str],
) -> tuple[str, str, dict[str, Any], int, str]:
    """Resolve one island-planned definition to its root cause.

    Returns (kind, cause key, root record, recoverable, suggestion). The
    cause key groups the demotions that share one boundary; `recoverable`
    is 1 when placing a typed boundary would put the definition back on the
    native plane.
    """

    if name in marked:
        return (
            KIND_DELIBERATE,
            f"{rel_path}: @island marker",
            {"file": rel_path, "cause": "marked @island"},
            0,
            f"{name} plans island by source marker; no boundary to place",
        )

    fence = fences_by_def.get(name)
    if fence is not None:
        code = str(fence.get("code", ""))
        idiom = fence.get("typedIdiom")
        reflection = fence.get("rootCause") == "reflection" or fence.get("culprit")
        kind = KIND_FORCED if reflection or not idiom else KIND_ACCIDENTAL
        cause_label = str(fence.get("culprit") or fence.get("message") or code)
        suggestion = (
            f"apply the typed idiom: {idiom}"
            if kind == KIND_ACCIDENTAL
            else f"{name} needs the island plane ({cause_label}); keep it behind an explicit boundary"
        )
        return (
            kind,
            f"{rel_path}: {cause_label}",
            {
                "file": rel_path,
                "line": int(fence.get("line", 1)),
                "code": code,
                "statement": str(fence.get("statement", "")),
                "message": cause_label,
            },
            1 if kind == KIND_ACCIDENTAL else 0,
            suggestion,
        )

    if top_island:
        stmt = str((top_fence or {}).get("statement", ""))
        message = str((top_fence or {}).get("message", ""))
        imp = _import_in_statement(stmt, island_roots)
        kind = KIND_FORCED if imp else KIND_ACCIDENTAL
        cause = f"{rel_path}: import {imp}" if imp else f"{rel_path}: module top level"
        if imp:
            suggestion = (
                f"extract {name} and the other typed definitions into a sibling module; "
                f"the {imp} boundary stays island (requires libpython)"
            )
        else:
            suggestion = f"move `{stmt}` behind a function or constant the lowering can fold"
        return (
            kind,
            cause,
            {
                "file": rel_path,
                "line": int((top_fence or {}).get("line", 1)),
                "code": str((top_fence or {}).get("code", "")),
                "statement": stmt,
                "message": message or "module top level is island",
            },
            1,
            suggestion,
        )

    reason = demoted_by.get(name, "")
    if reason in planes:
        # Call-chain demotion: `reason` is the island caller that pulled
        # this definition over. Walk to the terminal cause so the report
        # names the boundary, not the middle of the chain.
        seen = {name}
        current = reason
        while demoted_by.get(current, "") in planes and demoted_by[current] not in seen:
            seen.add(current)
            current = demoted_by[current]
        terminal = demoted_by.get(current, "")
        root_name = current
        cause_text = f"call chain from island {root_name}"
        if terminal and terminal not in planes:
            cause_text = f"{cause_text} ({terminal})"
        suggestion = (
            f"place an explicit typed boundary on {name}; it only joins the island because {root_name} calls it"
        )
        return (
            KIND_ACCIDENTAL,
            f"{rel_path}: {cause_text}",
            {"file": rel_path, "cause": cause_text},
            1,
            suggestion,
        )

    if reason.startswith("island class "):
        cls = reason.removeprefix("island class ").strip()
        return (
            KIND_FORCED,
            f"{rel_path}: island class {cls}",
            {"file": rel_path, "cause": reason},
            0,
            f"split {name} from the {cls} object graph, or accept the class boundary",
        )

    if "takes a mutable container argument" in reason:
        return (
            KIND_ACCIDENTAL,
            f"{rel_path}: mutable-container seam",
            {"file": rel_path, "cause": reason},
            1,
            f"copy the container across the boundary or return a value from {name}",
        )

    if reason == "marked @island":
        return (
            KIND_DELIBERATE,
            f"{rel_path}: @island marker",
            {"file": rel_path, "cause": reason},
            0,
            f"{name} plans island by source marker; no boundary to place",
        )

    if reason.startswith("module top level is island"):
        return (
            KIND_ACCIDENTAL,
            f"{rel_path}: module top level",
            {"file": rel_path, "cause": reason},
            1,
            f"move the top-level construct that islands {rel_path} behind a typed boundary",
        )

    return (
        KIND_FORCED,
        f"{rel_path}: {reason or 'island'}",
        {"file": rel_path, "cause": reason or "island"},
        0,
        "",
    )


def build(
    file_results: list[dict[str, Any]],
    assessed_imports: list[dict[str, Any]],
) -> dict[str, Any]:
    """Fold the per-file plane maps into the offload-boundary report.

    `file_results` are the assess report's per-file records (planeMap and
    groupedFences included); `assessed_imports` the import table with the
    routing the manifest-aware pass already decided, so a manifest-bound
    import never counts as an island boundary.
    """

    island_roots = {
        str(imp.get("name", "")).split(".")[0] for imp in assessed_imports if imp.get("routing") == "island"
    }
    island_roots.discard("")

    causes: dict[str, dict[str, Any]] = {}
    boundaries: dict[str, dict[str, Any]] = {}
    totals = {"island": 0, "forced": 0, "accidental": 0, "deliberate": 0}

    for file_result in file_results:
        rel_path = str(file_result.get("file", ""))
        plane = file_result.get("planeMap") or {}
        planes = {**_str_map(plane, "functions"), **_str_map(plane, "classes")}
        demoted_by = {str(k): str(v) for k, v in (plane.get("demotedBy") or {}).items()}
        marked = set(plane.get("islandMarked") or [])
        top_island = plane.get("moduleTopLevel") == "island"

        all_fences: list[dict[str, Any]] = []
        for group in (file_result.get("groupedFences") or {}).values():
            all_fences.extend(group)
        top_fences = _unowned_fences(all_fences)
        top_fence = top_fences[0] if top_fences else None
        fences_by_def = {str(f.get("definition")): f for f in all_fences if f.get("definition") is not None}

        for name, target_plane in planes.items():
            if target_plane != "island":
                continue
            totals["island"] += 1
            kind, cause, root, recoverable, suggestion = _classify(
                name,
                rel_path,
                planes,
                demoted_by,
                marked,
                top_island,
                top_fence,
                fences_by_def,
                island_roots,
            )
            totals[{"forced-island": "forced", "accidental": "accidental", "deliberate": "deliberate"}[kind]] += 1
            entry = causes.setdefault(cause, _cause_entry(kind, cause, root))
            entry["definitions"].append(name)
            if rel_path not in entry["files"]:
                entry["files"].append(rel_path)
            entry["recoverable"] += recoverable
            if suggestion and not entry.get("suggestion"):
                entry["suggestion"] = suggestion

            boundary = boundaries.setdefault(
                rel_path,
                {
                    "file": rel_path,
                    "kind": kind,
                    "forcedBy": set(),
                    "demoted": [],
                    "recoverable": 0,
                },
            )
            if kind == KIND_FORCED:
                boundary["kind"] = KIND_FORCED
            boundary["forcedBy"].add(cause.split(": ", 1)[1] if cause.startswith(f"{rel_path}: ") else cause)
            boundary["demoted"].append(name)
            boundary["recoverable"] += recoverable

    top_causes = sorted(
        causes.values(),
        key=lambda e: (-len(e["definitions"]), -len(e["files"]), e["cause"]),
    )
    for entry in top_causes:
        entry["affectedDefinitions"] = len(entry["definitions"])
        entry["affectedModules"] = len(entry["files"])
        entry["definitions"] = sorted(entry["definitions"])
        entry["files"] = sorted(entry["files"])
        entry["extractionUnit"] = entry["root"].get("file", "")

    boundary_list = []
    for rel_path in sorted(boundaries):
        b = boundaries[rel_path]
        forced_by = sorted(b["forcedBy"])
        boundary_list.append(
            {
                "file": rel_path,
                "kind": b["kind"],
                "forcedBy": forced_by,
                "demoted": sorted(b["demoted"]),
                "recoverable": b["recoverable"],
            }
        )

    return {
        "schemaVersion": BOUNDARY_SCHEMA_VERSION,
        "summary": {
            "islandDefinitions": totals["island"],
            "forcedIsland": totals["forced"],
            "accidental": totals["accidental"],
            "deliberate": totals["deliberate"],
        },
        "topCauses": top_causes,
        "boundaries": boundary_list,
    }
