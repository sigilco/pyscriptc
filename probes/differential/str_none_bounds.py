# SPDX-License-Identifier: Apache-2.0
"""None start/end bounds mean the omitted scan and affix defaults."""


def probe_main() -> None:
    text: str = "hello hello"
    data: bytes = b"hello hello"
    print(text.find("l", None), text.find("l", -2, None), text.find("h", None, 5))
    print(text.rfind("l", None), text.index("h", None, None), text.count("l", None, -2))
    print(text.startswith("he", None), text.startswith("ll", 2, None), text.endswith("lo", None, 5))
    print(data.find(b"l", None), data.rfind(b"l", -2, None), data.count(b"l", None, -2))
    print(data.startswith(b"he", None), data.startswith(b"ll", 2, None), data.endswith(b"lo", None, 5))


probe_main()
