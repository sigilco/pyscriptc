# SPDX-License-Identifier: Apache-2.0
# The first class-parameter rows: StructTime, Date and Time objects cross
# the generated row boundary with the same shapes the fixed lane emitted.
import datetime
import time


def run() -> int:
    print(time.mktime(time.localtime()) > 0.0)
    d: datetime.date = datetime.date(2020, 1, 2)
    t: datetime.time = datetime.time(3, 4, 5)
    print(datetime.datetime.combine(d, t).isoformat())
    return 0


raise SystemExit(run())
