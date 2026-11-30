# SPDX-License-Identifier: Apache-2.0
"""The measurements of one compiled variant.

Every measurement is an object with a `status`:

- `measured`: the numbers are there;
- `unavailable`: this host or this artifact cannot answer, with a reason;
- `failed`: the harness should have been able to answer and could not.

A missing number is never a zero.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchmarks.app_receipts.dependencies import DependencyError, read_distribution
from benchmarks.app_receipts.execute import Completed, ExecutionError
from benchmarks.app_receipts.manifest import PlaneExpectation
from benchmarks.harness import median, read_peak, rss_sampler

Metric = dict[str, Any]

# Why there is no executed share: the compiler writes the plane map at
# compile time and records nothing about which definitions ran.
NO_EXECUTION_TRACE = "no runtime execution trace; planes.nativeShare is the static share of definitions"


def measured(**values: Any) -> Metric:
    return {"status": "measured", **values}


def unavailable(reason: str) -> Metric:
    return {"status": "unavailable", "reason": reason}


def failed(reason: str) -> Metric:
    return {"status": "failed", "reason": reason}


@dataclass(frozen=True)
class Artifact:
    """What a compile produced."""

    # The file a user starts.
    executable: Path
    # What ships: the executable itself, or the bundle directory around it.
    root: Path
    # The `-o` path of the compile. A onefile build leaves its staged bundle
    # directory there, beside the single file.
    output: Path

    @property
    def report(self) -> Path:
        """The compiler's `.report.json` sidecar."""

        return Path(f"{self.output}.report.json")


# The extension point for dependency payload accounting: a staging pipeline
# that records its own manifest answers here. None defers to the next reader
# and, last, to the site-packages scan.
PayloadReader = Callable[[Artifact], "Metric | None"]


def tree_size(root: Path) -> tuple[int, int]:
    """Bytes and file count of a file or a directory. Symlinks are not followed or counted."""

    if root.is_file() and not root.is_symlink():
        return root.stat().st_size, 1
    total = files = 0
    for directory, _names, filenames in os.walk(root):
        for filename in filenames:
            path = Path(directory) / filename
            if path.is_symlink():
                continue
            total += path.stat().st_size
            files += 1
    return total, files


def artifact_size(artifact: Artifact) -> Metric:
    try:
        total, files = tree_size(artifact.root)
    except OSError as error:
        return failed(f"cannot size the artifact: {error.strerror}")
    kind = "directory" if artifact.root.is_dir() else "file"
    return measured(kind=kind, bytes=total, files=files)


def dependency_payload(artifact: Artifact, readers: Sequence[PayloadReader] = ()) -> Metric:
    """The size of the dependency tree the artifact carries."""

    try:
        for reader in readers:
            answer = reader(artifact)
            if answer is not None:
                return answer
        if artifact.root.is_dir():
            tree, source = artifact.root, "artifact-site-packages"
        elif artifact.output.is_dir():
            tree, source = artifact.output, "staged-bundle-site-packages"
        else:
            return unavailable("the artifact has no bundled site-packages tree")
        sites = sorted(path for path in tree.glob("lib/python*/site-packages") if path.is_dir())
        if not sites:
            return unavailable("the artifact has no bundled site-packages tree")
        total = files = 0
        distributions: list[dict[str, str]] = []
        for site in sites:
            site_bytes, site_files = tree_size(site)
            total += site_bytes
            files += site_files
            for info in sorted(site.glob("*.dist-info")):
                name, version = read_distribution(info)
                distributions.append({"name": name, "version": version})
        return measured(source=source, bytes=total, files=files, distributions=distributions)
    except (OSError, DependencyError) as error:
        return failed(f"cannot size the dependency payload: {error}")
    except Exception as error:  # a payload reader is extension code
        return failed(f"a payload reader raised {type(error).__name__}: {error}")


def plane_metrics(report: Path) -> tuple[Metric, Metric, dict[str, str]]:
    """`planes`, `requiresLibpython` and the per-definition plane of each name."""

    if not report.is_file():
        reason = "the compile wrote no .report.json"
        return unavailable(reason), unavailable(reason), {}
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
        requires = data["requiresLibpython"]
        if not isinstance(requires, bool):
            raise ValueError("requiresLibpython is not a boolean")
        requires_metric = measured(value=requires)
        plane_map = data["planeMap"]
        if plane_map is None:
            return unavailable("the report carries no plane map"), requires_metric, {}
        groups: dict[str, dict[str, int]] = {}
        names: dict[str, str] = {}
        for group in ("functions", "classes"):
            counts = {"native": 0, "island": 0}
            for name, plane in plane_map[group].items():
                counts[plane] += 1
                names[name] = plane
            groups[group] = counts
        native = sum(counts["native"] for counts in groups.values())
        island = sum(counts["island"] for counts in groups.values())
        top = plane_map["moduleTopLevel"]
        if top not in ("native", "island"):
            raise ValueError(f"unknown module top level plane {top!r}")
        planes = measured(
            moduleTopLevel=top,
            native=native,
            island=island,
            demoted=len(plane_map["demotedBy"]),
            functions=groups["functions"],
            classes=groups["classes"],
            nativeShare=native / (native + island) if native + island else None,
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        reason = f"the .report.json is malformed: {type(error).__name__}: {error}"
        return failed(reason), failed(reason), {}
    return planes, requires_metric, names


def check_planes(
    expected: PlaneExpectation, planes: Metric, requires: Metric, names: dict[str, str]
) -> tuple[list[str], list[str]]:
    """Compare the plane map with the expectation.

    Returns `(mismatches, unverifiable)`: an expectation that does not hold,
    and an expectation that has no measurement to hold against.
    """

    mismatches: list[str] = []
    unverifiable: list[str] = []
    if expected.requires_libpython is not None:
        if requires["status"] != "measured":
            unverifiable.append(f"requires_libpython: {requires['reason']}")
        elif requires["value"] != expected.requires_libpython:
            mismatches.append(f"requiresLibpython is {requires['value']}, expected {expected.requires_libpython}")
    wants_map = expected != PlaneExpectation(requires_libpython=expected.requires_libpython)
    if not wants_map:
        return mismatches, unverifiable
    if planes["status"] != "measured":
        unverifiable.append(f"plane map: {planes['reason']}")
        return mismatches, unverifiable
    if expected.module_top_level is not None and planes["moduleTopLevel"] != expected.module_top_level:
        mismatches.append(f"module top level is {planes['moduleTopLevel']}, expected {expected.module_top_level}")
    if expected.min_native is not None and planes["native"] < expected.min_native:
        mismatches.append(f"{planes['native']} native definitions, expected at least {expected.min_native}")
    if expected.max_island is not None and planes["island"] > expected.max_island:
        mismatches.append(f"{planes['island']} island definitions, expected at most {expected.max_island}")
    if expected.max_demoted is not None and planes["demoted"] > expected.max_demoted:
        mismatches.append(f"{planes['demoted']} demoted definitions, expected at most {expected.max_demoted}")
    for plane, wanted in (("native", expected.native), ("island", expected.island)):
        for name in wanted:
            actual = names.get(name, "not in the plane map")
            if actual != plane:
                mismatches.append(f"{name} is {actual}, expected {plane}")
    return mismatches, unverifiable


# A run of the artifact behind an optional wrapper command.
Run = Callable[[Sequence[str]], Completed]
# Why a sample is not the program the parity check accepted, or "".
Check = Callable[[Completed], str]


def cold_start(iterations: int, run: Run, check: Check) -> Metric:
    """Wall time of `iterations` fresh processes, each with a fresh `HOME`."""

    samples: list[float] = []
    for index in range(iterations):
        try:
            completed = run(())
        except ExecutionError as error:
            return failed(f"sample {index + 1}: {error}")
        difference = check(completed)
        if difference:
            return failed(f"sample {index + 1}: {difference}")
        samples.append(round(completed.elapsed_ms, 3))
    return measured(
        unit="ms",
        samples=samples,
        median=round(median(samples), 3),
        min=min(samples),
        max=max(samples),
        # Said in the document so nobody reads these as disk-cold numbers.
        processCache="fresh-process-and-home",
        pageCache="not-dropped",
    )


def peak_memory(iterations: int, run: Run, check: Check, *, runner: str) -> Metric:
    """Peak resident set of the entry process, where the host can report it."""

    if runner != "native":
        return unavailable("peak memory under an emulator measures the emulator")
    if sys.platform == "darwin":
        method = "darwin-wait4-maxrss"
        sampler = None
    elif sys.platform.startswith("linux"):
        method = "linux-vmhwm-sampler"
        try:
            sampler = rss_sampler()
        except (OSError, RuntimeError) as error:
            return unavailable(f"the RSS sampler cannot be built: {error}")
    else:
        return unavailable(f"no peak memory method for platform {sys.platform}")
    samples: list[int] = []
    with tempfile.TemporaryDirectory(prefix="pyscriptc-app-rss-") as tmp:
        peak_file = Path(tmp) / "peak"
        for index in range(iterations):
            peak_file.unlink(missing_ok=True)
            try:
                completed = run(() if sampler is None else (str(sampler), str(peak_file), "--"))
                difference = check(completed)
                if difference:
                    return failed(f"sample {index + 1}: {difference}")
                if sampler is None:
                    if completed.max_rss is None:
                        return unavailable("this host reports no per-child rusage")
                    peak = completed.max_rss
                else:
                    peak = read_peak(peak_file)[0] * 1024
            except (ExecutionError, RuntimeError) as error:
                return failed(f"sample {index + 1}: {error}")
            if peak <= 0:
                return unavailable("the process exited before its peak memory could be sampled")
            samples.append(peak)
    return measured(
        unit="bytes",
        method=method,
        samples=samples,
        median=int(median([float(value) for value in samples])),
        max=max(samples),
    )
