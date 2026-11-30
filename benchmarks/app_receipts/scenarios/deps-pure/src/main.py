import six
from dateutil import parser


def main() -> int:
    moment = parser.parse("2026-01-02T03:04:05")
    print(moment.isoformat())
    print(six.PY3)
    return 0


main()
