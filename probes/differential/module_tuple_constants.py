# SPDX-License-Identifier: Apache-2.0
"""A module list of tuple constants is visible inside function bodies."""

PHRASES = [("x", "label"), ("y", "other")]
VOCAB = ["delve", "robust"]


def scan() -> str:
    out = ""
    for pat, label in PHRASES:
        out = out + pat + ":" + label + ";"
    return out + PHRASES[0][1] + ":" + VOCAB[1]


print(scan())
