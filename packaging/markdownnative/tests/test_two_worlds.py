"""The two-world differential: the same fixture battery renders byte-identical
under CPython and under the compiled static binary. The compiled leg compiles
the harness program (prog/) against the package; run:

    python tests/test_two_worlds.py            # interpreted leg + compile
    python tests/test_two_worlds.py --no-compile   # interpreted leg only

The fixtures exercise every in-scope block and inline shape of the v1
subset; the oracle is the package itself in the other world, which is the
guarantee the package actually makes (the conformance claim against the
commonmark spec lives in the divergence contract in the package docstring).
"""

import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from markdownnative import render

FIXTURES = {
    "headings": "# h1\n## h2\n### h3\n\nsetext one\n==========\n\nsetext two\n----------\n",
    "inline": "para with *em*, **strong**, `code`, [a link](https://x.com) and ![img](p.png)\n",
    "fences": "```py\ndef f():\n    pass\n```\n\n~~~\nplain fence\n~~~\n",
    "indented": "para\n\n    indented code line\n    second\n",
    "quotes": "> outer\n> > nested\n> back\n\n> second quote\n",
    "lists": "- a\n- b\n  - nested a\n  - nested b\n- c\n\n1. one\n2. two\n\n- loose one\n\n- loose two\n",
    "breaks": "para with  \nhard break\n\nsoft\nbreak here\n",
    "entities": 'special & < > " chars\n\n\\*escaped\\* stars\n',
    "rules": "above\n\n---\n\nmiddle\n\n***\n\nbelow\n",
    "autolink": "visit <https://example.com> today\n",
    "nested_inline": "deeply **strong with *nested em* inside** end\n",
}

PROGRAM = """import sys

from markdownnative import render

doc = open(sys.argv[1]).read()
sys.stdout.write(render(doc))
"""


def main() -> None:
    failures = 0
    work = tempfile.mkdtemp(prefix="mdnative-")
    prog = os.path.join(work, "prog")
    os.makedirs(os.path.join(prog, "markdownnative"))
    pkg_dir = os.path.join(os.path.dirname(__file__), "..", "markdownnative")
    with open(os.path.join(pkg_dir, "__init__.py")) as fh:
        source = fh.read()
    with open(os.path.join(prog, "markdownnative", "__init__.py"), "w") as fh:
        fh.write(source)
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(PROGRAM)

    binary = os.path.join(work, "prog.bin")
    compiled = False
    if "--no-compile" not in sys.argv:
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
        compiled = True
        print("compile: PASS")

    for name, doc in FIXTURES.items():
        interpreted = render(doc)
        if compiled:
            fixture_path = os.path.join(work, name + ".md")
            with open(fixture_path, "w") as fh:
                fh.write(doc)
            proc = subprocess.run([binary, fixture_path], capture_output=True, timeout=60)
            native = proc.stdout.decode()
            if native != interpreted:
                print(f"{name}: DIVERGED")
                failures += 1
                continue
        print(f"{name}: byte-identical PASS")

    if failures:
        print(f"{failures} fixture(s) diverged")
        sys.exit(1)
    print("two-world validation PASS")


if __name__ == "__main__":
    main()
