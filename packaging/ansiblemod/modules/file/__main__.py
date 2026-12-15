"""file: the compile-native twin of ansible's file module core.

Ensures a path's state: present as an empty file, as a directory, or
absent. Covers the shapes minimal-image provisioning actually uses; the
mode/owner/selinux fleet of real ansible file is the migration surface,
not part of the wire."""

import os
from dataclasses import dataclass

from ansiblemod import exit_json, fail_json, read_args_json

from pyscriptc import typed_loads


@dataclass
class FileArgs:
    path: str = ""
    state: str = "file"


def main() -> None:
    args = typed_loads(FileArgs, read_args_json())
    if args.path == "":
        fail_json("path is required")
    exists = os.path.exists(args.path)
    if args.state == "absent":
        if not exists:
            exit_json(False, "path already absent")
        if os.path.isdir(args.path):
            # directory removal is not yet in the compiled os subset
            # (#1909) - the module answers honestly rather than silently
            # half-completing the provisioning step
            fail_json("directory removal needs os.rmdir, not yet in the compiled subset (#1909)")
        os.remove(args.path)
        exit_json(True, "path removed")
    if args.state == "directory":
        if exists and os.path.isdir(args.path):
            exit_json(False, "directory already present")
        if exists:
            fail_json("path exists and is not a directory")
        os.makedirs(args.path)
        exit_json(True, "directory created")
    # state == file (touch)
    if exists:
        exit_json(False, "file already present")
    parent = os.path.dirname(args.path)
    if parent != "" and not os.path.isdir(parent):
        fail_json("parent directory does not exist")
    with open(args.path, "w") as fh:
        fh.write("")
    exit_json(True, "file created")


main()
