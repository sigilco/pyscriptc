# SPDX-License-Identifier: Apache-2.0
"""The ownership-correct rebind ordering (issue #2084).

`f = transform(f)` reads the handle its own overwrite free releases. The
sound sequence evaluates the new value into a temporary first, frees the
old binding, then rebinds - and the self-reading shape compiles rather
than corrupting memory. A plain rebind keeps the free-first order it
always had: nothing there depends on the old value.
"""

from pathlib import Path

from pyscriptc.emit.llvm import emit_llvm
from pyscriptc.ffi_manifest import load_manifest
from pyscriptc.lower import lower_source
from pyscriptc.stdlib_queue import ffi_modules

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tests" / "fixtures" / "ffi" / "ffx.toml"


def _lower(source: str):
    manifest = load_manifest(MANIFEST)
    with ffi_modules([manifest]):
        return lower_source(source, "ffx_demo.py")


def test_the_self_reading_rebind_compiles_clean() -> None:
    source = (
        "import ffx\n"
        "\n"
        "def main() -> int:\n"
        "    r: ffx.Resource = ffx.open('x')\n"
        "    r = ffx.take(r)\n"
        "    return ffx.use(r, 2)\n"
    )
    module = _lower(source)
    assert module["fences"] == []


def test_the_free_follows_the_transform_in_the_emitted_ir() -> None:
    source = (
        "import ffx\n"
        "\n"
        "def main() -> int:\n"
        "    r: ffx.Resource = ffx.open('x')\n"
        "    r = ffx.take(r)\n"
        "    return ffx.use(r, 2)\n"
    )
    module = _lower(source)
    ll = emit_llvm(module, standalone=True)
    body = ll[ll.index("@ps.user.main(") :]
    take_at = body.index("call ptr @ps_ffi_ffx_take")
    close_at = body.index("call void @ps_ffi_ffx_close", take_at)
    assert take_at < close_at, "the transform must evaluate before the overwrite free fires"


def test_the_temp_spill_binds_the_new_value_before_the_free() -> None:
    source = (
        "import ffx\n"
        "\n"
        "def main() -> int:\n"
        "    r: ffx.Resource = ffx.open('x')\n"
        "    r = ffx.take(r)\n"
        "    return ffx.use(r, 2)\n"
    )
    module = _lower(source)
    fn = module["functions"][0]
    names = [local["name"] for local in fn["locals"]]
    assert any(name.startswith("rebind$r$") for name in names), names


def test_a_plain_rebind_keeps_the_free_first_order() -> None:
    """`r = ffx.open('y')` over an owned r: nothing in the new value reads
    the old, so the original free-first sequence stands - no temp spill."""
    source = (
        "import ffx\n"
        "\n"
        "def main() -> int:\n"
        "    r: ffx.Resource = ffx.open('x')\n"
        "    r = ffx.open('y')\n"
        "    return ffx.use(r, 2)\n"
    )
    module = _lower(source)
    fn = module["functions"][0]
    names = [local["name"] for local in fn["locals"]]
    assert not any(name.startswith("rebind$") for name in names), names
