"""Spike compiler: CPython ast to a Python typed IR to LLVM.

The package doubles as the pure-Python half of the compile-native model
layer: `parse`, `Field` and `AfterValidator` run as ordinary Python
here, and the compiler recognizes the identical spellings and lowers them
natively — the same file behaves the same in both worlds.
"""

import importlib as _importlib
from typing import TYPE_CHECKING as _TYPE_CHECKING

if _TYPE_CHECKING:
    from pyscriptc._runtime_db import (
        db_execute as db_execute,
    )
    from pyscriptc._runtime_db import (
        db_query as db_query,
    )
    from pyscriptc._runtime_db import (
        db_query_one as db_query_one,
    )
    from pyscriptc._runtime_model import (
        AfterValidator as AfterValidator,
    )
    from pyscriptc._runtime_model import (
        Field as Field,
    )
    from pyscriptc._runtime_model import (
        dump as dump,
    )
    from pyscriptc._runtime_model import (
        parse as parse,
    )
    from pyscriptc._runtime_pool import (
        pool_map as pool_map,
    )


def _resolve_version() -> str:
    """Release version of this pyscriptc.

    Order: the `_release.py` stamp written next to the PostHog token stamp in the
    release and CI workflows (release truth, also present in the frozen binary),
    then the installed package metadata (dev checkouts install from pyproject.toml),
    then an unknown marker.
    """
    try:
        from pyscriptc._release import VERSION

        return str(VERSION)
    except ModuleNotFoundError:
        pass
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as _metadata_version

    try:
        return _metadata_version("pyscriptc")
    except PackageNotFoundError:
        return "0+unknown"


# The flat compat surface loads lazily (PEP 562): `import pyscriptc` is the
# compiler toolchain and stays light, while the everyday SDK spellings —
# parse and friends — resolve on first access. This is the pydantic
# machinery: one flat import surface whose depth costs nothing until used,
# so applications depending on the package purely for the debug-interpreted
# compat layer never pay for pieces they do not touch.
_LAZY = {
    "AfterValidator": "pyscriptc._runtime_model",
    "Field": "pyscriptc._runtime_model",
    "db_execute": "pyscriptc._runtime_db",
    "db_query": "pyscriptc._runtime_db",
    "db_query_one": "pyscriptc._runtime_db",
    "dump": "pyscriptc._runtime_model",
    "parse": "pyscriptc._runtime_model",
    "pool_map": "pyscriptc._runtime_pool",
}

__all__ = sorted(_LAZY)


# The version cache lives in a module-level private the reload machinery
# rebinds, never in `__version__` itself: a reloaded module must resolve
# afresh (the release stamp can arrive between import and reload), while a
# cached `__version__` global would survive the reload and answer stale.
_version_cache: str | None = None


def __getattr__(name: str):
    if name == "__version__":
        global _version_cache
        if _version_cache is None:
            _version_cache = _resolve_version()
        return _version_cache
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(_importlib.import_module(module_name), name)
    # A plain dict write: `globals()` is never a typed record, so the
    # access-layer spelling would only drag tacc into every package import
    # (tests/test_shadow_annotations.py pins the lazy surface exactly).
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted([*globals(), *_LAZY])
