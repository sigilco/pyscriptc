# SPDX-License-Identifier: Apache-2.0
"""The self-host ratchet comparison (issues #2290, #2365): regenerate the
browser-kernel and full-compiler-surface inventories from the current tree
and diff the native-definition share against the committed inventories.
Informational-only - the script always exits 0; the lane flips to enforcing
when the migration tail lands.

Usage:
  uv run python scripts/selfhost_ratchet.py          regenerate and compare
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMITTED = ROOT / "docs" / "superpowers" / "plans" / "browser-kernel-selfhost-inventory.json"
COMMITTED_FULL = ROOT / "docs" / "superpowers" / "plans" / "compiler-full-selfhost-inventory.json"


def regenerate(full: bool, tmp: str) -> dict:
    assess = Path(tmp) / "assess.json"
    if not assess.exists():
        with assess.open("w") as fh:
            comp = subprocess.run(
                [sys.executable, "-m", "pyscriptc", "assess", "src/pyscriptc", "--json", "--skip-check"],
                cwd=ROOT,
                stdout=fh,
                stderr=subprocess.PIPE,
                timeout=600,
            )
        if comp.returncode != 0:
            print(f"assess failed: {comp.stderr.decode('utf-8', 'replace')[:200]}", file=sys.stderr)
            sys.exit(2)
    out = Path(tmp) / ("inventory-full.json" if full else "inventory.json")
    build = subprocess.run(
        [
            sys.executable,
            "packaging/wasm/build_selfhost_inventory.py",
            "--assess",
            str(assess),
            "--output",
            str(out),
            *(["--full"] if full else []),
        ],
        cwd=ROOT,
        capture_output=True,
        timeout=120,
    )
    if build.returncode != 0:
        print(f"inventory build failed: {build.stderr.decode('utf-8', 'replace')[:200]}", file=sys.stderr)
        sys.exit(2)
    return json.loads(out.read_text(encoding="utf-8"))


def compare(committed_path: Path, full: bool, label: str, tmp: str) -> None:
    committed = json.loads(committed_path.read_text(encoding="utf-8"))
    current = regenerate(full, tmp)
    before = committed["summary"]
    after = current["summary"]
    share_before = float(before["nativeDefinitionShare"])
    share_after = float(after["nativeDefinitionShare"])
    delta = share_after - share_before
    direction = "up" if delta > 0 else "down" if delta < 0 else "level"
    print(f"## self-host ratchet ({label})")
    print()
    print(f"native-definition share: {share_before:.4f} -> {share_after:.4f} ({direction} {abs(delta):.4f})")
    print()
    print("| measure | committed | this tree |")
    print("| --- | --- | --- |")
    for key in ("modules", "nativeDefinitions", "fencedDefinitions", "islandDefinitions", "mixedModules"):
        if key in before and key in after:
            print(f"| {key} | {before[key]} | {after[key]} |")
    # The biggest per-module movers, so a share drop names where it went.
    committed_rows = {row["module"]: row for row in committed["modules"]}
    movers: list[tuple[str, int, int, int]] = []
    for row in current["modules"]:
        prior = committed_rows.get(row["module"])
        if prior is None:
            continue
        native_delta = int(row["native"]) - int(prior["native"])
        if native_delta != 0:
            movers.append((row["module"], int(prior["native"]), int(row["native"]), native_delta))
    if movers:
        movers.sort(key=lambda m: m[3])
        print()
        print("biggest movers (native definitions):")
        print()
        for module, was, now, d in movers[:8]:
            print(f"- {module}: {was} -> {now} ({'+' if d > 0 else ''}{d})")


def main() -> int:
    print("informational - the lane flips to enforcing when the migration tail lands")
    print()
    with tempfile.TemporaryDirectory(prefix="pysc-ratchet-") as tmp:
        compare(COMMITTED, full=False, label="browser-kernel scope", tmp=tmp)
        print()
        compare(COMMITTED_FULL, full=True, label="full compiler surface - #2365", tmp=tmp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
