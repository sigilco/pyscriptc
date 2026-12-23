# SPDX-License-Identifier: Apache-2.0
"""Distill `pyscriptc assess` output into a browser-kernel self-hosting inventory."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from build_compiler_payload import EXCLUDE_DIRS, HOST_ONLY_FILES, INCLUDE_SUFFIXES


def kernel_files(repo: Path, full: bool = False) -> list[str]:
    root = repo / "src" / "pyscriptc"
    files: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS or (full and d in {"cli", "parser"}))
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            if path.suffix not in INCLUDE_SUFFIXES:
                continue
            rel = path.relative_to(root).as_posix()
            if rel.startswith("runtime/") or (rel in HOST_ONLY_FILES and not full):
                continue
            files.append(rel)
    return files


def module_name(rel: str) -> str:
    stem = rel.removesuffix(".py").removesuffix("/__init__")
    return "pyscriptc." + stem.replace("/", ".")


def plane(row: dict[str, Any]) -> str:
    if row["definitions"] == 0:
        return "empty"
    if row["native"] == row["definitions"]:
        return "native-ready"
    if row["native"]:
        return "mixed"
    return "compatibility"


def build(repo: Path, assess_path: Path, full: bool = False) -> dict[str, Any]:
    assess = json.loads(assess_path.read_text())
    by_file = {row["file"]: row for row in assess["files"]}
    modules: list[dict[str, Any]] = []
    for rel in kernel_files(repo, full):
        if not rel.endswith(".py"):
            continue
        row = by_file.get(rel)
        if row is None:
            modules.append({"module": module_name(rel), "file": rel, "status": "unassessed", "plane": "compatibility"})
            continue
        item = {
            "module": module_name(rel),
            "file": rel,
            "status": row["status"],
            "definitions": row["definitions"],
            "native": row["native"],
            "island": row["island"],
            "fenced": row["fenced"],
            "fences": row["fences"],
        }
        item["plane"] = plane(item)
        modules.append(item)
    totals = {
        "modules": len(modules),
        "definitions": sum(row.get("definitions", 0) for row in modules),
        "nativeDefinitions": sum(row.get("native", 0) for row in modules),
        "islandDefinitions": sum(row.get("island", 0) for row in modules),
        "fencedDefinitions": sum(row.get("fenced", 0) for row in modules),
        "fences": sum(row.get("fences", 0) for row in modules),
        "nativeReadyModules": sum(1 for row in modules if row["plane"] == "native-ready"),
        "mixedModules": sum(1 for row in modules if row["plane"] == "mixed"),
        "compatibilityModules": sum(1 for row in modules if row["plane"] == "compatibility"),
        "emptyModules": sum(1 for row in modules if row["plane"] == "empty"),
    }
    definitions = totals["definitions"]
    totals["nativeDefinitionShare"] = round(totals["nativeDefinitions"] / definitions, 4) if definitions else 0.0
    return {
        "schemaVersion": 1,
        "target": assess.get("target", "wasm32-wasi-musl"),
        "summary": totals,
        "modules": modules,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--assess", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--full", action="store_true", help="the full compiler surface, not the browser kernel")
    args = parser.parse_args()
    payload = build(args.repo, args.assess, full=args.full)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps(payload["summary"], indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
