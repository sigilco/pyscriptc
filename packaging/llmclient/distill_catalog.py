"""Distill the models.dev catalog into the compile-native embedding.

Run under CPython against a fresh api.json: the catalog is data, never
code, so the snapshot is ordinary compile-time literals - and a runtime
refresh can layer over it in exactly the same shapes. The tables are
parallel str-keyed dicts rather than tuple rows: the compile-native
container shape.
"""

import json
import sys

DIALECTS = {
    "@ai-sdk/openai-compatible": "openai",
    "@ai-sdk/openai": "openai",
    "@ai-sdk/anthropic": "anthropic",
    # Provider-specific SDKs that speak a known wire dialect anyway.
    "@openrouter/ai-sdk-provider": "openai",
    "@ai-sdk/google": "openai",
    "@ai-sdk/google-vertex": "openai",
}
# First-party providers carry no api field: the SDK default applies.
# Provider-specific overrides for endpoints that differ from the dialect
# default - google's openai-compatible surface lives under /v1beta/openai.
PROVIDER_DEFAULTS = {"google": "https://generativelanguage.googleapis.com/v1beta/openai"}
DEFAULTS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
}


def rows(raw):
    for pid in sorted(raw):
        p = raw[pid]
        dialect = DIALECTS.get(p.get("npm", ""))
        if dialect is None:
            continue
        yield pid, p, dialect


def main() -> None:
    raw = json.load(open(sys.argv[1] if len(sys.argv) > 1 else "api.json"))
    out = []
    out.append('"""The distilled models.dev catalog, embedded at build time.')
    out.append("")
    out.append("Regenerate with `python distill_catalog.py api.json` against a fresh")
    out.append("snapshot. Parallel str-keyed tables: the compile-native container shape.")
    out.append('"""')
    out.append("")
    for table, pick in [
        (
            "PROVIDER_BASE",
            lambda p, d, pid: repr(p.get("api") or PROVIDER_DEFAULTS.get(pid, "") or DEFAULTS.get(d, "")),
        ),
        ("PROVIDER_ENV", lambda p, d, pid: repr((p.get("env") or [""])[0])),
        ("PROVIDER_DIALECT", lambda p, d, pid: repr(d)),
    ]:
        out.append(table + " = {")
        for pid, p, dialect in rows(raw):
            out.append(f"    {pid!r}: {pick(p, dialect, pid)},")
        out.append("}")
        out.append("")
    for table, pick in [
        ("MODEL_CONTEXT", lambda m: repr((m.get("limit") or {}).get("context") or 0)),
        # Costs embed as integer micro-dollars per million tokens: the
        # compile-native exportable tables are int/str-valued, and the
        # precision is noise against the bills they estimate.
        ("MODEL_COST_IN", lambda m: repr(round(((m.get("cost") or {}).get("input") or 0.0) * 1000000))),
        ("MODEL_COST_OUT", lambda m: repr(round(((m.get("cost") or {}).get("output") or 0.0) * 1000000))),
    ]:
        out.append(table + " = {")
        for pid, p, _dialect in rows(raw):
            for mid, m in sorted((p.get("models") or {}).items()):
                out.append(f"    {pid + '/' + mid!r}: {pick(m)},")
        out.append("}")
        out.append("")
    open("llmclient/_catalog.py", "w").write("\n".join(out) + "\n")
    print("catalog distilled:", len(out), "lines")


if __name__ == "__main__":
    main()
