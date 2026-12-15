"""Program-mode global slot initializers (issue #1892 follow-up).

The entry module carries no `__init__` — its body IS the program — so its
global slot initializers ride the unit's `globals` list, and the merge
must carry them into the program module or the binary main never emits
them: the first slot read raised `RuntimeError: global is unset` on an
annotated container binding mutated in the entry.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", *args], cwd=ROOT, capture_output=True, text=True, timeout=300
    )


def _compare(tmp_path: Path, files: dict[str, str]) -> tuple[int, str]:
    root = tmp_path / "prog"
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    binary = tmp_path / "bin"
    comp = _cli("compile", str(root), "--program", "--skip-check", "--emit", "bin", "-o", str(binary))
    assert comp.returncode == 0, comp.stderr[-2000:]
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run(
        [sys.executable, str(root / "__main__.py")], capture_output=True, text=True, timeout=60, cwd=root
    )
    assert (got.returncode, got.stdout) == (want.returncode, want.stdout)
    return got.returncode, got.stdout


ANNOTATED_EMPTY = (
    "import sys\n"
    "\n"
    "items: list[int] = []\n"
    "for i in range(3):\n"
    "    items.append(i)\n"
    'print("appended:", len(items))\n'
    "\n"
    "def main() -> int:\n"
    "    return 0\n"
    "\n"
    "sys.exit(main())\n"
)

ANNOTATED_NONEMPTY = ANNOTATED_EMPTY.replace("items: list[int] = []", "items: list[int] = [0]").replace(
    '"appended:", len(items)', '"appended:", len(items)'
)


def test_annotated_empty_list_initializer_runs_in_program_mode(tmp_path: Path) -> None:
    rc, out = _compare(tmp_path, {"__main__.py": ANNOTATED_EMPTY})
    assert rc == 0
    assert out == "appended: 3\n"


def test_annotated_nonempty_list_initializer_runs_in_program_mode(tmp_path: Path) -> None:
    rc, out = _compare(tmp_path, {"__main__.py": ANNOTATED_NONEMPTY})
    assert rc == 0
    assert out == "appended: 4\n"
