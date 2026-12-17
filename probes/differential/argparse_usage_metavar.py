# SPDX-License-Identifier: Apache-2.0
# argparse `usage=` on the parser and `metavar=` on add_argument (#1863's
# census: the pair is the root of the reveal-md-shaped scripts' fences).
# Both are display surface: the usage line and error prefixes print from the
# compile-time help replay, and a positional's metavar is the name error
# messages use. The parse shapes here keep the namespace behavior pinned
# while the metavars ride along; the help, usage and error bytes are covered
# in test_stdlib_argparse.py's runtime cases.
import argparse


def build() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tool", usage="%(prog)s [opts] FILE")
    parser.add_argument("input", metavar="FILE")
    parser.add_argument("-n", "--count", type=int, default=1, metavar="N")
    parser.add_argument("--verbose", action="store_true")
    return parser


def show(argv: list[str]) -> None:
    args = build().parse_args(argv)
    print(args.input, args.count, args.verbose)


show(["data.txt"])
show(["-n", "3", "data.txt"])
show(["--count=7", "--verbose", "x.csv"])
