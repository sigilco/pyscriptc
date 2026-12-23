"""datetime: the script-shaped surface.

`datetime.strptime`, `combine`, `fromtimestamp`, the naive `timestamp`,
and the `date.min`/`date.max` class constants join the lowered set. Every
probe diffs stdout against the CPython oracle, and the strptime engine is
differentially fuzzed against CPython's `_strptime` in `test_strptime_fuzz`.
"""

from __future__ import annotations

import datetime as py_datetime
import random
import re
from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def _oracle(tmp_path: Path, name: str, source: str, func: str = "run") -> None:
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, func)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, func), got.stdout


def test_strptime_iso_shapes(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "strptime.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    a: datetime.datetime = datetime.datetime.strptime('2020-01-02', '%Y-%m-%d')",
                "    print(a.year, a.month, a.day, a.hour)",
                "    b: datetime.datetime = datetime.datetime.strptime('2020-01-02T03:04:05', '%Y-%m-%dT%H:%M:%S')",
                "    print(b.isoformat())",
                "    c: datetime.datetime = datetime.datetime.strptime('2020-01-02 03:04:05.123456',"
                " '%Y-%m-%d %H:%M:%S.%f')",
                "    print(c.microsecond)",
                "    d: datetime.datetime = datetime.datetime.strptime('19991231235959', '%Y%m%d%H%M%S')",
                "    print(d.isoformat())",
                "    e: datetime.datetime = datetime.datetime.strptime('991231235959', '%y%m%d%H%M%S')",
                "    print(e.isoformat())",
                "    f: datetime.datetime = datetime.datetime.strptime('691231235959', '%y%m%d%H%M%S')",
                "    print(f.isoformat())",
                "    return 0",
                "",
            ]
        ),
    )


def test_strptime_names_and_ampm(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "names.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    a: datetime.datetime = datetime.datetime.strptime('Feb 29, 2024', '%b %d, %Y')",
                "    print(a.isoformat())",
                "    b: datetime.datetime = datetime.datetime.strptime('January 05', '%B %d')",
                "    print(b.isoformat())",
                "    c: datetime.datetime = datetime.datetime.strptime('12:00:00 PM', '%I:%M:%S %p')",
                "    print(c.hour)",
                "    d: datetime.datetime = datetime.datetime.strptime('12:00:00 am', '%I:%M:%S %p')",
                "    print(d.hour)",
                "    e: datetime.datetime = datetime.datetime.strptime('Mon Jan 02', '%a %b %d')",
                "    print(e.isoformat())",
                "    return 0",
                "",
            ]
        ),
    )


def test_strptime_partial_digits_and_errors(tmp_path: Path) -> None:
    """The refusals print a flag, not the message: CPython words the messages
    differently per version, the accept and reject decisions do not change."""

    _oracle(
        tmp_path,
        "errors.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    a: datetime.datetime = datetime.datetime.strptime('2020-1-2', '%Y-%m-%d')",
                "    print(a.isoformat())",
                "    b: datetime.datetime = datetime.datetime.strptime('5', '%d')",
                "    print(b.day)",
                "    try:",
                "        datetime.datetime.strptime('2020-01-02 tail', '%Y-%m-%d')",
                "        print('accepted')",
                "    except ValueError:",
                "        print('refused')",
                "    try:",
                "        datetime.datetime.strptime('2020', '%q')",
                "        print('accepted')",
                "    except ValueError:",
                "        print('refused')",
                "    try:",
                "        datetime.datetime.strptime('2020-02-30', '%Y-%m-%d')",
                "        print('accepted')",
                "    except ValueError:",
                "        print('refused')",
                "    try:",
                "        datetime.datetime.strptime('2020-01-32', '%Y-%m-%d')",
                "        print('accepted')",
                "    except ValueError:",
                "        print('refused')",
                "    return 0",
                "",
            ]
        ),
    )


def test_combine_and_fromtimestamp_and_timestamp(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "combine.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    d: datetime.date = datetime.date(2020, 6, 1)",
                "    t: datetime.time = datetime.time(13, 45, 30, 250000)",
                "    combined: datetime.datetime = datetime.datetime.combine(d, t)",
                "    print(combined.isoformat())",
                "    ts: datetime.datetime = datetime.datetime.fromtimestamp(1591019130.25)",
                "    print(ts.year, ts.month, ts.day, ts.hour, ts.minute, ts.second, ts.microsecond)",
                "    back: float = datetime.datetime(2020, 1, 2, 3, 4, 5, 6).timestamp()",
                "    print('%.6f' % back)",
                "    day: datetime.date = datetime.date.fromtimestamp(1591019130.25)",
                "    print(day.isoformat())",
                "    return 0",
                "",
            ]
        ),
    )


def test_fromtimestamp_int_stamp_widens(tmp_path: Path) -> None:
    # Issue #2449: CPython takes any int where the stamp is a float. The
    # C row reads a double, so the i64 spelling must widen at lowering -
    # before the coercion the binary read register garbage and segfaulted.
    _oracle(
        tmp_path,
        "intstamp.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def stamp() -> int:",
                "    return 1700000000",
                "",
                "def run() -> int:",
                "    a: datetime.datetime = datetime.datetime.fromtimestamp(0)",
                "    print(a.isoformat())",
                "    b: datetime.datetime = datetime.datetime.fromtimestamp(stamp())",
                "    print(b.isoformat())",
                "    c: datetime.datetime = datetime.datetime.fromtimestamp(-86400)",
                "    print(c.isoformat())",
                "    d: datetime.datetime = datetime.datetime.fromtimestamp(0, None)",
                "    print(d.isoformat())",
                "    e: datetime.date = datetime.date.fromtimestamp(0)",
                "    print(e.isoformat())",
                "    return 0",
                "",
            ]
        ),
    )


def test_class_constants(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "consts.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    lo: datetime.date = datetime.date.min",
                "    hi: datetime.date = datetime.date.max",
                "    print(lo.year, lo.month, lo.day)",
                "    print(hi.year, hi.month, hi.day)",
                "    dtlo: datetime.datetime = datetime.datetime.min",
                "    dthi: datetime.datetime = datetime.datetime.max",
                "    print(dtlo.isoformat())",
                "    print(dthi.isoformat())",
                "    return 0",
                "",
            ]
        ),
    )


DIRECTIVES = ["%Y", "%y", "%m", "%d", "%H", "%I", "%M", "%S", "%f", "%j", "%w", "%p", "%b", "%B", "%a", "%A", "%%"]
LITERALS = ["-", "/", ":", "T", " ", ",", ""]
ALPHABET = "0123456789 -/:.,JanFebMarAprilMayJuneJulAugSepOctNovDecMonTueWedThuFriSatSunAMPmapm"


def _fuzz_case(rng: random.Random) -> tuple[str, str]:
    parts: list[str] = []
    for _ in range(rng.randint(1, 4)):
        if rng.random() < 0.4:
            parts.append(rng.choice(LITERALS))
        parts.append(rng.choice(DIRECTIVES))
    fmt = "".join(parts)
    text = "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 20)))
    return fmt, text


def test_strptime_fuzz(tmp_path: Path) -> None:
    """One binary, many strptime calls: the compiled run must print the same
    lines CPython prints, where both either parse the pair or both refuse it."""

    rng = random.Random(20241021)
    cases = [_fuzz_case(rng) for _ in range(500)]

    lines: list[str] = ["import datetime", "", "def run() -> int:"]
    for fmt, text in cases:
        safe_text = text.replace("\\", "\\\\").replace("'", "\\'")
        safe_fmt = fmt.replace("'", "\\'")
        lines.append("    try:")
        lines.append(f"        value: datetime.datetime = datetime.datetime.strptime('{safe_text}', '{safe_fmt}')")
        lines.append("        print(value.isoformat())")
        lines.append("    except ValueError:")
        lines.append("        print('err')")
    lines.append("    return 0")
    lines.append("")

    source = "\n".join(lines)
    path = write_case(tmp_path, "fuzz.py", source)

    expected: list[str] = []
    for fmt, text in cases:
        try:
            value = py_datetime.datetime.strptime(text, fmt)
            expected.append(value.isoformat())
        except ValueError:
            expected.append("err")
        except re.error:
            expected.append("err")

    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    actual = got.stdout.splitlines()
    diffs = [(case, want, have) for case, want, have in zip(cases, expected, actual, strict=False) if want != have]
    assert not diffs, diffs[:10]


def test_strftime_calendar_codes(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "strftime_cal.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    dt: datetime.datetime = datetime.datetime(2024, 3, 5, 14, 30, 45, 123456)",
                "    print(dt.strftime('%Y-%m-%d %H:%M:%S'))",
                "    print(dt.strftime('%A %B'))",
                "    print(dt.strftime('%j %U %W'))",
                "    print(dt.strftime('%y %c %x %X'))",
                "    print(dt.strftime('%p %I'))",
                "    print(dt.strftime('%e %k %l %P'))",
                "    print(dt.strftime('year=%Y month=%m day=%d'))",
                "    print(dt.strftime('abc'))",
                "    print(dt.strftime('100%%'))",
                "    print(dt.strftime(''))",
                "    return 0",
                "",
            ]
        ),
    )


def test_strftime_compile_native_codes(tmp_path: Path) -> None:
    # %f/%z/%Z/%G/%V/%u are the codes libc cannot answer — the runtime
    # computes them, %z/%Z empty for the naive datetime.
    _oracle(
        tmp_path,
        "strftime_native.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    dt: datetime.datetime = datetime.datetime(2024, 3, 5, 14, 30, 45, 123456)",
                "    print(dt.strftime('%f'))",
                "    print(dt.strftime('[%z][%Z]'))",
                "    print(dt.strftime('%G %V %u'))",
                "    z: datetime.datetime = datetime.datetime(2024, 1, 1, 0, 0, 0, 7)",
                "    print(z.strftime('%f'))",
                "    print(datetime.datetime(2020, 12, 31).strftime('%G %V %u'))",
                "    print(datetime.datetime(2021, 1, 1).strftime('%G %V %u'))",
                "    print(datetime.datetime(2019, 12, 30).strftime('%G %V %u'))",
                "    print(datetime.datetime(2024, 1, 15).strftime('%V'))",
                "    return 0",
                "",
            ]
        ),
    )


def test_strftime_small_years_and_dates(tmp_path: Path) -> None:
    # Year padding is the glibc-delegated shape, %G the plain decimal, and
    # date.strftime zero-fills the time fields exactly like CPython.
    _oracle(
        tmp_path,
        "strftime_edge.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    print(datetime.datetime(5, 1, 4).strftime('%Y %G %V %u'))",
                "    print(datetime.datetime(999, 6, 15).strftime('%Y %G'))",
                "    print(datetime.datetime(2024, 1, 5).strftime('%j'))",
                "    print(datetime.datetime(2024, 3, 5).strftime('%m/%-d/%Y'))",
                "    d: datetime.date = datetime.date(2024, 3, 5)",
                "    print(d.strftime('%f'))",
                "    print(d.strftime('%H:%M:%S'))",
                "    print(d.strftime('%A %d %B %Y'))",
                "    print(d.strftime('%G %V %u'))",
                "    return 0",
                "",
            ]
        ),
    )


def test_utcnow_is_the_utc_clock(tmp_path: Path) -> None:
    # utcnow is nondeterministic, so the probe asserts shape and the
    # relationship that pins the semantics: utcnow and now differ by the
    # local offset, and the naive fields are the UTC wall clock. The
    # deterministic oracle half is strftime over the parsed fields.
    _oracle(
        tmp_path,
        "utcnow.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    u: datetime.datetime = datetime.datetime.utcnow()",
                "    print(u.year >= 2025)",
                "    print(len(u.isoformat()) == 26 or len(u.isoformat()) == 19)",
                "    n: datetime.datetime = datetime.datetime.now()",
                "    delta: datetime.timedelta = n - u",
                "    secs: float = delta.total_seconds()",
                "    print(secs >= -39600.0 and secs <= 39600.0)",
                "    print(secs % 3600.0 < 1.0 or secs % 3600.0 > 3599.0 or -secs % 3600.0 < 1.0)",
                "    return 0",
                "",
            ]
        ),
    )


def test_strftime_time_of_day(tmp_path: Path) -> None:
    # time.strftime formats against the 1900-01-01 date, like CPython.
    _oracle(
        tmp_path,
        "strftime_tod.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    t: datetime.time = datetime.time(14, 30, 45, 123456)",
                "    print(t.strftime('%H:%M:%S'))",
                "    print(t.strftime('%Y-%m-%d'))",
                "    print(t.strftime('%f'))",
                "    print(t.strftime('%A'))",
                "    print(t.strftime('%j %U %W %G %V %u'))",
                "    print(datetime.time(0, 0).strftime('%p %I'))",
                "    print(t.strftime('[%z][%Z]'))",
                "    return 0",
                "",
            ]
        ),
    )


def test_print_and_str_of_the_datetime_family(tmp_path: Path) -> None:
    # print(x) and str(x) of the datetime family are the isoformat spelling:
    # the datetime with a space separator, the date and the time exactly,
    # aware datetimes keeping the offset suffix (issue #1819).
    _oracle(
        tmp_path,
        "print_str.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    print(datetime.datetime(2024, 1, 15, 10, 30))",
                "    print(datetime.datetime(2024, 1, 15, 10, 30, 45, 123456))",
                "    print(datetime.date(2024, 1, 15))",
                "    print(datetime.time(10, 30, 45))",
                "    print(datetime.datetime(2024, 1, 15, 10, 30).replace(tzinfo=datetime.timezone.utc))",
                "    print(str(datetime.datetime(2024, 2, 3, 4, 5, 6)))",
                "    d: datetime.datetime = datetime.datetime(2024, 1, 15, 10, 30)",
                "    print(f'at {d}')",
                "    return 0",
                "",
            ]
        ),
    )


def test_from_import_of_the_class_constant_utc(tmp_path: Path) -> None:
    # `from datetime import UTC` binds the class-typed constant value: the
    # bare name inside a function reads the runtime record exactly like the
    # attribute spelling `datetime.UTC`, including the singleton identity.
    _oracle(
        tmp_path,
        "fromimport.py",
        "\n".join(
            [
                "from datetime import UTC, datetime",
                "",
                "def utc_year() -> int:",
                "    return datetime.now(UTC).year",
                "",
                "def run() -> int:",
                "    print(datetime.now(UTC).isoformat().endswith('+00:00'))",
                "    print(datetime.now(UTC).timestamp() > 1700000000.0)",
                "    print(utc_year() >= 2024)",
                "    return 0",
                "",
            ]
        ),
    )


def test_from_import_of_utc_aliased(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "fromimportalias.py",
        "\n".join(
            [
                "from datetime import UTC as utc",
                "from datetime import datetime",
                "",
                "def run() -> int:",
                "    print(datetime.now(utc).isoformat().endswith('+00:00'))",
                "    return 0",
                "",
            ]
        ),
    )


def test_timedelta_full_constructor_surface(tmp_path: Path) -> None:
    # `timedelta` takes the full CPython constructor: weeks, hours, minutes
    # and milliseconds fold into the base three units exactly CPython's own
    # normalization, keyword and positional spellings alike.
    _oracle(
        tmp_path,
        "tdfull.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    print(datetime.timedelta(hours=1).total_seconds())",
                "    print(datetime.timedelta(1, 2, 3, 4, 5, 6, 7).total_seconds())",
                "    print(datetime.timedelta(weeks=2, hours=3, minutes=4, milliseconds=5).total_seconds())",
                "    print(datetime.timedelta(days=1, hours=25).total_seconds())",
                "    print(datetime.timedelta(minutes=-90).total_seconds())",
                "    print(datetime.timedelta(hours=1) == datetime.timedelta(minutes=60))",
                "    print(datetime.timedelta(milliseconds=1).total_seconds())",
                "    d: datetime.timedelta = datetime.timedelta(hours=2)",
                "    print(d.days, d.seconds, d.microseconds)",
                "    x: int = 3",
                "    print(datetime.timedelta(hours=x).total_seconds())",
                "    print(datetime.timedelta(0, x, 0, 0, x, x, 0).total_seconds())",
                "    return 0",
                "",
            ]
        ),
    )


def test_timedelta_float_unit_fences(tmp_path: Path) -> None:
    # A float unit is outside the int-only subset the constructor lowers;
    # the fence names the parameter and the type rather than miscompiling.
    path = write_case(
        tmp_path,
        "tdfloat.py",
        "\n".join(
            [
                "import datetime",
                "",
                "def run() -> int:",
                "    print(datetime.timedelta(hours=1.5).total_seconds())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode != 0
    assert "wrong type" in got.stderr


def test_str_and_print_of_timedelta_and_timezone(tmp_path: Path) -> None:
    # str/print/f-string of a timedelta is CPython's `D day[s], H:MM:SS`
    # spelling exactly - hours unpadded, minutes and seconds zero-padded,
    # the microseconds appended only when nonzero, the floor-normalized
    # negative form carrying the sign on the days. A timezone prints UTC
    # or the fixed-offset `UTC+HH:MM` form.
    _oracle(
        tmp_path,
        "tdstr.py",
        "\n".join(
            [
                "from datetime import timedelta, timezone",
                "",
                "def run() -> int:",
                "    print(str(timedelta(hours=2)))",
                "    print(str(timedelta(days=1, seconds=4)))",
                "    print(str(timedelta(microseconds=5)))",
                "    print(str(timedelta(seconds=-1)))",
                "    print(str(timedelta(days=2, hours=3, minutes=4, seconds=5, microseconds=6)))",
                "    print(str(timedelta(0)))",
                "    print(str(timedelta(days=-2, seconds=1)))",
                "    print(str(timedelta(minutes=90)))",
                "    print(str(timedelta(seconds=86399)))",
                "    print(str(timedelta(days=-1)))",
                "    print(str(timedelta(hours=15, microseconds=999999)))",
                "    print(str(timezone.utc))",
                "    print(str(timezone(timedelta(hours=1))))",
                "    print(str(timezone(timedelta(hours=-5, minutes=-30))))",
                "    print(str(timezone(timedelta(hours=5, minutes=30))))",
                "    td: timedelta = timedelta(days=1, hours=2)",
                "    print(td)",
                "    print(f'elapsed {td}!')",
                "    tz: timezone = timezone.utc",
                "    print(f'tz {tz}')",
                "    return 0",
                "",
            ]
        ),
    )


def test_timezone_equality_is_structural_on_the_offset(tmp_path: Path) -> None:
    # `timezone.utc == timezone(timedelta(0))` holds in CPython: the
    # equality is structural on the offset record, not the identity of
    # the object (issue #2040). Ordering still raises TypeError there,
    # so `<` keeps its honest fence.
    _oracle(
        tmp_path,
        "tzeq.py",
        "\n".join(
            [
                "from datetime import timezone, timedelta",
                "",
                "def run() -> int:",
                "    print(timezone.utc == timezone(timedelta(0)))",
                "    print(timezone.utc != timezone(timedelta(0)))",
                "    print(timezone(timedelta(hours=1)) == timezone(timedelta(minutes=60)))",
                "    print(timezone(timedelta(hours=-1)) == timezone(timedelta(minutes=60)))",
                "    a: timezone = timezone.utc",
                "    b: timezone = timezone.utc",
                "    print(a == b)",
                "    print(a != b)",
                "    print(timezone.utc == timezone(timedelta(hours=1)))",
                "    return 0",
                "",
            ]
        ),
    )


def test_timezone_ordering_stays_fenced(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "tzord.py",
        "\n".join(
            [
                "from datetime import timezone",
                "",
                "def run() -> int:",
                "    print(timezone.utc < timezone.utc)",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    # The ordering must not compile: CPython raises TypeError there, so the
    # subset keeps its fence - the checker preflight rejects it before the
    # lowering even reads it, and either layer is the honest refusal.
    assert got.returncode != 0


def test_datetime_constructor_tzinfo_keyword_and_positional(tmp_path: Path) -> None:
    # `datetime(..., tzinfo=tz)` - keyword or the positional eighth slot -
    # is the naive construction composed with the replace-tz mechanism:
    # aware isoformat carries the offset, timestamp reads the instant, and
    # the absent or explicit-None forms stay naive (issue #1819 tail).
    _oracle(
        tmp_path,
        "tzctor.py",
        "\n".join(
            [
                "from datetime import datetime, timezone, timedelta",
                "",
                "def run() -> int:",
                "    dt: datetime = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)",
                "    print(dt.isoformat())",
                "    dt2: datetime = datetime(2024, 6, 15, 8, 30, 0, 0, timezone(timedelta(hours=-5)))",
                "    print(dt2.isoformat())",
                "    dt3: datetime = datetime(2024, 1, 1, 12, 0, 0)",
                "    print(dt3.isoformat())",
                "    dt4: datetime = datetime(2024, 1, 1, 12, 0, 0, tzinfo=None)",
                "    print(dt4.isoformat())",
                "    print(dt.timestamp() > 1700000000.0)",
                "    print(dt2.timestamp() < dt.timestamp())",
                "    return 0",
                "",
            ]
        ),
    )


def test_fromtimestamp_with_tz_keyword_and_positional(tmp_path: Path) -> None:
    # `datetime.fromtimestamp(ts, tz)` - the hermes wire shape - renders the
    # instant in the fixed offset's wall clock: the gm split of the shifted
    # stamp, the microsecond rounding exactly the naive fill's, keyword or
    # positional, and the bare or explicit-None forms stay naive (issue
    # #1819 tail).
    _oracle(
        tmp_path,
        "fromts.py",
        "\n".join(
            [
                "from datetime import datetime, timezone, timedelta, UTC",
                "",
                "def run() -> int:",
                "    dt: datetime = datetime.fromtimestamp(1704110400.0, tz=timezone.utc)",
                "    print(dt.isoformat())",
                "    dt2: datetime = datetime.fromtimestamp(1704110400.0, UTC)",
                "    print(dt2.isoformat())",
                "    dt3: datetime = datetime.fromtimestamp(1704110400.5, tz=timezone(timedelta(hours=-5)))",
                "    print(dt3.isoformat())",
                "    dt4: datetime = datetime.fromtimestamp(1704110400.9999999, tz=timezone.utc)",
                "    print(dt4.isoformat())",
                "    print(dt.timestamp())",
                "    print(dt == datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc))",
                "    return 0",
                "",
            ]
        ),
    )
