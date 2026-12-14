"""Shard layout for the compat data documents.

The monolithic documents (`data/compat/support.json`, `what_will_fail.json`,
`compat.json`) conflict on every parallel branch: each regeneration rewrites
the volatile `generated`/`commit` stamps and the derived aggregate counters,
so two branches that change disjoint rows still produce overlapping byte
hunks. The treadmill — rebase, regenerate, rerun CI — is the cost.

The committed form is a shard directory per document instead:

```
data/compat/support/
    _meta.json          schema, sources, summary inputs — no stamps
    builtins/len.json   one file per row, keyed by a stable slug
    stdlib/json.json
    ...
```

The volatile stamps (`generated`, `commit`) never enter committed content:
they are stamped at assembly time from the tree being assembled. Derived
aggregates (`summary`, fence counters) are recomputed at assembly from the
rows, so a branch never commits them either. What remains in a row shard is
measured content keyed by a stable id — disjoint row edits merge cleanly in
git, and only two branches changing the same row genuinely conflict, which
is the honest semantic conflict anyway.

`assemble()` merges a shard directory back into the monolithic document the
consumers (tests, the compat site) already read; the site build materializes
the monoliths as gitignored artifacts. Row order in the assembled arrays is
the sorted shard order — deterministic regardless of merge order.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "compat"


def slug(text: str) -> str:
    """Stable shard key for a row label or name."""
    out = []
    for char in text.lower():
        if char.isalnum():
            out.append(char)
        elif out and out[-1] != "-":
            out.append("-")
    return "".join(out).strip("-") or "row"


def write_tree(directory: Path, files: dict[str, str]) -> None:
    """Write the shard tree, removing shards that no longer exist."""
    directory.mkdir(parents=True, exist_ok=True)
    written: set[Path] = set()
    for rel, content in files.items():
        path = directory / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_text(encoding="utf-8") != content:
            path.write_text(content, encoding="utf-8")
        written.add(path)
    for stale in sorted(directory.rglob("*.json"), reverse=True):
        if stale not in written:
            stale.unlink()
    for child in sorted(directory.rglob("*"), reverse=True):
        if child.is_dir() and not any(child.iterdir()):
            child.rmdir()


def write_shards(
    directory: Path,
    meta: dict[str, Any],
    sections: dict[str, list[tuple[str, dict[str, Any]]]],
) -> None:
    """Write one shard directory: `_meta.json` plus `<section>/<key>.json` rows.

    `sections` maps the array name to its (key, row) pairs. The meta dict
    carries everything else in the document except the volatile stamps.
    """
    files: dict[str, str] = {
        "_meta.json": json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
    }
    for section, rows in sections.items():
        seen: set[str] = set()
        for key, row in rows:
            shard_key = key
            counter = 2
            while shard_key in seen:
                shard_key = f"{key}-{counter}"
                counter += 1
            seen.add(shard_key)
            files[f"{section}/{shard_key}.json"] = json.dumps(row, indent=2, ensure_ascii=False) + "\n"
    write_tree(directory, files)


def read_shards(directory: Path) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    """Read a shard directory back into (meta, sections) with sorted row order."""
    meta = json.loads((directory / "_meta.json").read_text(encoding="utf-8"))
    sections: dict[str, list[dict[str, Any]]] = {}
    for section_dir in sorted(p for p in directory.iterdir() if p.is_dir()):
        rows = []
        for shard in sorted(section_dir.glob("*.json")):
            rows.append(json.loads(shard.read_text(encoding="utf-8")))
        sections[section_dir.name] = rows
    return meta, sections


def _row_key_support(section: str, row: dict[str, Any]) -> str:
    if section == "packages":
        return slug(str(row["name"]))
    return slug(str(row["label"]))


def _row_key_cause(_section: str, row: dict[str, Any]) -> str:
    return slug(str(row["id"]))


def _row_key_compat(section: str, row: dict[str, Any]) -> str:
    if section in ("builtins", "stdlib", "language"):
        return slug(str(row["id"]))
    if section == "packages":
        return slug(str(row.get("import_name") or row["name"]))
    if section == "fences":
        return slug(str(row["code"]))
    return slug(str(row.get("id") or row.get("label") or row.get("name") or "row"))


def split_support(doc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, list[tuple[str, dict[str, Any]]]]]:
    meta = {"schema": doc["schema"], "sources": doc["sources"]}
    sections = {}
    for section in ("builtins", "stdlib", "operators", "packages"):
        rows = doc.get(section, [])
        sections[section] = [(_row_key_support(section, row), row) for row in rows]
    return meta, sections


def assemble_support(
    meta: dict[str, Any], sections: dict[str, list[dict[str, Any]]], stamps: dict[str, str]
) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "schema": meta["schema"],
        "generated": stamps.get("generated", ""),
        "commit": stamps.get("commit", ""),
        "sources": meta["sources"],
    }
    summary: dict[str, Any] = {}
    for section in ("builtins", "stdlib", "operators", "packages"):
        rows = sections.get(section, [])
        tally = {"green": 0, "yellow": 0, "red": 0}
        key_of = {"🟢": "green", "🟡": "yellow", "🔴": "red"}
        for row in rows:
            bucket = key_of.get(row.get("status", ""))
            if bucket:
                tally[bucket] += int(row.get("count", 1))
        summary[section] = tally
        doc[section] = rows
    doc["summary"] = summary
    return doc


def split_what_will_fail(doc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, list[tuple[str, dict[str, Any]]]]]:
    meta = {"schema": doc["schema"], "sources": doc["sources"], "scripts": doc.get("summary", {}).get("scripts", 0)}
    sections = {"causes": [(_row_key_cause("causes", row), row) for row in doc.get("causes", [])]}
    return meta, sections


def assemble_what_will_fail(
    meta: dict[str, Any], sections: dict[str, list[dict[str, Any]]], stamps: dict[str, str]
) -> dict[str, Any]:
    causes = sections.get("causes", [])
    codes = sorted(
        {
            str(fence["code"])
            for row in causes
            for fence in row.get("fences", [])
            if isinstance(fence, dict) and "code" in fence
        }
    )
    total = sum(len(row.get("fences", [])) for row in causes)
    return {
        "schema": meta["schema"],
        "generated": stamps.get("generated", ""),
        "commit": stamps.get("commit", ""),
        "sources": meta["sources"],
        "summary": {"scripts": meta.get("scripts", 0), "total_fences": total, "unique_codes": codes},
        "causes": causes,
    }


def split_compat(doc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, list[tuple[str, dict[str, Any]]]]]:
    # The island section carries per-run stamps; the committed meta blanks
    # them and assembly fills them back, so a regeneration that changes no
    # measurement rewrites no committed byte.
    island = dict(doc.get("island", {}))
    island["date"] = ""
    island["commit"] = ""
    meta = {
        "schema": doc["schema"],
        "sources": doc["sources"],
        "channel": doc.get("channel", {}),
        "island": island,
        "ladder": doc.get("ladder", {}),
        # weighted_pass derives from the external nightly score weights, not
        # from any row, so assembly cannot recompute it — it is measured input.
        "weighted_pass": doc.get("summary", {}).get("weighted_pass", 0.0),
    }
    sections = {}
    for section in ("builtins", "stdlib", "packages", "language", "fences"):
        rows = doc.get(section, [])
        if rows and isinstance(rows, list) and isinstance(rows[0], dict):
            sections[section] = [(_row_key_compat(section, row), row) for row in rows]
    # History points shard one file per date: two branches measuring the same
    # day write byte-identical points, which git merges cleanly either way.
    history_rows = [row for row in doc.get("history", []) if isinstance(row, dict) and row.get("date")]
    sections["history"] = [(str(row["date"]), row) for row in history_rows]
    return meta, sections


def assemble_compat(
    meta: dict[str, Any], sections: dict[str, list[dict[str, Any]]], stamps: dict[str, str]
) -> dict[str, Any]:
    history_rows = sorted(
        (row for row in sections.get("history", []) if isinstance(row, dict)), key=lambda row: str(row.get("date", ""))
    )
    # The generated stamp is the last measurement's date by construction —
    # the writer appends a history point the day it measures — so assembly
    # derives it from the newest history row when no stamp is in hand.
    generated = stamps.get("generated", "") or (str(history_rows[-1].get("date", "")) if history_rows else "")
    doc: dict[str, Any] = {
        "schema": meta["schema"],
        "generated": generated,
        "commit": stamps.get("commit", ""),
        "sources": meta["sources"],
        "channel": meta.get("channel", {}),
    }
    for section in ("builtins", "stdlib", "packages", "language", "fences"):
        if section in sections:
            doc[section] = sections[section]
    doc["ladder"] = meta.get("ladder", {})
    island = dict(meta.get("island", {}))
    if not island.get("date"):
        island["date"] = generated
    if not island.get("commit"):
        island["commit"] = stamps.get("commit", "")
    doc["island"] = island
    summary: dict[str, Any] = {}
    for prefix, section in (("builtins", "builtins"), ("stdlib", "stdlib"), ("packages", "packages")):
        rows = sections.get(section, [])
        full = sum(1 for r in rows if r.get("status") == "full")
        partial = sum(1 for r in rows if r.get("status") == "partial")
        none = sum(1 for r in rows if r.get("status") == "none")
        summary[f"{prefix}_full"] = full
        summary[f"{prefix}_partial"] = partial
        summary[f"{prefix}_none"] = none
    summary["fences"] = sum(
        int(r.get("fences", 0)) for r in sections.get("packages", []) if isinstance(r.get("fences"), int)
    )
    summary["weighted_pass"] = meta.get("weighted_pass", 0.0)
    doc["summary"] = summary
    doc["history"] = history_rows
    return doc


SPECS = {
    "support": (split_support, assemble_support),
    "what_will_fail": (split_what_will_fail, assemble_what_will_fail),
    "compat": (split_compat, assemble_compat),
}


def write_document(name: str, doc: dict[str, Any]) -> None:
    """Split a built document into its shard tree under data/compat/<name>/."""
    split, _ = SPECS[name]
    meta, sections = split(doc)
    write_shards(DATA / name, meta, sections)


def assemble_document(name: str, stamps: dict[str, str] | None = None) -> dict[str, Any]:
    """Assemble the monolithic document from its shard tree."""
    _, assemble = SPECS[name]
    meta, sections = read_shards(DATA / name)
    return assemble(meta, sections, stamps or {})


def split_to_strings(name: str, doc: dict[str, Any]) -> dict[str, str]:
    """The shard tree of a document as path -> content, without writing it."""
    split, _ = SPECS[name]
    meta, sections = split(doc)
    files: dict[str, str] = {
        "_meta.json": json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
    }
    for section, rows in sections.items():
        seen: set[str] = set()
        for key, row in rows:
            shard_key = key
            counter = 2
            while shard_key in seen:
                shard_key = f"{key}-{counter}"
                counter += 1
            seen.add(shard_key)
            files[f"{section}/{shard_key}.json"] = json.dumps(row, indent=2, ensure_ascii=False) + "\n"
    return files


def committed_tree(name: str) -> dict[str, str]:
    """The committed shard tree as path -> content, empty when absent."""
    directory = DATA / name
    if not directory.is_dir():
        return {}
    return {
        str(path.relative_to(directory)): path.read_text(encoding="utf-8") for path in sorted(directory.rglob("*.json"))
    }


def commit_document(name: str, doc: dict[str, Any], check: bool = False) -> list[str]:
    """Write a built document as its shard tree, or compare in check mode.

    Returns the list of drift messages — empty means the committed tree
    matches what the tree measures. In write mode the tree is rewritten
    and the drift list is empty by construction.
    """
    fresh = split_to_strings(name, doc)
    committed = committed_tree(name)
    drift: list[str] = []
    if check:
        for rel in sorted(set(fresh) | set(committed)):
            if rel not in committed:
                drift.append(f"{name}/{rel}: missing from the committed shards")
            elif rel not in fresh:
                drift.append(f"{name}/{rel}: stale shard, no longer measured")
            elif fresh[rel] != committed[rel]:
                drift.append(f"{name}/{rel}: out of date")
        return drift
    directory = DATA / name
    write_tree(directory, fresh)
    # The materialized monolith is a local convenience artifact for the
    # consumers that read it directly (the astro build's relative import);
    # it is gitignored and regenerated by every writer run. Consumers in a
    # fresh checkout assemble it from the committed shards instead.
    (DATA / f"{name}.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return drift


def load_document(name: str) -> dict[str, Any]:
    """The document from its materialized monolith, or assembled from shards.

    Dev trees that ran a writer carry the monolith artifact; fresh checkouts
    only carry the committed shards. Either way the content is the same
    modulo the volatile stamps, which the shard path stamps empty.
    """
    monolith = DATA / f"{name}.json"
    if monolith.is_file():
        return json.loads(monolith.read_text(encoding="utf-8"))
    return assemble_document(name)
