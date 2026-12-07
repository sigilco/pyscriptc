"""html: the closed subset.

`unescape` lowers natively with the full HTML5 entity table; the rows diff
against the CPython oracle byte for byte, including the malformed and the
boundary numeric references. `escape` stays fenced until its row lands.
"""

from __future__ import annotations

import html as py_html
from pathlib import Path

from tests.test_gates import compile_run, run_cli, write_case


def _run(tmp_path: Path, name: str, source: str) -> str:
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    return got.stdout


def test_unescape_matches_cpython(tmp_path: Path) -> None:
    refs = [
        "&amp;",
        "&lt;tag&gt;",
        "&nbsp;&copy;&frac34;",
        "&unknownref;",
        "&ampx",
        "&CounterClockwiseContourIntegral;",
        "&#65;&#x42;&#X63;",
        "&#0;",
        "&#xD800;",
        "&#x80;",
        "&#xfffe;",
        "&#x1F600;",
        "&#;",
        "a&b",
        "plain",
    ]
    lines = ["import html", "", "def run() -> int:"]
    for ref in refs:
        lines.append(f"    print(html.unescape({ref!r}))")
    lines.append("    return 0")
    lines.append("run()")
    got = _run(tmp_path, "html_probe.py", "\n".join(lines) + "\n")
    # The harness captures latin-1 so the bytes compare exactly; the oracle
    # string encodes UTF-8 first, which is what both processes write.
    want = "".join(py_html.unescape(ref) + "\n" for ref in refs).encode("utf-8").decode("latin-1")
    assert got == want + "0\n"


def test_escape_stays_fenced(tmp_path: Path) -> None:
    path = write_case(tmp_path, "html_escape.py", "import html\ndef probe(x: str) -> str:\n    return html.escape(x)\n")
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "x.ll"))
    assert got.returncode == 3
    assert "PS2001" in got.stderr
