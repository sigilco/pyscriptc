# SPDX-License-Identifier: Apache-2.0
"""The inheritance static-dispatch fence (issue #2064).

Method calls lower statically (`cls.{owner}.{method}`), so a receiver that
carries a subclass instance runs the base body even when the subclass
overrides the method: the silent wrong answer the Django-inventory spike
measured on the class-based-view shape. Until virtual dispatch exists the
compile refuses the call. The fence is broad by design: it fires for any
receiver whose static type has a strict descendant overriding the method,
because `self` inside an inherited method is the one polymorphic value the
exact type discipline cannot rule out.
"""

from pyscriptc.lower import lower_source


def test_override_call_through_the_inherited_receiver_fences() -> None:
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
    assert mod["fences"], "the template-method shape with an override must fence"
    assert "dispatches statically" in mod["fences"][0]["message"]
    assert "User" in mod["fences"][0]["message"]
    assert mod["fences"][0]["code"] == "PS2001"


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
