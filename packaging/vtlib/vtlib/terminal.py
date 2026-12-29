"""vtlib.terminal - the screen model: a mutable cell grid with dirty tracking.

Clean-room implementation of VTxxx screen behavior over flat parallel
arrays. Where the classic python reference design uses sparse row dicts
of immutable char records, vtlib keeps one contiguous grid of mutable
slots - chars, foregrounds, backgrounds and a packed attribute word in
parallel lists - so a frame diff is one linear scan and a scroll is a
slice copy. Consumers read cells through accessors; nothing here is
shaped by any existing emulator's object model.

Behavioral references are the public DEC VT100/VT220/VT520 manuals and
the xterm ctlseqs document - terminal semantics, not library semantics.
"""

from ._width import char_width as wcwidth

# The DEC special-graphics table, inlined from the retired leaf module
# under the same exemption (issue #1939).

_DECSG = {
    "`": "◆",
    "a": "▒",
    "b": "␉",
    "c": "␌",
    "d": "␍",
    "e": "␊",
    "f": "°",
    "g": "±",
    "h": "␤",
    "i": "␋",
    "j": "┘",
    "k": "┐",
    "l": "┌",
    "m": "└",
    "n": "┼",
    "o": "⎺",
    "p": "⎻",
    "q": "─",
    "r": "⎼",
    "s": "⎽",
    "t": "├",
    "u": "┤",
    "v": "┴",
    "w": "┬",
    "x": "│",
    "y": "≤",
    "z": "≥",
    "{": "π",
    "|": "≠",
    "}": "£",
    "~": "·",
}

# Packed attribute bits in the attrs word.
ATTR_BOLD: int = 1
ATTR_FAINT: int = 2
ATTR_ITALICS: int = 4
ATTR_UNDERSCORE: int = 8
ATTR_BLINK: int = 16
ATTR_INVERSE: int = 32
ATTR_STRIKETHROUGH: int = 64

# Cursor shapes reported through cursor_shape (DECSCUSR), v1 read-only.
CURSOR_BLOCK: int = 1
CURSOR_UNDERLINE: int = 3
CURSOR_BAR: int = 5

_DEFAULT_FG: int = 0
_DEFAULT_BG: int = 0


class Cursor:
    """A snapshot of cursor state, returned by Terminal.cursor()."""

    x: int
    y: int
    hidden: bool

    def __init__(self, x: int, y: int, hidden: bool) -> None:
        self.x = x
        self.y = y
        self.hidden = hidden


class Cell:
    """One grid slot, a snapshot copy returned by Terminal.cell()."""

    data: str
    fg: int
    bg: int
    attrs: int
    wide_cont: bool

    def __init__(self, data: str, fg: int, bg: int, attrs: int, wide_cont: bool) -> None:
        self.data = data
        self.fg = fg
        self.bg = bg
        self.attrs = attrs
        self.wide_cont = wide_cont

    def bold(self) -> bool:
        return self.attrs & ATTR_BOLD != 0

    def inverse(self) -> bool:
        return self.attrs & ATTR_INVERSE != 0

    def underscore(self) -> bool:
        return self.attrs & ATTR_UNDERSCORE != 0


class Terminal:
    """A VTxxx screen: cols x rows of cells, one cursor, a scroll region.

    The grid is row-major: index = y * cols + x. A wide glyph occupies
    two slots; the second slot carries an empty string and is flagged
    through the wide_cont marker on read.
    """

    cols: int
    rows: int
    chars: list[str]
    fgs: list[int]
    bgs: list[int]
    attrs: list[int]
    rowmap: list[int]
    cursor_x: int
    cursor_y: int
    cursor_hidden: bool
    margin_top: int
    margin_bottom: int
    origin_mode: bool
    insert_mode: bool
    wraparound: bool
    newline_mode: bool
    reverse_wraparound: bool
    mouse_tracking: int
    mouse_encoding: int
    focus_events: bool
    bracketed_paste: bool
    cur_fg: int
    cur_bg: int
    cur_attrs: int
    tabstops: list[int]
    g0_charset: str
    g1_charset: str
    charset_active: int
    use_utf8: bool
    title: str
    icon_name: str
    dirty_lo: int
    dirty_hi: int
    version: int
    saved_x: int
    saved_y: int
    saved_fg: int
    saved_bg: int
    saved_attrs: int
    saved_origin: bool
    saved_charset_active: int
    wide_pending: bool
    sb_cap: int
    sb_head: int
    sb_count: int
    sb_chars: list[str]
    sb_fgs: list[int]
    sb_bgs: list[int]
    sb_attrs: list[int]

    def __init__(self, cols: int, rows: int, scrollback: int = 0) -> None:
        self.cols = cols
        self.rows = rows
        n: int = cols * rows
        self.chars = [" "] * n
        self.fgs = [_DEFAULT_FG] * n
        self.bgs = [_DEFAULT_BG] * n
        self.attrs = [0] * n
        rowmap: list[int] = []
        for r in range(self.rows):
            rowmap.append(r)
        self.rowmap = rowmap
        self.cursor_x = 0
        self.cursor_y = 0
        self.cursor_hidden = False
        self.margin_top = 0
        self.margin_bottom = rows - 1
        self.origin_mode = False
        self.insert_mode = False
        self.wraparound = True
        self.newline_mode = False
        self.reverse_wraparound = False
        self.mouse_tracking = 0
        self.mouse_encoding = 0
        self.focus_events = False
        self.bracketed_paste = False
        self.cur_fg = _DEFAULT_FG
        self.cur_bg = _DEFAULT_BG
        self.cur_attrs = 0
        self.tabstops = []
        for i in range(8, cols, 8):
            self.tabstops.append(i)
        self.g0_charset = "latin1"
        self.g1_charset = "latin1"
        self.charset_active = 0
        self.use_utf8 = True
        self.title = ""
        self.icon_name = ""
        self.dirty_lo = rows
        self.dirty_hi = -1
        self.version = 0
        self.saved_x = 0
        self.saved_y = 0
        self.saved_fg = _DEFAULT_FG
        self.saved_bg = _DEFAULT_BG
        self.saved_attrs = 0
        self.saved_origin = False
        self.saved_charset_active = 0
        self.wide_pending = False
        # Scrollback ring: rows leaving the screen top (scroll region at
        # row 0, xterm semantics) are copied into a flat ring before the
        # rowmap rotation recycles their physical row. Row r of the ring
        # lives at physical slot (sb_head + r) % sb_cap, sb_cap rows of
        # `cols` cells each; 0 disables capture entirely.
        self.sb_cap = scrollback
        self.sb_head = 0
        self.sb_count = 0
        self.sb_chars = [" "] * (scrollback * cols)
        self.sb_fgs = [_DEFAULT_FG] * (scrollback * cols)
        self.sb_bgs = [_DEFAULT_BG] * (scrollback * cols)
        self.sb_attrs = [0] * (scrollback * cols)

    # -- read surface ------------------------------------------------

    def cursor(self) -> Cursor:
        return Cursor(self.cursor_x, self.cursor_y, self.cursor_hidden)

    def _idx(self, x: int, y: int) -> int:
        return self.rowmap[y] * self.cols + x

    def cell(self, x: int, y: int) -> Cell:
        i: int = self._idx(x, y)
        cont: bool = False
        if x > 0 and self.chars[i] == " ":
            pass
        return Cell(self.chars[i], self.fgs[i], self.bgs[i], self.attrs[i], cont)

    def line_text(self, y: int) -> str:
        base: int = self.rowmap[y] * self.cols
        parts: list[str] = []
        for x in range(self.cols):
            parts.append(self.chars[base + x])
        return "".join(parts).rstrip()

    def screen_text(self) -> str:
        lines: list[str] = []
        for y in range(self.rows):
            lines.append(self.line_text(y))
        return "\n".join(lines)

    def dirty_rows(self) -> list[int]:
        """Rows touched since the last call; resets the dirty window."""
        out: list[int] = []
        if self.dirty_hi >= self.dirty_lo:
            for y in range(self.dirty_lo, self.dirty_hi + 1):
                out.append(y)
        self.dirty_lo = self.rows
        self.dirty_hi = -1
        return out

    def _touch(self, y: int) -> None:
        if y < self.dirty_lo:
            self.dirty_lo = y
        if y > self.dirty_hi:
            self.dirty_hi = y
        self.version += 1

    # -- internal writes ---------------------------------------------

    def _put(self, x: int, y: int, ch: str) -> None:
        i: int = self._idx(x, y)
        self.chars[i] = ch
        self.fgs[i] = self.cur_fg
        self.bgs[i] = self.cur_bg
        self.attrs[i] = self.cur_attrs

    def _blank(self, x: int, y: int) -> None:
        # BCE: blank fills carry the current background with the default
        # foreground and no attrs (xterm), so erase/scroll fills under an
        # active SGR background paint the row in that color.
        i: int = self._idx(x, y)
        self.chars[i] = " "
        self.fgs[i] = _DEFAULT_FG
        self.bgs[i] = self.cur_bg
        self.attrs[i] = 0

    def _blank_row(self, y: int, x0: int, x1: int) -> None:
        # Bulk blank: the row is contiguous in the flat arrays, so the loop
        # writes the blank cell quadruple directly instead of routing every
        # cell through _blank/_idx - the per-cell method calls were over half
        # the feed time of a scrolling workload (issue #1947).
        base: int = self.rowmap[y] * self.cols
        width: int = x1 - x0
        # Slice writes are the memmove-class bulk operation in both worlds:
        # the interpreted list assignment copies at C speed, and the
        # compiled lowering never touches per-element dispatch.
        self.chars[base + x0 : base + x1] = [" "] * width
        self.fgs[base + x0 : base + x1] = [_DEFAULT_FG] * width
        self.bgs[base + x0 : base + x1] = [self.cur_bg] * width
        self.attrs[base + x0 : base + x1] = [0] * width
        self._touch(y)

    # -- control events ----------------------------------------------

    def bell(self) -> None:
        pass

    def backspace(self) -> None:
        # xterm semantics: BS clears the pending wrap and steps back from
        # the visible margin cell - a pending wrap sits at cursor_x == cols,
        # so the step lands one before the margin. BS never wraps backwards.
        if self.cursor_x >= self.cols:
            self.cursor_x = self.cols - 2 if self.cols > 1 else 0
        elif self.cursor_x > 0:
            self.cursor_x -= 1

    def tab(self) -> None:
        if self.cursor_x >= self.cols and self.wraparound:
            # HT at the pending margin wraps to the first column of the
            # next line and stops there (xterm) instead of jumping on to
            # the next stop.
            self.cursor_x = 0
            if self.cursor_y == self.margin_bottom:
                self._scroll_up(self.margin_top, self.margin_bottom)
            elif self.cursor_y < self.rows - 1:
                self.cursor_y += 1
            return
        x: int = self.cursor_x + 1
        found: int = -1
        for stop in self.tabstops:
            if stop >= x:
                found = stop
                break
        if found >= 0 and found < self.cols:
            self.cursor_x = found
        else:
            self.cursor_x = self.cols - 1

    def linefeed(self) -> None:
        # A vertical move clears the pending wrap (xterm): the clamped
        # margin cell takes the next printable instead of wrapping again.
        if self.cursor_x >= self.cols:
            self.cursor_x = self.cols - 1
        if self.cursor_y == self.margin_bottom:
            self._scroll_up(self.margin_top, self.margin_bottom)
        elif self.cursor_y < self.rows - 1:
            self.cursor_y += 1
        if self.newline_mode:
            self.cursor_x = 0

    def carriage_return(self) -> None:
        self.cursor_x = 0

    def shift_out(self) -> None:
        self.charset_active = 1

    def shift_in(self) -> None:
        self.charset_active = 0

    def index(self) -> None:
        if self.cursor_x >= self.cols:
            self.cursor_x = self.cols - 1
        if self.cursor_y == self.margin_bottom:
            self._scroll_up(self.margin_top, self.margin_bottom)
        elif self.cursor_y < self.rows - 1:
            self.cursor_y += 1

    def nel(self) -> None:
        # NEL is the index plus the carriage return, independent of the
        # newline mode (ECMA-48 8.3.86) - ESC E is not a synonym for LF.
        self.index()
        self.cursor_x = 0

    def reverse_index(self) -> None:
        if self.cursor_x >= self.cols:
            self.cursor_x = self.cols - 1
        if self.cursor_y == self.margin_top:
            self._scroll_down(self.margin_top, self.margin_bottom)
        elif self.cursor_y > 0:
            self.cursor_y -= 1

    def set_tab_stop(self) -> None:
        if self.cursor_x not in self.tabstops:
            self.tabstops.append(self.cursor_x)
            self.tabstops.sort()

    def save_cursor(self) -> None:
        self.saved_x = self.cursor_x
        self.saved_y = self.cursor_y
        self.saved_fg = self.cur_fg
        self.saved_bg = self.cur_bg
        self.saved_attrs = self.cur_attrs
        self.saved_origin = self.origin_mode
        self.saved_charset_active = self.charset_active

    def restore_cursor(self) -> None:
        self.cursor_x = self.saved_x
        self.cursor_y = self.saved_y
        self.cur_fg = self.saved_fg
        self.cur_bg = self.saved_bg
        self.cur_attrs = self.saved_attrs
        self.origin_mode = self.saved_origin
        self.charset_active = self.saved_charset_active

    def alignment_display(self) -> None:
        for y in range(self.rows):
            for x in range(self.cols):
                i: int = self._idx(x, y)
                self.chars[i] = "E"
                self.fgs[i] = _DEFAULT_FG
                self.bgs[i] = _DEFAULT_BG
                self.attrs[i] = 0
            self._touch(y)

    def debug(self, _info: str) -> None:
        pass

    def define_charset(self, _code: str, mode: str) -> None:
        # DEC/ISO charset designation. v1 tracks latin1 vs the DEC
        # special-graphics set; the mapping is applied in draw().
        if mode == "(":
            self.g0_charset = "decsg" if _code == "0" else "latin1"
        elif mode == ")":
            self.g1_charset = "decsg" if _code == "0" else "latin1"

    # -- scrolling ----------------------------------------------------

    def _capture_row(self, phys: int) -> None:
        if self.sb_cap == 0:
            return
        slot: int = 0
        if self.sb_count < self.sb_cap:
            slot = (self.sb_head + self.sb_count) % self.sb_cap
            self.sb_count += 1
        else:
            slot = self.sb_head
            self.sb_head = (self.sb_head + 1) % self.sb_cap
        src: int = phys * self.cols
        dst: int = slot * self.cols
        end_src: int = src + self.cols
        end_dst: int = dst + self.cols
        # Slice copies: the row handoff is four memmove-class operations
        # instead of a per-cell python loop (issue #1947).
        self.sb_chars[dst:end_dst] = self.chars[src:end_src]
        self.sb_fgs[dst:end_dst] = self.fgs[src:end_src]
        self.sb_bgs[dst:end_dst] = self.bgs[src:end_src]
        self.sb_attrs[dst:end_dst] = self.attrs[src:end_src]

    def scrollback_rows(self) -> int:
        """Rows of scrollback currently stored; 0 when capture is off."""
        return self.sb_count

    def scrollback_cell(self, row: int, x: int) -> Cell:
        """Cell at scrollback row, column; row 0 is the oldest stored line."""
        if self.sb_cap == 0 or row < 0 or row >= self.sb_count:
            return Cell(" ", _DEFAULT_FG, _DEFAULT_BG, 0, False)
        slot: int = (self.sb_head + row) % self.sb_cap
        i: int = slot * self.cols + x
        return Cell(self.sb_chars[i], self.sb_fgs[i], self.sb_bgs[i], self.sb_attrs[i], False)

    def scrollback_text(self, row: int) -> str:
        """Text of one scrollback row, right-stripped like line_text."""
        if self.sb_cap == 0 or row < 0 or row >= self.sb_count:
            return ""
        slot: int = (self.sb_head + row) % self.sb_cap
        base: int = slot * self.cols
        parts: list[str] = []
        for x in range(self.cols):
            parts.append(self.sb_chars[base + x])
        return "".join(parts).rstrip()

    def _scroll_up(self, top: int, bottom: int) -> None:
        # Row indirection: scrolling rotates the rowmap window and the
        # physical row falling off the bottom is blanked in place. The
        # cell grid never moves, so a scroll is O(rows) swaps instead of
        # O(rows x cols) element copies.
        first: int = self.rowmap[top]
        if top == 0:
            # xterm semantics: lines enter scrollback when they leave the
            # screen top; margin scrolling below row 0 never captures.
            self._capture_row(first)
        for y in range(top, bottom):
            self.rowmap[y] = self.rowmap[y + 1]
        self.rowmap[bottom] = first
        self._blank_row(bottom, 0, self.cols)
        # The whole scroll region is dirty; batch the dirty-window update
        # instead of per-row _touch calls (the version counter stays
        # monotonic, which is its only contract).
        if top < self.dirty_lo:
            self.dirty_lo = top
        if bottom > self.dirty_hi:
            self.dirty_hi = bottom
        self.version += bottom - top + 1

    def _scroll_down(self, top: int, bottom: int) -> None:
        last: int = self.rowmap[bottom]
        y: int = bottom
        while y > top:
            self.rowmap[y] = self.rowmap[y - 1]
            y -= 1
        self.rowmap[top] = last
        self._blank_row(top, 0, self.cols)
        if top < self.dirty_lo:
            self.dirty_lo = top
        if bottom > self.dirty_hi:
            self.dirty_hi = bottom
        self.version += bottom - top + 1

    # -- drawing ------------------------------------------------------

    def draw_run(self, run: str) -> None:
        # Bulk write of a printable narrow-ASCII run. Exact draw()
        # semantics for the common case (utf-8 mode, no insert mode,
        # no zero-width or wide glyphs - the parser only ever passes
        # printable ASCII here); anything exotic flushes through the
        # per-char path.
        active_set: str = self.g0_charset if self.charset_active == 0 else self.g1_charset
        if not self.use_utf8 or self.insert_mode or active_set == "decsg":
            for ch in run:
                self.draw(ch)
            return
        pos: int = 0
        n: int = len(run)
        while pos < n:
            if self.cursor_x >= self.cols:
                if self.wraparound:
                    self.cursor_x = 0
                    if self.cursor_y == self.margin_bottom:
                        self._scroll_up(self.margin_top, self.margin_bottom)
                    elif self.cursor_y < self.rows - 1:
                        self.cursor_y += 1
                else:
                    # Pinned cursor: the rest of the run overwrites the
                    # last cell repeatedly - per-char path, it is rare.
                    while pos < n:
                        self.draw(run[pos])
                        pos += 1
                    return
            fit: int = self.cols - self.cursor_x
            take: int = fit if fit < n - pos else n - pos
            phys: int = self.rowmap[self.cursor_y]
            base: int = phys * self.cols
            x: int = self.cursor_x
            chunk: str = run[pos : pos + take]
            lo: int = base + x
            hi: int = lo + take
            # The color and attribute arrays receive the same value at every
            # cell of the run (_put writes the current SGR state uniformly),
            # so they write as bulk slices - memmove-class in both worlds.
            # Only the character cells differ per position.
            self.fgs[lo:hi] = [self.cur_fg] * take
            self.bgs[lo:hi] = [self.cur_bg] * take
            self.attrs[lo:hi] = [self.cur_attrs] * take
            # Per-cell copy of the differing character cells. A
            # list(chunk) explosion plus slice assignment measured
            # SLOWER than this loop compiled (the explosion
            # materializes each one-character str the expensive way,
            # sigilco/pyscriptc#1947), so the bulk treatment stays
            # limited to the uniform color/attr arrays above.
            k: int = 0
            while k < take:
                self.chars[lo + k] = chunk[k]
                k += 1
            self._touch(self.cursor_y)
            self.cursor_x += take
            pos += take

    def draw(self, ch: str) -> None:
        # DEC special graphics translation for the G0/G1 active set,
        # only when the terminal is in a non-utf8 charset mode.
        out: str = ch
        # DEC special graphics translation follows the active G0/G1 set in
        # every encoding mode: xterm honors it in UTF-8 mode too, and the
        # ncurses acs borders rely on exactly that.
        active: str = self.g0_charset if self.charset_active == 0 else self.g1_charset
        if active == "decsg":
            out = _translate_decsg(ch)

        w: int = wcwidth(ord(out[0]))
        if w == 0 and out != " ":
            # Zero-width combining: overlay onto the previous cell.
            if self.cursor_x > 0:
                i: int = self._idx(self.cursor_x - 1, self.cursor_y)
                self.chars[i] = self.chars[i] + out
                self._touch(self.cursor_y)
            return
        if w < 0:
            return

        if self.cursor_x >= self.cols:
            if self.wraparound:
                self.cursor_x = 0
                if self.cursor_y == self.margin_bottom:
                    self._scroll_up(self.margin_top, self.margin_bottom)
                elif self.cursor_y < self.rows - 1:
                    self.cursor_y += 1
            else:
                self.cursor_x = self.cols - 1

        if self.insert_mode and w > 0:
            # Shift the rest of the row right by the glyph width.
            end: int = self.cols - w
            x: int = end
            cx: int = self.cursor_x
            while x >= cx:
                if x >= cx + w:
                    i: int = self._idx(x, self.cursor_y)
                    j: int = self._idx(x - w, self.cursor_y)
                    self.chars[i] = self.chars[j]
                    self.fgs[i] = self.fgs[j]
                    self.bgs[i] = self.bgs[j]
                    self.attrs[i] = self.attrs[j]
                x -= 1

        self._put(self.cursor_x, self.cursor_y, out)
        self._touch(self.cursor_y)
        if w == 2:
            if self.cursor_x + 1 < self.cols:
                j2: int = self._idx(self.cursor_x + 1, self.cursor_y)
                self.chars[j2] = ""
                self.fgs[j2] = self.cur_fg
                self.bgs[j2] = self.cur_bg
                self.attrs[j2] = self.cur_attrs
        self.cursor_x += w if w > 0 else 1

    # -- cursor movement (CSI) ---------------------------------------

    def cursor_up(self, count: int) -> None:
        n: int = count if count > 0 else 1
        top: int = self.margin_top if self.origin_mode else 0
        self.cursor_y = max(top, self.cursor_y - n)

    def cursor_down(self, count: int) -> None:
        n: int = count if count > 0 else 1
        bottom: int = self.margin_bottom if self.origin_mode else self.rows - 1
        self.cursor_y = min(bottom, self.cursor_y + n)

    def cursor_forward(self, count: int) -> None:
        n: int = count if count > 0 else 1
        self.cursor_x = min(self.cols - 1, self.cursor_x + n)

    def cursor_back(self, count: int) -> None:
        n: int = count if count > 0 else 1
        x: int = self.cursor_x
        if x >= self.cols:
            # The pending wrap sits one past the margin; relative moves
            # count from the margin cell itself (xterm).
            x = self.cols - 1
        self.cursor_x = max(0, x - n)

    def cursor_down1(self, count: int) -> None:
        self.cursor_down(count)
        self.cursor_x = 0

    def cursor_up1(self, count: int) -> None:
        self.cursor_up(count)
        self.cursor_x = 0

    def cursor_to_column(self, column: int) -> None:
        col: int = column if column > 0 else 1
        self.cursor_x = min(self.cols - 1, col - 1)

    def cursor_to_line(self, line: int) -> None:
        ln: int = line if line > 0 else 1
        base: int = self.margin_top if self.origin_mode else 0
        y: int = base + ln - 1
        hi: int = self.margin_bottom if self.origin_mode else self.rows - 1
        self.cursor_y = min(hi, max(base, y))

    def cursor_position(self, line: int, column: int) -> None:
        self.cursor_to_line(line)
        self.cursor_to_column(column)

    # -- erase --------------------------------------------------------

    def erase_in_display(self, how: int, _private: bool) -> None:
        if how == 3:
            # scrollback purge: no scrollback in v1, nothing to do
            return
        if how == 0:
            self.erase_in_line(0, False)
            for y in range(self.cursor_y + 1, self.rows):
                self._blank_row(y, 0, self.cols)
        elif how == 1:
            for y in range(0, self.cursor_y):
                self._blank_row(y, 0, self.cols)
            self.erase_in_line(1, False)
        elif how == 2:
            for y in range(0, self.rows):
                self._blank_row(y, 0, self.cols)

    def erase_in_line(self, how: int, _private: bool) -> None:
        y: int = self.cursor_y
        if how == 0:
            self._blank_row(y, self.cursor_x, self.cols)
        elif how == 1:
            self._blank_row(y, 0, self.cursor_x + 1)
        elif how == 2:
            self._blank_row(y, 0, self.cols)

    def erase_characters(self, count: int) -> None:
        n: int = count if count > 0 else 1
        for x in range(self.cursor_x, min(self.cols, self.cursor_x + n)):
            self._blank(x, self.cursor_y)
        self._touch(self.cursor_y)

    # -- insert / delete ---------------------------------------------

    def insert_characters(self, count: int) -> None:
        n: int = count if count > 0 else 1
        y: int = self.cursor_y
        cx: int = self.cursor_x
        x: int = self.cols - 1
        while x >= cx:
            src: int = x - n
            i: int = self._idx(x, y)
            if src >= cx:
                j: int = self._idx(src, y)
                self.chars[i] = self.chars[j]
                self.fgs[i] = self.fgs[j]
                self.bgs[i] = self.bgs[j]
                self.attrs[i] = self.attrs[j]
            else:
                self.chars[i] = " "
                self.fgs[i] = _DEFAULT_FG
                self.bgs[i] = _DEFAULT_BG
                self.attrs[i] = 0
            x -= 1
        self._touch(y)

    def delete_characters(self, count: int) -> None:
        n: int = count if count > 0 else 1
        y: int = self.cursor_y
        cx: int = self.cursor_x
        for x in range(cx, self.cols):
            src: int = x + n
            i: int = self._idx(x, y)
            if src < self.cols:
                j: int = self._idx(src, y)
                self.chars[i] = self.chars[j]
                self.fgs[i] = self.fgs[j]
                self.bgs[i] = self.bgs[j]
                self.attrs[i] = self.attrs[j]
            else:
                self.chars[i] = " "
                self.fgs[i] = _DEFAULT_FG
                self.bgs[i] = _DEFAULT_BG
                self.attrs[i] = 0
        self._touch(y)

    def scroll_up(self, count: int) -> None:
        n: int = count if count > 0 else 1
        while n > 0:
            self._scroll_up(self.margin_top, self.margin_bottom)
            n -= 1

    def scroll_down(self, count: int) -> None:
        n: int = count if count > 0 else 1
        while n > 0:
            self._scroll_down(self.margin_top, self.margin_bottom)
            n -= 1

    def insert_lines(self, count: int) -> None:
        n: int = count if count > 0 else 1
        cy: int = self.cursor_y
        if cy < self.margin_top or cy > self.margin_bottom:
            return
        bottom: int = self.margin_bottom
        height: int = bottom - cy + 1
        if n > height:
            n = height
        # rotate the rowmap window [cy, bottom] down by n positions
        saved: list[int] = []
        for k in range(n):
            saved.append(self.rowmap[bottom - k])
        y: int = bottom
        while y - n >= cy:
            self.rowmap[y] = self.rowmap[y - n]
            y -= 1
        for k in range(n):
            self.rowmap[cy + k] = saved[n - 1 - k]
        for k in range(n):
            self._blank_row(cy + k, 0, self.cols)
        for yy in range(cy, bottom + 1):
            self._touch(yy)

    def delete_lines(self, count: int) -> None:
        n: int = count if count > 0 else 1
        cy: int = self.cursor_y
        if cy < self.margin_top or cy > self.margin_bottom:
            return
        bottom: int = self.margin_bottom
        height: int = bottom - cy + 1
        if n > height:
            n = height
        saved: list[int] = []
        for k in range(n):
            saved.append(self.rowmap[cy + k])
        for y in range(cy, bottom + 1):
            if y + n <= bottom:
                self.rowmap[y] = self.rowmap[y + n]
        for k in range(n):
            self.rowmap[bottom - k] = saved[n - 1 - k]
        for k in range(n):
            self._blank_row(bottom - k, 0, self.cols)
        for yy in range(cy, bottom + 1):
            self._touch(yy)

    def _copy_row(self, src_y: int, dst_y: int) -> None:
        c: int = self.cols
        for x in range(c):
            s: int = self.rowmap[src_y] * c + x
            d: int = self.rowmap[dst_y] * c + x
            self.chars[d] = self.chars[s]
            self.fgs[d] = self.fgs[s]
            self.bgs[d] = self.bgs[s]
            self.attrs[d] = self.attrs[s]
        self._touch(dst_y)

    # -- modes --------------------------------------------------------

    def report_device_attributes(self, _param: int, _private: bool) -> None:
        pass

    def report_device_status(self, _param: int, _private: bool) -> None:
        pass

    def clear_tab_stop(self, how: int, _private: bool) -> None:
        if how == 0 or how == 3:
            pass
        if how == 3:
            self.tabstops = []
        elif self.cursor_x in self.tabstops:
            kept: list[int] = []
            for stop in self.tabstops:
                if stop != self.cursor_x:
                    kept.append(stop)
            self.tabstops = kept

    def set_mode(self, params: list[int], private: bool) -> None:
        self._mode(params, private, True)

    def reset_mode(self, params: list[int], private: bool) -> None:
        self._mode(params, private, False)

    def _mode(self, params: list[int], private: bool, on: bool) -> None:
        for m in params:
            if private:
                if m == 1:
                    pass  # application cursor keys: input-side, not screen
                elif m == 6:
                    self.origin_mode = on
                    if on:
                        self.cursor_x = 0
                        self.cursor_y = self.margin_top
                elif m == 7:
                    self.wraparound = on
                elif m == 25:
                    self.cursor_hidden = not on
                elif m == 9 or m == 1000 or m == 1002 or m == 1003:
                    # Mouse tracking levels (xterm ctlseqs, the mutually
                    # exclusive reporting tiers): X10 click-only, normal
                    # press/release, button-event with motion, any-event.
                    # Setting one replaces the tier wholesale; resetting
                    # clears only when it names the live tier.
                    if on:
                        self.mouse_tracking = m
                    elif self.mouse_tracking == m:
                        self.mouse_tracking = 0
                elif m == 1005 or m == 1006 or m == 1015 or m == 1016:
                    # Mouse report encodings, one live at a time the same
                    # way: utf-8, sgr, urxvt, sgr-pixels.
                    if on:
                        self.mouse_encoding = m
                    elif self.mouse_encoding == m:
                        self.mouse_encoding = 0
                elif m == 1004:
                    self.focus_events = on
                elif m == 2004:
                    self.bracketed_paste = on
            else:
                if m == 4:
                    self.insert_mode = on
                elif m == 20:
                    self.newline_mode = on

    def set_margins(self, top: int, bottom: int) -> None:
        t: int = (top if top > 0 else 1) - 1
        b: int = (bottom if bottom > 0 else self.rows) - 1
        if t < b and b < self.rows:
            self.margin_top = t
            self.margin_bottom = b
            # DECSTBM homes the cursor (origin-relative when set).
            self.cursor_x = 0
            self.cursor_y = self.margin_top if self.origin_mode else 0

    # -- SGR ----------------------------------------------------------

    def select_graphic_rendition(self, params: list[int], _private: bool) -> None:
        if len(params) == 0:
            self.cur_attrs = 0
            self.cur_fg = _DEFAULT_FG
            self.cur_bg = _DEFAULT_BG
            return
        i: int = 0
        while i < len(params):
            p: int = params[i]
            if p == 0:
                self.cur_attrs = 0
                self.cur_fg = _DEFAULT_FG
                self.cur_bg = _DEFAULT_BG
            elif p == 1:
                self.cur_attrs |= ATTR_BOLD
                self.cur_attrs = self.cur_attrs & ~ATTR_FAINT
            elif p == 2:
                self.cur_attrs |= ATTR_FAINT
            elif p == 3:
                self.cur_attrs |= ATTR_ITALICS
            elif p == 4:
                self.cur_attrs |= ATTR_UNDERSCORE
            elif p == 5:
                self.cur_attrs |= ATTR_BLINK
            elif p == 7:
                self.cur_attrs |= ATTR_INVERSE
            elif p == 9:
                self.cur_attrs |= ATTR_STRIKETHROUGH
            elif p == 22:
                self.cur_attrs &= ~(ATTR_BOLD | ATTR_FAINT)
            elif p == 23:
                self.cur_attrs &= ~ATTR_ITALICS
            elif p == 24:
                self.cur_attrs &= ~ATTR_UNDERSCORE
            elif p == 25:
                self.cur_attrs &= ~ATTR_BLINK
            elif p == 27:
                self.cur_attrs &= ~ATTR_INVERSE
            elif p == 29:
                self.cur_attrs &= ~ATTR_STRIKETHROUGH
            elif p >= 30 and p <= 37:
                self.cur_fg = p - 30 + 1
            elif p == 39:
                self.cur_fg = _DEFAULT_FG
            elif p >= 40 and p <= 47:
                self.cur_bg = p - 40 + 1
            elif p == 49:
                self.cur_bg = _DEFAULT_BG
            elif p >= 90 and p <= 97:
                self.cur_fg = p - 90 + 1 + 8
            elif p >= 100 and p <= 107:
                self.cur_bg = p - 100 + 1 + 8
            elif p == 38 or p == 48:
                # extended color: 5 = 256 palette, 2 = rgb (packed)
                is_fg: int = 1 if p == 38 else 0
                if i + 1 < len(params):
                    kind: int = params[i + 1]
                    if kind == 5 and i + 2 < len(params):
                        val: int = 1000 + params[i + 2]
                        if is_fg == 1:
                            self.cur_fg = val
                        else:
                            self.cur_bg = val
                        i += 2
                    elif kind == 2 and i + 4 < len(params):
                        rgb: int = 2000000 + (params[i + 2] << 16) + (params[i + 3] << 8) + params[i + 4]
                        if is_fg == 1:
                            self.cur_fg = rgb
                        else:
                            self.cur_bg = rgb
                        i += 4
            i += 1

    # -- OSC ----------------------------------------------------------

    def set_title(self, text: str) -> None:
        self.title = text

    def set_icon_name(self, text: str) -> None:
        self.icon_name = text

    # -- resize / reset ----------------------------------------------

    def resize(self, cols: int, rows: int) -> None:
        # Preserve the shared top-left window, clip the rest.
        width_before: int = self.cols
        ncols: int = cols
        nrows: int = rows
        n: int = ncols * nrows
        new_chars: list[str] = [" "] * n
        new_fgs: list[int] = [_DEFAULT_FG] * n
        new_bgs: list[int] = [_DEFAULT_BG] * n
        new_attrs: list[int] = [0] * n
        ymax: int = min(self.rows, nrows)
        xmax: int = min(self.cols, ncols)
        for y in range(ymax):
            for x in range(xmax):
                s: int = self.rowmap[y] * self.cols + x
                d: int = y * ncols + x
                new_chars[d] = self.chars[s]
                new_fgs[d] = self.fgs[s]
                new_bgs[d] = self.bgs[s]
                new_attrs[d] = self.attrs[s]
        rowmap2: list[int] = []
        for r in range(nrows):
            rowmap2.append(r)
        self.rowmap = rowmap2
        self.cols = ncols
        self.rows = nrows
        self.chars = new_chars
        self.fgs = new_fgs
        self.bgs = new_bgs
        self.attrs = new_attrs
        self.margin_top = 0
        self.margin_bottom = nrows - 1
        self.cursor_x = min(self.cursor_x, ncols - 1)
        self.cursor_y = min(self.cursor_y, nrows - 1)
        kept: list[int] = []
        for stop in self.tabstops:
            if stop < ncols:
                kept.append(stop)
        for i in range(8, ncols, 8):
            if i not in kept:
                kept.append(i)
        kept.sort()
        self.tabstops = kept
        if ncols != width_before:
            # Width changes invalidate the flat scrollback ring layout;
            # v1 clears it rather than rewrapping. Height-only resizes
            # keep the captured rows.
            self.sb_head = 0
            self.sb_count = 0
            self.sb_chars = [" "] * (self.sb_cap * ncols)
            self.sb_fgs = [_DEFAULT_FG] * (self.sb_cap * ncols)
            self.sb_bgs = [_DEFAULT_BG] * (self.sb_cap * ncols)
            self.sb_attrs = [0] * (self.sb_cap * ncols)
        self.dirty_lo = 0
        self.dirty_hi = nrows - 1
        self.version += 1

    def reset(self) -> None:
        n: int = self.cols * self.rows
        self.chars = [" "] * n
        self.fgs = [_DEFAULT_FG] * n
        self.bgs = [_DEFAULT_BG] * n
        self.attrs = [0] * n
        rowmap: list[int] = []
        for r in range(self.rows):
            rowmap.append(r)
        self.rowmap = rowmap
        self.cursor_x = 0
        self.cursor_y = 0
        self.cursor_hidden = False
        self.margin_top = 0
        self.margin_bottom = self.rows - 1
        self.origin_mode = False
        self.insert_mode = False
        self.wraparound = True
        self.newline_mode = False
        self.mouse_tracking = 0
        self.mouse_encoding = 0
        self.focus_events = False
        self.bracketed_paste = False
        self.cur_fg = _DEFAULT_FG
        self.cur_bg = _DEFAULT_BG
        self.cur_attrs = 0
        tabstops: list[int] = []
        for i in range(8, self.cols, 8):
            tabstops.append(i)
        self.tabstops = tabstops
        self.g0_charset = "latin1"
        self.g1_charset = "latin1"
        self.charset_active = 0
        self.use_utf8 = True
        self.title = ""
        self.icon_name = ""
        self.saved_x = 0
        self.saved_y = 0
        self.saved_fg = _DEFAULT_FG
        self.saved_bg = _DEFAULT_BG
        self.saved_attrs = 0
        self.saved_origin = False
        self.saved_charset_active = 0
        # xterm semantics: a full reset clears scrollback.
        self.sb_head = 0
        self.sb_count = 0
        self.dirty_lo = 0
        self.dirty_hi = self.rows - 1
        self.version += 1


# DEC special-graphics translation table (the "line drawing" set,
# public DEC documentation). Only the positions that differ from
# ascii/latin-1 printables are mapped.


def _translate_decsg(ch: str) -> str:
    if ch in _DECSG:
        return _DECSG[ch]
    return ch
