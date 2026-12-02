# SPDX-License-Identifier: Apache-2.0

import hashlib

from config import int_value, str_value


def session_key(path):
    user = str_value(path, "session_user")
    secret = str_value(path, "session_secret")
    now_ts = int_value(path, "now_ts")
    return hashlib.sha256((user + ":" + secret + ":" + str(now_ts)).encode()).hexdigest()
