"""The two-world differential: the library store core answers byte-identical
under the compiled static binary and the interpreted twin, and the compiled
binary's database reads back through real sqlite3 with beets' exact schema.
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

from beetsnative import (
    add_album,
    add_item,
    all_items,
    find_by_artist,
    format_item,
    get_flex,
    initdb,
    set_flex,
    update_title,
)

conn = initdb(sys.argv[1])
aid = add_album(conn, "the-sample-lp", "lane-artist", 2024)
print("album:", aid)
i1 = add_item(conn, "/music/a.flac", "first-cut", "lane-artist", "the-sample-lp", aid, 201.5, 900000, "FLAC")
print("item:", i1)
i2 = add_item(conn, "/music/b.flac", "second-cut", "lane-artist", "the-sample-lp", aid, 180.0, 850000, "FLAC")
print("item:", i2)
i3 = add_item(conn, "/music/c.mp3", "other-take", "other-artist", "elsewhere", 0, 150.25, 320000, "MP3")
print("item:", i3)
set_flex(conn, i1, "acoustid_id", "ac-123")
set_flex(conn, i1, "mood", "bright")
set_flex(conn, i1, "mood", "revised-mood")
print("flex acoustid:", get_flex(conn, i1, "acoustid_id"))
print("flex mood:", get_flex(conn, i1, "mood"))
print("flex miss:", "[" + get_flex(conn, i1, "nosuch") + "]")
for item in all_items(conn):
    print(format_item(item))
hits = find_by_artist(conn, "lane-artist")
print("artist hits:", len(hits))
update_title(conn, i1, "first-cut-remaster")
for item in all_items(conn):
    print(format_item(item))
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

    work = tempfile.mkdtemp(prefix="beetsnative-")
    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    shutil.copytree(os.path.join(here, "beetsnative"), os.path.join(prog, "beetsnative"))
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
        print("compiled:", repr(compiled[:300]))
        print("interp:", repr(interp[:300]))
        sys.exit(1)
    print("store byte-identical both worlds: PASS")

    import sqlite3 as real_sqlite3

    conn = real_sqlite3.connect(db_c)
    rows = conn.execute("SELECT id, title, artist, format FROM items ORDER BY id").fetchall()
    assert len(rows) == 3, rows
    assert rows[0][1] == "first-cut-remaster", rows[0]
    flex = conn.execute("SELECT key, value FROM item_attributes ORDER BY key").fetchall()
    assert ("acoustid_id", "ac-123") in flex, flex
    assert ("mood", "revised-mood") in flex, flex
    album = conn.execute("SELECT album, albumartist, year FROM albums").fetchall()
    assert album == [("the-sample-lp", "lane-artist", 2024)], album
    conn.close()
    print("compiled database reads back in real sqlite3 with beets' exact shapes: PASS")


if __name__ == "__main__":
    main()
