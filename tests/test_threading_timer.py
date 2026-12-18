"""`threading.Timer` lowers as a thread whose body fires after the interval (issue #1819)."""

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def test_timer_fires_after_interval_byte_exact(tmp_path: Path) -> None:
    source = (
        "import threading\n"
        "\n"
        "def probe() -> int:\n"
        "    out: list[str] = []\n"
        "    def fire(msg: str) -> None:\n"
        "        out.append(msg)\n"
        "    t = threading.Timer(0.02, fire, args=(\"done\",))\n"
        "    t.start()\n"
        "    t.join()\n"
        "    print(out)\n"
        "    print(t.is_alive())\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert "PS2001" not in got.stderr and "PS2002" not in got.stderr, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_timer_cancel_before_fire_byte_exact(tmp_path: Path) -> None:
    source = (
        "import threading\n"
        "\n"
        "def probe() -> int:\n"
        "    out: list[str] = []\n"
        "    def fire(msg: str) -> None:\n"
        "        out.append(msg)\n"
        "    t = threading.Timer(5.0, fire, args=(\"never\",))\n"
        "    t.start()\n"
        "    t.cancel()\n"
        "    t.join()\n"
        "    print(out)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_timer_daemon_and_name_writes_byte_exact(tmp_path: Path) -> None:
    """`timer.daemon = True` / `timer.name = text` write the record - the
    hermes watchdog shape."""
    source = (
        "import threading\n"
        "\n"
        "def probe() -> int:\n"
        "    def fire() -> None:\n"
        "        print(\"fired\")\n"
        "    t = threading.Timer(0.01, fire)\n"
        "    t.daemon = True\n"
        "    t.name = \"watchdog\"\n"
        "    print(t.daemon, t.name)\n"
        "    t.start()\n"
        "    t.join()\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_timer_from_import_byte_exact(tmp_path: Path) -> None:
    source = (
        "from threading import Timer\n"
        "\n"
        "def probe() -> int:\n"
        "    def fire(msg: str) -> None:\n"
        "        print(msg)\n"
        "    t = Timer(0.01, fire, args=(\"x\",))\n"
        "    t.start()\n"
        "    t.join()\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert "PS2001" not in got.stderr, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_timer_int_interval_byte_exact(tmp_path: Path) -> None:
    """An int interval widens to the double seconds the runtime takes."""
    source = (
        "import threading\n"
        "\n"
        "def probe() -> int:\n"
        "    def fire() -> None:\n"
        "        print(\"int-fire\")\n"
        "    t = threading.Timer(0, fire)\n"
        "    t.start()\n"
        "    t.join()\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_timer_kwargs_fences(tmp_path: Path) -> None:
    source = (
        "import threading\n"
        "\n"
        "def probe() -> int:\n"
        "    def fire() -> None:\n"
        "        pass\n"
        "    t = threading.Timer(0.01, fire, kwargs={})\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe", extra=["--skip-check"])
    assert got.returncode != 0
    assert "PS2002" in got.stderr
