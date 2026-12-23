"""The compile audit stream: machine-readable notes for the island plane.

Issue #2231: a compile that cannot lower everything natively still answers
a machine-readable account of what routed where and why. The notes stream
is that account. Agents read it off the compile report
(`<artifact>.report.json`, key `notes`); the human spelling stays the
stderr rendering it always was.

The schema is `compile-audit/1`. A note is one of two kinds:

- `fence`: one per lowering fence, carrying the stable PS-code, the
  location, the owning unit, the plane the unit compiled to (or would
  compile to under the island lane - a strict compile's notes are the same
  account, which is what `--strict` promoting notes to errors means), and
  rewrite guidance where a mechanical respell exists.
- `plane`: one per island-planned unit no fence names, carrying the
  demotion reason the plane map recorded. A unit whose body never
  native-lowered has no fence of its own - the island lane plans it
  without probing - so the causal chain the audit can honestly report is
  the demotion: `main` is island because the module top level is island,
  and the top level is island because of the fence notes above it.
"""

from __future__ import annotations

from typing import Any

from pyscriptc.tacc import tget

SCHEMA = "compile-audit/1"

#: Rewrite guidance for the codes a mechanical respell exists for. The
#: generic fallback (`None` key) applies to every other code: the unit
#: stays correct on the island plane, and the note names why it is there.
_GUIDANCE: dict[str, str] = {
    "": "the unit runs on the embedded-CPython island plane; compile-native it by rewriting the "
    "fenced construct into the lowered subset, or leave it - the binary is correct either way",
    "PS2001": "the import is outside the closed import table; vendor the dependency into the compile "
    "or keep it island-side",
    "PS2002": "rewrite the call into the lowered subset (see docs/reference/subset.md), or keep the "
    "unit on the island plane",
    "PS2003": "the argument shape is outside the lowered surface; respell it with the literal form "
    "the lowering accepts",
    "PS1003": "the value's type is outside what the inference can prove; annotate it with a concrete type, "
    "or keep the unit on the island plane",
}


def compile_notes(fences: list[dict[str, Any]], plane_map: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The audit notes of one compile: fence notes, then plane notes.

    Duplicate fences collapse - the lowering can raise the same refusal
    twice when a probe replays a unit, and the audit is a report, not a
    log. Plane notes cover the island-planned units no fence named, so
    every islanded unit is named in the stream exactly once.
    """
    notes: list[dict[str, Any]] = []
    seen: set[str] = set()
    named_units: set[str] = set()
    for fence in fences:
        unit = tget(fence, "function") or tget(fence, "definition") or ""
        # A fence inside a unit means the unit cannot compile native, so
        # the plane is island. The map is the island lane's own product,
        # built from this same fence list, so it can only agree; a strict
        # compile reconstructs it with an empty fence list (every plane
        # native), and the fence is the ground truth there.
        plane = "island"
        if not unit and tget(plane_map or {}, "moduleTopLevel") is not None:
            plane = tget(plane_map or {}, "moduleTopLevel")
        code = str(tget(fence, "code") or "")
        message = str(tget(fence, "message") or "")
        span = tget(fence, "span") or {}
        key = code + "\x1f" + message + "\x1f" + unit + "\x1f" + str(tget(span, "line") or 0)
        if key in seen:
            continue
        seen.add(key)
        if unit:
            named_units.add(unit)
        notes.append(
            {
                "kind": "fence",
                "code": code,
                "severity": "note",
                "message": message,
                "unit": unit,
                "plane": plane,
                "span": tget(fence, "span"),
                "guidance": _GUIDANCE.get(code, _GUIDANCE[""]),
            }
        )
    if plane_map:
        demoted = tget(plane_map, "demotedBy") or {}
        functions = tget(plane_map, "functions") or {}
        classes = tget(plane_map, "classes") or {}
        island_units = [
            *[name for name, plane in functions.items() if plane == "island"],
            *[name for name, plane in classes.items() if plane == "island"],
        ]
        for name in sorted(set(island_units)):
            if name in named_units:
                continue
            notes.append(
                {
                    "kind": "plane",
                    # The plane family carries one stable code (issue #2316):
                    # per-code `--warn` selectivity needs a code on every
                    # note, and the demotion chain is one family however it
                    # islanded - the causal detail stays in the reason.
                    "code": "PS2007",
                    "severity": "note",
                    "unit": name,
                    "plane": "island",
                    "reason": demoted.get(name) or "planned island",
                    "message": f"{name} compiles on the island plane: {demoted.get(name) or 'planned island'}",
                    "guidance": _GUIDANCE[""],
                }
            )
    return notes
