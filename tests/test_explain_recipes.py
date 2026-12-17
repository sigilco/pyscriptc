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
    assert "store_true" in data["before"]
    assert '"--verbose" in sys.argv' in data["after"]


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
    assert "Path.open, glob, with_suffix and with_name compile natively" in text
    assert "file=sys.stderr" in text


# --- v2: message-keyed triggers ---------------------------------------------


def test_trigger_matches_the_fence_message():
    from pyscriptc.diagnostics import explain_message

    data = explain_message("PS2002", "prog.py:12: PS2002: func is not an arm of the dynamic value sum (issue #1226)")
    assert data is not None
    assert data["matched_trigger"] == "func is not an arm of the dynamic value sum"
    assert data["kind"] == "respell"
    assert "def dispatch" in data["after"]
    assert "table[key](args)" in data["note"]


def test_no_trigger_match_keeps_the_base_pair():
    from pyscriptc.diagnostics import explain_message

    data = explain_message("PS2002", "prog.py:3: PS2002: module os is not a value in the static subset")
    assert data is not None
    assert "matched_trigger" not in data


def test_triggers_validate_against_the_controlled_vocabulary():
    for entry in DIAGNOSTICS.values():
        for trigger in entry.triggers:
            assert trigger.kind in {"respell", "workaround", "blocked"}
            assert trigger.before and trigger.after, f"{entry.code} trigger {trigger.substring!r} needs the pair"
            assert trigger.substring, f"{entry.code} carries an empty trigger substring"


def test_r6_dict_state_recipe_is_message_keyed():
    from pyscriptc.diagnostics import explain_message

    data = explain_message("PS1001", "x.py:2: PS1001: state needs an annotation before use")
    assert data is not None
    assert "dataclass" in data["after"]
    assert "fixed-shape record" in data["note"]


def test_r7_manual_argv_recipe_is_message_keyed():
    from pyscriptc.diagnostics import explain_message

    data = explain_message("PS2003", "x.py:4: PS2003: argparse.add_argument keyword choices is not lowered")
    assert data is not None
    assert "sys.argv" in data["after"]


def test_cli_message_flag_picks_the_trigger():
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "explain",
            "PS2002",
            "--message",
            "func is not an arm of the dynamic value sum",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert "def dispatch" in proc.stdout
    assert "Note:" in proc.stdout


def test_cli_message_json_marks_the_match():
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "explain",
            "PS2002",
            "--json",
            "--message",
            "func is not an arm of the dynamic value sum",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["matched_trigger"] == "func is not an arm of the dynamic value sum"


def test_explain_json_lists_the_triggers():
    data = explain_json("PS2002")
    assert data is not None
    substrings = [t["substring"] for t in data["triggers"]]
    assert "func is not an arm of the dynamic value sum" in substrings
