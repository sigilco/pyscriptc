# SPDX-License-Identifier: Apache-2.0
"""Target-family classification shared by host and browser compiler planes."""

from __future__ import annotations

MOBILE_TARGET_NAMES = frozenset(
    {
        "aarch64-apple-ios",
        "aarch64-apple-ios-simulator",
        "aarch64-linux-android",
    }
)


def is_mobile_target_name(target: str | None) -> bool:
    """True when `target` names one of the supported mobile triples."""
    return target is not None and target in MOBILE_TARGET_NAMES
