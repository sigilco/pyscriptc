# SPDX-License-Identifier: Apache-2.0
"""Closed-world virtual dispatch across inheritance (issue #2064).

A method call on a base-typed receiver emits exact-runtime-layout branches
to the closed set of overriding subclasses and falls back to the base body.
The template-method shape that once statically answered the base body now
answers the override exactly like CPython.
"""

from pyscriptc.lower import lower_source


def test_override_call_through_the_inherited_receiver_dispatches() -> None:
    mod = lower_source(
        "class Base:\n"
        "    def kind(self) -> str:\n"
        "        return 'base'\n"
        "    def describe(self) -> str:\n"
        "        return self.kind()\n"
        "class User(Base):\n"
        "    def kind(self) -> str:\n"
        "        return 'user'\n"
    )
    assert mod["fences"] == []


def test_inheritance_without_an_override_still_compiles() -> None:
    mod = lower_source(
        "class Base:\n"
        "    def kind(self) -> str:\n"
        "        return 'base'\n"
        "    def describe(self) -> str:\n"
        "        return self.kind()\n"
        "class User(Base):\n"
        "    def extra(self) -> str:\n"
        "        return self.describe()\n"
    )
    assert not mod["fences"], f"inheritance without overrides is exact: {mod['fences']}"


def test_the_exact_subclass_receiver_does_not_fence() -> None:
    mod = lower_source(
        "class Base:\n"
        "    def kind(self) -> str:\n"
        "        return 'base'\n"
        "class User(Base):\n"
        "    def kind(self) -> str:\n"
        "        return 'user'\n"
        "u = User()\n"
        "print(u.kind())\n"
    )
    assert not mod["fences"], f"a call on the exact subclass receiver is correct statically: {mod['fences']}"
