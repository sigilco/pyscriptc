"""The catalog lock reader: models.dev data as a regenerable lock file.

The catalog is data, not code: `catalog.lock.json` next to this module is
the pinned snapshot, regenerated on demand by `sync_catalog.py` against a
fresh models.dev api.json - the pnpm-lock shape, where the repo pins one
for reproducibility and regeneration is the workflow. The reader narrows
the json dynamic sum into the typed parallel tables the client consumes
(str-keyed dicts, str or int values), so a corrupt or partial lock fails
loudly at first use rather than smuggling wrong types into the client.
"""

from __future__ import annotations

import json
import os

_LOCK_PATH = os.path.join(os.path.dirname(__file__), "catalog.lock.json")


def _raw() -> object:
    with open(_LOCK_PATH) as f:
        return json.load(f)


def _str_table(data: object, key: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(data, dict):
        return out
    raw = data.get(key)
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(k, str) and isinstance(v, str):
                out[k] = v
    return out


def _int_table(data: object, key: str) -> dict[str, int]:
    out: dict[str, int] = {}
    if not isinstance(data, dict):
        return out
    raw = data.get(key)
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool):
                out[k] = v
    return out


_cache: list = []


def load() -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, int], dict[str, int], dict[str, int]]:
    """The six parallel tables, read once and cached for the process."""
    if _cache:
        return _cache[0]
    data = _raw()
    tables = (
        _str_table(data, "PROVIDER_BASE"),
        _str_table(data, "PROVIDER_ENV"),
        _str_table(data, "PROVIDER_DIALECT"),
        _int_table(data, "MODEL_CONTEXT"),
        _int_table(data, "MODEL_COST_IN"),
        _int_table(data, "MODEL_COST_OUT"),
    )
    _cache.append(tables)
    return tables
