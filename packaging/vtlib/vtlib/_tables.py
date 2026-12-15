"""vtlib._tables - the parser and charset lookup tables as compile-time data.

Leaf module by design: it imports nothing, so the tables bind as module
constants visible to every reader. Consumers import the names they need;
the dicts are read-only lookups in every consumer.

The keys are the control bytes, escape finals and CSI finals of the
public references - ECMA-48 sections 5 and 8, the DEC VT100/VT220
programmer manuals, and the xterm control sequences document. The event
names are the standard's own function names (ECMA-48 names erase-in-
display ED, select-graphic-rendition SGR, and so on), snake-cased. The
_DECSG rows are the DEC special-graphics set of the VT220 programmer
reference manual, chapter 2 table 2-4: each byte of the uppercase-half
range maps to the Unicode glyph of the documented symbol.
"""

_BASIC = {
    "\x07": "bell",
    "\x08": "backspace",
    "\x09": "tab",
    "\n": "linefeed",
    "\x0b": "linefeed",
    "\x0c": "linefeed",
    "\r": "carriage_return",
    "\x0e": "shift_out",
    "\x0f": "shift_in",
}


_ESCAPE = {
    "c": "reset",
    "D": "index",
    "E": "linefeed",
    "M": "reverse_index",
    "H": "set_tab_stop",
    "7": "save_cursor",
    "8": "restore_cursor",
}


_SHARP = {
    "8": "alignment_display",
}


_CSI = {
    "@": "insert_characters",
    "A": "cursor_up",
    "B": "cursor_down",
    "C": "cursor_forward",
    "D": "cursor_back",
    "E": "cursor_down1",
    "F": "cursor_up1",
    "G": "cursor_to_column",
    "H": "cursor_position",
    "J": "erase_in_display",
    "K": "erase_in_line",
    "L": "insert_lines",
    "M": "delete_lines",
    "P": "delete_characters",
    "X": "erase_characters",
    "a": "cursor_forward",
    "c": "report_device_attributes",
    "d": "cursor_to_line",
    "e": "cursor_down",
    "f": "cursor_position",
    "g": "clear_tab_stop",
    "h": "set_mode",
    "l": "reset_mode",
    "m": "select_graphic_rendition",
    "n": "report_device_status",
    "r": "set_margins",
    "'": "cursor_to_column",
}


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
