"""tui.screen - the packed-cell damage renderer.

Two flat cell buffers - the back buffer the application writes the next
frame into, the front buffer mirroring what the terminal currently shows -
and a damage pass that emits the escape stream transforming one into the
other. Each cell is a character string plus one packed rendition word:
attribute bits, foreground, background and the wide-continuation flag. The
text stays a string because zero-width combining characters overlay into a
cell cluster; the rendition word is the packed part the hot damage scan
compares. Colors are -1 for the terminal default, 0-7 standard, 8-15
bright; the attribute bits are vtlib's (bold 1, faint 2, italics 4,
underscore 8, blink 16, inverse 32, strikethrough 64).

Writes maintain dirty row spans. Untouched rows cost nothing in a frame;
inside a dirty row the scan starts at the first touched cell and ends at
the last. Before cell damage the pass tries bounded scroll-band detection:
when a contiguous band is the previous frame shifted vertically, it emits
the scroll-region sequence, mirrors that transformation in the front
buffer, and lets ordinary cell damage repair only the rows that still
differ.
"""

from ._width import char_width as _cp_width
from ._width import is_control as _cp_control

ATTR_BOLD = 1
ATTR_FAINT = 2
ATTR_ITALICS = 4
ATTR_UNDERSCORE = 8
ATTR_BLINK = 16
ATTR_INVERSE = 32
ATTR_STRIKETHROUGH = 64

_META_CONT = 131072


def _text_hash(text: str) -> int:
    # A cheap deterministic cluster fingerprint. `hash` is deliberately not
    # part of the compile-native surface and is process-randomized in CPython,
    # while scroll detection must make the same choice in both worlds. Cells
    # are usually one glyph; edge codepoints plus length separate ordinary
    # combining clusters well enough, and every positive is verified anyway.
    n = len(text)
    if n == 0:
        return 0
    if n == 1:
        return ord(text[0])
    return ord(text[0]) * 1021 + ord(text[n - 1]) * 31 + n


def _cell_hash(text: str, meta: int, x: int) -> int:
    # This is a scroll-detection hint, not a correctness primitive: a hit
    # is verified cell-by-cell before any scroll bytes are emitted. The
    # positional term keeps duplicate glyphs in distinct cells from
    # cancelling one another in the per-row xor.
    return _text_hash(text) ^ (meta * 1000003) ^ ((x + 1) * 10000019)


def char_width(ch: str) -> int:
    if ch == "":
        return 0
    return _cp_width(ord(ch[0]))


def _pack_meta(fg: int, bg: int, attrs: int, cont: bool) -> int:
    meta = (attrs & 127) | ((fg + 1) << 7) | ((bg + 1) << 12)
    if cont:
        meta |= _META_CONT
    return meta


def _meta_fg(meta: int) -> int:
    return ((meta >> 7) & 31) - 1


def _meta_bg(meta: int) -> int:
    return ((meta >> 12) & 31) - 1


def _meta_attrs(meta: int) -> int:
    return meta & 127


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
    bmeta: list[int]
    fchars: list[str]
    fmeta: list[int]
    dirty_lo: list[int]
    dirty_hi: list[int]
    bhash: list[int]
    fhash: list[int]
    blank_hash: int

    def __init__(self, cols: int, rows: int) -> None:
        self.cols = cols
        self.rows = rows
        n = cols * rows
        self.bchars = []
        self.bmeta = []
        self.fchars = []
        self.fmeta = []
        self.dirty_lo = []
        self.dirty_hi = []
        self.bhash = []
        self.fhash = []
        blank_row = 0
        i = 0
        while i < n:
            self.bchars.append(" ")
            self.bmeta.append(0)
            self.fchars.append(" ")
            self.fmeta.append(0)
            i += 1
        x = 0
        while x < cols:
            blank_row ^= _cell_hash(" ", 0, x)
            x += 1
        self.blank_hash = blank_row
        y = 0
        while y < rows:
            self.dirty_lo.append(cols)
            self.dirty_hi.append(-1)
            self.bhash.append(blank_row)
            self.fhash.append(blank_row)
            y += 1

    def _touch(self, y: int, x: int) -> None:
        if x < self.dirty_lo[y]:
            self.dirty_lo[y] = x
        if x > self.dirty_hi[y]:
            self.dirty_hi[y] = x

    def _touch_span(self, y: int, x0: int, x1: int) -> None:
        if x0 < self.dirty_lo[y]:
            self.dirty_lo[y] = x0
        if x1 > self.dirty_hi[y]:
            self.dirty_hi[y] = x1

    def _set_cell_meta(self, x: int, y: int, ch: str, meta: int) -> None:
        idx = y * self.cols + x
        if self.bchars[idx] == ch and self.bmeta[idx] == meta:
            return
        self.bhash[y] ^= _cell_hash(self.bchars[idx], self.bmeta[idx], x) ^ _cell_hash(ch, meta, x)
        self.bchars[idx] = ch
        self.bmeta[idx] = meta
        self._touch(y, x)

    def _set_cell(self, x: int, y: int, ch: str, fg: int, bg: int, attrs: int, cont: bool) -> None:
        self._set_cell_meta(x, y, ch, _pack_meta(fg, bg, attrs, cont))

    def _erase_wide_overlap(self, x: int, y: int, fg: int, bg: int, attrs: int) -> None:
        if x < 0 or x >= self.cols:
            return
        idx = y * self.cols + x
        if self.bmeta[idx] & _META_CONT:
            self._set_cell(x, y, " ", fg, bg, attrs, False)
            if x > 0:
                self._set_cell(x - 1, y, " ", fg, bg, attrs, False)
            return
        if x + 1 < self.cols and self.bmeta[idx + 1] & _META_CONT:
            # Continuation at x+1 implies a wide head at x by the cell
            # invariant; no width lookup is needed on this hot path.
            self._set_cell(x, y, " ", fg, bg, attrs, False)
            self._set_cell(x + 1, y, " ", fg, bg, attrs, False)

    def _overlay_zero(self, x: int, y: int, ch: str) -> None:
        target = x - 1
        if target < 0 or target >= self.cols:
            return
        idx = y * self.cols + target
        if target > 0 and self.bmeta[idx] & _META_CONT:
            target -= 1
            idx = y * self.cols + target
        text = self.bchars[idx] + ch
        if text != self.bchars[idx]:
            self.bhash[y] ^= _cell_hash(self.bchars[idx], self.bmeta[idx], target) ^ _cell_hash(
                text, self.bmeta[idx], target
            )
            self.bchars[idx] = text
            self._touch(y, target)

    def _write_width(self, x: int, y: int, ch: str, fg: int, bg: int, attrs: int, width: int) -> None:
        if width == 0:
            # A zero-width mark belongs to the glyph immediately to its
            # left in this coordinate-addressed write API.
            self._overlay_zero(x, y, ch)
            return
        if width == 2 and x + 1 >= self.cols:
            # The renderer never emits half a wide glyph. Coordinate writes
            # do not wrap rows implicitly, so an edge-straddling glyph clips.
            return
        idx = y * self.cols + x
        meta = _pack_meta(fg, bg, attrs, False)
        if width == 1 and self.bchars[idx] == ch and self.bmeta[idx] == meta:
            return
        if (
            width == 2
            and self.bchars[idx] == ch
            and self.bmeta[idx] == meta
            and self.bchars[idx + 1] == ""
            and self.bmeta[idx + 1] == _pack_meta(fg, bg, attrs, True)
        ):
            return
        if self.bmeta[idx] & _META_CONT or (x + 1 < self.cols and self.bmeta[idx + 1] & _META_CONT):
            self._erase_wide_overlap(x, y, fg, bg, attrs)
        if width == 2 and (
            self.bmeta[idx + 1] & _META_CONT or (x + 2 < self.cols and self.bmeta[idx + 2] & _META_CONT)
        ):
            self._erase_wide_overlap(x + 1, y, fg, bg, attrs)
        self._set_cell(x, y, ch, fg, bg, attrs, False)
        if width == 2:
            self._set_cell(x + 1, y, "", fg, bg, attrs, True)

    def write(self, x: int, y: int, ch: str, fg: int, bg: int, attrs: int) -> None:
        if x < 0 or x >= self.cols or y < 0 or y >= self.rows or ch == "":
            return
        cp = ord(ch[0])
        if _cp_control(cp):
            return
        self._write_width(x, y, ch, fg, bg, attrs, _cp_width(cp))

    def write_text(self, x: int, y: int, text: str, fg: int, bg: int, attrs: int) -> None:
        cx = x
        narrow_meta = _pack_meta(fg, bg, attrs, False)
        in_rows = y >= 0 and y < self.rows
        for ch in text:
            cp = ord(ch)
            if cp >= 32 and cp < 0x7F:
                width = 1
                if in_rows and cx >= 0 and cx < self.cols:
                    idx = y * self.cols + cx
                    if self.bchars[idx] != ch or self.bmeta[idx] != narrow_meta:
                        if self.bmeta[idx] & _META_CONT or (cx + 1 < self.cols and self.bmeta[idx + 1] & _META_CONT):
                            self._erase_wide_overlap(cx, y, fg, bg, attrs)
                        self._set_cell_meta(cx, y, ch, narrow_meta)
            else:
                if _cp_control(cp):
                    continue
                width = _cp_width(cp)
                if in_rows and cx >= 0 and cx < self.cols:
                    self._write_width(cx, y, ch, fg, bg, attrs, width)
            cx += width

    def clear(self) -> None:
        y = 0
        while y < self.rows:
            x = 0
            while x < self.cols:
                self._set_cell(x, y, " ", -1, -1, 0, False)
                x += 1
            y += 1

    def cell_text(self, x: int, y: int) -> str:
        return self.bchars[y * self.cols + x]

    def _rows_equal(self, back_row: int, front_row: int) -> bool:
        cols = self.cols
        bb = back_row * cols
        fb = front_row * cols
        x = 0
        while x < cols:
            if self.bchars[bb + x] != self.fchars[fb + x] or self.bmeta[bb + x] != self.fmeta[fb + x]:
                return False
            x += 1
        return True

    def _row_nonblank(self, row: int) -> bool:
        base = row * self.cols
        x = 0
        while x < self.cols:
            if self.bchars[base + x] != " " or self.bmeta[base + x] != 0:
                return True
            x += 1
        return False

    def _dirty_row_count(self) -> int:
        count = 0
        y = 0
        while y < self.rows:
            if self.dirty_hi[y] >= self.dirty_lo[y]:
                count += 1
            y += 1
        return count

    def _detect_scroll(self) -> list[int]:
        """[up, delta, top, bottom], or empty when no band is worthwhile."""
        rows = self.rows
        if rows < 3 or self._dirty_row_count() < 3:
            return []
        max_delta = rows - 1
        if max_delta > 8:
            max_delta = 8
        need = 3
        best_score = 0
        best_up = 1
        best_delta = 0
        best_top = 0
        best_bottom = 0
        delta = 1
        while delta <= max_delta:
            direction = 0
            while direction < 2:
                up = direction == 0
                run_start = -1
                run_len = 0
                best_start = -1
                best_len = 0
                if up:
                    y = 0
                    limit = rows - delta
                    while y < limit:
                        if self.bhash[y] == self.fhash[y + delta]:
                            if run_start < 0:
                                run_start = y
                                run_len = 0
                            run_len += 1
                            if run_len > best_len:
                                best_len = run_len
                                best_start = run_start
                        else:
                            run_start = -1
                            run_len = 0
                        y += 1
                else:
                    y = delta
                    while y < rows:
                        if self.bhash[y] == self.fhash[y - delta]:
                            if run_start < 0:
                                run_start = y
                                run_len = 0
                            run_len += 1
                            if run_len > best_len:
                                best_len = run_len
                                best_start = run_start
                        else:
                            run_start = -1
                            run_len = 0
                        y += 1
                if best_len >= need and best_len > best_score:
                    if up:
                        top = best_start
                        bottom = best_start + best_len - 1 + delta
                    else:
                        top = best_start - delta
                        bottom = best_start + best_len - 1
                    nonblank = False
                    if up:
                        check = top
                        check_end = bottom - delta
                    else:
                        check = top + delta
                        check_end = bottom
                    while check <= check_end:
                        if self._row_nonblank(check):
                            nonblank = True
                            break
                        check += 1
                    verified = nonblank
                    if verified:
                        check = top if up else top + delta
                        check_end = bottom - delta if up else bottom
                        while check <= check_end:
                            if not self._rows_equal(check, check + delta if up else check - delta):
                                verified = False
                                break
                            check += 1
                    if verified:
                        best_score = best_len
                        best_up = 1 if up else 0
                        best_delta = delta
                        best_top = top
                        best_bottom = bottom
                direction += 1
            delta += 1
        if best_score == 0:
            return []
        return [best_up, best_delta, best_top, best_bottom]

    def _copy_front_row(self, src: int, dst: int) -> None:
        cols = self.cols
        sb = src * cols
        db = dst * cols
        self.fchars[db : db + cols] = self.fchars[sb : sb + cols]
        self.fmeta[db : db + cols] = self.fmeta[sb : sb + cols]
        self.fhash[dst] = self.fhash[src]

    def _blank_front_row(self, row: int) -> None:
        base = row * self.cols
        self.fchars[base : base + self.cols] = [" "] * self.cols
        self.fmeta[base : base + self.cols] = [0] * self.cols
        self.fhash[row] = self.blank_hash

    def _apply_scroll(self, out: list[str], up: int, delta: int, top: int, bottom: int) -> None:
        # Reset rendition before the scroll because the terminal fills the
        # vacated rows with the active rendition. The mirror uses default
        # blanks for exactly that state.
        out.append("\x1b[0m")
        out.append("\x1b[" + str(top + 1) + ";" + str(bottom + 1) + "r")
        out.append("\x1b[" + str(delta) + ("S" if up else "T"))
        out.append("\x1b[r")
        if up:
            y = top
            while y + delta <= bottom:
                self._copy_front_row(y + delta, y)
                y += 1
            while y <= bottom:
                self._blank_front_row(y)
                y += 1
        else:
            y = bottom
            while y - delta >= top:
                self._copy_front_row(y - delta, y)
                y -= 1
            while y >= top:
                self._blank_front_row(y)
                y -= 1
        # The shifted rows are exact by the verification pass above, so they
        # are clean immediately. Only the vacated edge rows can still differ;
        # keep those dirty instead of scanning the whole band again.
        y = top
        while y <= bottom:
            self.dirty_lo[y] = self.cols
            self.dirty_hi[y] = -1
            y += 1
        if up:
            y = bottom - delta + 1
            while y <= bottom:
                self._touch_span(y, 0, self.cols - 1)
                y += 1
        else:
            y = top
            while y < top + delta and y <= bottom:
                self._touch_span(y, 0, self.cols - 1)
                y += 1

    def diff(self) -> str:
        """The escape stream transforming the front buffer into the back buffer."""
        cols = self.cols
        out: list[str] = []
        scroll = self._detect_scroll()
        if scroll:
            self._apply_scroll(out, scroll[0], scroll[1], scroll[2], scroll[3])
        cur_fg = -99  # impossible rendition: forces the first emission
        cur_bg = -99
        cur_attrs = -99
        y = 0
        while y < self.rows:
            x0 = self.dirty_lo[y]
            x1 = self.dirty_hi[y]
            if x1 >= x0:
                base = y * cols
                x = x0
                while x <= x1:
                    idx = base + x
                    if self.bchars[idx] == self.fchars[idx] and self.bmeta[idx] == self.fmeta[idx]:
                        x += 1
                        continue
                    out.append("\x1b[" + str(y + 1) + ";" + str(x + 1) + "H")
                    while x <= x1:
                        idx = base + x
                        if self.bchars[idx] == self.fchars[idx] and self.bmeta[idx] == self.fmeta[idx]:
                            break
                        meta = self.bmeta[idx]
                        fg = _meta_fg(meta)
                        bg = _meta_bg(meta)
                        attrs = _meta_attrs(meta)
                        if fg != cur_fg or bg != cur_bg or attrs != cur_attrs:
                            out.append(_sgr(fg, bg, attrs))
                            cur_fg = fg
                            cur_bg = bg
                            cur_attrs = attrs
                        if not (meta & _META_CONT):
                            out.append(self.bchars[idx])
                        x += 1
                # Only the damaged span is committed. Clean rows cost no
                # copy; outside the span front already equals back, so the
                # row fingerprint becomes the back fingerprint wholesale.
                self.fchars[base + x0 : base + x1 + 1] = self.bchars[base + x0 : base + x1 + 1]
                self.fmeta[base + x0 : base + x1 + 1] = self.bmeta[base + x0 : base + x1 + 1]
                self.fhash[y] = self.bhash[y]
                self.dirty_lo[y] = cols
                self.dirty_hi[y] = -1
            y += 1
        return "".join(out)
