"""Distill sherlock's data.json into the compile-native embedding.

The catalog is data, never code: a JSON document shaped for one typed
parse at startup. Site rows become a `{"rows": [...]}` wrapper so the
root model carries the proven nested list-of-models shape. Fields are
normalized at build time: errorMsg always a list, absent keys absent.
"""

import json
import sys


def main() -> None:
    raw = json.load(open(sys.argv[1] if len(sys.argv) > 1 else "data.json"))
    rows = []
    for name in sorted(raw):
        row = raw[name]
        if not isinstance(row, dict):
            continue  # the $schema row
        out = {"name": name}
        for key in ("url", "urlMain", "errorType", "errorUrl", "regexCheck", "urlProbe", "username_claimed"):
            if key in row:
                out[key] = row[key]
        if "errorCode" in row:
            out["errorCode"] = row["errorCode"]
        if "errorMsg" in row:
            msgs = row["errorMsg"]
            out["errorMsg"] = msgs if isinstance(msgs, list) else [msgs]
        rows.append(out)
    document = json.dumps({"rows": rows}, separators=(",", ":"))
    with open("sherlocknative/_catalog.py", "w") as fh:
        fh.write('"""The distilled sherlock site catalog, embedded at build time.\n\n')
        fh.write("# ruff: noqa: E501 - generated single-line data payload\n")
        fh.write("Regenerate with `python distill_catalog.py data.json`. The catalog is\n")
        fh.write("data, never code: one typed parse at startup, in both worlds.\n")
        fh.write('"""\n\n')
        fh.write("CATALOG_JSON = " + repr(document) + "\n")
    print(f"catalog distilled: {len(rows)} sites, {len(document)} bytes")


if __name__ == "__main__":
    main()
