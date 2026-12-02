# SPDX-License-Identifier: Apache-2.0

from config import int_value, str_value


def service_summary(path: str) -> str:
    user: str = str_value(path, "session_user")
    retention: int = int_value(path, "retention_days")
    return user + "/" + str(retention)
