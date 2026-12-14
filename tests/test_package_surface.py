"""The flat compat surface loads lazily (PEP 562).

`import pyscriptc` is the compiler toolchain and stays light: the everyday
SDK spellings resolve on first access, so applications that depend on the
package purely for the debug-interpreted compat layer never pay for pieces
they do not touch. Modeled on pydantic's lazy __init__ machinery.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

LAZINESS_PROBE = """
import sys
import pyscriptc
assert "pyscriptc._runtime_model" not in sys.modules, "the compat module loaded eagerly"
assert "typed_loads" in dir(pyscriptc)
from pyscriptc import typed_loads
assert "pyscriptc._runtime_model" in sys.modules, "access did not load the module"
assert pyscriptc.typed_loads is typed_loads, "repeated access does not re-resolve"
assert pyscriptc.typed_dumps is not None
assert pyscriptc.Field is not None
assert pyscriptc.AfterValidator is not None
try:
    pyscriptc.not_a_spelling
except AttributeError:
    pass
else:
    raise SystemExit("unknown attribute did not raise")
print("ok")
"""


def test_flat_surface_loads_lazily() -> None:
    got = subprocess.run(
        [sys.executable, "-c", LAZINESS_PROBE],
        capture_output=True,
        text=True,
        env=ENV,
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout.strip() == "ok"


def test_all_is_the_lazy_table() -> None:
    probe = "import pyscriptc; print(sorted(pyscriptc.__all__))"
    got = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env=ENV)
    assert got.returncode == 0, got.stderr
    expected = ["AfterValidator", "Field", "db_execute", "db_query", "db_query_one", "typed_dumps", "typed_loads"]
    assert got.stdout.strip() == str(sorted(expected))
