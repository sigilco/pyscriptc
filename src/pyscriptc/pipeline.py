# SPDX-License-Identifier: Apache-2.0
"""The unstable programmatic pipeline API (researcher surface).

STABILITY: unstable. Any signature in this module may change in any
release; pin the exact pyscriptc version when you depend on it. The full
contract — what is exposed, what is deliberately not, and the mir schema
epoch rules — is `docs/reference/pipeline-api.md`.

This is the rustc_private pattern applied to pyscriptc: the pipeline is
importable because the compiler is plain Python, and this facade is the
blessed seam. Entry and exit records are typed; the handles they carry
(the HIR module dict, the MirModule arena) are the compiler's own objects,
not copies, so a researcher reads pipeline internals at pipeline depth.
The mir schema epoch (`MIR_SCHEMA_VERSION`) is the one stability contract:
mir bytes at a fixed epoch mean one thing.

Boundary of this first surface: source in, mir out, plus the IR-level LLVM
text emission the browser kernel already drives. Object emission, linking,
island bridging, FFI manifests, delegates and project discovery stay with
the CLI driver; they are driver orchestration, not pipeline stages.
"""

from __future__ import annotations

from typing import Any

from pyscriptc.configmodel import Config
from pyscriptc.lower import lower_source, render_fences
from pyscriptc.lower._core import Fence
from pyscriptc.mir import MIR_SCHEMA_VERSION, MirFunction, MirModule, serialize
from pyscriptc.mirlower import lower_module
from pyscriptc.mirprint import print_module
from pyscriptc.mirverify import verify_function
from pyscriptc.tacc import tacc, tget, thas

# The facade epoch: which shape this module's records and entry points
# have. Independent of the mir schema epoch: this one moves when the
# Python surface moves, that one when the mir bytes change meaning.
PIPELINE_API_EPOCH = 1


class SpanRecord:
    """One source location: the typed projection of a fence span."""

    file: str
    line: int
    col: int

    def __init__(self, file: str, line: int, col: int) -> None:
        self.file = file
        self.line = line
        self.col = col


class FenceRecord:
    """One lowering fence as data: code, message, location, function."""

    code: str
    message: str
    function: str
    span: SpanRecord

    def __init__(self, code: str, message: str, function: str, span: SpanRecord) -> None:
        self.code = code
        self.message = message
        self.function = function
        self.span = span


def _span_of(raw: dict[str, Any]) -> SpanRecord:
    file = str(tget(raw, "file") or "")
    line = int(tget(raw, "line") or 0)
    col = int(tget(raw, "col") or 0)
    return SpanRecord(file, line, col)


def _fence_record(raw: dict[str, Any]) -> FenceRecord:
    code = str(tget(raw, "code") or "")
    message = str(tget(raw, "message") or "")
    function = str(tget(raw, "function") or "")
    span_raw: dict[str, Any] = tacc(raw, "span") if thas(raw, "span") else {}
    return FenceRecord(code, message, function, _span_of(span_raw))


class LowerResult:
    """The lowering stage: the HIR module handle plus its fences as data.

    `module` is the compiler's own HIR object (the typed-node/dict tree the
    emitter consumes), not a copy. `island_source` is 1 when the module
    routed to the CPython island plane; such a module has no mir lane.
    """

    module: dict[str, Any]
    fences: list[FenceRecord]
    island_source: int
    source_file: str

    def __init__(self, module: dict[str, Any], fences: list[FenceRecord], island_source: int, source_file: str) -> None:
        self.module = module
        self.fences = fences
        self.island_source = island_source
        self.source_file = source_file


class MirResult:
    """The mir stage: the arena module plus its entry metadata.

    `mir` is the MirModule (typed arena shape, `src/pyscriptc/mir.py`).
    `schema_version` is the epoch the module was produced at — consumers
    key every assumption about op meaning to it.
    """

    mir: MirModule
    entry: str
    has_entry: int
    skipped: list[str]
    schema_version: int

    def __init__(self, mir: MirModule, entry: str, has_entry: int, skipped: list[str], schema_version: int) -> None:
        self.mir = mir
        self.entry = entry
        self.has_entry = has_entry
        self.skipped = skipped
        self.schema_version = schema_version


class MirDiagnostic:
    """One mirverify violation as data."""

    code: str
    message: str
    function: str

    def __init__(self, code: str, message: str, function: str) -> None:
        self.code = code
        self.message = message
        self.function = function


def lower(source: str, filename: str = "<api>", target: str | None = None) -> LowerResult:
    """Lower one typed-Python source string to the HIR module.

    Raises `pyscriptc.lower._core.Fence` (re-exported here) for a hard
    refusal; soft lowering fences ride the result as data, matching what
    the CLI prints. Checker preflight is the caller's business — this is
    the pipeline stage, not the driver: pass source that has already been
    checked, or accept that the lowerer reads annotations as written.
    """

    module = lower_source(source, filename, bridge=None, ffi=[], target=target, dep_lane_report={}, config=Config())
    raw_fences: list[dict[str, Any]] = tacc(module, "fences") if thas(module, "fences") else []
    fences: list[FenceRecord] = []
    for raw in raw_fences:
        fences.append(_fence_record(raw))
    island = 1 if tget(module, "islandSource") else 0
    source_file = str(tget(module, "sourceFile") or filename)
    return LowerResult(module, fences, island, source_file)


def render(result: LowerResult, source: str) -> str:
    """The human-readable fence rendering the CLI prints, for one result."""

    return render_fences(result.module, source)


def mir_lower(result: LowerResult) -> MirResult:
    """Lower one LowerResult's HIR module to the mir arena."""

    mir = lower_module(result.module)
    entry = mir.entry if mir.entry is not None else ""
    has_entry = 1 if mir.entry is not None else 0
    skipped: list[str] = []
    for name in mir.skipped:
        skipped.append(name)
    return MirResult(mir, entry, has_entry, skipped, MIR_SCHEMA_VERSION)


def mir_verify(result: MirResult) -> list[MirDiagnostic]:
    """Structural verification of every function in one mir module.

    An empty list is a compliant module. Externally produced mir that
    yields any diagnostic is not valid input at any schema epoch; the
    compliance gate contract is in `docs/reference/pipeline-api.md`.
    """

    out: list[MirDiagnostic] = []
    for fn in result.mir.functions:
        for err in verify_function(fn):
            out.append(MirDiagnostic(err.code, str(err), fn.name))
    return out


def mir_serialize(fn: MirFunction) -> str:
    """The canonical byte-stable text form of one mir function.

    This is the hash gate's byte source: same construction order, same
    bytes, on every host, at the same schema epoch.
    """

    return serialize(fn)


def mir_print(result: MirResult) -> str:
    """The human-readable mir text (`--emit mir` output shape)."""

    return print_module(result.mir)


def mir_schema_version() -> int:
    """The mir schema epoch this build produces and consumes."""

    return MIR_SCHEMA_VERSION


def pipeline_api_epoch() -> int:
    """The epoch of this facade's own surface."""

    return PIPELINE_API_EPOCH


__all__ = [
    "PIPELINE_API_EPOCH",
    "Fence",
    "FenceRecord",
    "LowerResult",
    "MirDiagnostic",
    "MirResult",
    "SpanRecord",
    "lower",
    "mir_lower",
    "mir_print",
    "mir_schema_version",
    "mir_serialize",
    "mir_verify",
    "pipeline_api_epoch",
    "render",
]
