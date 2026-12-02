# SPDX-License-Identifier: Apache-2.0


def next_ts(expr: str, now_ts: int) -> int:
    parts: list[str] = expr.split()
    if len(parts) != 5 or parts[2] != "*" or parts[3] != "*" or parts[4] != "*":
        raise ValueError("typed receipt supports minute hour * * *")
    minute: int = int(parts[0])
    hour: int = int(parts[1])
    day_start: int = now_ts - (now_ts % 86400)
    candidate: int = day_start + (hour * 3600) + (minute * 60)
    if candidate <= now_ts:
        return candidate + 86400
    return candidate
