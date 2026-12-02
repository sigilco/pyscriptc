# SPDX-License-Identifier: Apache-2.0

import handlers


def run(name, path):
    handler = getattr(handlers, name)
    return str(handler(path))
