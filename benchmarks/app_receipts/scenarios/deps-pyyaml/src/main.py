import importlib.metadata

import yaml


def main() -> int:
    print(yaml.__version__)
    print(yaml.__with_libyaml__)
    print(yaml.safe_load("answer: 42")["answer"])
    print(importlib.metadata.version("pyyaml"))
    return 0


main()
