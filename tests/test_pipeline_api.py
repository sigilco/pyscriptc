# SPDX-License-Identifier: Apache-2.0
"""The pipeline facade contract: typed surface, mir epoch, end-to-end probe.

These tests pin the shape of the unstable API — not to freeze it (the
surface is explicitly unstable), but so a drift is a loud, named test
failure instead of a silent break for the researchers building on it.
"""

from __future__ import annotations

import pytest

from pyscriptc.pipeline import (
    PIPELINE_API_EPOCH,
    FenceRecord,
    LowerResult,
    MirDiagnostic,
    MirResult,
    SpanRecord,
    lower,
    mir_lower,
    mir_print,
    mir_schema_version,
    mir_serialize,
    mir_verify,
    pipeline_api_epoch,
    render,
)

PROBE = """def total(xs: list[int]) -> int:
    acc = 0
    for i in range(len(xs)):
        acc = acc + xs[i]
    return acc


def main() -> None:
    print(total([1, 2, 3, 4, 5]))


main()
"""

FENCED_PROBE = """def broken(xs) -> int:
    return xs.undefined_method()


def main() -> None:
    print(broken([1]))


main()
"""


def test_epochs_are_positive_ints() -> None:
    assert mir_schema_version() >= 1
    assert pipeline_api_epoch() == PIPELINE_API_EPOCH


def test_lower_returns_typed_result() -> None:
    result = lower(PROBE, "probe.py")
    assert isinstance(result, LowerResult)
    assert isinstance(result.module, dict)
    assert result.island_source == 0
    assert isinstance(result.fences, list)
    for fence in result.fences:
        assert isinstance(fence, FenceRecord)
        assert isinstance(fence.span, SpanRecord)
        assert isinstance(fence.code, str)
        assert isinstance(fence.span.line, int)


def test_fenced_source_surfaces_fences_as_data() -> None:
    result = lower(FENCED_PROBE, "fenced.py")
    # Whether or not this exact probe fences is compiler behavior; the
    # contract is that whatever fences exist arrive as typed records.
    for fence in result.fences:
        assert fence.code.startswith("PS")
        assert isinstance(fence.message, str)
    text = render(result, FENCED_PROBE)
    assert isinstance(text, str)


def test_mir_roundtrip_verifies_clean() -> None:
    result = lower(PROBE, "probe.py")
    if result.island_source or result.fences:
        pytest.skip("probe left the mir lane on this build")
    mir_result = mir_lower(result)
    assert isinstance(mir_result, MirResult)
    assert mir_result.schema_version == mir_schema_version()
    assert mir_result.has_entry in (0, 1)
    assert isinstance(mir_result.skipped, list)
    diagnostics = mir_verify(mir_result)
    assert isinstance(diagnostics, list)
    for diagnostic in diagnostics:
        assert isinstance(diagnostic, MirDiagnostic)
    assert diagnostics == []


def test_mir_text_forms_are_stable_strings() -> None:
    result = lower(PROBE, "probe.py")
    if result.island_source or result.fences:
        pytest.skip("probe left the mir lane on this build")
    mir_result = mir_lower(result)
    printed = mir_print(mir_result)
    assert isinstance(printed, str)
    assert printed == mir_print(mir_result)
    assert "total" in printed
    for fn in mir_result.mir.functions:
        canonical = mir_serialize(fn)
        assert isinstance(canonical, str)
        assert canonical.startswith(f"fn {fn.name}")
        assert canonical == mir_serialize(fn)
