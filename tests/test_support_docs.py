"""Support data drift test: scripts/support_data.toml against compat/data/support.json.

The generated data file is developer data, not user docs: it lives under
`compat/data/support.json` and the user-facing summary links to the compat site.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import json  # noqa: E402

from scripts.compat_shards import commit_document, load_document  # noqa: E402
from scripts.gen_support_table import DEFAULT_DATA, build  # noqa: E402


def test_build_has_no_errors() -> None:
    _, errors = build()
    assert errors == []


def test_generated_data_is_current() -> None:
    """The committed shard tree matches a fresh measurement of the tree.

    The monolith is a local assembly artifact, not the committed form:
    drift is the shard comparison `commit_document(check=True)` runs,
    which ignores the volatile stamps by construction.
    """
    files, errors = build()
    assert errors == []
    doc = json.loads(files[str(DEFAULT_DATA)])
    assert commit_document("support", doc, check=True) == []


def test_cli_check_flag() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "gen_support_table.py"), "--check"],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    assert result.returncode == 0, f"check failed: {result.stderr}\n{result.stdout}"


def test_support_json_structure() -> None:
    document = load_document("support")
    assert document["schema"] == "1"
    for key in ("sources", "summary", "builtins", "stdlib", "packages"):
        assert key in document, f"missing key {key}"
    assert "green" in document["summary"]["builtins"]
    assert len(document["builtins"]) > 0
    assert len(document["stdlib"]) > 0
