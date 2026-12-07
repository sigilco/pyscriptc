# SPDX-License-Identifier: Apache-2.0

import json
import sys
from pathlib import Path


def _inventory_module(monkeypatch):
    script_dir = Path(__file__).resolve().parents[1] / "packaging" / "wasm"
    monkeypatch.syspath_prepend(str(script_dir))
    sys.modules.pop("build_selfhost_inventory", None)
    import build_selfhost_inventory

    return build_selfhost_inventory


def test_selfhost_inventory_distills_kernel_assessment(tmp_path: Path, monkeypatch) -> None:
    build_selfhost_inventory = _inventory_module(monkeypatch)
    repo = tmp_path / "repo"
    source = repo / "src" / "pyscriptc"
    source.mkdir(parents=True)
    (source / "webcompiler.py").write_text("# browser kernel\n")
    (source / "targetfamilies.py").write_text("# target policy\n")
    (source / "runtime").mkdir()
    (source / "runtime" / "rt.c").write_text("/* host input */\n")
    assess = tmp_path / "assess.json"
    assess.write_text(
        json.dumps(
            {
                "target": "wasm32-wasi-musl",
                "files": [
                    {
                        "file": "webcompiler.py",
                        "status": "partly",
                        "definitions": 3,
                        "native": 1,
                        "island": 2,
                        "fenced": 0,
                        "fences": 5,
                    },
                    {
                        "file": "targetfamilies.py",
                        "status": "fully",
                        "definitions": 2,
                        "native": 2,
                        "island": 0,
                        "fenced": 0,
                        "fences": 0,
                    },
                ],
            }
        )
    )

    inventory = build_selfhost_inventory.build(repo, assess)
    assert inventory["schemaVersion"] == 1
    assert inventory["target"] == "wasm32-wasi-musl"
    assert inventory["summary"]["modules"] == 2
    assert inventory["summary"]["definitions"] == 5
    assert inventory["summary"]["nativeDefinitions"] == 3
    assert inventory["summary"]["nativeDefinitionShare"] == 0.6
    assert inventory["summary"]["nativeReadyModules"] == 1
    assert inventory["summary"]["mixedModules"] == 1
    rows = {row["module"]: row for row in inventory["modules"]}
    assert rows["pyscriptc.webcompiler"]["plane"] == "mixed"
    assert rows["pyscriptc.targetfamilies"]["plane"] == "native-ready"
    assert not any(row["file"].startswith("runtime/") for row in inventory["modules"])


def test_committed_selfhost_inventory_matches_kernel_files(monkeypatch) -> None:
    build_selfhost_inventory = _inventory_module(monkeypatch)
    repo = Path(__file__).resolve().parents[1]
    inventory = json.loads((repo / "docs/superpowers/plans/browser-kernel-selfhost-inventory.json").read_text())
    kernel_python = {rel for rel in build_selfhost_inventory.kernel_files(repo) if rel.endswith(".py")}
    inventory_files = {row["file"] for row in inventory["modules"]}
    assert inventory_files == kernel_python
    summary = inventory["summary"]
    assert summary["modules"] == len(inventory["modules"])
    assert summary["definitions"] == sum(row.get("definitions", 0) for row in inventory["modules"])
    assert summary["nativeDefinitions"] == sum(row.get("native", 0) for row in inventory["modules"])
    assert summary["fences"] == sum(row.get("fences", 0) for row in inventory["modules"])
