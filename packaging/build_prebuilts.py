# SPDX-License-Identifier: Apache-2.0
"""Build the prebuilt runtime object tier (issue #2291).

The honest builder: compile a trivial probe with a pristine cache dir, which
compiles every runtime unit through the exact key function and flag assembly
a user compile uses, then harvest the cache. The objects ship stripped where
the host strip can read them (ELF; mach-o and PE objects ship unstripped -
the keys do not depend on object content, so stripping is only a size win)
under src/pyscriptc/prebuilt/ with a provenance manifest.

The tier covers the target matrix a wheel user compiles for, not only the
release host: zig cc cross-compiles every target from the one linux release
runner, and the flags part of the object key keeps each target's objects
distinct in the flat directory. The plain (no --target) compile is always
first: it is the shape a native compile on any host takes.

Usage:
  uv run python packaging/build_prebuilts.py           build into the package
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from pyscriptc.zigshim import ensure_on_path

ROOT = Path(__file__).resolve().parents[1]
TIER = ROOT / "src" / "pyscriptc" / "prebuilt"

PROBE = """\
def main() -> None:
    print(1)

main()
"""

# The shipping matrix. The empty spelling is the native compile shape - no
# -target flag in the key - which is what every host-native user compile
# computes. wasm targets are absent by design: they drive through the pinned
# wasi-sdk, not zig cc, so their flags spell a different toolchain and the
# objects would never key-hit a zig-lane compile (issue #1765).
TARGETS = [
    "",
    "x86_64-linux-gnu",
    "aarch64-linux-gnu",
    "x86_64-macos",
    "aarch64-macos",
    "x86_64-windows-gnu",
]


def harvest_one(probe: Path, target: str, tier: Path) -> tuple[int, int]:
    """Compile the probe for one target with a pristine cache, harvest the
    objects into the tier. Returns (units, bytes)."""
    with tempfile.TemporaryDirectory(prefix="pysc-prebuilt-") as tmp:
        cache = Path(tmp) / "rtcache"
        out = Path(tmp) / "probe-bin"
        env = {**os.environ, "PYSC_RT_CACHE_DIR": str(cache)}
        argv = [
            sys.executable,
            "-m",
            "pyscriptc",
            "build",
            str(probe),
            "--emit",
            "bin",
            "-o",
            str(out),
        ]
        if target:
            argv += ["--target", target]
        comp = subprocess.run(
            argv,
            cwd=ROOT,
            env=env,
            capture_output=True,
            timeout=900,
        )
        if comp.returncode != 0:
            print(
                f"probe compile failed for {target or 'native'}: {comp.stderr.decode('utf-8', 'replace')[:300]}",
                file=sys.stderr,
            )
            return (0, 0)
        objects = sorted(cache.rglob("*.o"))
        if not objects:
            print(f"no objects in the harvest cache for {target or 'native'}", file=sys.stderr)
            return (0, 0)
        before = len(list(tier.glob("*.o")))
        copied = 0
        for obj in objects:
            dest = tier / obj.name
            if dest.exists():
                # Two targets sharing a key means identical inputs, so the
                # objects must be interchangeable; first copy wins.
                continue
            shutil.copy2(obj, dest)
            copied += 1
        strip = shutil.which("strip")
        stripped_bytes = 0
        for obj in objects:
            dest = tier / obj.name
            if strip is not None:
                # Host strip reads ELF only; mach-o and PE objects fail the
                # strip quietly and ship unstripped - correct either way.
                subprocess.run([strip, "-x", str(dest)], capture_output=True)
            stripped_bytes += dest.stat().st_size
        after = len(list(tier.glob("*.o")))
        print(f"  {target or 'native'}: {len(objects)} units harvested, {copied} new in tier ({after - before} net)")
        return (copied, stripped_bytes)


def main() -> int:
    if not ensure_on_path():
        print("no usable zig toolchain (system zig or the ziglang wheel)", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="pysc-prebuilt-probe-") as tmp:
        probe = Path(tmp) / "probe.py"
        probe.write_text(PROBE, encoding="utf-8")
        TIER.mkdir(parents=True, exist_ok=True)
        for stale in TIER.glob("*.o"):
            stale.unlink()
        started = time.monotonic()
        total_new = 0
        total_bytes = 0
        failed = []
        for target in TARGETS:
            units, nbytes = harvest_one(probe, target, TIER)
            if units == 0:
                failed.append(target or "native")
            total_new += units
            total_bytes += nbytes
        if failed:
            print(f"targets with no harvest: {', '.join(failed)}", file=sys.stderr)
            return 1
        elapsed = time.monotonic() - started
        objects = sorted(TIER.glob("*.o"))
        total = sum(obj.stat().st_size for obj in objects)
        zig = subprocess.run(["zig", "version"], capture_output=True, text=True)
        manifest = {
            "units": len(objects),
            "bytes": total,
            "targets": TARGETS,
            "zig": zig.stdout.strip() if zig.returncode == 0 else "unknown",
            "builtAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "hashes": {obj.name.split("-")[0]: obj.name for obj in objects[:4]},
            "note": "objects are keyed by content+compiler+flags; the filename IS the manifest (issue #2291)",
        }
        (TIER / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(
            f"prebuilt tier: {len(objects)} objects across {len(TARGETS)} targets, "
            f"{total / 1e6:.1f} MB, built in {elapsed:.1f}s"
        )
        return 0


if __name__ == "__main__":
    sys.exit(main())
