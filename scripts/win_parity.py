# ruff: noqa: E501
# SPDX-License-Identifier: Apache-2.0
"""Windows parity battery: cross-compile probe programs for
x86_64-windows-gnu and execute them under wine, byte-comparing stdout and
exit codes against the pinned CPython oracle (CRLF normalized: the
translation is correct Windows text-mode semantics, what CPython-on-Windows
itself writes to pipes). Platform-shaped rows whose correct answer is not
the Linux oracle's carry explicit Windows expectations in the artifact.

Usage:
  python scripts/win_parity.py              build, run under wine, compare
  python scripts/win_parity.py build DIR    compile probes and record oracle
                                            outputs into DIR (linux, CI)
  python scripts/win_parity.py run DIR      execute the binaries in DIR and
                                            compare against the recorded
                                            oracle outputs; runs the exes
                                            directly on Windows, under wine
                                            elsewhere
  python scripts/win_parity.py native DIR   compile every probe natively (no
                                            --target: zig cc on win32 targets
                                            the gnu triple itself) and compare
                                            against the recorded oracle outputs

The build/run split is what the CI windows leg uses: the ubuntu job
cross-compiles and records the oracle, the windows-2022 job downloads the
artifact and executes the binaries on real Windows, so the parity claim is
CI-backed rather than wine-local. Extend CASES when a new surface is
verified.
"""

import concurrent.futures as cf
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("WIN_PARITY_OUT", "/tmp/winparity"))
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "WINEDEBUG": "-all"}


def oracle() -> str:
    pinned = Path.home() / ".local/share/uv/python"
    candidates = sorted(pinned.glob("cpython-3.14.*-*/bin/python3"))
    if candidates:
        return str(candidates[-1])
    return sys.executable


def norm(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def zig_cc_cmd() -> list[str]:
    zig = shutil.which("zig")
    if zig is not None:
        return [zig, "cc"]
    return [sys.executable, "-m", "ziglang", "cc"]


_HELPER_TARGET_BUILDS: set[tuple[Path, Path, str]] = set()


def _compile_helper_target(helper_c: Path, output: Path, target: str) -> str:
    """Compile one helper fixture target once per battery; empty on success."""
    key = (helper_c.resolve(), output.resolve(), target)
    if key in _HELPER_TARGET_BUILDS:
        return ""
    build = subprocess.run(
        [*zig_cc_cmd(), "-target", target, str(helper_c), "-o", str(output)],
        capture_output=True,
        # A cold zig cache compiles the target's mingw runtime before the
        # helper itself; on the hosted ubuntu lane the first aarch64 build
        # can cross two minutes even though the warm-cache build is seconds.
        timeout=300,
    )
    if build.returncode != 0:
        return "helper compile failed: " + build.stderr.decode("utf-8", "replace")[:120]
    if not output.exists():
        return "helper compile produced no exe"
    _HELPER_TARGET_BUILDS.add(key)
    return ""


def compile_helper(name: str, workdir: Path, native: bool) -> str:
    """Provide the small C child a probe needs; empty on success or no helper.

    The helper is fixture scaffolding, not part of the native-compile proof:
    the ubuntu build lane cross-compiles it for both Windows architectures,
    and the native lanes reuse those bytes. Recompiling it on windows-2022
    paid a cold zig link plus a fresh Defender scan for no product signal
    and intermittently exceeded the helper timeout (issue #2739).
    """
    source = CASE_HELPERS.get(name)
    if source is None:
        return ""
    helper_c = workdir / "helper.c"
    helper_exe = workdir / "helper.exe"
    helper_c.write_text(source, encoding="utf-8")
    if native:
        machine = platform.machine().lower()
        if machine in {"arm64", "aarch64"}:
            prebuilt = workdir / "helper-aarch64.exe"
            if not prebuilt.exists():
                return "missing cross-compiled aarch64 helper fixture"
            shutil.copyfile(prebuilt, helper_exe)
        if not helper_exe.exists():
            return "missing cross-compiled helper fixture"
        return ""
    error = _compile_helper_target(helper_c, helper_exe, "x86_64-windows-gnu")
    if error:
        return error
    return _compile_helper_target(helper_c, workdir / "helper-aarch64.exe", "aarch64-windows-gnu")


def compile_probe(name: str, source: str, workdir: Path, native: bool = False) -> tuple[str, str]:
    """Compile one probe for windows; return (status, detail)."""
    workdir.mkdir(parents=True, exist_ok=True)
    src = workdir / f"probe_{name}.py"
    src.write_text(source, encoding="utf-8")
    exe = workdir / f"{name}.exe"
    comp = subprocess.run(
        [
            "uv",
            "run",
            "python",
            "-m",
            "pyscriptc",
            "compile",
            str(src),
            "--emit",
            "bin",
            # The cross battery compiles explicitly for the gnu triple; the
            # native mode compiles with no --target because zig cc on a
            # Windows host targets x86_64-windows-gnu natively already.
            *(("--target", "x86_64-windows-gnu") if not native else ()),
            "-o",
            str(exe),
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        timeout=300,
    )
    if comp.returncode != 0:
        return ("COMPILE-FAIL", comp.stderr.decode("utf-8", "replace")[:150])
    helper_error = compile_helper(name, workdir, native)
    if helper_error:
        return ("COMPILE-FAIL", helper_error)
    return ("BUILT", "")


def record_oracle(name: str, source: str, workdir: Path) -> None:
    """Record the bytes the run side must produce.

    Most rows run the probe under the pinned oracle. The Windows-only rows in
    CASE_EXPECTED are deliberate target semantics instead: the Linux oracle
    cannot answer them because the surface itself is platform-shaped."""
    fixed = CASE_EXPECTED.get(name)
    if fixed is not None:
        want_out, want_rc = fixed
    else:
        src = workdir / f"probe_{name}.py"
        want = subprocess.run(
            [oracle(), str(src)], input=CASE_INPUT.get(name), capture_output=True, timeout=60, cwd=workdir
        )
        want_out = want.stdout
        want_rc = want.returncode
    (workdir / "oracle.stdout").write_bytes(want_out)
    (workdir / "oracle.rc").write_text(str(want_rc), encoding="utf-8")


def executor() -> list[str]:
    if sys.platform == "win32":
        return []
    return ["wine"]


def run_case(case_dir: Path) -> tuple[str, str, str]:
    name = case_dir.name
    exe = case_dir / f"{name}.exe"
    if not exe.exists():
        return (name, "MISSING", "no exe in the artifact")
    run = subprocess.run(
        [*executor(), str(exe.resolve())],
        input=CASE_INPUT.get(name),
        capture_output=True,
        timeout=120,
        cwd=case_dir,
        env=ENV,
    )
    want_out = (case_dir / "oracle.stdout").read_bytes()
    want_rc = int((case_dir / "oracle.rc").read_text(encoding="utf-8"))
    ok = (norm(run.stdout), run.returncode) == (norm(want_out), want_rc)
    detail = ""
    if not ok:
        detail = (
            f"got {norm(run.stdout)[:100]!r} want {norm(want_out)[:100]!r} "
            f"rc {run.returncode}/{want_rc} err {run.stderr[:80]!r}"
        )
    return (name, "OK" if ok else "DIFF", detail)


def one(case: tuple[str, str]) -> tuple[str, str, str]:
    name, source = case
    workdir = OUT / name
    status, detail = compile_probe(name, source, workdir)
    if status != "BUILT":
        return (name, status, detail)
    record_oracle(name, source, workdir)
    return run_case(workdir)


def prewarm_helpers(out: Path) -> str:
    """Build the helper fixtures before the parallel probe compile fanout.

    The helper is scaffolding, but its cold zig link used to race three other
    zig probe compilations in the build pool and intermittently exceeded its
    timeout without producing a product signal.
    """
    for name, source in CASE_HELPERS.items():
        workdir = out / name
        workdir.mkdir(parents=True, exist_ok=True)
        helper_c = workdir / "helper.c"
        helper_c.write_text(source, encoding="utf-8")
        error = _compile_helper_target(helper_c, workdir / "helper.exe", "x86_64-windows-gnu")
        if error:
            return f"{name}: {error}"
        error = _compile_helper_target(helper_c, workdir / "helper-aarch64.exe", "aarch64-windows-gnu")
        if error:
            return f"{name}: {error}"
    return ""


def build_all(out: Path) -> int:
    def build_one(case: tuple[str, str]) -> tuple[str, str, str]:
        name, source = case
        status, detail = compile_probe(name, source, out / name)
        if status == "BUILT":
            record_oracle(name, source, out / name)
        return (name, status, detail)

    helper_error = prewarm_helpers(out)
    if helper_error:
        print(f"COMPILE-FAIL helper fixtures {helper_error}")
        return 1
    with cf.ThreadPoolExecutor(4) as pool:
        results = list(pool.map(build_one, BATTERY_CASES))
    oks = sum(1 for r in results if r[1] == "BUILT")
    print(f"BUILD: {oks}/{len(results)}")
    for name, note, detail in results:
        print(f"{note:12s} {name} {detail[:170]}")
    return 0 if oks == len(results) else 1


def run_all(out: Path) -> int:
    case_dirs = sorted(d for d in out.iterdir() if d.is_dir())
    results = [run_case(d) for d in case_dirs]
    oks = sum(1 for r in results if r[1] == "OK")
    print(f"PARITY: {oks}/{len(results)}")
    for name, note, detail in results:
        print(f"{note:12s} {name} {detail[:170]}")
    return 0 if oks == len(results) else 1


def native_all(out: Path) -> int:
    """Compile every probe of the artifact natively on the Windows host and
    compare against the recorded oracle bytes.

    The compile drops `--target`: zig cc on win32 targets the gnu triple
    natively, which is exactly what the cross lane produces. The oracle
    bytes stay the linux-recorded ones — the runtime semantics are the same
    surface either way, so the comparison measures what the claim needs:
    natively compiled binaries behave identically to cross-compiled ones.
    """
    case_dirs = sorted(d for d in out.iterdir() if d.is_dir())
    results: list[tuple[str, str, str]] = []
    for case_dir in case_dirs:
        name = case_dir.name
        src = case_dir / f"probe_{name}.py"
        if not src.exists():
            results.append((name, "MISSING", "no probe source in the artifact"))
            continue
        status, detail = compile_probe(name, src.read_text(encoding="utf-8"), case_dir, native=True)
        if status != "BUILT":
            results.append((name, status, detail))
            continue
        results.append(run_case(case_dir))
    oks = sum(1 for r in results if r[1] == "OK")
    print(f"NATIVE-PARITY: {oks}/{len(results)}")
    for name, note, detail in results:
        print(f"{note:12s} {name} {detail[:170]}")
    return 0 if oks == len(results) else 1


CASES: list[tuple[str, str]] = [
    (
        "arith",
        "x: int = 7\ny: int = 3\nprint(x + y, x - y, x * y, x // y, x % y, x ** y)\nprint(-x, abs(-x), divmod(x, y))\nf: float = 2.5\nprint(f * 4, f / 2, round(2.675, 2))\n",
    ),
    (
        "strings",
        's: str = "Hello, Windows"\nprint(s.upper(), s.lower(), s[7:], s[::-1])\nprint(s.split(", "), len(s), s.replace("Windows", "wine"))\nprint("abc".join(["x", "y"]), s.startswith("He"), s.find("win"))\n',
    ),
    (
        "containers",
        'xs: list[int] = [3, 1, 2]\nxs.sort()\nxs.append(4)\nprint(xs, len(xs), sum(xs), max(xs), min(xs))\nd: dict[str, int] = {"a": 1, "b": 2}\nprint(sorted(d.keys()), d["a"], "b" in d)\nt: tuple[int, str] = (1, "x")\nprint(t)\n',
    ),
    (
        "jsonuse",
        'import json\nd: dict[str, object] = json.loads(\'{"a":[1,2.5,"x"],"b":{"c":true}}\')\nprint(json.dumps(d, sort_keys=True))\n',
    ),
    (
        "mathuse",
        "import math\nprint(math.gcd(12, 18), math.factorial(5), math.sqrt(2.0))\nprint(math.floor(2.7), math.ceil(2.2), math.pi)\n",
    ),
    (
        "exceptions",
        'def f() -> int:\n    raise ValueError("boom")\n\ntry:\n    f()\nexcept ValueError as e:\n    print("caught", e)\nfinally:\n    print("finally")\ntry:\n    xs: list[int] = []\n    print(xs[5])\nexcept IndexError:\n    print("indexed")\n',
    ),
    (
        "classes",
        "class Point:\n    x: int\n    y: int\n    def __init__(self, x: int, y: int) -> None:\n        self.x = x\n        self.y = y\n    def mag2(self) -> int:\n        return self.x * self.x + self.y * self.y\n\np = Point(3, 4)\nprint(p.mag2())\n",
    ),
    (
        "dataclass",
        'from dataclasses import dataclass\n\n@dataclass\nclass User:\n    name: str\n    age: int\n\nu = User("ada", 36)\nprint(u)\nprint(u.name, u.age)\n',
    ),
    (
        "comprehension",
        'print([x * x for x in range(6)])\nprint([c.upper() for c in "abc"])\nprint({k: v for k, v in [("a", 1), ("b", 2)]})\n',
    ),
    (
        "fileio",
        'with open("probe.txt", "w") as f:\n    f.write("line1\\nline2\\n")\nwith open("probe.txt") as f:\n    print(repr(f.read()))\nimport os\nprint(os.path.exists("probe.txt"))\nos.remove("probe.txt")\nprint(os.path.exists("probe.txt"))\n',
    ),
    (
        "ospath",
        'import os\nprint(os.path.join("a", "b", "c"))\nprint(os.path.basename("/x/y/z.txt"), os.path.dirname("/x/y/z.txt"))\nprint(os.path.exists("/nonexistent"))\n',
    ),
    (
        "randomuse",
        "import random\nrandom.seed(42)\nprint(random.random(), random.randint(1, 100))\nprint(random.choice([1, 2, 3]))\n",
    ),
    (
        "reuse",
        'import re\nm = re.search(r"(\\d+)-(\\d+)", "call 555-1234")\nif m is not None:\n    print(m.group(0), m.group(1), m.group(2))\nprint(re.findall(r"\\w+", "hello world foo"))\nprint(re.sub(r"\\d", "#", "a1b2"))\n',
    ),
    (
        "fstring",
        'x: int = 42\nname: str = "world"\nprint(f"x={x} hex={x:x} padded={x:5d}")\nprint(f"{name!r} {name:>10} pi~{3.14159:.2f}")\n',
    ),
    (
        "threads",
        "import threading\nresults: list[int] = []\nlock = threading.Lock()\n\ndef work(n: int) -> None:\n    for _ in range(100):\n        lock.acquire()\n        results.append(n)\n        lock.release()\n\nts: list[threading.Thread] = []\nfor i in range(3):\n    t = threading.Thread(target=work, args=(i,))\n    t.start()\n    ts.append(t)\nfor t in ts:\n    t.join()\nprint(len(results), sorted(set(results)))\n",
    ),
    (
        "pathlibuse",
        'from pathlib import Path\np = Path("ptest.txt")\np.write_text("content")\nprint(p.read_text())\nprint(p.exists(), p.name, p.suffix)\np.unlink()\nprint(p.exists())\n',
    ),
    ("argv", 'import sys\nprint(sys.argv[0] != "")\nprint(len(sys.argv))\n'),
    (
        "bigmix",
        'import json\nimport re\nfrom dataclasses import dataclass\n\n@dataclass\nclass Rec:\n    id: int\n    tag: str\n\nrecs: list[Rec] = []\nfor i in range(5):\n    recs.append(Rec(i, f"t{i}"))\nout: list[str] = []\nfor r in recs:\n    d: dict[str, object] = {"id": r.id, "tag": r.tag}\n    out.append(json.dumps(d))\nprint(len(out))\nprint(re.sub(r"\\d", "N", out[2]))\n',
    ),
]


# Platform-shaped rows. CASES stays the shared POSIX/WASI battery; these rows
# run only in the Windows battery because their correct answers are the
# target's own semantics rather than the Linux oracle's.
WINDOWS_ONLY_CASES: list[tuple[str, str]] = [
    (
        "inputuse",
        'first: str = input()\nprint("got", repr(first))\nsecond: str = input("prompt: ")\nprint("got2", repr(second))\n',
    ),
    (
        "winpaths",
        r"""import os
print(os.path.join("a", "b", "c"))
print(os.path.normpath("C:foo"))
print(os.path.normpath("C:../x"))
print(os.path.normpath("C:/foo/../bar"))
print(os.path.normpath("a\\b\\..\\c"))
print(os.path.isabs("C:\\x"), os.path.isabs("\\x"), os.path.isabs("/x"))
print(os.path.splitdrive("C:\\x\\y"))
""",
    ),
    (
        "errnos",
        'try:\n    open("missing-file-for-probe.txt").close()\nexcept FileNotFoundError as e:\n    print(type(e).__name__, str(e))\n',
    ),
    (
        "subreturn",
        'import subprocess\nr = subprocess.run(["./helper.exe"], capture_output=True)\nprint("rc", r.returncode)\n',
    ),
]

CASE_INPUT: dict[str, bytes] = {
    "inputuse": b"alpha beta\nsecond line\n",
}

# Deliberate Windows semantics. The path row canonicalizes separators to /
# (the documented pyscriptc spelling) while preserving drive-relative meaning;
# the subprocess row proves the Windows returncode is the raw process exit
# code, not a POSIX wait-status translation.
CASE_EXPECTED: dict[str, tuple[bytes, int]] = {
    "winpaths": (
        b"a/b/c\nC:foo\nC:../x\nC:/bar\na/c\nTrue True True\n('C:', '" + b"\\\\x\\\\y" + b"')\n",
        0,
    ),
    "subreturn": (b"rc 3\n", 0),
}

CASE_HELPERS: dict[str, str] = {
    # Keep the helper header-free: including windows.h makes the small x64
    # Windows-hosted compile crawl under Defender scanning, while the probe
    # needs only these two kernel32 declarations.
    "subreturn": """typedef void *HANDLE;
typedef unsigned int UINT;
extern int TerminateProcess(HANDLE hProcess, UINT uExitCode);
extern HANDLE GetCurrentProcess(void);
int main(void) { TerminateProcess(GetCurrentProcess(), 3); return 0; }
""",
}

BATTERY_CASES = CASES + WINDOWS_ONLY_CASES


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "build":
        return build_all(Path(sys.argv[2]))
    if len(sys.argv) >= 3 and sys.argv[1] == "run":
        return run_all(Path(sys.argv[2]))
    if len(sys.argv) >= 3 and sys.argv[1] == "native":
        return native_all(Path(sys.argv[2]))
    with cf.ThreadPoolExecutor(4) as pool:
        results = list(pool.map(one, BATTERY_CASES))
    oks = sum(1 for r in results if r[1] == "OK")
    print(f"PARITY: {oks}/{len(results)}")
    for name, note, detail in results:
        print(f"{note:12s} {name} {detail[:170]}")
    return 0 if oks == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
