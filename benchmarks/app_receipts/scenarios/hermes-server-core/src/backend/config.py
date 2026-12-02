# SPDX-License-Identifier: Apache-2.0


def _data(path: str):
    from ruamel.yaml import YAML

    with open(path, encoding="utf-8") as handle:
        return YAML(typ="safe").load(handle)


def int_value(path, key):
    return int(_data(path)[key])


def str_value(path, key):
    return str(_data(path)[key])
