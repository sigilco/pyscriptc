"""Sync the models.dev catalog into the regenerable lock file.

Run under CPython against a fresh api.json snapshot:

    python sync_catalog.py api.json

or with no argument to fetch the live catalog first (needs network):

    python sync_catalog.py

Writes `llmclient/catalog.lock.json` - the pinned lock the library reads
at runtime. The pnpm-lock shape: the repo commits one lock for
reproducibility, regeneration is the workflow, and the diff of a re-sync
is reviewable data rather than generated code.
"""

import json
import sys
import urllib.request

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
API_URL = "https://models.dev/api.json"


def rows(raw):
    for pid in sorted(raw):
        p = raw[pid]
        dialect = DIALECTS.get(p.get("npm", ""))
        if dialect is None:
            continue
        yield pid, p, dialect


def distill(raw) -> dict:
    provider_base = {}
    provider_env = {}
    provider_dialect = {}
    model_context = {}
    model_cost_in = {}
    model_cost_out = {}
    for pid, p, dialect in rows(raw):
        provider_base[pid] = p.get("api") or PROVIDER_DEFAULTS.get(pid, "") or DEFAULTS.get(dialect, "")
        provider_env[pid] = (p.get("env") or [""])[0]
        provider_dialect[pid] = dialect
        for mid, m in sorted((p.get("models") or {}).items()):
            key = pid + "/" + mid
            model_context[key] = (m.get("limit") or {}).get("context") or 0
            # Costs embed as integer micro-dollars per million tokens:
            # the precision is noise against the bills they estimate.
            model_cost_in[key] = round(((m.get("cost") or {}).get("input") or 0.0) * 1000000)
            model_cost_out[key] = round(((m.get("cost") or {}).get("output") or 0.0) * 1000000)
    return {
        "format": "llmclient-catalog-lock/v1",
        "source": "models.dev api.json, distilled",
        "PROVIDER_BASE": provider_base,
        "PROVIDER_ENV": provider_env,
        "PROVIDER_DIALECT": provider_dialect,
        "MODEL_CONTEXT": model_context,
        "MODEL_COST_IN": model_cost_in,
        "MODEL_COST_OUT": model_cost_out,
    }


def main() -> None:
    if len(sys.argv) > 1:
        raw = json.load(open(sys.argv[1]))
    else:
        with urllib.request.urlopen(API_URL, timeout=60) as resp:
            raw = json.load(resp)
    lock = distill(raw)
    out_path = "llmclient/catalog.lock.json"
    with open(out_path, "w") as f:
        json.dump(lock, f, indent=1, sort_keys=True)
        f.write("\n")
    print(
        "catalog lock synced:",
        len(lock["PROVIDER_BASE"]),
        "providers,",
        len(lock["MODEL_CONTEXT"]),
        "models ->",
        out_path,
    )


if __name__ == "__main__":
    main()
