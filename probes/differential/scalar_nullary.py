# SPDX-License-Identifier: Apache-2.0
"""Zero-argument scalar constructors produce their empty values."""


def probe_main() -> None:
    print(repr(int()))  # noqa: UP018 - the constructor itself is under test
    print(repr(float()))  # noqa: UP018 - the constructor itself is under test
    print(repr(str()))  # noqa: UP018 - the constructor itself is under test
    print(repr(bool()))  # noqa: UP018 - the constructor itself is under test


probe_main()
