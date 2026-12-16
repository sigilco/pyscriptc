"""Program entry: dispatch to one shim module's driver by name."""

from __future__ import annotations

import sys

from shims import difflib, glob, ini, unidecode


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.stderr.write("usage: python -m shims <ini|difflib|unidecode|glob> ...\n")
        return 2
    which = argv[1]
    rest = [argv[0], *argv[2:]]
    if which == "ini":
        return ini.main(rest)
    if which == "difflib":
        return difflib.main(rest)
    if which == "unidecode":
        return unidecode.main(rest)
    if which == "glob":
        return glob.main(rest)
    sys.stderr.write("unknown shim: " + which + "\n")
    return 2


sys.exit(main(sys.argv))
