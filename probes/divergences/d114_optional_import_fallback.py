# SPDX-License-Identifier: Apache-2.0
"""An optional import fallback is chosen statically (#1337)."""

try:
    import pickle as codec
except ImportError:
    import json as codec

print(codec.dumps({"a": 1}))
