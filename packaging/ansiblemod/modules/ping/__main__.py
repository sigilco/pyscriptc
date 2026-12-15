"""ping: the compile-native twin of ansible's ping module.

Answers the controller's data argument back as pong - the module ansible
itself uses to verify a target is reachable and sane. The canonical first
receipt: if this static binary answers correctly on a python-less target,
the whole product shape is proven."""

from dataclasses import dataclass

from ansiblemod import exit_json, fail_json, read_args_json

from pyscriptc import typed_loads


@dataclass
class PingArgs:
    data: str = "pong"


def main() -> None:
    args = typed_loads(PingArgs, read_args_json())
    if args.data == "crash":
        fail_json("boom")
    exit_json(False, args.data)


main()
