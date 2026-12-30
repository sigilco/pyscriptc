"""Browser-profile compile API and zip-safe package resources."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tarfile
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
        "pyscriptc.mobile",
        "pyscriptc.ffi_manifest",
        "pyscriptc.config",
        "pyscriptc.emit.llvm._driver",
        "pyscriptc.dwarf",
    }
    assert host_plane.isdisjoint(payload["modules"])
    # The inventory is allowed to shrink, but new kernel imports need an explicit
    # payload-size/self-hosting review rather than arriving as import side effects.
    # lower/_service.py (#1676) is the serve() composition lowering: it is
    # compiler machinery the browser kernel needs for parity, reviewed as
    # one module of payload growth. ctfe.py (#1773) is the compile-time
    # evaluator shared by the lowering fold positions: kernel machinery
    # likewise, reviewed as one further module. lower/_cache_expand.py is
    # the functools memoization synthesis: lowering machinery, reviewed as
    # one further module.
    # tacc.py (#2156) is the typed-or-dict IR access layer: the typed-HIR
    # migration's kernel machinery, reviewed as one further module.
    # restlower/_inspect.py (#2196) is the inspect.isawaitable static fold:
    # lowering machinery, reviewed as one further module.
    # The scalar migration wave (#2232, PR #2321) rows fifty members across
    # eleven modules plus the os batch: every rowed module generates its
    # binding module, measuring 141, so the ceiling moves to 145.
    # The positional migration tail adds the inspect/socket/threading and
    # class-returning datetime/pathlib rows to the probe's import closure,
    # measuring 148. The subprocess check_output row adds one more generated
    # binding module: 149. The logging rows add one more: 150. The sys
    # stdio rows add one more: 151. The base64 rows add one more: 152. The
    # math rows add two: the generated handler and the leaf metadata module
    # shared with the emitter without importing the restlower package.
    # The urllib.parse rows add one generated handler; the remaining wave
    # fallback lives in the already imported urllib module. The re.escape row
    # adds one generated handler reached through the lowerer's direct re seam.
    # The hash constructor rows add one generated handler: 157 modules.
    # emit/_direct_borrow.py joins the kernel with the direct-lane ownership
    # proof: it is the lightweight scan the LLVM emitter uses, deliberately
    # independent of the host-only MIR adapter. lower/_poolmap.py (#2751)
    # joins it as compile-time rewrite machinery, reviewed as one further
    # module; the interpreted veneer half is payload data, not an import of
    # the browser compiler kernel.
    assert (
        len(payload["modules"]) <= 159
    )  # the row migration generates _gen_<module> binding modules, one per rowed module needing keyword binding


def test_compile_source_refuses_unsupported_wasi_surface() -> None:
    result = compile_source("import subprocess\n\ndef main() -> int:\n    return subprocess.call(['echo', 'x'])\n")
    assert result["success"] is False
    assert result["error"]["code"] == "PSW006"
    assert "ps_sub_" in result["error"]["message"]


def test_compile_source_does_not_read_project_config(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "pyproject.toml").write_text('[tool.pyscriptc.imports]\nnomoremod = "refuse"\n')
    monkeypatch.chdir(tmp_path)
    result = compile_source("import nomoremod\ndef main() -> int:\n    return 0\n")
    assert result["success"] is False
    assert result["error"]["code"] == "PSW005"
    assert "nomoremod is not in the closed import table" in result["diagnostics"]
    assert "refused by the `imports` policy" not in result["diagnostics"]


def test_browser_payload_is_kernel_scoped(tmp_path: Path, monkeypatch) -> None:
    repo = Path(__file__).resolve().parents[1]
    script = repo / "packaging" / "wasm" / "build_compiler_payload.py"
    zstd_spec = importlib.util.spec_from_file_location("zstd_compress", script.with_name("zstd_compress.py"))
    assert zstd_spec is not None and zstd_spec.loader is not None
    zstd_compress = importlib.util.module_from_spec(zstd_spec)
    zstd_spec.loader.exec_module(zstd_compress)
    monkeypatch.setitem(sys.modules, "zstd_compress", zstd_compress)
    spec = importlib.util.spec_from_file_location("build_compiler_payload", script)
    assert spec is not None and spec.loader is not None
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    monkeypatch.setattr(builder, "compress_zstd", lambda data: data)

    archive = tmp_path / "payload.tar"
    metadata = builder.build(repo, archive)
    # audit.py (#2231) joins the kernel: the audit stream is compile
    # semantics, so the browser lane emits the same notes the CLI does.
    # _gen_copy.py (the first templated row) is one more payload module.
    # The scalar migration wave adds one generated binding module per rowed
    # module (posixpath through unicodedata plus the os batch): 157 entries.
    # contracts.py joins the kernel with the verification artifact (#2451):
    # 160 entries. The vendored hash package rides the selfpack payload
    # with the runtime sources (#2414): 164 entries. The positional-row
    # migration tail adds seven generated binding modules (fnmatch, inspect,
    # socket, threading, warnings, datetime and pathlib): 171 entries. The
    # subprocess check_output row adds one more: 172 entries. The logging rows
    # add one generated binding module: 173 entries. The sys stdio rows add one
    # more: 174 entries. The base64 rows add one more: 175 entries. The math
    # rows add the generated handler and the leaf metadata module: 177 entries.
    # The urllib.parse rows add one generated handler: 178 entries. The
    # re.escape row adds one generated handler: 179 entries. The hash
    # constructor rows add one generated handler: 180 entries. The direct-lane
    # borrow proof adds one lightweight emitter module without the MIR adapter:
    # 181 entries. lower/_poolmap.py is compiler machinery and _runtime_pool.py
    # is the interpreted half of the same veneer (#2751): 183 entries.
    assert metadata["entries"] < 184
    with tarfile.open(archive) as tar:
        names = set(tar.getnames())
        tar.extractall(tmp_path / "extracted")
    assert "pyscriptc/webcompiler.py" in names
    assert "pyscriptc/target.json" in names
    assert not any(name.startswith("pyscriptc/cli/") for name in names)
    for rel in ("embed.py", "rtcache.py", "zigshim.py", "typefacts.py", "package.py", "deps.py"):
        assert f"pyscriptc/{rel}" not in names

    probe = r"""
import json
import pyscriptc
from pyscriptc.webcompiler import compile_source
cases = {
    "reference": (
        "import math\nimport hashlib\ndef main() -> int:\n"
        "    print(math.sqrt(16), hashlib.sha256(b'abc').hexdigest()[:8])\n"
        "    return 0\n"
    ),
    "class": (
        "class Box:\n    def __init__(self, x: int) -> None:\n        self.x = x\n"
        "def main() -> int:\n    return Box(3).x\n"
    ),
    "bisect": "import bisect\ndef main() -> int:\n    return bisect.bisect_left([1, 3], 2)\n",
    "fence": "import threading\ndef main() -> int:\n    threading.Thread(target=lambda: None).start()\n    return 0\n",
}
results = {name: compile_source(source) for name, source in cases.items()}
print(json.dumps({
    "module": pyscriptc.__file__,
    "success": {name: bool(result["success"]) for name, result in results.items()},
    "codes": {name: (result["error"] or {}).get("code") for name, result in results.items()},
}))
"""
    env = dict(os.environ)
    extracted = tmp_path / "extracted"
    env["PYTHONPATH"] = str(extracted) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True, env=env)
    payload = json.loads(proc.stdout)
    assert payload["module"].startswith(str(extracted))
    assert payload["success"] == {"reference": True, "class": True, "bisect": True, "fence": False}
    assert payload["codes"]["fence"] == "PSW005"


def test_compile_source_rejects_non_browser_target() -> None:
    result = compile_source("def main() -> int:\n    return 0\n", target="x86_64-linux-gnu")
    assert result["success"] is False
    assert result["error"]["code"] == "PSW001"


def test_target_resource_loads_from_zipimport(tmp_path: Path, monkeypatch) -> None:
    source_root = Path(__file__).resolve().parents[1] / "src" / "pyscriptc"
    archive = tmp_path / "pyscriptc-resource.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for name in ("__init__.py", "target.py", "target.json", "_runtime_model.py", "tacc.py", "_irnode.py"):
            zf.write(source_root / name, f"pyscriptc/{name}")
    monkeypatch.syspath_prepend(str(archive))
    for name in list(sys.modules):
        if name == "pyscriptc" or name.startswith("pyscriptc."):
            monkeypatch.delitem(sys.modules, name)
    import pyscriptc.target as zipped_target

    assert zipped_target.TARGET_CPYTHON == "3.14.9"
    assert zipped_target.TARGET_MINOR == "3.14"
