# SPDX-License-Identifier: Apache-2.0
"""A module-level logging.Logger is one runtime record in a global slot (#1334)."""

import logging

logger = logging.getLogger(__name__)
logger.warning("module warning")


def report() -> int:
    logger.error("body error")
    return 0


print(report())
