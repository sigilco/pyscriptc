# SPDX-License-Identifier: Apache-2.0
# Issue #1909: `os.rmdir`/`os.removedirs` lower through rmdir(2). The probe
# builds a nested tree, removes the leaf through rmdir, and collapses the
# rest through removedirs, printing the survivors at each step.
import os

base = "/tmp/pyscriptc-probe-rmdir"


def main() -> None:
    os.makedirs(base + "/a/b/c")
    os.makedirs(base + "/keep")
    os.rmdir(base + "/a/b/c")
    print("leaf gone:", not os.path.exists(base + "/a/b/c"))
    print("parent stays:", os.path.isdir(base + "/a/b"))
    os.removedirs(base + "/a/b")
    print("tree collapsed:", not os.path.exists(base + "/a"))
    print("sibling untouched:", os.path.isdir(base + "/keep"))
    os.rmdir(base + "/keep")
    os.rmdir(base)
    print("base gone:", not os.path.exists(base))


if __name__ == "__main__":
    main()
