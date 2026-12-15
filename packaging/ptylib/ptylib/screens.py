# ruff: noqa: E501
"""
pyte.screens
~~~~~~~~~~~~

This module provides classes for terminal screens, currently
it contains three screens with different features:

* :class:`~pyte.screens.Screen` -- base screen implementation,
  which handles all the core escape sequences, recognized by
  :class:`~pyte.streams.Stream`.
* If you need a screen to keep track of the changed lines
  (which you probably do need) -- use
  :class:`~pyte.screens.DiffScreen`.
* If you also want a screen to collect history and allow
  pagination -- :class:`pyte.screen.HistoryScreen` is here
  for ya ;)

.. note:: It would be nice to split those features into mixin
          classes, rather than subclasses, but it's not obvious
          how to do -- feel free to submit a pull request.

:copyright: (c) 2011-2012 by Selectel.
:copyright: (c) 2012-2017 by pyte authors and contributors,
                see AUTHORS for details.
:license: LGPL, see LICENSE for more details.
"""

from __future__ import annotations

import unicodedata
from typing import (
    Any,
    NamedTuple,
    TypeVar,
)

from ._width import char_width as _char_width
from .charsets import (  # (port: module data members do not resolve by attribute in program mode - from-imports, pyscriptc#1889)
    LAT1_MAP,
    MAPS,
    VT100_MAP,
)
from .control import (
    CSI,  # (port: module data members do not resolve by attribute in program mode - from-imports, pyscriptc#1889)
)
from .graphics import (  # (port: module data members do not resolve by attribute in program mode - from-imports, pyscriptc#1889)
    BG_256,
    BG_AIXTERM,
    BG_ANSI,
    FG_256,
    FG_AIXTERM,
    FG_ANSI,
    FG_BG_256,
    TEXT,
)
from .modes import (  # (port: module data members do not resolve by attribute in program mode - from-imports, pyscriptc#1889)
    DECAWM,
    DECCOLM,
    DECOM,
    DECSCNM,
    DECTCEM,
    IRM,
    LNM,
)

# (pyscriptc port: lru_cache is a stdlib decorator factory and does not
# lower; the memoization is an explicit dict, behaviorally transparent.)
_wcwidth_cache: dict[str, int] = {}


def wcwidth(wc: str) -> int:
    cached = _wcwidth_cache.get(wc)
    if cached is not None:
        return cached
    width: int = _char_width(ord(wc))
    if len(_wcwidth_cache) < 4096:
        _wcwidth_cache[wc] = width
    return width


KT = TypeVar("KT")
VT = TypeVar("VT")


class Margins(NamedTuple):
    """A container for screen's scroll margins."""

    top: int
    bottom: int


class Savepoint(NamedTuple):
    """A container for savepoint, created on :data:`~pyte.escape.DECSC`."""

    cursor: Cursor
    g0_charset: str
    g1_charset: str
    charset: int
    origin: int
    wrap: int


class Char(NamedTuple):
    """A single styled on-screen character.

    :param str data: unicode character. Invariant: ``len(data) == 1``.
    :param str fg: foreground colour. Defaults to ``"default"``.
    :param str bg: background colour. Defaults to ``"default"``.
    :param bool bold: flag for rendering the character using bold font.
                      Defaults to ``False``.
    :param bool italics: flag for rendering the character using italic font.
                         Defaults to ``False``.
    :param bool underscore: flag for rendering the character underlined.
                            Defaults to ``False``.
    :param bool strikethrough: flag for rendering the character with a
                               strike-through line. Defaults to ``False``.
    :param bool reverse: flag for swapping foreground and background colours
                         during rendering. Defaults to ``False``.
    :param bool blink: flag for rendering the character blinked. Defaults to
                       ``False``.
    """

    data: str
    fg: str = "default"
    bg: str = "default"
    bold: int = 0
    italics: int = 0
    underscore: int = 0
    strikethrough: int = 0
    reverse: int = 0
    blink: int = 0


class Cursor:
    """Screen cursor.

    :param int x: 0-based horizontal cursor position.
    :param int y: 0-based vertical cursor position.
    :param pyte.screens.Char attrs: cursor attributes (see
        :meth:`~pyte.screens.Screen.select_graphic_rendition`
        for details).
    """

    x: int
    y: int
    attrs: Char
    hidden: bool

    def __init__(self, x: int, y: int, attrs: Char | None = None) -> None:
        # (pyscriptc port: NamedTuple values do not lower as parameter
        # defaults - the None sentinel constructs at runtime, byte-exact
        # since Char is immutable)
        if attrs is None:
            attrs = Char(" ", "default", "default", 0, 0, 0, 0, 0, 0)
        self.x = x
        self.y = y
        self.attrs: Char = attrs
        self.hidden: bool = False


class RowDict:
    """A sparse row of cells with a static default fill.

    (pyscriptc port: composition over the Dict[KT, VT] subclassing, which
    does not lower. Semantics are upstream's StaticDefaultDict exactly:
    missing reads answer the creation-time default and store nothing;
    writes go to the explicit cells. Iteration is over the explicit keys.)
    """

    def __init__(self, default: Char) -> None:
        self.default: Char = default
        self.cells: dict[int, Char] = {}

    def __getitem__(self, x: int) -> Char:
        if x in self.cells:
            return self.cells[x]
        return self.default

    def __setitem__(self, x: int, value: Char) -> None:
        self.cells[x] = value

    def __len__(self) -> int:
        return len(self.cells)

    def __eq__(self, other: RowDict) -> bool:
        # (pyscriptc port: user-class isinstance does not lower; the
        # annotation narrows instead. Row-to-row comparison is the whole
        # test contract - non-RowDict comparisons degrade to comparing
        # against the cells dict rather than NotImplemented, a documented
        # deviation.)
        return self.cells == other.cells

    def pop(self, x: int, fallback: Char) -> Char:
        return self.cells.pop(x, fallback)


class BufferDict:
    """The screen buffer: rows auto-create on read, upstream's
    defaultdict(lambda: RowDict(default_char)) spelled as a class.
    Reads through the subscript are the whole contract; row replacement,
    pops, clears and iteration use the explicit rows dict."""

    def __init__(self, screen: Screen) -> None:
        self.screen: Screen = screen
        self.rows: dict[int, RowDict] = {}

    def __getitem__(self, y: int) -> RowDict:
        if y not in self.rows:
            self.rows[y] = RowDict(self.screen.default_char)
        return self.rows[y]

    def __setitem__(self, y: int, row: RowDict) -> None:
        self.rows[y] = row

    def __len__(self) -> int:
        return len(self.rows)


class Screen:
    """
    A screen is an in-memory matrix of characters that represents the
    screen display of the terminal. It can be instantiated on its own
    and given explicit commands, or it can be attached to a stream and
    will respond to events.

    .. attribute:: buffer

       A sparse ``lines x columns`` :class:`~pyte.screens.Char` matrix.

    .. attribute:: dirty

       A set of line numbers, which should be re-drawn. The user is responsible
       for clearing this set when changes have been applied.

       >>> screen = Screen(80, 24)
       >>> screen.dirty.clear()
       >>> screen.draw("!")
       >>> list(screen.dirty)
       [0]

       .. versionadded:: 0.7.0

    .. attribute:: cursor

       Reference to the :class:`~pyte.screens.Cursor` object, holding
       cursor position and attributes.

    .. attribute:: margins

       Margins determine which screen lines move during scrolling
       (see :meth:`index` and :meth:`reverse_index`). Characters added
       outside the scrolling region do not make the screen to scroll.

       The value is ``None`` if margins are set to screen boundaries,
       otherwise -- a pair 0-based top and bottom line indices.

    .. attribute:: charset

       Current charset number; can be either ``0`` or ``1`` for `G0`
       and `G1` respectively, note that `G0` is activated by default.

    .. note::

       According to ``ECMA-48`` standard, **lines and columns are
       1-indexed**, so, for instance ``ESC [ 10;10 f`` really means
       -- move cursor to position (9, 9) in the display matrix.

    .. versionchanged:: 0.4.7
    .. warning::

       :data:`~pyte.modes.LNM` is reset by default, to match VT220
       specification. Unfortunately this makes :mod:`pyte` fail
       ``vttest`` for cursor movement.

    .. versionchanged:: 0.4.8
    .. warning::

       If `DECAWM` mode is set than a cursor will be wrapped to the
       **beginning** of the next line, which is the behaviour described
       in ``man console_codes``.

    .. seealso::

       `Standard ECMA-48, Section 6.1.1 \
       <http://ecma-international.org/publications/standards/Ecma-048.htm>`_
       for a description of the presentational component, implemented
       by ``Screen``.
    """

    @property
    def default_char(self) -> Char:
        """An empty character with default foreground and background colors."""
        reverse: int = 1 if DECSCNM in self.mode else 0
        return Char(data=" ", fg="default", bg="default", reverse=reverse)

    def __init__(self, columns: int, lines: int) -> None:
        self.savepoints: list[Savepoint] = []
        self.columns = columns
        self.lines = lines
        self.buffer: BufferDict = BufferDict(self)
        self.dirty: set[int] = set()
        # (port: field declarations hoisted - the compiler binds instance
        # fields at their first assignment in __init__; reset() re-assigns.
        # zero-init values are immediately overwritten by reset().)
        self.title: str = ""
        self.icon_name: str = ""
        self.charset: int = 0
        self.g0_charset: str = LAT1_MAP
        self.g1_charset: str = VT100_MAP
        self.tabstops: set[int] = set()
        self.cursor: Cursor = Cursor(0, 0)
        self.saved_columns: int | None = None
        self.reset()
        self.mode: set[int] = set(
            [DECAWM, DECTCEM]
        )  # (port: inlined - module set constants do not ctfe in program mode, pyscriptc#1890)
        self.margins: Margins | None = None

    def __repr__(self) -> str:
        return f"Screen({self.columns}, {self.lines})"  # (port: __class__ access does not lower - static name, subclasses share it)

    @property
    def display(self) -> list[str]:
        """A :func:`list` of screen lines as unicode strings."""
        # (port: nested generator defs, comprehensions as call arguments and
        # map() do not lower - flat loop accumulation, byte-exact. The
        # zero-width invariant assert is dropped - invariant, not behavior.)
        lines: list[str] = []
        for y in range(self.lines):
            line = self.buffer[y]
            is_wide_char = False
            row = ""
            for x in range(self.columns):
                if is_wide_char:  # Skip stub
                    is_wide_char = False
                    continue
                char = line[x].data
                is_wide_char = wcwidth(char[0]) == 2
                row += char
            lines.append(row)
        return lines

    def reset(self) -> None:
        """Reset the terminal to its initial state.

        * Scrolling margins are reset to screen boundaries.
        * Cursor is moved to home location -- ``(0, 0)`` and its
          attributes are set to defaults (see :attr:`default_char`).
        * Screen is cleared -- each character is reset to
          :attr:`default_char`.
        * Tabstops are reset to "every eight columns".
        * All lines are marked as :attr:`dirty`.

        .. note::

           Neither VT220 nor VT102 manuals mention that terminal modes
           and tabstops should be reset as well, thanks to
           :manpage:`xterm` -- we now know that.
        """
        for _di in range(self.lines):
            self.dirty.add(_di)
        self.buffer.rows.clear()
        self.margins = None

        self.mode = set(
            [DECAWM, DECTCEM]
        )  # (port: inlined - module set constants do not ctfe in program mode, pyscriptc#1890)

        self.title = ""
        self.icon_name = ""

        self.charset: int = 0
        self.g0_charset: str = LAT1_MAP
        self.g1_charset: str = VT100_MAP

        # From ``man terminfo`` -- "... hardware tabs are initially
        # set every `n` spaces when the terminal is powered up. Since
        # we aim to support VT102 / VT220 and linux -- we use n = 8.
        self.tabstops: set[int] = set(range(8, self.columns, 8))

        self.cursor: Cursor = Cursor(0, 0)
        self.cursor_position()

    def resize(self, lines: int | None = None, columns: int | None = None) -> None:
        """Resize the screen to the given size.

        If the requested screen size has more lines than the existing
        screen, lines will be added at the bottom. If the requested
        size has less lines than the existing screen lines will be
        clipped at the top of the screen. Similarly, if the existing
        screen has less columns than the requested screen, columns will
        be added at the right, and if it has more -- columns will be
        clipped at the right.

        :param int lines: number of lines in the new screen.
        :param int columns: number of columns in the new screen.

        .. versionchanged:: 0.7.0

           If the requested screen size is identical to the current screen
           size, the method does nothing.
        """
        # (port: `lines or self.lines` keeps the Optional type in inference;
        # explicit None guards narrow byte-exactly.)
        if lines is None:
            lines = self.lines
        if columns is None:
            columns = self.columns

        if lines == self.lines and columns == self.columns:
            return  # No changes.

        for _di in range(lines):
            self.dirty.add(_di)

        if lines < self.lines:
            self.save_cursor()
            self.cursor_position(0, 0)
            self.delete_lines(self.lines - lines)  # Drop from the top.
            self.restore_cursor()

        if columns < self.columns:
            for line in self.buffer.rows.values():
                for x in range(columns, self.columns):
                    line.pop(x, line.default)

        self.lines, self.columns = lines, columns
        self.set_margins()

    def set_margins(self, top: int | None = None, bottom: int | None = None) -> None:
        """Select top and bottom margins for the scrolling region.

        :param int top: the smallest line number that is scrolled.
        :param int bottom: the biggest line number that is scrolled.
        """
        # XXX 0 corresponds to the CSI with no parameters.
        if (top is None or top == 0) and bottom is None:
            self.margins = None
            return

        margins = self.margins or Margins(0, self.lines - 1)

        # Arguments are 1-based, while :attr:`margins` are zero
        # based -- so we have to decrement them by one. We also
        # make sure that both of them is bounded by [0, lines - 1].
        # (port: narrowing only applies inside positive `is not None`
        # branches - the else of `is None` keeps the Optional type, so the
        # branches are swapped, byte-exact.)
        # (port: narrowing breaks when the narrowed name is reassigned in
        # its own branch - fresh typed locals, byte-exact.)
        if top is not None:
            top_n: int = max(0, min(top - 1, self.lines - 1))
        else:
            top_n = margins.top
        if bottom is not None:
            bottom_n: int = max(0, min(bottom - 1, self.lines - 1))
        else:
            bottom_n = margins.bottom

        # Even though VT102 and VT220 require DECSTBM to ignore
        # regions of width less than 2, some programs (like aptitude
        # for example) rely on it. Practicality beats purity.
        if bottom_n - top_n >= 1:
            self.margins = Margins(top_n, bottom_n)

            # The cursor moves to the home position when the top and
            # bottom margins of the scrolling region (DECSTBM) changes.
            self.cursor_position()

    def set_mode(self, modes: list[int], private: bool) -> None:
        """Set (enable) a given list of modes.

        :param list modes: modes to set, where each mode is a constant
                           from :mod:`pyte.modes`.
        """
        mode_list = list(modes)
        # Private mode codes are shifted, to be distinguished from non
        # private ones.
        if private:
            mode_list = [mode << 5 for mode in modes]
            if DECSCNM in mode_list:
                for _di in range(self.lines):
                    self.dirty.add(_di)

        mode_set2 = self.mode
        for _mo in mode_list:
            mode_set2.add(_mo)

        # When DECOLM mode is set, the screen is erased and the cursor
        # moves to the home position.
        if DECCOLM in mode_list:
            self.saved_columns = self.columns
            self.resize(columns=132)
            self.erase_in_display(2, False)
            self.cursor_position()

        # According to VT520 manual, DECOM should also home the cursor.
        if DECOM in mode_list:
            self.cursor_position()

        # Mark all displayed characters as reverse.
        if DECSCNM in mode_list:
            for line in self.buffer.rows.values():
                line.default = self.default_char
                for x in line.cells:
                    line[x] = Char(
                        line[x].data,
                        line[x].fg,
                        line[x].bg,
                        line[x].bold,
                        line[x].italics,
                        line[x].underscore,
                        line[x].strikethrough,
                        1,
                        line[x].blink,
                    )

            self.select_graphic_rendition([7], False)  # +reverse.

        # Make the cursor visible.
        if DECTCEM in mode_list:
            self.cursor.hidden = False

    def reset_mode(self, modes: list[int], private: bool) -> None:
        """Reset (disable) a given list of modes.

        :param list modes: modes to reset -- hopefully, each mode is a
                           constant from :mod:`pyte.modes`.
        """
        mode_list = list(modes)
        # Private mode codes are shifted, to be distinguished from non
        # private ones.
        if private:
            mode_list = [mode << 5 for mode in modes]
            if DECSCNM in mode_list:
                for _di in range(self.lines):
                    self.dirty.add(_di)

        # (port: set methods only lower through plain name receivers - the
        # local alias shares identity, probe-verified.)
        mode_set = self.mode
        for _mo in mode_list:
            if _mo in mode_set:
                mode_set.remove(_mo)

        # Lines below follow the logic in :meth:`set_mode`.
        if DECCOLM in mode_list:
            if self.columns == 132 and self.saved_columns is not None:
                self.resize(columns=self.saved_columns)
                self.saved_columns = None
            self.erase_in_display(2, False)
            self.cursor_position()

        if DECOM in mode_list:
            self.cursor_position()

        if DECSCNM in mode_list:
            for line in self.buffer.rows.values():
                line.default = self.default_char
                for x in line.cells:
                    line[x] = Char(
                        line[x].data,
                        line[x].fg,
                        line[x].bg,
                        line[x].bold,
                        line[x].italics,
                        line[x].underscore,
                        line[x].strikethrough,
                        0,
                        line[x].blink,
                    )

            self.select_graphic_rendition([27], False)  # -reverse.

        # Hide the cursor.
        if DECTCEM in mode_list:
            self.cursor.hidden = True

    def define_charset(self, code: str, mode: str) -> None:
        """Define ``G0`` or ``G1`` charset.

        :param str code: character set code, should be a character
                         from ``"B0UK"``, otherwise ignored.
        :param str mode: if ``"("`` ``G0`` charset is defined, if
                         ``")"`` -- we operate on ``G1``.

        .. warning:: User-defined charsets are currently not supported.
        """
        if code in MAPS:
            if mode == "(":
                self.g0_charset = MAPS[code]
            elif mode == ")":
                self.g1_charset = MAPS[code]

    def shift_in(self) -> None:
        """Select ``G0`` character set."""
        self.charset = 0

    def shift_out(self) -> None:
        """Select ``G1`` character set."""
        self.charset = 1

    def draw(self, data: str) -> None:
        """Display decoded characters at the current cursor position and
        advances the cursor if :data:`~pyte.modes.DECAWM` is set.

        :param str data: text to display.

        .. versionchanged:: 0.5.0

           Character width is taken into account. Specifically, zero-width
           and unprintable characters do not affect screen state. Full-width
           characters are rendered into two consecutive character containers.
        """
        # (port: str.translate is not lowered - the explicit loop is exact:
        # PyUnicode_Translate keeps the char when the table lookup raises
        # IndexError, and the tables are 256 chars.)
        table = self.g1_charset if self.charset else self.g0_charset
        translated = ""
        for _ch in data:
            if ord(_ch) < 256:
                translated += table[ord(_ch)]
            else:
                translated += _ch
        data = translated

        for char in data:
            char_width = wcwidth(char)

            # If this was the last column in a line and auto wrap mode is
            # enabled, move the cursor to the beginning of the next line,
            # otherwise replace characters already displayed with newly
            # entered.
            if self.cursor.x == self.columns:
                if DECAWM in self.mode:
                    self.dirty.add(self.cursor.y)
                    self.carriage_return()
                    self.linefeed()
                elif char_width > 0:
                    self.cursor.x -= char_width

            # If Insert mode is set, new characters move old characters to
            # the right, otherwise terminal is in Replace mode and new
            # characters replace old characters at cursor position.
            if IRM in self.mode and char_width > 0:
                self.insert_characters(char_width)

            line = self.buffer[self.cursor.y]
            if char_width == 1:
                line[self.cursor.x] = Char(
                    char,
                    self.cursor.attrs.fg,
                    self.cursor.attrs.bg,
                    self.cursor.attrs.bold,
                    self.cursor.attrs.italics,
                    self.cursor.attrs.underscore,
                    self.cursor.attrs.strikethrough,
                    self.cursor.attrs.reverse,
                    self.cursor.attrs.blink,
                )
            elif char_width == 2:
                # A two-cell character has a stub slot after it.
                line[self.cursor.x] = Char(
                    char,
                    self.cursor.attrs.fg,
                    self.cursor.attrs.bg,
                    self.cursor.attrs.bold,
                    self.cursor.attrs.italics,
                    self.cursor.attrs.underscore,
                    self.cursor.attrs.strikethrough,
                    self.cursor.attrs.reverse,
                    self.cursor.attrs.blink,
                )
                if self.cursor.x + 1 < self.columns:
                    line[self.cursor.x + 1] = Char(
                        "",
                        self.cursor.attrs.fg,
                        self.cursor.attrs.bg,
                        self.cursor.attrs.bold,
                        self.cursor.attrs.italics,
                        self.cursor.attrs.underscore,
                        self.cursor.attrs.strikethrough,
                        self.cursor.attrs.reverse,
                        self.cursor.attrs.blink,
                    )
            elif char_width == 0 and unicodedata.combining(char):
                # A zero-cell character is combined with the previous
                # character either on this or preceding line.
                if self.cursor.x:
                    last = line[self.cursor.x - 1]
                    normalized = unicodedata.normalize("NFC", last.data + char)
                    line[self.cursor.x - 1] = Char(
                        normalized,
                        last.fg,
                        last.bg,
                        last.bold,
                        last.italics,
                        last.underscore,
                        last.strikethrough,
                        last.reverse,
                        last.blink,
                    )
                elif self.cursor.y:
                    last = self.buffer[self.cursor.y - 1][self.columns - 1]
                    normalized = unicodedata.normalize("NFC", last.data + char)
                    self.buffer[self.cursor.y - 1][self.columns - 1] = Char(
                        normalized,
                        last.fg,
                        last.bg,
                        last.bold,
                        last.italics,
                        last.underscore,
                        last.strikethrough,
                        last.reverse,
                        last.blink,
                    )
            else:
                break  # Unprintable character or doesn't advance the cursor.

            # .. note:: We can't use :meth:`cursor_forward()`, because that
            #           way, we'll never know when to linefeed.
            if char_width > 0:
                self.cursor.x = min(self.cursor.x + char_width, self.columns)

        self.dirty.add(self.cursor.y)

    def set_title(self, param: str) -> None:
        """Set terminal title.

        .. note:: This is an XTerm extension supported by the Linux terminal.
        """
        self.title = param

    def set_icon_name(self, param: str) -> None:
        """Set icon name.

        .. note:: This is an XTerm extension supported by the Linux terminal.
        """
        self.icon_name = param

    def carriage_return(self) -> None:
        """Move the cursor to the beginning of the current line."""
        self.cursor.x = 0

    def index(self) -> None:
        """Move the cursor down one line in the same column. If the
        cursor is at the last line, create a new line at the bottom.
        """
        top, bottom = self.margins or Margins(0, self.lines - 1)
        if self.cursor.y == bottom:
            # TODO: mark only the lines within margins?
            for _di in range(self.lines):
                self.dirty.add(_di)
            for y in range(top, bottom):
                self.buffer[y] = self.buffer[y + 1]
            # (port: the shift loop's reads auto-create rows[bottom] through
            # BufferDict.__getitem__, so the row always exists here and the
            # membership-guarded single-arg pop is byte-exact.)
            if bottom in self.buffer.rows:
                self.buffer.rows.pop(bottom)
        else:
            self.cursor_down()

    def reverse_index(self) -> None:
        """Move the cursor up one line in the same column. If the cursor
        is at the first line, create a new line at the top.
        """
        top, bottom = self.margins or Margins(0, self.lines - 1)
        if self.cursor.y == top:
            # TODO: mark only the lines within margins?
            for _di in range(self.lines):
                self.dirty.add(_di)
            for y in range(bottom, top, -1):
                self.buffer[y] = self.buffer[y - 1]
            # (port: same shape as index() - rows[top] exists post-loop.)
            if top in self.buffer.rows:
                self.buffer.rows.pop(top)
        else:
            self.cursor_up()

    def linefeed(self) -> None:
        """Perform an index and, if :data:`~pyte.modes.LNM` is set, a
        carriage return.
        """
        self.index()

        if LNM in self.mode:
            self.carriage_return()

    def tab(self) -> None:
        """Move to the next tab space, or the end of the screen if there
        aren't anymore left.
        """
        for stop in sorted(self.tabstops):
            if self.cursor.x < stop:
                column = stop
                break
        else:
            column = self.columns - 1

        self.cursor.x = column

    def backspace(self) -> None:
        """Move cursor to the left one or keep it in its position if
        it's at the beginning of the line already.
        """
        self.cursor_back()

    def save_cursor(self) -> None:
        """Push the current cursor position onto the stack."""
        # (port: copy.copy is not lowered - explicit field-wise copy,
        # byte-exact for the flat Cursor record.)
        cur = self.cursor
        cursor_copy = Cursor(cur.x, cur.y, cur.attrs)
        cursor_copy.hidden = cur.hidden
        self.savepoints.append(
            Savepoint(
                cursor_copy,
                self.g0_charset,
                self.g1_charset,
                self.charset,
                1 if DECOM in self.mode else 0,
                1 if DECAWM in self.mode else 0,
            )
        )

    def restore_cursor(self) -> None:
        """Set the current cursor position to whatever cursor is on top
        of the stack.
        """
        if self.savepoints:
            # (port: list.pop only lowers for scalar elements - read-then-
            # reslice, exact for the internal stack discipline.)
            savepoint = self.savepoints[len(self.savepoints) - 1]
            self.savepoints = self.savepoints[: len(self.savepoints) - 1]

            self.g0_charset = savepoint.g0_charset
            self.g1_charset = savepoint.g1_charset
            self.charset = savepoint.charset

            if savepoint.origin:
                self.set_mode([DECOM], False)
            if savepoint.wrap:
                self.set_mode([DECAWM], False)

            self.cursor = savepoint.cursor
            self.ensure_hbounds()
            self.ensure_vbounds(use_margins=True)
        else:
            # If nothing was saved, the cursor moves to home position;
            # origin mode is reset. :todo: DECAWM?
            self.reset_mode([DECOM], False)
            self.cursor_position()

    def insert_lines(self, count: int | None = None) -> None:
        """Insert the indicated # of lines at line with cursor. Lines
        displayed **at** and below the cursor move down. Lines moved
        past the bottom margin are lost.

        :param count: number of lines to insert.
        """
        count_n = 1
        # (port: upstream's `count or 1` treats 0 as the default too -
        # falsy, not just None.)
        if count is not None and count != 0:
            count_n = count
        top, bottom = self.margins or Margins(0, self.lines - 1)

        # If cursor is outside scrolling margins it -- do nothin'.
        if top <= self.cursor.y <= bottom:
            for _di in range(self.cursor.y, self.lines):
                self.dirty.add(_di)
            for y in range(bottom, self.cursor.y - 1, -1):
                if y + count_n <= bottom and y in self.buffer.rows:
                    self.buffer[y + count_n] = self.buffer[y]
                # (port: pop-with-default mistypes the fallback; the
                # deletion is membership-guarded instead, byte-exact.)
                if y in self.buffer.rows:
                    self.buffer.rows.pop(y)

            self.carriage_return()

    def delete_lines(self, count: int | None = None) -> None:
        """Delete the indicated # of lines, starting at line with
        cursor. As lines are deleted, lines displayed below cursor
        move up. Lines added to bottom of screen have spaces with same
        character attributes as last line moved up.

        :param int count: number of lines to delete.
        """
        count_n = 1
        # (port: upstream's `count or 1` treats 0 as the default too -
        # falsy, not just None.)
        if count is not None and count != 0:
            count_n = count
        top, bottom = self.margins or Margins(0, self.lines - 1)

        # If cursor is outside scrolling margins -- do nothin'.
        if top <= self.cursor.y <= bottom:
            for _di in range(self.cursor.y, self.lines):
                self.dirty.add(_di)
            for y in range(self.cursor.y, bottom + 1):
                if y + count_n <= bottom:
                    if y + count_n in self.buffer.rows:
                        self.buffer[y] = self.buffer.rows.pop(y + count_n)
                else:
                    if y in self.buffer.rows:
                        self.buffer.rows.pop(y)

            self.carriage_return()

    def insert_characters(self, count: int | None = None) -> None:
        """Insert the indicated # of blank characters at the cursor
        position. The cursor does not move and remains at the beginning
        of the inserted blank characters. Data on the line is shifted
        forward.

        :param int count: number of characters to insert.
        """
        self.dirty.add(self.cursor.y)

        count_n = 1
        # (port: upstream's `count or 1` treats 0 as the default too -
        # falsy, not just None.)
        if count is not None and count != 0:
            count_n = count
        line = self.buffer[self.cursor.y]
        for x in range(self.columns, self.cursor.x - 1, -1):
            if x + count_n <= self.columns:
                line[x + count_n] = line[x]
            # (port: None mistypes the Char fallback; deletion is
            # membership-guarded, byte-exact since pop only fires present.)
            if x in line.cells:
                line.pop(x, self.default_char)

    def delete_characters(self, count: int | None = None) -> None:
        """Delete the indicated # of characters, starting with the
        character at cursor position. When a character is deleted, all
        characters to the right of cursor move left. Character attributes
        move with the characters.

        :param int count: number of characters to delete.
        """
        self.dirty.add(self.cursor.y)
        count_n = 1
        # (port: upstream's `count or 1` treats 0 as the default too -
        # falsy, not just None.)
        if count is not None and count != 0:
            count_n = count

        line = self.buffer[self.cursor.y]
        for x in range(self.cursor.x, self.columns):
            if x + count_n <= self.columns:
                line[x] = line.pop(x + count_n, self.default_char)
            else:
                # (port: None mistypes the Char fallback; deletion is
                # membership-guarded, byte-exact since pop only fires present.)
                if x in line.cells:
                    line.pop(x, self.default_char)

    def erase_characters(self, count: int | None = None) -> None:
        """Erase the indicated # of characters, starting with the
        character at cursor position. Character attributes are set
        cursor attributes. The cursor remains in the same position.

        :param int count: number of characters to erase.

        .. note::

           Using cursor attributes for character attributes may seem
           illogical, but if recall that a terminal emulator emulates
           a type writer, it starts to make sense. The only way a type
           writer could erase a character is by typing over it.
        """
        self.dirty.add(self.cursor.y)
        count_n = 1
        # (port: upstream's `count or 1` treats 0 as the default too -
        # falsy, not just None.)
        if count is not None and count != 0:
            count_n = count

        line = self.buffer[self.cursor.y]
        for x in range(self.cursor.x, min(self.cursor.x + count_n, self.columns)):
            line[x] = self.cursor.attrs

    def erase_in_line(self, how: int = 0, private: bool = False) -> None:
        """Erase a line in a specific way.

        Character attributes are set to cursor attributes.

        :param int how: defines the way the line should be erased in:

            * ``0`` -- Erases from cursor to end of line, including cursor
              position.
            * ``1`` -- Erases from beginning of line to cursor,
              including cursor position.
            * ``2`` -- Erases complete line.
        :param bool private: when ``True`` only characters marked as
                             erasable are affected **not implemented**.
        """
        self.dirty.add(self.cursor.y)
        if how == 0:
            interval = range(self.cursor.x, self.columns)
        elif how == 1:
            interval = range(self.cursor.x + 1)
        elif how == 2:
            interval = range(self.columns)

        line = self.buffer[self.cursor.y]
        for x in interval:
            line[x] = self.cursor.attrs

    def erase_in_display(self, how: int, private: bool) -> None:
        """Erases display in a specific way.

        Character attributes are set to cursor attributes.

        :param int how: defines the way the line should be erased in:

            * ``0`` -- Erases from cursor to end of screen, including
              cursor position.
            * ``1`` -- Erases from beginning of screen to cursor,
              including cursor position.
            * ``2`` and ``3`` -- Erases complete display. All lines
              are erased and changed to single-width. Cursor does not
              move.
        :param bool private: when ``True`` only characters marked as
                             erasable are affected **not implemented**.

        .. versionchanged:: 0.8.1

           The method accepts any number of positional arguments as some
           ``clear`` implementations include a ``;`` after the first
           parameter causing the stream to assume a ``0`` second parameter.
        """
        if how == 0:
            interval = range(self.cursor.y + 1, self.lines)
        elif how == 1:
            interval = range(self.cursor.y)
        elif how == 2 or how == 3:
            interval = range(self.lines)

        for _iv in interval:
            self.dirty.add(_iv)
        for y in interval:
            line = self.buffer[y]
            for x in line.cells:
                line[x] = self.cursor.attrs

        if how == 0 or how == 1:
            self.erase_in_line(how)

    def set_tab_stop(self) -> None:
        """Set a horizontal tab stop at cursor position."""
        self.tabstops.add(self.cursor.x)

    def clear_tab_stop(self, how: int, private: bool) -> None:
        """Clear a horizontal tab stop.

        :param int how: defines a way the tab stop should be cleared:

            * ``0`` or nothing -- Clears a horizontal tab stop at cursor
              position.
            * ``3`` -- Clears all horizontal tab stops.
        """
        if how == 0:
            # Clears a horizontal tab stop at cursor position, if it's
            # present, or silently fails if otherwise.
            # (port: set methods need a plain-name receiver - the local
            # alias shares identity, mutation is visible either way.)
            tabstops_alias = self.tabstops
            tabstops_alias.discard(self.cursor.x)
        elif how == 3:
            self.tabstops = set()  # Clears all horizontal tab stops.

    def ensure_hbounds(self) -> None:
        """Ensure the cursor is within horizontal screen bounds."""
        self.cursor.x = min(max(0, self.cursor.x), self.columns - 1)

    def ensure_vbounds(self, use_margins: bool | None = None) -> None:
        """Ensure the cursor is within vertical screen bounds.

        :param bool use_margins: when ``True`` or when
                                 :data:`~pyte.modes.DECOM` is set,
                                 cursor is bounded by top and and bottom
                                 margins, instead of ``[0; lines - 1]``.
        """
        if (use_margins or DECOM in self.mode) and self.margins is not None:
            top, bottom = self.margins
        else:
            top, bottom = 0, self.lines - 1

        self.cursor.y = min(max(top, self.cursor.y), bottom)

    def cursor_up(self, count: int | None = None) -> None:
        """Move cursor up the indicated # of lines in same column.
        Cursor stops at top margin.

        :param int count: number of lines to skip.
        """
        top, _bottom = self.margins or Margins(0, self.lines - 1)
        count_n = 1
        if count is not None and count != 0:
            count_n = count
        self.cursor.y = max(self.cursor.y - count_n, top)

    def cursor_up1(self, count: int | None = None) -> None:
        """Move cursor up the indicated # of lines to column 1. Cursor
        stops at bottom margin.

        :param int count: number of lines to skip.
        """
        self.cursor_up(count)
        self.carriage_return()

    def cursor_down(self, count: int | None = None) -> None:
        """Move cursor down the indicated # of lines in same column.
        Cursor stops at bottom margin.

        :param int count: number of lines to skip.
        """
        _top, bottom = self.margins or Margins(0, self.lines - 1)
        count_n = 1
        if count is not None and count != 0:
            count_n = count
        self.cursor.y = min(self.cursor.y + count_n, bottom)

    def cursor_down1(self, count: int | None = None) -> None:
        """Move cursor down the indicated # of lines to column 1.
        Cursor stops at bottom margin.

        :param int count: number of lines to skip.
        """
        self.cursor_down(count)
        self.carriage_return()

    def cursor_back(self, count: int | None = None) -> None:
        """Move cursor left the indicated # of columns. Cursor stops
        at left margin.

        :param int count: number of columns to skip.
        """
        # Handle the case when we've just drawn in the last column
        # and would wrap the line on the next :meth:`draw()` call.
        if self.cursor.x == self.columns:
            self.cursor.x -= 1

        count_n = 1
        if count is not None and count != 0:
            count_n = count
        self.cursor.x -= count_n
        self.ensure_hbounds()

    def cursor_forward(self, count: int | None = None) -> None:
        """Move cursor right the indicated # of columns. Cursor stops
        at right margin.

        :param int count: number of columns to skip.
        """
        count_n = 1
        if count is not None and count != 0:
            count_n = count
        self.cursor.x += count_n
        self.ensure_hbounds()

    def cursor_position(self, line: int | None = None, column: int | None = None) -> None:
        """Set the cursor to a specific `line` and `column`.

        Cursor is allowed to move out of the scrolling region only when
        :data:`~pyte.modes.DECOM` is reset, otherwise -- the position
        doesn't change.

        :param int line: line number to move the cursor to.
        :param int column: column number to move the cursor to.
        """
        column_n = 1
        if column is not None and column != 0:
            column_n = column
        column_v = (column_n) - 1
        line_n = 1
        if line is not None and line != 0:
            line_n = line
        line_v = (line_n) - 1

        # If origin mode (DECOM) is set, line number are relative to
        # the top scrolling margin.
        if self.margins is not None and DECOM in self.mode:
            line_v += self.margins.top

            # Cursor is not allowed to move out of the scrolling region.
            if not self.margins.top <= line_v <= self.margins.bottom:
                return

        self.cursor.x = column_v
        self.cursor.y = line_v
        self.ensure_hbounds()
        self.ensure_vbounds()

    def cursor_to_column(self, column: int | None = None) -> None:
        """Move cursor to a specific column in the current line.

        :param int column: column number to move the cursor to.
        """
        column_n = 1
        if column is not None and column != 0:
            column_n = column
        self.cursor.x = column_n - 1
        self.ensure_hbounds()

    def cursor_to_line(self, line: int | None = None) -> None:
        """Move cursor to a specific line in the current column.

        :param int line: line number to move the cursor to.
        """
        line_n = 1
        if line is not None and line != 0:
            line_n = line
        self.cursor.y = line_n - 1

        # If origin mode (DECOM) is set, line number are relative to
        # the top scrolling margin.
        if DECOM in self.mode:
            assert self.margins is not None
            self.cursor.y += self.margins.top

            # FIXME: should we also restrict the cursor to the scrolling
            # region?

        self.ensure_vbounds()

    def bell(self, *args: Any) -> None:
        """Bell stub -- the actual implementation should probably be
        provided by the end-user.
        """

    def before_event(self, event: str) -> None:
        """(pyscriptc port: base no-op hook - the dispatch-site protocol
        replacing upstream's __getattribute__ interception.)"""

    def after_event(self, event: str) -> None:
        """(pyscriptc port: base no-op hook, see before_event.)"""

    def alignment_display(self) -> None:
        """Fills screen with uppercase E's for screen focus and alignment."""
        for _di in range(self.lines):
            self.dirty.add(_di)
        for y in range(self.lines):
            for x in range(self.columns):
                self.buffer[y][x] = Char(
                    "E",
                    self.buffer[y][x].fg,
                    self.buffer[y][x].bg,
                    self.buffer[y][x].bold,
                    self.buffer[y][x].italics,
                    self.buffer[y][x].underscore,
                    self.buffer[y][x].strikethrough,
                    self.buffer[y][x].reverse,
                    self.buffer[y][x].blink,
                )

    def select_graphic_rendition(self, attrs: list[int], private: bool) -> None:
        """Set display attributes.

        :param list attrs: a list of display attributes to set.
        """
        # Fast path for resetting all attributes.
        if not attrs or attrs == [0]:
            self.cursor.attrs = self.default_char
            return

        attrs_list = list(reversed(attrs))

        # (pyscriptc port: the heterogeneous replace-dict + _replace(**kwargs)
        # neither lowers nor types - the accumulation moves to typed locals,
        # the construction spells every field. Semantics identical: fields the
        # stream never mentions keep the cursor's current values; attr 0
        # resets every field to the default char's, including data.)
        cur: Char = self.cursor.attrs
        data: str = cur.data
        fg: str = cur.fg
        bg: str = cur.bg
        bold: int = cur.bold
        italics: int = cur.italics
        underscore: int = cur.underscore
        strikethrough: int = cur.strikethrough
        reverse: int = cur.reverse
        blink: int = cur.blink

        while attrs_list:
            attr = attrs_list.pop()
            if attr == 0:
                # Reset all attributes.
                data = " "
                fg = "default"
                bg = "default"
                bold = 0
                italics = 0
                underscore = 0
                strikethrough = 0
                reverse = 0
                blink = 0
            elif attr in FG_ANSI:
                fg = FG_ANSI[attr]
            elif attr in BG_ANSI:
                bg = BG_ANSI[attr]
            elif attr in TEXT:
                attr_str = TEXT[attr]
                flag: int = 1 if attr_str.startswith("+") else 0
                field: str = attr_str[1:]
                if field == "bold":
                    bold = flag
                elif field == "italics":
                    italics = flag
                elif field == "underscore":
                    underscore = flag
                elif field == "blink":
                    blink = flag
                elif field == "reverse":
                    reverse = flag
                elif field == "strikethrough":
                    strikethrough = flag
            elif attr in FG_AIXTERM:
                fg = FG_AIXTERM[attr]
            elif attr in BG_AIXTERM:
                bg = BG_AIXTERM[attr]
            # (port: tuple membership does not lower - the pair spells out.)
            elif attr == FG_256 or attr == BG_256:
                is_fg: int = 1 if attr == FG_256 else 0
                try:
                    n = attrs_list.pop()
                    if n == 5:  # 256.
                        m = attrs_list.pop()
                        if is_fg:
                            fg = FG_BG_256[m]
                        else:
                            bg = FG_BG_256[m]
                    elif n == 2:  # 24bit.
                        # This is somewhat non-standard but is nonetheless
                        # supported in quite a few terminals. See discussion
                        # here https://gist.github.com/XVilka/8346728.
                        # (port: upstream pops THREE channel values for
                        # 24-bit color - the migration dropped one, an
                        # oracle-visible bug the extended-SGR case missed
                        # because it only exercises the 256-color path.
                        # Hex spelled manually - format-spec lowering is
                        # not guaranteed.)
                        r8 = attrs_list.pop()
                        g8 = attrs_list.pop()
                        b8 = attrs_list.pop()
                        hexcolor: str = _hex2(r8) + _hex2(g8) + _hex2(b8)
                        if is_fg:
                            fg = hexcolor
                        else:
                            bg = hexcolor
                except IndexError:
                    pass

        self.cursor.attrs = Char(data, fg, bg, bold, italics, underscore, strikethrough, reverse, blink)

    def report_device_attributes(self, mode: int = 0, private: bool = False) -> None:
        """Report terminal identity.

        .. versionadded:: 0.5.0

        .. versionchanged:: 0.7.0

           If ``private`` keyword argument is set, the method does nothing.
           This behaviour is consistent with VT220 manual.
        """
        # We only implement "primary" DA which is the only DA request
        # VT102 understood, see ``VT102ID`` in ``linux/drivers/tty/vt.c``.
        if mode == 0 and not private:
            self.write_process_input(CSI + "?6c")

    def report_device_status(self, mode: int, private: bool) -> None:
        """Report terminal status or cursor position.

        :param int mode: if 5 -- terminal status, 6 -- cursor position,
                         otherwise a noop.

        .. versionadded:: 0.5.0
        """
        if mode == 5:  # Request for terminal status.
            self.write_process_input(CSI + "0n")
        elif mode == 6:  # Request for cursor position.
            x = self.cursor.x + 1
            y = self.cursor.y + 1

            # "Origin mode (DECOM) selects line numbering."
            if DECOM in self.mode:
                assert self.margins is not None
                y -= self.margins.top
            self.write_process_input(CSI + f"{y};{x}R")

    def write_process_input(self, data: str) -> None:
        """Write data to the process running inside the terminal.

        By default is a noop.

        :param str data: text to write to the process ``stdin``.

        .. versionadded:: 0.5.0
        """

    def debug(self, raw: str) -> None:
        """Endpoint for unrecognized escape sequences.

        By default is a noop.
        """


def cursor_report(screen: Screen) -> str:
    """The cursor position read INSIDE the package - entry modules reading
    screen.cursor.x directly hit the cross-module field-export priming gap
    (pyscriptc#1897 shape); consumers use this helper or a compiled method."""
    return "cursor: " + str(screen.cursor.y) + " " + str(screen.cursor.x)


def cursor_xy(screen: Screen) -> str:
    """Cursor position as 'y:x', read inside the package - pyscriptc#1926
    keeps nested field reads from priming in consumer modules."""
    return str(screen.cursor.y) + ":" + str(screen.cursor.x)


def _hex2(v: int) -> str:
    digits = "0123456789abcdef"
    hi = (v >> 4) & 15
    lo = v & 15
    return digits[hi] + digits[lo]
