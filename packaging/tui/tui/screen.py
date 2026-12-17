"""tui.screen - the line-diff screen model (issue #1865 slice 2).

Two flat cell buffers - the back buffer the application writes the next
frame into, the front buffer mirroring what the terminal currently shows -
and a diff pass that emits the escape stream transforming one into the
other. The cell model mirrors vtlib's: parallel arrays of chars,
foregrounds, backgrounds and a packed attribute word, so a frame diff is
one linear scan. Colors are -1 for the terminal default, 0-7 standard,
8-15 bright; the attribute bits are vtlib's (bold 1, faint 2, italics 4,
underscore 8, blink 16, inverse 32, strikethrough 64).

Emission is minimal in the sense that untouched cells cost nothing: a run
starts at the first differing cell of a row and ends at the last, cursor
positioning is one absolute CUP per run, and the graphic rendition is
re-emitted only when it changes inside the run.
"""

ATTR_BOLD = 1
ATTR_FAINT = 2
ATTR_ITALICS = 4
ATTR_UNDERSCORE = 8
ATTR_BLINK = 16
ATTR_INVERSE = 32
ATTR_STRIKETHROUGH = 64


def char_width(ch: str) -> int:
    cp = ord(ch)
    # the wide ranges, matching vtlib's table semantics: CJK wide/fullwidth
    if cp >= 0x1100 and (
        cp <= 0x115F
        or cp == 0x2329
        or cp == 0x232A
        or (0x2E80 <= cp <= 0xA4CF and cp != 0x303F)
        or (0xAC00 <= cp <= 0xD7A3)
        or (0xF900 <= cp <= 0xFAFF)
        or (0xFE30 <= cp <= 0xFE4F)
        or (0xFF00 <= cp <= 0xFF60)
        or (0xFFE0 <= cp <= 0xFFE6)
        or (0x20000 <= cp <= 0x2FFFD)
        or (0x30000 <= cp <= 0x3FFFD)
    ):
        return 2
    return 1


def _sgr(fg: int, bg: int, attrs: int) -> str:
    parts: list[str] = ["0"]
    if attrs & ATTR_BOLD:
        parts.append("1")
    if attrs & ATTR_FAINT:
        parts.append("2")
    if attrs & ATTR_ITALICS:
        parts.append("3")
    if attrs & ATTR_UNDERSCORE:
        parts.append("4")
    if attrs & ATTR_BLINK:
        parts.append("5")
    if attrs & ATTR_INVERSE:
        parts.append("7")
    if attrs & ATTR_STRIKETHROUGH:
        parts.append("9")
    if 0 <= fg <= 7:
        parts.append(str(30 + fg))
    elif 8 <= fg <= 15:
        parts.append(str(90 + fg - 8))
    if 0 <= bg <= 7:
        parts.append(str(40 + bg))
    elif 8 <= bg <= 15:
        parts.append(str(100 + bg - 8))
    return "\x1b[" + ";".join(parts) + "m"


class Screen:
    cols: int
    rows: int
    bchars: list[str]
    bfgs: list[int]
    bbgs: list[int]
    battrs: list[int]
    fchars: list[str]
    ffgs: list[int]
    fbgs: list[int]
    fattrs: list[int]

    def __init__(self, cols: int, rows: int) -> None:
        self.cols = cols
        self.rows = rows
        n = cols * rows
        blank = []
        zeros = []
        negs = []
        zeros2 = []
        i = 0
        while i < n:
            blank.append(" ")
            zeros.append(-1)
            negs.append(-1)
            zeros2.append(0)
            i += 1
        self.bchars = list(blank)
        self.bfgs = list(zeros)
        self.bbgs = list(negs)
        self.battrs = list(zeros2)
        self.fchars = list(blank)
        self.ffgs = list(zeros)
        self.fbgs = list(negs)
        self.fattrs = list(zeros2)

    def write(self, x: int, y: int, ch: str, fg: int, bg: int, attrs: int) -> None:
        if x < 0 or x >= self.cols or y < 0 or y >= self.rows or ch == "":
            return
        idx = y * self.cols + x
        self.bchars[idx] = ch
        self.bfgs[idx] = fg
        self.bbgs[idx] = bg
        self.battrs[idx] = attrs
        if char_width(ch) == 2 and x + 1 < self.cols:
            # the continuation cell of a wide glyph: blank content of the
            # same rendition, so the scan never emits half a glyph
            self.bchars[idx + 1] = ""
            self.bfgs[idx + 1] = fg
            self.bbgs[idx + 1] = bg
            self.battrs[idx + 1] = attrs

    def write_text(self, x: int, y: int, text: str, fg: int, bg: int, attrs: int) -> None:
        cx = x
        for ch in text:
            self.write(cx, y, ch, fg, bg, attrs)
            cx += char_width(ch)

    def clear(self) -> None:
        n = self.cols * self.rows
        i = 0
        while i < n:
            self.bchars[i] = " "
            self.bfgs[i] = -1
            self.bbgs[i] = -1
            self.battrs[i] = 0
            i += 1

    def cell_text(self, x: int, y: int) -> str:
        return self.bchars[y * self.cols + x]

    def diff(self) -> str:
        """The escape stream transforming the front buffer into the back buffer."""
        cols = self.cols
        out: list[str] = []
        cur_fg = -99  # impossible rendition: forces the first emission
        cur_bg = -99
        cur_attrs = -99
        y = 0
        while y < self.rows:
            base = y * cols
            x = 0
            while x < cols:
                idx = base + x
                same: bool = (
                    self.bchars[idx] == self.fchars[idx]
                    and self.bfgs[idx] == self.ffgs[idx]
                    and self.bbgs[idx] == self.fbgs[idx]
                    and self.battrs[idx] == self.fattrs[idx]
                )
                if same:
                    x += 1
                    continue
                # a differing cell opens a run: position absolutely, then
                # emit contiguous content while cells differ
                out.append("\x1b[" + str(y + 1) + ";" + str(x + 1) + "H")
                while x < cols:
                    idx = base + x
                    same = (
                        self.bchars[idx] == self.fchars[idx]
                        and self.bfgs[idx] == self.ffgs[idx]
                        and self.bbgs[idx] == self.fbgs[idx]
                        and self.battrs[idx] == self.fattrs[idx]
                    )
                    if same:
                        break
                    if self.bfgs[idx] != cur_fg or self.bbgs[idx] != cur_bg or self.battrs[idx] != cur_attrs:
                        out.append(_sgr(self.bfgs[idx], self.bbgs[idx], self.battrs[idx]))
                        cur_fg = self.bfgs[idx]
                        cur_bg = self.bbgs[idx]
                        cur_attrs = self.battrs[idx]
                    ch = self.bchars[idx]
                    if ch == "":
                        # continuation slot of a wide glyph: the head cell
                        # emitted it; nothing crosses the wire here
                        x += 1
                        continue
                    out.append(ch)
                    x += 1
            y += 1
        # commit the back buffer into the front mirror
        n = cols * self.rows
        i = 0
        while i < n:
            self.fchars[i] = self.bchars[i]
            self.ffgs[i] = self.bfgs[i]
            self.fbgs[i] = self.bbgs[i]
            self.fattrs[i] = self.battrs[i]
            i += 1
        return "".join(out)
