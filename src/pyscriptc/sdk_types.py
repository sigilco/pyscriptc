"""GENERATED from schema/*.schema.json by scripts/gen_sdk_types.py - do not edit.

The SDK record types of the machine-readable envelope (issue #2277). The
schema documents are the source of truth; these types are its Python
projection, and the SDK of #2278 returns them. All TypedDicts are
total=False because the envelope evolves by addition: a consumer pins
schemaVersion, never the absence of a key.
"""

from __future__ import annotations

from typing import TypedDict


class Diagnostic(TypedDict, total=False):
    """One compiler diagnostic: a fence (PSxxxx refusal) or a note the compiler raises against the source. The
    rewrite hint is the message-keyed recipe of pyscriptc explain when a mechanical respell exists."""
    code: str
    message: str
    rewrite: str
    severity: str
    span: Span


class Note(TypedDict, total=False):
    """One entry of the audit stream: the machine-readable account of a compile decision. kind fences name the
    construct that kept a unit off the native plane; kind planes name the unit's routing with its reason."""
    code: str
    guidance: str
    kind: str
    message: str
    plane: str
    severity: str
    span: Span
    unit: str


class Span(TypedDict, total=False):
    """A source location. Line and column are 1-based as the compiler's diagnostics print them; end positions are
    absent when the producer cannot name them."""
    col: int
    endCol: int
    endLine: int
    file: str
    line: int


class PlaneMap(TypedDict, total=False):
    classes: dict[str, str]
    demotedBy: dict[str, str]
    functions: dict[str, str]
    islandMarked: list[str]
    moduleTopLevel: str
    topLevelFences: int


class CompileReport(TypedDict, total=False):
    """The sidecar envelope every compile writes next to its artifact (<artifact>.report.json): the plane map,
    the fallback account, the island imports, the backend bindings and the audit notes stream. Schema version
    1. This is the transport the always-compiles notes of issue #2231 emit into, and the shape the SDK's
    build() result mirrors."""
    backendBindings: list[dict]
    fallback: PlaneMap
    fences: list[Diagnostic]
    hostDependencyStaging: str
    islandImports: list[str]
    notes: list[Note]
    outcome: str
    planeMap: PlaneMap
    requiresLibpython: bool
    schemaVersion: int
    strictModules: list[str]
    target: str
