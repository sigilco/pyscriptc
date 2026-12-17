"""os and os.path: the script-shaped surface.

`os.path.expanduser`, `expandvars`, `realpath`, `relpath`, `getsize`,
`getmtime`, `getatime`, `islink` and `splitdrive` join the fixed rows, and
`os.getpid`, `os.access`, `os.chdir`, `os.chmod`, `os.mkdir`, `os.replace`
and `os.unlink` join the `os` rows. Each probe diffs stdout against the
CPython oracle; the paths that depend on the machine (home, cwd) are
normalized by printing a boolean instead of the text.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def _oracle(tmp_path: Path, name: str, source: str, func: str = "run") -> None:
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, func)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, func)


def test_os_path_expanduser(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "expanduser.py",
        "\n".join(
            [
                "import os",
                "",
                "def run() -> int:",
                "    home: str = os.path.expanduser('~')",
                "    print(len(home) > 0)",
                "    print(os.path.expanduser('~').startswith('/'))",
                "    print(os.path.expanduser('~/x').startswith(home))",
                "    print(os.path.expanduser('/tmp/plain'))",
                "    print(os.path.expanduser('relative'))",
                "    return 0",
                "",
            ]
        ),
    )


def test_os_path_expandvars(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "expandvars.py",
        "\n".join(
            [
                "import os",
                "",
                "def run() -> int:",
                "    print(os.path.expandvars('$HOME'))",
                "    print(os.path.expandvars('${HOME}/x'))",
                "    print(os.path.expandvars('a$HOME'))",
                "    print(os.path.expandvars('$$'))",
                "    print(os.path.expandvars('plain'))",
                "    return 0",
                "",
            ]
        ),
    )


def test_os_path_relpath(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "relpath.py",
        "\n".join(
            [
                "import os",
                "",
                "def run() -> int:",
                "    print(os.path.relpath('/a/b/c', '/a'))",
                "    print(os.path.relpath('/a/b/c', '/a/b'))",
                "    print(os.path.relpath('/a/b/c', '/a/b/c'))",
                "    print(os.path.relpath('/a/b', '/a/b'))",
                "    return 0",
                "",
            ]
        ),
    )


def test_os_path_stats_and_realpath(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "stats.py",
        "\n".join(
            [
                "import os",
                "",
                "def run() -> int:",
                "    print(os.path.getsize('/etc/hosts') > 0)",
                "    print(os.path.getmtime('/etc/hosts') > 0)",
                "    print(os.path.getatime('/etc/hosts') > 0)",
                "    print(os.path.islink('/etc/hosts'))",
                "    print(os.path.islink('/etc'))",
                "    print(os.path.realpath('/etc/../etc/hosts'))",
                "    print(os.path.splitdrive('/a/b')[0])",
                "    print(os.path.splitdrive('/a/b')[1])",
                "    return 0",
                "",
            ]
        ),
    )


def test_os_path_realpath_missing_tail(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "realpath_missing.py",
        "\n".join(
            [
                "import os",
                "",
                "def run() -> int:",
                "    print(os.path.realpath('pyscriptc-no-such-dir-x9/deep/file.txt'))",
                "    print(os.path.realpath('src/pyscriptc/no-such-leaf-x9/file.py'))",
                "    return 0",
                "",
            ]
        ),
    )


def test_os_access_and_getpid(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "access.py",
        "\n".join(
            [
                "import os",
                "",
                "def run() -> int:",
                "    print(os.access('/etc/hosts', os.R_OK))",
                "    print(os.access('/etc/hosts', os.W_OK))",
                "    print(os.getpid() > 0)",
                "    return 0",
                "",
            ]
        ),
    )


def test_os_mkdir_chmod_replace_unlink(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "import os",
            "import tempfile",
            "",
            "def run() -> int:",
            "    d: str = tempfile.mkdtemp()",
            "    p: str = os.path.join(d, 'a.txt')",
            "    with open(p, 'w') as handle:",
            "        handle.write('x')",
            "    os.mkdir(os.path.join(d, 'sub'))",
            "    print(os.path.isdir(os.path.join(d, 'sub')))",
            "    os.replace(p, os.path.join(d, 'b.txt'))",
            "    print(os.path.exists(os.path.join(d, 'b.txt')))",
            "    os.chmod(os.path.join(d, 'b.txt'), 0o644)",
            "    print(os.access(os.path.join(d, 'b.txt'), os.R_OK))",
            "    os.unlink(os.path.join(d, 'b.txt'))",
            "    print(os.path.exists(os.path.join(d, 'b.txt')))",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "mkdir.py", source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    # The mkdtemp path differs between the two runs, so the probe prints
    # only booleans; the CPython oracle runs the same source.
    assert got.stdout == oracle(path, "run")


def test_os_symlink_readlink(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "symlink.py",
        "\n".join(
            [
                "import os",
                "import tempfile",
                "",
                "def run() -> int:",
                "    d: str = tempfile.mkdtemp()",
                "    target: str = os.path.join(d, 'target.txt')",
                "    with open(target, 'w') as handle:",
                "        handle.write('payload')",
                "    link: str = target + '.link'",
                "    os.symlink(target, link)",
                "    print(os.readlink(link) == target)",
                "    print(os.path.isfile(link))",
                "    print(os.path.exists(link))",
                "    os.unlink(link)",
                "    print(os.path.exists(link))",
                "    rel: str = os.path.join(d, 'rel.link')",
                "    os.symlink('target.txt', rel)",
                "    print(os.readlink(rel))",
                "    print(os.path.isfile(rel))",
                "    return 0",
                "",
            ]
        ),
    )


def test_os_chdir_returns_to_the_start(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "chdir.py",
        "\n".join(
            [
                "import os",
                "",
                "def run() -> int:",
                "    here: str = os.getcwd()",
                "    os.chdir('/tmp')",
                "    print(os.getcwd() != here)",
                "    os.chdir(here)",
                "    print(os.getcwd() == here)",
                "    return 0",
                "",
            ]
        ),
    )


def test_os_kill_and_killpg(tmp_path: Path) -> None:
    """The watchdog primitive (#1244): kill and killpg over the ps_os_kill helpers.

    SIGCONT to the own process and to the own process group are no-ops for a
    running, untracked process, so both sides run the same shape; the errno
    translation (ESRCH -> ProcessLookupError) is the part CPython shares.
    """
    _oracle(
        tmp_path,
        "kill.py",
        "\n".join(
            [
                "import os",
                "import signal",
                "",
                "def run() -> int:",
                "    os.kill(os.getpid(), signal.SIGCONT)",
                "    print('continued')",
                "    os.killpg(0, signal.SIGCONT)",
                "    print('group continued')",
                "    try:",
                "        os.kill(999999, signal.SIGTERM)",
                "    except ProcessLookupError:",
                "        print('no-such-process')",
                "    try:",
                "        os.killpg(999999, signal.SIGKILL)",
                "    except ProcessLookupError:",
                "        print('no-such-group')",
                "    return 0",
                "",
            ]
        ),
    )


def test_makedirs_exist_ok_byte_identical(tmp_path: Path) -> None:
    # exist_ok suppresses exactly the existing-directory leaf: computed
    # bools ride into the runtime, the False spelling raises, and a file
    # in the way raises FileExistsError either way - all CPython's rules.
    source = """\
import os


def probe() -> int:
    os.makedirs("/tmp/mkprobe/sub", exist_ok=True)
    flag = len(os.listdir("/tmp")) > 0
    os.makedirs("/tmp/mkprobe/sub", exist_ok=flag)
    print("no raise")
    try:
        os.makedirs("/tmp/mkprobe/sub", exist_ok=False)
        print("no raise 2")
    except FileExistsError:
        print("raised")
    with open("/tmp/mkprobe-file", "w") as f:
        f.write("x")
    try:
        os.makedirs("/tmp/mkprobe-file", exist_ok=True)
        print("no raise 3")
    except FileExistsError:
        print("file-raised")
    return 0
"""
    import os
    import shutil

    shutil.rmtree("/tmp/mkprobe", ignore_errors=True)
    if os.path.exists("/tmp/mkprobe-file"):
        os.unlink("/tmp/mkprobe-file")
    path = write_case(tmp_path, "mkok.py", source)
    got = compile_run(tmp_path, path, "probe")
    shutil.rmtree("/tmp/mkprobe", ignore_errors=True)
    if os.path.exists("/tmp/mkprobe-file"):
        os.unlink("/tmp/mkprobe-file")
    assert got.returncode == 0, got.stderr
    want = oracle(path, "probe")
    shutil.rmtree("/tmp/mkprobe", ignore_errors=True)
    if os.path.exists("/tmp/mkprobe-file"):
        os.unlink("/tmp/mkprobe-file")
    assert got.stdout == want
    assert "file-raised" in got.stdout and "no raise\n" in got.stdout


def test_rmtree_ignore_errors_and_the_exception_class(tmp_path: Path) -> None:
    # ignore_errors suppresses every failure the walk meets; the bare
    # spelling raises the errno-mapped FileNotFoundError for the missing
    # root, not the generic runtime error.
    source = """\
import os
import shutil


def probe() -> int:
    os.makedirs("/tmp/rmtree-probe/sub")
    with open("/tmp/rmtree-probe/f.txt", "w") as f:
        f.write("x")
    shutil.rmtree("/tmp/rmtree-probe")
    print(os.path.exists("/tmp/rmtree-probe"))
    shutil.rmtree("/tmp/rmtree-probe", ignore_errors=True)
    print("no raise")
    try:
        shutil.rmtree("/tmp/rmtree-probe")
        print("no raise 2")
    except FileNotFoundError:
        print("raised")
    flag = len(os.listdir("/tmp")) > 0
    shutil.rmtree("/tmp/rmtree-probe", ignore_errors=flag)
    print("computed")
    return 0
"""
    import shutil as sh

    sh.rmtree("/tmp/rmtree-probe", ignore_errors=True)
    path = write_case(tmp_path, "rmprobe.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    want = oracle(path, "probe")
    sh.rmtree("/tmp/rmtree-probe", ignore_errors=True)
    assert got.stdout == want
    assert "raised" in got.stdout and "computed" in got.stdout
