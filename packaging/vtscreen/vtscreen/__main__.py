"""The compiled-binary oracle replay: the same corpus as the interpreted
battery, emitted as a deterministic digest the harness diffs against the
vtscreen-interpreted run (itself byte-exact with real pyte)."""

from vtscreen import Screen, Stream
from vtscreen.screens import cursor_xy

CORPUS = [
    "hello world",
    "sam\nis \nfoo\n",
    "ab\r\ncd\r\n",
    "\x1b[1;32mfoo\x1b[0m bar",
    "abc\x1b[2;5Hxyz",
    "ab\x1b[10CD\x1b[3Dz",
    "abcdef\x1b[3D\x1b[K",
    "abcdef\x1b[1;3H\x1b[0K",
    "abcdef\x1b[1;5H\x1b[1K",
    "aaaa\nbbbb\ncccc\x1b[2J",
    "abcdef\x1b[1;2H\x1b[3@X",
    "abcdef\x1b[1;2H\x1b[2P",
    "l1\nl2\nl3\x1b[2;1H\x1b[2L",
    "l1\nl2\nl3\x1b[2;1H\x1b[1M",
    "1\n2\n3\n4\n5\n6\x1b[2;5r\x1b[5;1H\n",
    "a\tb\tc",
    "abc\b\bx",
    "\x1b[1;1H\x1bMabc",
    "abc\x1b7xyz\x1b8q",
    "\u4f60\u5974abc",
    "e\u0301x",
    "\x1b]2;my title\x07",
    "\x1b]1;icon\x07abc",
    "\x1b[?25l\x1b[?25h",
    "\x1b(0lqk\x1b(B",
    "\x1b#8",
    "\x1b[!p",
    "\x9b3;3Hab",
    "\x1b[31\x18mabc",
    "".join("line" + str(i) + "\n" for i in range(30)),
    "\x1b[38;5;196mred\x1b[0m",
    "\x1b[3;8r\x1b[?6h\x1b[2;2HX",
]

for data in CORPUS:
    screen = Screen(80, 24)
    stream = Stream(screen)
    stream.feed(data)
    for line in screen.display:
        print("D:" + line)
    print("C:" + cursor_xy(screen))
    print("T:" + screen.title)
    print("I:" + screen.icon_name)
    print("--")
