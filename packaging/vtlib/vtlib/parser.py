"""vtlib.parser - the explicit state-machine terminal input parser.

Compile-native by design: the classic emulators implement the input
FSM as a coroutine-style generator driven by ``.send(char)`` (which
does not lower - sigilco/pyscriptc#1925), so vtlib uses a pull-based
explicit state machine. ``feed(data)`` loops over the input
internally and steps the machine char by char; all state lives in
annotated instance fields.

Semantics follow the public references - ECMA-48, the DEC VT100/VT220
manuals, and the xterm control sequences document:

- CSI parameters are unsigned decimals, most-significant first,
  clamped to 9999, absent means 0
- CAN/SUB during a sequence aborts it and draws the character
- OSC terminators are ST (both C0/C1 forms) and BEL
- SI/SO are ignored in UTF-8 mode
- charset designation only applies when not in UTF-8 mode
"""

from .control import BEL, CSI_C1, ESC, OSC_C1, SP
from .terminal import Terminal

# The dispatch tables live in the module they serve: with the
# closed-literal exemption (issue #1939) a module's own literal tables
# stay visible to its function bodies, so the leaf-module workaround is
# retired. Instance copies materialize per parser (see __init__); these
# module rows are the sources.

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
    "E": "nel",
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

# Parser states. The machine is always in exactly one.
STATE_GROUND: int = 0
STATE_ESC: int = 1  # saw ESC, deciding the sequence kind
STATE_CSI: int = 2  # accumulating CSI params until the final byte
STATE_OSC: int = 3  # accumulating an OSC string until a terminator
STATE_SHARP: int = 4  # ESC # <one more char>
STATE_CHARSET_PCT: int = 5  # ESC % <one more char>
STATE_CHARSET_DESIGNATE: int = 6  # ESC ( or ) <one more char>
STATE_CSI_DOLLAR: int = 7  # CSI ... $ - swallow one more, abort


ALLOWED_IN_CSI: str = "\x07\x08\x09\x0a\x0b\x0c\x0d"  # BEL BS HT LF VT FF CR - control.py values inlined, see #1939
NUL_OR_DEL: str = "\x00\x7f"  # NUL DEL - control.py values inlined, see #1939
CAN_OR_SUB: str = "\x18\x1a"  # CAN SUB - control.py values inlined, see #1939


class Parser:
    """The explicit terminal input state machine.

    One parser instance pairs with one listener (the screen). Input
    arrives through ``feed``; events dispatch to the listener through
    direct method calls - no computed attribute lookup, no generator
    protocol, both of which are compile-hostile shapes.
    """

    listener: Terminal
    state: int
    csi_params: list[int]
    csi_current: str
    csi_private: bool
    osc_param: str
    osc_code: str
    osc_escaped: bool
    use_utf8: bool
    _charset_mode: str
    _t_basic: dict[str, str]
    _t_csi: dict[str, str]
    _t_escape: dict[str, str]
    _t_sharp: dict[str, str]

    def __init__(self, screen: Terminal) -> None:
        self.listener = screen
        self.state = STATE_GROUND
        self.csi_params = []
        self.csi_current = ""
        self.csi_private = False
        self.osc_param = ""
        self.osc_code = ""
        self.osc_escaped = False
        self.use_utf8 = True
        self._charset_mode = "("
        # Instance copies of the dispatch tables. A module-constant
        # container re-materializes its literal on every read in the
        # compiled world (the diversion design), so a per-char
        # `_CSI.get(ch)` rebuilt the fifty-entry table once per sequence
        # byte - the dominant compiled parse cost on an escape-dense
        # stream (sigilco/pyscriptc#1947). The copies materialize once
        # per parser; the reads below are plain dict lookups.
        self._t_basic = {}
        for key in _BASIC:
            self._t_basic[key] = _BASIC[key]
        self._t_csi = {}
        for key in _CSI:
            self._t_csi[key] = _CSI[key]
        self._t_escape = {}
        for key in _ESCAPE:
            self._t_escape[key] = _ESCAPE[key]
        self._t_sharp = {}
        for key in _SHARP:
            self._t_sharp[key] = _SHARP[key]

    def feed(self, data: str) -> None:
        # Bytes-level scanning (sigilco/pyscriptc#1947). Indexing a str
        # materializes a fresh one-character str per byte in both
        # worlds, and the allocation dominated the scan loop. UTF-8 is
        # self-synchronizing: bytes 0x20..0x7e are exactly the printable
        # ASCII codepoints, every control byte is < 0x20 or 0x7f, and
        # every byte of a multibyte sequence is >= 0x80, so scanning the
        # encoded bytes answers the same classification the str scan
        # did - as integer compares against cached small ints, with no
        # per-byte allocation in either world. ``sidx`` tracks the str
        # index in parallel (one per ASCII byte, one per multibyte
        # sequence), so anything outside the printable fast path steps
        # the machine with the exact same character it always did.
        try:
            b: bytes = data.encode("utf-8")
        except UnicodeEncodeError:
            # Lone surrogates cannot encode; they are pathological in
            # terminal input but must still draw exactly as before -
            # fall back to the str scan for the whole chunk.
            self._feed_str(data)
            return
        n: int = len(b)
        pos: int = 0
        sidx: int = 0
        while pos < n:
            if self.state == STATE_GROUND:
                start: int = pos
                while pos < n:
                    o: int = b[pos]
                    if 32 <= o and o <= 126:
                        pos += 1
                    else:
                        break
                if pos > start:
                    self.listener.draw_run(b[start:pos].decode("ascii"))
                    sidx += pos - start
                else:
                    o = b[pos]
                    if o < 0x80:
                        # ASCII control byte: one codepoint, one byte.
                        self._step(data[sidx])
                        pos += 1
                        sidx += 1
                    else:
                        # Lead byte of a multibyte sequence: the whole
                        # sequence is one codepoint, one str index.
                        if o >= 0xf0:
                            pos += 4
                        elif o >= 0xe0:
                            pos += 3
                        elif o >= 0xc0:
                            pos += 2
                        else:
                            # A bare continuation byte cannot occur in
                            # valid UTF-8; treat it as one byte of
                            # progress so the loop never stalls.
                            pos += 1
                        self._step(data[sidx])
                        sidx += 1
            else:
                o = b[pos]
                if o < 0x80:
                    pos += 1
                elif o >= 0xf0:
                    pos += 4
                elif o >= 0xe0:
                    pos += 3
                elif o >= 0xc0:
                    pos += 2
                else:
                    pos += 1
                self._step(data[sidx])
                sidx += 1

    def _feed_str(self, data: str) -> None:
        # The pre-bytes scan path, kept verbatim for inputs the UTF-8
        # encoder refuses (lone surrogates).
        n: int = len(data)
        pos: int = 0
        while pos < n:
            if self.state == STATE_GROUND:
                start: int = pos
                while pos < n:
                    o: int = ord(data[pos])
                    if 32 <= o and o <= 126:
                        pos += 1
                    else:
                        break
                if pos > start:
                    self.listener.draw_run(data[start:pos])
                else:
                    self._step(data[pos])
                    pos += 1
            else:
                self._step(data[pos])
                pos += 1

    def _step(self, ch: str) -> None:
        st = self.state
        if st == STATE_GROUND:
            self._ground(ch)
        elif st == STATE_ESC:
            self._esc(ch)
        elif st == STATE_CSI:
            self._csi(ch)
        elif st == STATE_OSC:
            self._osc(ch)
        elif st == STATE_SHARP:
            self._invoke0(self._t_sharp.get(ch, "debug"))
            self.state = STATE_GROUND
        elif st == STATE_CHARSET_PCT:
            self._select_other_charset(ch)
            self.state = STATE_GROUND
        elif st == STATE_CHARSET_DESIGNATE:
            # xterm honors designation in UTF-8 mode too - the ncurses acs
            # border path depends on it.
            self.listener.define_charset(ch, mode=self._charset_mode)
            self.state = STATE_GROUND
        elif st == STATE_CSI_DOLLAR:
            self.state = STATE_GROUND

    def _ground(self, ch: str) -> None:
        if ch == ESC:
            self.state = STATE_ESC
        elif ch == CSI_C1:
            self._enter_csi()
        elif ch == OSC_C1:
            self.state = STATE_OSC
            self.osc_param = ""
            self.osc_code = ""
            self.osc_escaped = False
        elif ch in self._t_basic:
            self._invoke0(self._t_basic.get(ch, "debug"))
        elif ch not in NUL_OR_DEL:
            self.listener.draw(ch)

    def _esc(self, ch: str) -> None:
        if ch == "[":
            self._enter_csi()
        elif ch == "]":
            self.state = STATE_OSC
            self.osc_param = ""
            self.osc_code = ""
            self.osc_escaped = False
        elif ch == "#":
            self.state = STATE_SHARP
        elif ch == "%":
            self.state = STATE_CHARSET_PCT
        elif ch == "(" or ch == ")":
            self._charset_mode = ch
            self.state = STATE_CHARSET_DESIGNATE
        else:
            self._invoke0(self._t_escape.get(ch, "debug"))
            self.state = STATE_GROUND

    def _enter_csi(self) -> None:
        self.state = STATE_CSI
        self.csi_params = []
        self.csi_current = ""
        self.csi_private = False

    def _csi(self, ch: str) -> None:
        if ch == "?":
            self.csi_private = True
        elif ch in ALLOWED_IN_CSI:
            self._invoke0(self._t_basic.get(ch, "debug"))
        elif ch == SP or ch == ">":
            pass  # secondary DA is not supported
        elif ch in CAN_OR_SUB:
            # CAN/SUB aborts the sequence; the character is drawn and
            # the machine returns to ground.
            self.listener.draw(ch)
            self.state = STATE_GROUND
        elif ch.isdigit():
            self.csi_current += ch
        elif ch == "$":
            # xterm-specific ESC]...$[a-z] sequences unsupported: swallow
            # one more char and abort.
            self.state = STATE_CSI_DOLLAR
        else:
            value = 0
            if self.csi_current != "":
                value = int(self.csi_current)
            if value > 9999:
                value = 9999
            self.csi_params.append(value)
            if ch == ";":
                self.csi_current = ""
            else:
                self._invoke_csi(self._t_csi.get(ch, "debug"), ch)
                self.state = STATE_GROUND

    def _osc(self, ch: str) -> None:
        # The first char after OSC is the code; everything after it
        # accumulates into the parameter, and ESC pairs with the next
        # char as a possible ST terminator. R/P as the first char abort
        # the sequence immediately - xterm treats them as the answerback
        # and VTxxx identification queries that never carry a string.
        if self.osc_code == "":
            if ch == "R" or ch == "P":
                self.state = STATE_GROUND
                return
            self.osc_code = ch
            return
        piece = ch
        if self.osc_escaped:
            piece = ESC + ch
            self.osc_escaped = False
        elif ch == ESC:
            self.osc_escaped = True
            return
        if piece == ESC + "\\" or piece == "\x9c" or piece == BEL:
            param = self.osc_param[1:]  # drop the leading ';'
            code = self.osc_code
            if code == "0" or code == "1":
                self.listener.set_icon_name(param)
            if code == "0" or code == "2":
                self.listener.set_title(param)
            self.state = STATE_GROUND
        elif len(piece) == 2:
            # ESC + non-terminator: the pair joins the param whole.
            self.osc_param += piece
        else:
            self.osc_param += piece

    def _select_other_charset(self, ch: str) -> None:
        # ESC % G selects UTF-8 mode, ESC % @ returns to the default
        # (latin-1-ish) handling - the xterm charset-selection keys.
        if ch == "G":
            self.use_utf8 = True
        elif ch == "@":
            self.use_utf8 = False

    def _invoke0(self, event: str) -> None:
        listener_obj = self.listener
        if event == "bell":
            listener_obj.bell()
        elif event == "backspace":
            listener_obj.backspace()
        elif event == "tab":
            listener_obj.tab()
        elif event == "linefeed":
            listener_obj.linefeed()
        elif event == "carriage_return":
            listener_obj.carriage_return()
        elif event == "shift_out":
            listener_obj.shift_out()
        elif event == "shift_in":
            listener_obj.shift_in()
        elif event == "reset":
            listener_obj.reset()
        elif event == "index":
            listener_obj.index()
        elif event == "reverse_index":
            listener_obj.reverse_index()
        elif event == "nel":
            listener_obj.nel()
        elif event == "set_tab_stop":
            listener_obj.set_tab_stop()
        elif event == "save_cursor":
            listener_obj.save_cursor()
        elif event == "restore_cursor":
            listener_obj.restore_cursor()
        elif event == "alignment_display":
            listener_obj.alignment_display()
        elif event == "debug":
            listener_obj.debug("")
        # unknown events drop silently: an emulator must not fault on
        # sequences it does not implement.

    def _invoke_csi(self, event: str, final: str) -> None:
        listener_obj = self.listener
        params = self.csi_params
        private = self.csi_private
        # Absent parameters arrive as zeros (the accumulator appends 0
        # for empty fields); the screen methods treat 0 as the default
        # the sequence documentation assigns each function.
        p0 = 0
        if len(params) > 0:
            p0 = params[0]
        p1 = 0
        if len(params) > 1:
            p1 = params[1]
        if event == "insert_characters":
            listener_obj.insert_characters(p0)
        elif event == "cursor_up":
            listener_obj.cursor_up(p0)
        elif event == "cursor_down":
            listener_obj.cursor_down(p0)
        elif event == "cursor_forward":
            listener_obj.cursor_forward(p0)
        elif event == "cursor_back":
            listener_obj.cursor_back(p0)
        elif event == "cursor_down1":
            listener_obj.cursor_down1(p0)
        elif event == "cursor_up1":
            listener_obj.cursor_up1(p0)
        elif event == "cursor_to_column":
            listener_obj.cursor_to_column(p0)
        elif event == "cursor_position":
            listener_obj.cursor_position(p0, p1)
        elif event == "erase_in_display":
            listener_obj.erase_in_display(p0, private)
        elif event == "erase_in_line":
            listener_obj.erase_in_line(p0, private)
        elif event == "insert_lines":
            listener_obj.insert_lines(p0)
        elif event == "delete_lines":
            listener_obj.delete_lines(p0)
        elif event == "delete_characters":
            listener_obj.delete_characters(p0)
        elif event == "erase_characters":
            listener_obj.erase_characters(p0)
        elif event == "report_device_attributes":
            listener_obj.report_device_attributes(p0, private)
        elif event == "cursor_to_line":
            listener_obj.cursor_to_line(p0)
        elif event == "clear_tab_stop":
            listener_obj.clear_tab_stop(p0, private)
        elif event == "set_mode":
            listener_obj.set_mode(params, private)
        elif event == "reset_mode":
            listener_obj.reset_mode(params, private)
        elif event == "select_graphic_rendition":
            listener_obj.select_graphic_rendition(params, private)
        elif event == "report_device_status":
            listener_obj.report_device_status(p0, private)
        elif event == "set_margins":
            listener_obj.set_margins(p0, p1)
        elif event == "debug":
            listener_obj.debug(final)
        _ = final
