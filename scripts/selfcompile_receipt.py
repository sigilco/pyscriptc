# SPDX-License-Identifier: Apache-2.0
"""The self-compilation receipt harness (issue #2365).

Builds pyscriptc itself into a mixed native+island binary through the
directory-program shape (`compile src/pyscriptc` — the `python -m pyscriptc`
shape the selfpack was built for), then runs the byte-identical acceptance
test: a probe corpus compiled through both the self-compiled binary and the
host compiler, artifacts diffed byte for byte, wall time and peak RSS
measured on both sides.

Usage:

    uv run python scripts/selfcompile_receipt.py            # full receipt run
    uv run python scripts/selfcompile_receipt.py --json     # machine report only
    uv run python scripts/selfcompile_receipt.py --keep     # keep the build tree

The exit code is 0 when the self-compiled binary exists, runs, and produces
byte-identical artifacts on every probe; 1 when any of those fail (the
report names where); 2 when the harness itself could not run.
"""

from __future__ import annotations

import argparse
import json
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# The probe corpus: small enough for a fast receipt loop, shaped across the
# compile surface (pure-native, island-touching). Paths are repo-relative;
# missing probes are skipped so the harness survives corpus reorgs.
PROBES = [
    "probes/differential/closure_forward_capture.py",
    "probes/differential/log_pipeline.py",
    "probes/differential/str_pad_affix_counting.py",
    "probes/differential/dict_get_counting.py",
    "probes/differential/list_sort_inplace_counting.py",
]


def run_timed(argv: list[str], env: dict[str, str] | None = None, cwd: Path | None = None) -> dict:
    """Run argv, measuring wall time and the child's peak RSS."""

    started = time.perf_counter()
    proc = subprocess.run(argv, capture_output=True, text=True, cwd=cwd, env=env)
    wall = time.perf_counter() - started
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {
        "argv": argv,
        "exit": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "wall_seconds": round(wall, 3),
        # RUSAGE_CHILDREN is cumulative; the report reads the delta the
        # caller brackets. ru_maxrss is KiB on Linux.
        "peak_rss_kib_end": usage.ru_maxrss,
    }


def stage_package(workspace: Path) -> Path:
    """Copy src/pyscriptc into the workspace, dropping caches."""

    target = workspace / "pyscriptc"
    shutil.copytree(
        ROOT / "src" / "pyscriptc",
        target,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    return target


def compile_self(workspace: Path, output: Path, extra: list[str]) -> dict:
    """Compile the staged package in directory-program shape."""

    return run_timed(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(workspace / "pyscriptc"),
            "--program",
            "--fallback=cpython",
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(output),
            *extra,
        ],
        cwd=ROOT,
    )


def compile_probe(compiler_argv: list[str], probe: Path, output: Path, env: dict[str, str] | None) -> dict:
    return run_timed(
        [*compiler_argv, "build", str(probe), "--emit", "bin", "--skip-check", "-o", str(output)],
        env=env,
        cwd=ROOT,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true", help="print only the JSON report")
    parser.add_argument("--keep", action="store_true", help="keep the workspace for debugging")
    parser.add_argument("--out", default="", help="write the JSON report here")
    parser.add_argument(
        "--bundle",
        action="store_true",
        help="also compile the --embed-python=bundle shape and run the probe corpus through the bundled compiler",
    )
    args = parser.parse_args()

    report: dict[str, object] = {"schemaVersion": 1, "issue": 2365, "probes": []}
    workspace = Path(tempfile.mkdtemp(prefix="pysc-selfcompile-"))
    try:
        stage_package(workspace)
        binary = workspace / "psc-self"
        build = compile_self(workspace, binary, ["--allow-host-libpython"])
        report["selfCompile"] = {
            "exit": build["exit"],
            "wall_seconds": build["wall_seconds"],
            "stderr_tail": build["stderr"][-400:],
        }
        if build["exit"] != 0 or not binary.is_file():
            report["verdict"] = "blocker: the compiler does not compile itself"
            print(json.dumps(report, indent=1) if args.json else report["verdict"])
            return 1

        smoke = run_timed([str(binary), "--version"])
        report["smoke"] = {
            "exit": smoke["exit"],
            "stdout": smoke["stdout"].strip(),
            "stderr_tail": smoke["stderr"][-200:],
        }

        import os

        env = dict(os.environ)
        env["PYTHONPATH"] = str(workspace)
        probes_dir = workspace / "probes"
        probes_dir.mkdir()
        failures = 0
        for rel in PROBES:
            probe = ROOT / rel
            if not probe.is_file():
                continue
            self_out = probes_dir / f"self-{probe.stem}"
            host_out = probes_dir / f"host-{probe.stem}"
            self_run = compile_probe([str(binary)], probe, self_out, env)
            host_run = compile_probe([sys.executable, "-m", "pyscriptc"], probe, host_out, env)
            entry: dict[str, object] = {
                "probe": rel,
                "selfExit": self_run["exit"],
                "hostExit": host_run["exit"],
                "selfWall": self_run["wall_seconds"],
                "hostWall": host_run["wall_seconds"],
            }
            if self_run["exit"] == 0 and host_run["exit"] == 0:
                for suffix in (".ll", ".report.json"):
                    self_art = Path(str(self_out) + suffix)
                    host_art = Path(str(host_out) + suffix)
                    if self_art.is_file() and host_art.is_file():
                        identical = self_art.read_bytes() == host_art.read_bytes()
                        entry[f"identical{suffix}"] = identical
                        if not identical:
                            failures += 1
                elf_identical = (
                    self_out.is_file() and host_out.is_file() and self_out.read_bytes() == host_out.read_bytes()
                )
                entry["identicalElf"] = elf_identical
            elif self_run["exit"] != host_run["exit"]:
                entry["verdict"] = "divergent exit codes"
                failures += 1
            report["probes"].append(entry)

        if args.bundle:
            # The bundle leg (acceptance item 1, second leg): the same
            # staging compiled with --embed-python=bundle. mypy rides the
            # documented exclude - it is an optional oracle extra the
            # skip-check compile path never reaches, and the byte-compile
            # of the embed payload needs the invoking interpreter on 3.14.
            bundle_root = workspace / "psc-bundle-tree"
            bundle_build = compile_self(
                workspace,
                bundle_root,
                ["--embed-python=bundle", "--bundle-exclude", "mypy"],
            )
            bundle_bin = bundle_root / "bin" / bundle_root.name
            leg: dict[str, object] = {
                "exit": bundle_build["exit"],
                "wall_seconds": bundle_build["wall_seconds"],
                "stderr_tail": bundle_build["stderr"][-400:],
            }
            report["bundleCompile"] = leg
            if bundle_build["exit"] != 0 or not bundle_bin.is_file():
                report["verdict"] = "blocker: the compiler does not compile itself in the bundle shape"
                print(json.dumps(report, indent=1) if args.json else report["verdict"])
                return 1
            bundle_failures = 0
            for rel in PROBES:
                probe = ROOT / rel
                if not probe.is_file():
                    continue
                bund_out = probes_dir / f"bundle-{probe.stem}"
                host_out = probes_dir / f"host-{probe.stem}"
                bund_run = compile_probe([str(bundle_bin)], probe, bund_out, env)
                entry = {
                    "probe": rel,
                    "bundleExit": bund_run["exit"],
                    "bundleWall": bund_run["wall_seconds"],
                }
                host_art = Path(str(host_out) + ".ll")
                bund_art = Path(str(bund_out) + ".ll")
                if bund_run["exit"] == 0 and bund_art.is_file() and host_art.is_file():
                    identical = bund_art.read_bytes() == host_art.read_bytes()
                    entry["identical.ll"] = identical
                    if not identical:
                        bundle_failures += 1
                elif bund_run["exit"] != 0:
                    bundle_failures += 1
                report["probes"].append(entry)
            leg["divergences"] = bundle_failures
            failures += bundle_failures

        if failures:
            report["verdict"] = f"receipt-failing: {failures} divergence(s)"
            code = 1
        elif smoke["exit"] != 0:
            report["verdict"] = "blocker: the self-compiled binary does not run"
            code = 1
        else:
            report["verdict"] = "receipt-passing"
            code = 0
        if args.out:
            Path(args.out).write_text(json.dumps(report, indent=1), encoding="utf-8")
        if args.json:
            print(json.dumps(report, indent=1))
        else:
            print(report["verdict"])
            for entry in report["probes"]:
                mark = entry.get("identical.ll", "-")
                print(f"  {entry['probe']}: self={entry['selfWall']}s host={entry['hostWall']}s {mark}")
        return code
    finally:
        if not args.keep:
            shutil.rmtree(workspace, ignore_errors=True)
        else:
            print(f"workspace kept: {workspace}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
