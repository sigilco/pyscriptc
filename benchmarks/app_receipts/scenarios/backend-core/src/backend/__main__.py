# SPDX-License-Identifier: Apache-2.0

from config import int_value, str_value
from dispatch import run
from keys import session_key
from workflow import run as run_workflow


def main() -> None:
    path = "backend.yml"
    retention: int = int_value(path, "retention_days")
    now_ts: int = int_value(path, "now_ts")
    action: str = str_value(path, "dispatch")

    key: str = session_key(path)
    print("session-key", key[:12])
    dispatched: str = run(action, path)
    print("dispatch", dispatched)

    run_workflow(now_ts, retention)


if __name__ == "__main__":
    main()
