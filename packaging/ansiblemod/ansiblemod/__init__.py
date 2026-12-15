"""ansiblemod: the compile-native ansible module harness.

The genuinely new product shape the outreach doc named: ansible modules are
self-contained scripts shipped to managed nodes and executed there, and
"needs python3 on the target" is ansible's single biggest operational pain.
A pyscriptc-compiled module is one static binary - scp it to a python-less
container or minimal appliance and it runs.

The wire contract is the whole game, and it is small: the controller writes
the module's arguments as JSON into a file whose path arrives as argv[1];
the module answers one JSON object on stdout - `changed`/`msg`/`failed`
plus module-specific keys - and exits 0 (or 1 on failure). Nothing else in
the contract requires the ansible module_utils framework: that framework is
convenience for interpreted modules, not part of the wire.

The same module file runs interpreted on CPython for the debugging loop
(the controller can even execute it directly on python-ful targets) and
compiles to the static binary for python-less ones - the both-worlds shape
every pyscriptc ecosystem package follows.
"""

import os
import sys
from dataclasses import dataclass

from pyscriptc import typed_dumps


@dataclass
class Result:
    changed: bool
    msg: str
    failed: bool


def read_args_json() -> str:
    """The raw JSON text of the module arguments: the controller passes the
    args file path as argv[1]. An empty file or no file is an empty object."""
    if len(sys.argv) < 2:
        return "{}"
    path = sys.argv[1]
    if not os.path.isfile(path):
        return "{}"
    with open(path) as fh:
        text = fh.read()
    if text.strip() == "":
        return "{}"
    return text


def exit_json(changed: bool, msg: str) -> None:
    """The success answer: one JSON object on stdout, exit 0."""
    print(typed_dumps(Result(changed=changed, msg=msg, failed=False)))
    sys.exit(0)


def fail_json(msg: str) -> None:
    """The failure answer: failed true, exit 1 - the controller keys its
    error reporting off the JSON, not the exit code, but both agree."""
    print(typed_dumps(Result(changed=False, msg=msg, failed=True)))
    sys.exit(1)
