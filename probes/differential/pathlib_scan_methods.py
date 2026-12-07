import os
import sys
from pathlib import Path


def run() -> int:
    base = Path("/tmp/plib_probe")
    if base.exists():
        os.system("rm -rf /tmp/plib_probe")
    base.mkdir()
    sub = base.joinpath("x/y")
    sub.mkdir(parents=True)
    f = base.joinpath("x/y/f.txt")
    f.write_text("hi")
    g = base.joinpath("top.txt")
    g.write_text("yo")
    rel = f.relative_to(base)
    print("rel", rel.as_posix())
    print("islink", f.is_symlink())
    print("islink-missing", base.joinpath("nope").is_symlink())
    hits: list[str] = []
    for p in base.rglob("*.txt"):
        hits.append(p.relative_to(base).as_posix())
    print("rglob", sorted(hits))
    d: dict[str, int] = {"b": 2, "a": 1}
    ks: list[str] = list(d)
    print("listd", ks)
    print("sortedd", sorted(d))
    return 0


sys.exit(run())
