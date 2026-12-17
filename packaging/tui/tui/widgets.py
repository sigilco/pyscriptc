"""tui.widgets - the immediate-mode widget surface (issue #1865 slice 4).

Every widget is a pure function writing its piece of a frame into the
screen model: no state objects inside the library, no callbacks, no
subclassing. The application owns widget state in its own dataclasses and
owns its loop; the library owns the drawing. Interaction helpers are pure
functions of (state values, keycode) answering new state values, so the
same edit/navigation logic runs in every application shape.

Colors and attributes are the screen model's: -1 default fg/bg, 0-7
standard, 8-15 bright; ATTR_BOLD/ATTR_INVERSE and friends from tui.screen.
"""

from tui.screen import ATTR_INVERSE, Screen, char_width

# the single-line box-drawing glyphs, unicode border set.
_H = "─"
_V = "│"
_TL = "┌"
_TR = "┐"
_BL = "└"
_BR = "┘"


def clip(text: str, w: int) -> str:
    """The first w display columns of text, wide-glyph aware."""
    out: list[str] = []
    used = 0
    for ch in text:
        cw = char_width(ch)
        if used + cw > w:
            break
        out.append(ch)
        used += cw
    return "".join(out)


def draw_text(scr: Screen, x: int, y: int, w: int, text: str, fg: int, bg: int, attrs: int) -> None:
    """One clipped line of text inside a w-wide region."""
    scr.write_text(x, y, clip(text, w), fg, bg, attrs)


def draw_border(scr: Screen, x: int, y: int, w: int, h: int, title: str, fg: int, bg: int, attrs: int) -> None:
    """The chrome of a box: corners, edges, and an optional title embedded
    in the top edge. The interior is the caller's."""
    if w < 2 or h < 2:
        return
    scr.write_text(x, y, _TL + _H * (w - 2) + _TR, fg, bg, attrs)
    scr.write_text(x, y + h - 1, _BL + _H * (w - 2) + _BR, fg, bg, attrs)
    row = 1
    while row < h - 1:
        scr.write_text(x, y + row, _V, fg, bg, attrs)
        scr.write_text(x + w - 1, y + row, _V, fg, bg, attrs)
        row += 1
    if title:
        scr.write_text(x + 2, y, " " + clip(title, w - 6) + " ", fg, bg, attrs)


def draw_wrapped(scr: Screen, x: int, y: int, w: int, text: str, fg: int, bg: int, attrs: int) -> int:
    """Word-wrapped paragraph inside a w-wide region; answers the rows used."""
    rows = 0
    line = ""
    for word in text.split(" "):
        trial = word if line == "" else line + " " + word
        if len(clip(trial, w)) < len(trial) and line != "":
            scr.write_text(x, y + rows, clip(line, w), fg, bg, attrs)
            rows += 1
            line = word
        else:
            line = trial
    if line != "" or rows == 0:
        scr.write_text(x, y + rows, clip(line, w), fg, bg, attrs)
        rows += 1
    return rows


def progress_bar(scr: Screen, x: int, y: int, w: int, percent: int, fg: int, bg: int, attrs: int) -> None:
    """A percent-filled bar w cells wide: inverse cells for the filled part."""
    if w < 1:
        return
    if percent < 0:
        percent = 0
    if percent > 100:
        percent = 100
    filled = (w * percent) // 100
    i = 0
    while i < w:
        if i < filled:
            scr.write_text(x + i, y, " ", -1, -1, ATTR_INVERSE)
        else:
            scr.write_text(x + i, y, " ", fg, bg, attrs)
        i += 1


def select_list(
    scr: Screen,
    x: int,
    y: int,
    w: int,
    items: list[str],
    selected: int,
    fg: int,
    bg: int,
    attrs: int,
) -> None:
    """One row per item; the selected row renders inverse."""
    row = 0
    for item in items:
        if row == selected:
            line = clip(item, w)
            scr.write_text(x, y + row, line + " " * (w - len(clip(line, w))), fg, bg, ATTR_INVERSE)
        else:
            scr.write_text(x, y + row, clip(item, w), fg, bg, attrs)
        row += 1


def select_move(pos: int, count: int, key: int) -> int:
    """The new selection index after a navigation keycode: K_UP/K_DOWN move,
    everything else is a no-op. Clamped, no wraparound."""
    if key == 1000:
        pos -= 1
    elif key == 1001:
        pos += 1
    if pos < 0:
        return 0
    if pos >= count:
        return count - 1 if count > 0 else 0
    return pos


def text_input(
    scr: Screen,
    x: int,
    y: int,
    w: int,
    text: str,
    cursor: int,
    focused: bool,
    fg: int,
    bg: int,
    attrs: int,
) -> None:
    """A single-line input field: the text clipped to a window around the
    cursor, the cursor cell inverse when focused."""
    if w < 1:
        return
    start = 0
    if cursor >= w:
        start = cursor - w + 1
    visible = text[start:]
    col = 0
    while col < w:
        idx = start + col
        ch = " "
        if idx < len(text):
            ch = visible[col] if col < len(visible) else " "
        cell_attrs = attrs
        if focused and idx == cursor:
            cell_attrs = attrs | ATTR_INVERSE
        scr.write_text(x + col, y, ch, fg, bg, cell_attrs)
        col += 1


class InputState:
    """The state of one text input: the text and the cursor index. The app
    owns the instance; input_edit mutates it per keycode."""

    text: str
    cursor: int

    def __init__(self, text: str, cursor: int) -> None:
        self.text = text
        self.cursor = cursor


def input_edit(state: InputState, key: int) -> None:
    """Apply one keycode to the input state in place. Printable ascii
    inserts at the cursor; backspace (127 or 8) deletes before it;
    K_LEFT/K_RIGHT move; everything else is a no-op."""
    if key == 1003:
        if state.cursor > 0:
            state.cursor -= 1
        return
    if key == 1002:
        if state.cursor < len(state.text):
            state.cursor += 1
        return
    if key == 127 or key == 8:
        if state.cursor > 0:
            state.text = state.text[: state.cursor - 1] + state.text[state.cursor :]
            state.cursor -= 1
        return
    if 32 <= key < 127:
        ch = chr(key)
        state.text = state.text[: state.cursor] + ch + state.text[state.cursor :]
        state.cursor += 1


def draw_table(
    scr: Screen,
    x: int,
    y: int,
    widths: list[int],
    rows: list[list[str]],
    fg: int,
    bg: int,
    attrs: int,
) -> None:
    """Column-aligned rows: each cell clipped to its column width, one space
    of gutter. The first row renders bold as the header."""
    row = 0
    for cells in rows:
        cx = x
        col = 0
        for cell in cells:
            if col < len(widths):
                cw = widths[col]
            else:
                cw = 8
            cell_attrs = attrs
            if row == 0:
                cell_attrs = attrs | 1
            scr.write_text(cx, y + row, clip(cell, cw), fg, bg, cell_attrs)
            cx += cw + 1
            col += 1
        row += 1
