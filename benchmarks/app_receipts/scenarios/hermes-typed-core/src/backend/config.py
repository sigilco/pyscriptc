# SPDX-License-Identifier: Apache-2.0


def _data(path: str) -> dict[str, str]:
    handle = open(path, encoding="utf-8")
    text: str = handle.read()
    handle.close()
    data: dict[str, str] = {}
    for line in text.splitlines():
        stripped: str = line.strip()
        if stripped == "" or stripped.startswith("#"):
            continue
        key, sep, value = stripped.partition(":")
        if sep == ":":
            data[key.strip()] = value.strip()
    return data


def int_value(path: str, key: str) -> int:
    return int(_data(path)[key])


def str_value(path: str, key: str) -> str:
    return str(_data(path)[key])
