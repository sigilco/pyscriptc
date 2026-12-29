"""tui.input receipt: the streaming decoder covers split CSI/SS3, Kitty
keyboard, mouse, paste, focus, resize and reply shapes, and the public seam
probe is byte-identical compiled and interpreted. Run with any python:
    python packaging/tui/tests/test_input.py
Exits 0 on pass, 1 with a diff otherwise."""

import os
import shutil
import subprocess
import sys
import tempfile

from _native import compile_native_failure

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))
sys.path.insert(0, here)


def feed(decoder, data: bytes) -> list[tuple[int, int, str, int, int, int, int, int, int]]:
    out = []
    for byte in data:
        ev = decoder.feed_byte(byte)
        if ev.kind != 0:
            out.append((ev.kind, ev.key, ev.text, ev.x, ev.y, ev.button, ev.action, ev.mods, ev.value))
    return out


def unit_check() -> bool:
    from tui.input import (
        EV_FOCUS,
        EV_KEY,
        EV_MOUSE,
        EV_PASTE,
        EV_REPLY,
        EV_RESIZE,
        EV_TEXT,
        K_BACKTAB,
        K_DELETE,
        K_F1,
        K_LEFT,
        K_UP,
        MOD_CTRL,
        MOD_SHIFT,
        InputDecoder,
    )

    ok = True

    def want(name: str, got, expected) -> None:
        nonlocal ok
        if got != expected:
            print(f"{name}: want {expected!r} got {got!r}")
            ok = False

    # every sequence byte is fed separately, so chunk boundaries cannot
    # drop state; SS3 F1, CSI modifiers and tilde keys decode with their mods.
    rows = feed(InputDecoder(), b"\x1b[A\x1bOP\x1b[1;5D\x1b[3~\x1b[Z")
    want(
        "keys",
        rows,
        [
            (EV_KEY, K_UP, "", 0, 0, 0, 0, 0, 0),
            (EV_KEY, K_F1, "", 0, 0, 0, 0, 0, 0),
            (EV_KEY, K_LEFT, "", 0, 0, 0, 0, MOD_CTRL, 0),
            (EV_KEY, K_DELETE, "", 0, 0, 0, 0, 0, 0),
            (EV_KEY, K_BACKTAB, "", 0, 0, 0, 0, MOD_SHIFT, 0),
        ],
    )

    rows = feed(InputDecoder(), b"\x1b[98;2u" + "é".encode())
    want("kitty-and-utf8", [(row[0], row[2], row[7]) for row in rows], [(EV_TEXT, "b", 1), (EV_TEXT, "é", 0)])

    rows = feed(InputDecoder(), b"\xc0\xaf" + b"\xf7\xbf\xbf\xbf" + b"x")
    want("malformed-utf8", rows, [(EV_TEXT, 0, "x", 0, 0, 0, 0, 0, 0)])

    rows = feed(InputDecoder(), b"\x1b[<0;10;20M\x1b[<0;10;20m")
    want(
        "sgr-mouse",
        [(row[0], row[3], row[4], row[5], row[6]) for row in rows],
        [(EV_MOUSE, 10, 20, 0, 1), (EV_MOUSE, 10, 20, 0, 2)],
    )

    rows = feed(InputDecoder(), b"\x1b[M" + bytes([32, 42, 52]))
    want("x10-mouse", [(row[0], row[3], row[4], row[5], row[6]) for row in rows], [(EV_MOUSE, 10, 20, 0, 1)])

    rows = feed(InputDecoder(), b"\x1b[200~hello\nworld\x1b[201~")
    want("paste", rows, [(EV_PASTE, 0, "hello\nworld", 0, 0, 0, 0, 0, 0)])

    rows = feed(InputDecoder(), b"\x1b[I\x1b[O\x1b[12;34R\x1b[?1;2c")
    want(
        "focus-and-replies",
        rows,
        [
            (EV_FOCUS, 0, "", 0, 0, 0, 0, 0, 1),
            (EV_FOCUS, 0, "", 0, 0, 0, 0, 0, 0),
            (EV_REPLY, 0, "\x1b[12;34R", 34, 12, 0, 0, 0, 0),
            (EV_REPLY, 0, "\x1b[?1;2c", 0, 0, 0, 0, 0, 0),
        ],
    )

    decoder = InputDecoder()
    ev = decoder.inject_resize(132, 43)
    want("resize", (ev.kind, ev.x, ev.y), (EV_RESIZE, 132, 43))

    decoder = InputDecoder()
    decoder.feed_byte(0x1B)
    ev = decoder.flush()
    want("lone-esc-flush", (ev.kind, ev.key), (EV_KEY, 1005))
    return ok


PROBE = """import tui

i = 0
while i < 14:
    ev = tui.read_event()
    print(ev.kind, ev.key, repr(ev.text), ev.x, ev.y, ev.button, ev.action, ev.mods, ev.value)
    i += 1
"""

KEYINPUT = (
    b"a"
    + b"\x1b[A"
    + b"\x1b[1;5D"
    + b"\x1bOP"
    + b"\x1b[3~"
    + b"\x1b[<0;10;20M"
    + b"\x1b[<0;10;20m"
    + b"\x1b[I"
    + b"\x1b[O"
    + b"\x1b[200~hello\nworld\x1b[201~"
    + b"\x1b[12;34R"
    + b"\x1b[98;2u"
    + "é".encode()
)


def two_worlds_check() -> bool:
    work = tempfile.mkdtemp(prefix="tui-input-")
    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    shutil.copytree(os.path.join(here, "tui"), os.path.join(prog, "tui"))
    for root, dirs, _files in os.walk(os.path.join(prog, "tui")):
        for d in list(dirs):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(root, d))
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(PROBE)
    binary = os.path.join(work, "prog.bin")
    candidates = [
        os.path.join(repo, ".venv", "bin", "python"),
        os.path.expanduser("~/repos/pyscriptc/.venv/bin/python"),
        sys.executable,
    ]
    compiler = candidates[0]
    for cand in candidates:
        if os.path.isfile(cand):
            compiler = cand
            break
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(repo, "src")
    proc = subprocess.run(
        [
            compiler,
            "-m",
            "pyscriptc",
            "build",
            prog,
            "--skip-check",
            "--emit",
            "bin",
            "--embed-python",
            "host",
            "-o",
            binary,
        ],
        capture_output=True,
        timeout=900,
        env=env,
    )
    if proc.returncode != 0:
        print("compile failed:", proc.stderr.decode()[-900:])
        return False
    native_failure = compile_native_failure(binary)
    if native_failure:
        print(native_failure)
        return False
    compiled = subprocess.run([binary], capture_output=True, timeout=60, input=KEYINPUT)
    if compiled.returncode != 0:
        print("compiled run failed:", compiled.stderr.decode()[-300:])
        return False
    env["PYTHONPATH"] = prog
    interpreted = subprocess.run(
        [sys.executable, os.path.join(prog, "__main__.py")], capture_output=True, timeout=60, input=KEYINPUT, env=env
    )
    if interpreted.returncode != 0:
        print("interpreted run failed:", interpreted.stderr.decode()[-300:])
        return False
    if compiled.stdout != interpreted.stdout:
        print("outputs differ:")
        print("compiled:  ", compiled.stdout[:500])
        print("interpreted:", interpreted.stdout[:500])
        return False
    if compiled.stdout.count(b"\n") != 14:
        print("wrong event count:", compiled.stdout)
        return False
    return True


def main() -> int:
    if not unit_check():
        return 1
    print("input protocol matrix: PASS")
    if not two_worlds_check():
        return 1
    print("input two-worlds byte-identical: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
