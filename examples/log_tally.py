# SPDX-License-Identifier: Apache-2.0
"""Tally HTTP status codes in a generated JSON-lines access log.

Usage: log_tally [RECORDS]   (default 1000000)
"""

import json
import sys


def build_log(n: int) -> list[str]:
    lines: list[str] = []
    state: int = 99
    paths: list[str] = ["/api/health", "/api/users", "/static/app.js", "/login"]
    for _ in range(n):
        state = (state * 1103515245 + 12345) % 2147483648
        rec: dict[str, str] = {
            "method": "GET",
            "path": paths[state % len(paths)],
            "status": str(200 + (state % 5)),
        }
        lines.append(json.dumps(rec))
    return lines


def tally(lines: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for line in lines:
        rec: dict[str, str] = json.loads(line)
        status: str = rec["status"]
        if status in counts:
            counts[status] = counts[status] + 1
        else:
            counts[status] = 1
    return counts


def main() -> None:
    n: int = 1000000
    if len(sys.argv) > 1:
        n = int(sys.argv[1])
    counts: dict[str, int] = tally(build_log(n))
    for status in sorted(counts.keys()):
        print(status, counts[status])


if __name__ == "__main__":
    main()
