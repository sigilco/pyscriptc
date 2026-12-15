"""The two-world differential: the store core's CRUD shape answers
byte-identical under the compiled static binary and the interpreted twin,
and the compiled binary's database reads back through real sqlite3.
Run: python tests/test_two_worlds.py
(needs the pyscriptc-sqlite vendor amalgamation fetched - see the adapter's
fetch_vendor.py - and rewrites the trusted-backends pin off the live
manifest hash.)
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

PROBE = """import sys

from bukunative import (
    add_bookmark,
    all_bookmarks,
    delete_bookmark,
    format_bookmark,
    initdb,
    search_bookmarks,
    update_tags,
)

conn = initdb(sys.argv[1])
bid = add_bookmark(conn, "https://example.com", "Example", ["web", "reference"], "the example site")
print("added:", bid)
bid2 = add_bookmark(conn, "https://python.org", "Python", ["programming", "web"], "python home")
print("added:", bid2)
rows = all_bookmarks(conn)
for bm in rows:
    print(format_bookmark(bm))
hits = search_bookmarks(conn, "python")
print("search hits:", len(hits))
update_tags(conn, bid, ["web", "updated"])
rows = all_bookmarks(conn)
print(format_bookmark(rows[0]))
print("deleted:", delete_bookmark(conn, bid2))
print("remaining:", len(all_bookmarks(conn)))
conn.close()
"""


def main() -> None:
    here = os.path.join(os.path.dirname(__file__), "..")
    repo = os.environ.get("PYSCRIPTC_REPO", os.path.expanduser("~/repos/pyscriptc"))
    worktree = os.path.abspath(os.path.join(here, "..", ".."))
    ffi = os.path.join(worktree, "packaging", "adapters", "pyscriptc-sqlite", "ffi.toml")
    if not os.path.isfile(ffi):
        print("pyscriptc-sqlite adapter not found beside the package - run inside the repo")
        sys.exit(1)
    if not os.path.isfile(os.path.join(os.path.dirname(ffi), "vendor", "sqlite3.c")):
        print("the vendored amalgamation is not fetched - run the adapter's fetch_vendor.py first")
        sys.exit(1)

    work = tempfile.mkdtemp(prefix="bukunative-")
    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    shutil.copytree(os.path.join(here, "bukunative"), os.path.join(prog, "bukunative"))
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(PROBE)
    digest = hashlib.sha256(open(ffi, "rb").read()).hexdigest()
    with open(os.path.join(prog, "pyproject.toml"), "w") as fh:
        fh.write(
            '[project]\nname = "prog"\nversion = "0.1.0"\n\n'
            '[tool.pyscriptc]\ntrusted-backends = ["db.sqlite=' + digest + '"]\n'
        )

    binary = os.path.join(work, "prog.bin")
    compiler = os.path.join(repo, ".venv", "bin", "python")
    proc = subprocess.run(
        [compiler, "-m", "pyscriptc", "compile", prog, "--skip-check", "--emit", "bin", "--ffi", ffi, "-o", binary],
        capture_output=True,
        timeout=900,
    )
    if proc.returncode != 0:
        print("compile failed:", proc.stderr.decode()[-500:])
        sys.exit(1)
    print("compile: PASS")

    db_c = os.path.join(work, "compiled.db")
    proc = subprocess.run([binary, db_c], capture_output=True, timeout=60)
    compiled = proc.stdout.decode()
    if proc.returncode != 0:
        print("compiled run failed:", proc.stderr.decode()[-300:])
        sys.exit(1)

    db_i = os.path.join(work, "interp.db")
    env = dict(os.environ)
    env["PYTHONPATH"] = here
    probe_main = os.path.join(prog, "__main__.py")
    proc = subprocess.run([sys.executable, probe_main, db_i], capture_output=True, timeout=60, env=env)
    interp = proc.stdout.decode()
    if compiled != interp:
        print("DIVERGED")
        print("compiled:", repr(compiled[:200]))
        print("interp:", repr(interp[:200]))
        sys.exit(1)
    print("crud byte-identical both worlds: PASS")

    import sqlite3 as real_sqlite3

    conn = real_sqlite3.connect(db_c)
    rows = conn.execute("SELECT id, URL, metadata, tags, `desc`, flags FROM bookmarks").fetchall()
    conn.close()
    if len(rows) != 1 or rows[0][3] != ",web,updated,":
        print("compiled database does not read back in buku's shape:", rows)
        sys.exit(1)
    print("compiled database reads back in real sqlite3 with buku's exact tag shape: PASS")
    print("two-world validation PASS")


if __name__ == "__main__":
    main()
