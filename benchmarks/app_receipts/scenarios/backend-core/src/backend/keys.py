# SPDX-License-Identifier: Apache-2.0

import hashlib


def session_key(user: str, secret: str, now_ts: int) -> str:
    return hashlib.sha256((user + ":" + secret + ":" + str(now_ts)).encode()).hexdigest()
