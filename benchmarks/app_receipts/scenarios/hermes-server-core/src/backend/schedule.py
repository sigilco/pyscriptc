# SPDX-License-Identifier: Apache-2.0


def next_ts(expr, now_ts):
    from datetime import UTC, datetime

    from croniter import croniter

    base = datetime.fromtimestamp(now_ts, UTC)
    return int(croniter(expr, base).get_next(datetime).timestamp())
