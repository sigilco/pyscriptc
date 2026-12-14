"""The explain recipe depth (#1863): kinds, before/after pairs, JSON output."""

from __future__ import annotations

import json
import subprocess
import sys

from pyscriptc.diagnostics import DIAGNOSTICS, explain, explain_json


def test_respell_entries_render_the_before_after_pair():
    text = explain("PS1001")
    assert text is not None
    assert "Respell - before:" in text
    assert "def process(stream, state):" in text
    assert "def process(stream: TextIO, state: State):" in text


def test_kind_tags_are_controlled_vocabulary():
    for entry in DIAGNOSTICS.values():
        assert entry.kind in {"", "respell", "workaround", "blocked"}
        if entry.before:
            assert entry.after, f"{entry.code} carries a before without an after"
            assert entry.kind, f"{entry.code} carries a rewrite pair without a kind"


def test_entries_without_recipes_render_unchanged():
    text = explain("PS0101")
    assert text is not None
    assert "before:" not in text


def test_explain_json_is_machine_readable():
    data = explain_json("PS2003")
    assert data is not None
    assert data["kind"] == "workaround"
    assert 'input("what? ")' in data["before"]
    assert 'print("what? ", end="")' in data["after"]


def test_explain_json_unknown_code_is_none():
    assert explain_json("PS9999") is None


def test_cli_explain_json_flag():
    proc = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "explain", "PS1003", "--json"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["code"] == "PS1003"
    assert data["kind"] == "respell"


def test_cascade_meta_recipe_lives_in_ps2002():
    text = explain("PS2002")
    assert text is not None
    assert "not a local or parameter" in text
    assert "do not edit the read site" in text


def test_ps2001_names_the_blocked_surface_and_the_negative_recipe():
    text = explain("PS2001")
    assert text is not None
    assert "sys.stdin" in text
    assert "open(str(p))" in text
    assert "file=sys.stderr" in text
