# SPDX-License-Identifier: Apache-2.0

import handlers


def run(name: str, path: str) -> str:
    if name == "service_summary":
        return str(handlers.service_summary(path))
    raise ValueError("unknown service handler: " + name)
