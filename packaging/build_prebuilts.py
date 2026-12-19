# SPDX-License-Identifier: Apache-2.0
"""Build the prebuilt runtime object tier (issue #2291).

The honest builder: compile a trivial probe with a pristine cache dir, which
compiles every runtime unit through the exact key function and flag assembly
a user compile uses, then harvest the cache. The objects ship stripped (the
spike measured a 2.3x size win; debug sections carry temp paths anyway) under
src/pyscriptc/prebuilt/ with a provenance manifest.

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

ROOT = Path(__file__).resolve().parents[1]
TIER = ROOT / "src" / "pyscriptc" / "prebuilt"

PROBE = """\
def main() -> None:
    print(1)

main()
"""


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pysc-prebuilt-") as tmp:
        cache = Path(tmp) / "rtcache"
        probe = Path(tmp) / "probe.py"
        probe.write_text(PROBE, encoding="utf-8")
        out = Path(tmp) / "probe-bin"
        env = {**os.environ, "PYSC_RT_CACHE_DIR": str(cache)}
        started = time.monotonic()
        comp = subprocess.run(
            [sys.executable, "-m", "pyscriptc", "compile", str(probe), "--emit", "bin", "-o", str(out)],
            cwd=ROOT,
            env=env,
            capture_output=True,
            timeout=900,
        )
        if comp.returncode != 0:
            print(f"probe compile failed: {comp.stderr.decode('utf-8', 'replace')[:300]}", file=sys.stderr)
            return 1
        objects = sorted((cache / "pyscriptc" / "rt").glob("*.o"))
        if not objects:
            # The cache root layout may nest differently; find them wherever they are.
            objects = sorted(cache.rglob("*.o"))
        if not objects:
            print("no objects in the harvest cache - the compile did not populate it", file=sys.stderr)
            return 1
        TIER.mkdir(parents=True, exist_ok=True)
        for stale in TIER.glob("*.o"):
            stale.unlink()
        for obj in objects:
            shutil.copy2(obj, TIER / obj.name)
        strip = shutil.which("strip")
        if strip is not None:
            for obj in TIER.glob("*.o"):
                subprocess.run([strip, "-x", str(obj)], capture_output=True)
        elapsed = time.monotonic() - started
        total = sum(obj.stat().st_size for obj in TIER.glob("*.o"))
        manifest = {
            "units": len(objects),
            "bytes": total,
            "builtAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "note": "objects are keyed by content+compiler+flags; the filename IS the manifest (issue #2291)",
        }
        (TIER / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(f"prebuilt tier: {len(objects)} units, {total / 1e6:.1f} MB stripped, built in {elapsed:.1f}s")
        return 0


if __name__ == "__main__":
    sys.exit(main())
