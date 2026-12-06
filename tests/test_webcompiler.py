"""Browser-profile compile API and zip-safe package resources."""

from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path

from pyscriptc.webcompiler import BROWSER_TARGET, compile_source

REFERENCE = """\
import math
import hashlib


def main() -> int:
    total: int = sum([1, 2, 3])
    root: int = int(math.sqrt(16))
    digest: str = hashlib.sha256(b"abc").hexdigest()[:8]
    print("sum", total, "sqrt", root, "sha", digest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


def test_compile_source_returns_standalone_wasm_llvm() -> None:
    result = compile_source(REFERENCE)
    assert result["success"] is True
    assert result["target"] == BROWSER_TARGET
    assert result["fences"] == []
    assert result["error"] is None
    llvm = result["llvm"]
    assert isinstance(llvm, str)
    assert "define i32 @__main_argc_argv" in llvm
    assert "declare ptr @ps_island_start" not in llvm


def test_browser_kernel_excludes_host_toolchain_plane() -> None:
    probe = r"""
import json
import sys
before = set(sys.modules)
from pyscriptc.webcompiler import compile_source
result = compile_source("def main() -> int:\n    return 0\n")
modules = sorted(m for m in sys.modules if m.startswith("pyscriptc") and m not in before)
print(json.dumps({"success": result["success"], "modules": modules}))
"""
    proc = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    payload = json.loads(proc.stdout)
    assert payload["success"] is True
    host_plane = {
        "pyscriptc.embed",
        "pyscriptc.rtcache",
        "pyscriptc.zigshim",
        "pyscriptc.licenses",
        "pyscriptc.sitedeps",
        "pyscriptc.stdlibzip",
        "pyscriptc.cachetemp",
    }
    assert host_plane.isdisjoint(payload["modules"])


def test_compile_source_refuses_unsupported_wasi_surface() -> None:
    result = compile_source("import subprocess\n\ndef main() -> int:\n    return subprocess.call(['echo', 'x'])\n")
    assert result["success"] is False
    assert result["error"]["code"] == "PSW006"
    assert "ps_sub_" in result["error"]["message"]


def test_compile_source_rejects_non_browser_target() -> None:
    result = compile_source("def main() -> int:\n    return 0\n", target="x86_64-linux-gnu")
    assert result["success"] is False
    assert result["error"]["code"] == "PSW001"


def test_target_resource_loads_from_zipimport(tmp_path: Path, monkeypatch) -> None:
    source_root = Path(__file__).resolve().parents[1] / "src" / "pyscriptc"
    archive = tmp_path / "pyscriptc-resource.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for name in ("__init__.py", "target.py", "target.json"):
            zf.write(source_root / name, f"pyscriptc/{name}")
    monkeypatch.syspath_prepend(str(archive))
    for name in list(sys.modules):
        if name == "pyscriptc" or name.startswith("pyscriptc."):
            monkeypatch.delitem(sys.modules, name)
    import pyscriptc.target as zipped_target

    assert zipped_target.TARGET_CPYTHON == "3.14.9"
    assert zipped_target.TARGET_MINOR == "3.14"
