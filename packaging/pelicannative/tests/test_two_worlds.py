"""The two-world differential: a fixture site builds byte-identical under
CPython and under the compiled static binary, output tree compared file by
file. Run: python tests/test_two_worlds.py"""

import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pelicannative import build

HELLO = """Title: Hello World
Date: 2024-01-15
Slug: hello

# Hello

This is the *first* post with **markdown** content.

- item one
- item two
"""

SECOND = """Title: Second Post
Date: 2024-01-20

A paragraph with [a link](https://example.com) and `code`.

```py
def example():
    return 42
```
"""

PROGRAM = """import sys

from pelicannative import build

written = build(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "Test Site")
print("written:", written)
"""


def populate(content: str) -> None:
    with open(os.path.join(content, "hello.md"), "w") as fh:
        fh.write(HELLO)
    with open(os.path.join(content, "second.md"), "w") as fh:
        fh.write(SECOND)


def tree(root: str) -> dict:
    out = {}
    for name in sorted(os.listdir(root)):
        with open(os.path.join(root, name)) as fh:
            out[name] = fh.read()
    return out


def main() -> None:
    work = tempfile.mkdtemp(prefix="pelnative-")
    here = os.path.join(os.path.dirname(__file__), "..")

    content_i = os.path.join(work, "content-i")
    os.makedirs(content_i)
    populate(content_i)
    out_i = os.path.join(work, "out-i")
    written = build(content_i, out_i, "Test Site")
    print("interpreted build: PASS (", written, "pages)")

    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    for pkg in ("pelicannative", "markdownnative"):
        src_dir = os.path.join(here, pkg)
        dst_dir = os.path.join(prog, pkg)
        os.makedirs(dst_dir)
        for name in os.listdir(src_dir):
            if name.endswith(".py"):
                with open(os.path.join(src_dir, name)) as fh:
                    text = fh.read()
                with open(os.path.join(dst_dir, name), "w") as fh:
                    fh.write(text)
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(PROGRAM)

    binary = os.path.join(work, "prog.bin")
    repo = os.environ.get("PYSCRIPTC_REPO", os.path.expanduser("~/repos/pyscriptc"))
    compiler = os.path.join(repo, ".venv", "bin", "python")
    proc = subprocess.run(
        [compiler, "-m", "pyscriptc", "compile", prog, "--skip-check", "--emit", "bin", "-o", binary],
        capture_output=True,
        timeout=600,
    )
    if proc.returncode != 0:
        print("compile failed:", proc.stderr.decode()[-500:])
        sys.exit(1)
    print("compile: PASS")

    content_c = os.path.join(work, "content-c")
    os.makedirs(content_c)
    populate(content_c)
    out_c = os.path.join(work, "out-c")
    proc = subprocess.run([binary, content_c, out_c, "Test Site"], capture_output=True, timeout=60)
    if proc.returncode != 0:
        print("compiled build failed:", proc.stderr.decode()[-300:])
        sys.exit(1)
    print("compiled build: PASS")

    ti = tree(out_i)
    tc = tree(out_c)
    if ti != tc:
        print("output trees DIVERGED:", sorted(ti), "vs", sorted(tc))
        sys.exit(1)
    for name in sorted(ti):
        print(f"  {name}: byte-identical ({len(ti[name])} bytes)")
    print("two-world validation PASS")


if __name__ == "__main__":
    main()
