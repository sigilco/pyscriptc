"""copy: the compile-native twin of ansible's copy module core.

Writes content to a dest path, idempotently: unchanged content answers
changed false. The controller-side file transfer (sftp of large binaries)
is a different shape - this is the inline-content core the majority of
copy tasks use."""

import os
from dataclasses import dataclass

from ansiblemod import exit_json, fail_json, read_args_json

from pyscriptc import typed_loads


@dataclass
class CopyArgs:
    dest: str = ""
    content: str = ""


def main() -> None:
    args = typed_loads(CopyArgs, read_args_json())
    if args.dest == "":
        fail_json("dest is required")
    existing = None
    if os.path.isfile(args.dest):
        with open(args.dest) as fh:
            existing = fh.read()
    if existing is not None and existing == args.content:
        exit_json(False, "content already present")
    parent = os.path.dirname(args.dest)
    if parent != "" and not os.path.isdir(parent):
        fail_json("parent directory does not exist")
    with open(args.dest, "w") as fh:
        fh.write(args.content)
    exit_json(True, "content written")


main()
