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
    csi_value: int
    csi_private: bool
    osc_param: str
    osc_code: str
    osc_escaped: bool
    use_utf8: bool
    _charset_mode: str

    def __init__(self, screen: Terminal) -> None:
        self.listener = screen
        self.state = STATE_GROUND
        self.csi_params = []
        self.csi_value = 0
        self.csi_private = False
        self.osc_param = ""
        self.osc_code = ""
        self.osc_escaped = False
        self.use_utf8 = True
        self._charset_mode = "("

    def feed(self, data: str) -> None:
        # Bytes-level scanning (sigilco/pyscriptc#1947). Indexing a str
        # materializes a fresh one-character str per byte in both
        # worlds, and the allocation dominated the scan loop. UTF-8 is
        # self-synchronizing: bytes 0x20..0x7e are exactly the printable
        # ASCII codepoints, every control byte is < 0x20 or 0x7f, and
        # every byte of a multibyte sequence is >= 0x80, so scanning the
        # encoded bytes answers the same classification the str scan
        # did. The scan uses a bytearray because compile-native bytearray
        # indexing is a direct byte load, while immutable bytes indexing
        # retains and releases the backing for every byte. ``sidx`` tracks the str
        # index in parallel (one per ASCII byte, one per multibyte
        # sequence), so anything outside the printable fast path steps
        # the machine with the exact same character it always did.
        try:
            b: bytearray = bytearray(data, "utf-8")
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
                    self.listener.draw_run_bytearray_region(b, start, pos)
                    sidx += pos - start
                else:
                    o = b[pos]
                    if o < 0x80:
                        # ASCII control byte: one codepoint, one byte.
                        self._step_byte(o)
                        pos += 1
                        sidx += 1
                    else:
                        # Lead byte of a multibyte sequence: the whole
                        # sequence is one codepoint, one str index.
                        if o >= 0xF0:
                            pos += 4
                        elif o >= 0xE0:
                            pos += 3
                        elif o >= 0xC0:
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
                elif o >= 0xF0:
                    pos += 4
                elif o >= 0xE0:
                    pos += 3
                elif o >= 0xC0:
                    pos += 2
                else:
                    pos += 1
                if o < 0x80 and (self.state == STATE_ESC or self.state == STATE_CSI):
                    self._step_byte(o)
                elif o < 0x80:
                    self._step(chr(o))
                else:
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

    def _step_byte(self, o: int) -> None:
        # ASCII controls and escape-sequence bytes dispatch as integers.
        # The str form materializes and scans a one-character string for
        # every byte; CSI-heavy input is exactly the shape that cannot
        # afford that (issue #1947).
        st = self.state
        if st == STATE_GROUND:
            if o == 27:
                self.state = STATE_ESC
            elif self._basic_byte(o):
                pass
            elif o != 0 and o != 127:
                self.listener.draw(chr(o))
        elif st == STATE_ESC:
            self._esc_byte(o)
        elif st == STATE_CSI:
            self._csi_byte(o)
        else:
            self._step(chr(o))

    def _basic_byte(self, o: int) -> bool:
        listener_obj = self.listener
        if o == 10 or o == 11 or o == 12:
            listener_obj.linefeed()
        elif o == 13:
            listener_obj.carriage_return()
        elif o == 7:
            listener_obj.bell()
        elif o == 8:
            listener_obj.backspace()
        elif o == 9:
            listener_obj.tab()
        elif o == 14:
            listener_obj.shift_out()
        elif o == 15:
            listener_obj.shift_in()
        else:
            return False
        return True

    def _esc_byte(self, o: int) -> None:
        if o == 91:
            self._enter_csi()
            return
        if o == 93:
            self.state = STATE_OSC
            self.osc_param = ""
            self.osc_code = ""
            self.osc_escaped = False
            return
        if o == 35:
            self.state = STATE_SHARP
            return
        if o == 37:
            self.state = STATE_CHARSET_PCT
            return
        if o == 40 or o == 41:
            self._charset_mode = chr(o)
            self.state = STATE_CHARSET_DESIGNATE
            return
        listener_obj = self.listener
        if o == 99:
            listener_obj.reset()
        elif o == 68:
            listener_obj.index()
        elif o == 69:
            listener_obj.nel()
        elif o == 77:
            listener_obj.reverse_index()
        elif o == 72:
            listener_obj.set_tab_stop()
        elif o == 55:
            listener_obj.save_cursor()
        elif o == 56:
            listener_obj.restore_cursor()
        else:
            listener_obj.debug("")
        self.state = STATE_GROUND

    def _csi_byte(self, o: int) -> None:
        if o == 63:
            self.csi_private = True
        elif o == 7 or o == 8 or o == 9 or o == 10 or o == 11 or o == 12 or o == 13:
            self._basic_byte(o)
        elif o == 32 or o == 62:
            pass
        elif o == 24 or o == 26:
            self.listener.draw(chr(o))
            self.state = STATE_GROUND
        elif o >= 48 and o <= 57:
            digit: int = o - 48
            if self.csi_value < 9999:
                self.csi_value = self.csi_value * 10 + digit
                if self.csi_value > 9999:
                    self.csi_value = 9999
        elif o == 36:
            self.state = STATE_CSI_DOLLAR
        else:
            self.csi_params.append(self.csi_value)
            if o == 59:
                self.csi_value = 0
            else:
                self._invoke_csi_byte(o)
                self.state = STATE_GROUND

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
            if ch == "8":
                self.listener.alignment_display()
            else:
                self.listener.debug("")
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

    def _basic(self, ch: str) -> bool:
        listener_obj = self.listener
        if ch == "\n" or ch == "\x0b" or ch == "\x0c":
            listener_obj.linefeed()
        elif ch == "\r":
            listener_obj.carriage_return()
        elif ch == "\x07":
            listener_obj.bell()
        elif ch == "\x08":
            listener_obj.backspace()
        elif ch == "\x09":
            listener_obj.tab()
        elif ch == "\x0e":
            listener_obj.shift_out()
        elif ch == "\x0f":
            listener_obj.shift_in()
        else:
            return False
        return True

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
        elif self._basic(ch):
            pass
        elif ch not in NUL_OR_DEL:
            self.listener.draw(ch)

    def _esc(self, ch: str) -> None:
        if ch == "[":
            self._enter_csi()
            return
        if ch == "]":
            self.state = STATE_OSC
            self.osc_param = ""
            self.osc_code = ""
            self.osc_escaped = False
            return
        if ch == "#":
            self.state = STATE_SHARP
            return
        if ch == "%":
            self.state = STATE_CHARSET_PCT
            return
        if ch == "(" or ch == ")":
            self._charset_mode = ch
            self.state = STATE_CHARSET_DESIGNATE
            return
        listener_obj = self.listener
        if ch == "c":
            listener_obj.reset()
        elif ch == "D":
            listener_obj.index()
        elif ch == "E":
            listener_obj.nel()
        elif ch == "M":
            listener_obj.reverse_index()
        elif ch == "H":
            listener_obj.set_tab_stop()
        elif ch == "7":
            listener_obj.save_cursor()
        elif ch == "8":
            listener_obj.restore_cursor()
        else:
            listener_obj.debug("")
        self.state = STATE_GROUND

    def _enter_csi(self) -> None:
        self.state = STATE_CSI
        while len(self.csi_params) > 0:
            self.csi_params.pop()
        self.csi_value = 0
        self.csi_private = False

    def _csi(self, ch: str) -> None:
        if ch == "?":
            self.csi_private = True
        elif ch in ALLOWED_IN_CSI:
            self._basic(ch)
        elif ch == SP or ch == ">":
            pass  # secondary DA is not supported
        elif ch in CAN_OR_SUB:
            # CAN/SUB aborts the sequence; the character is drawn and
            # the machine returns to ground.
            self.listener.draw(ch)
            self.state = STATE_GROUND
        elif ch.isdigit():
            digit_value: int = ord(ch) - 48
            if self.csi_value < 9999:
                self.csi_value = self.csi_value * 10 + digit_value
                if self.csi_value > 9999:
                    self.csi_value = 9999
        elif ch == "$":
            # xterm-specific ESC]...$[a-z] sequences unsupported: swallow
            # one more char and abort.
            self.state = STATE_CSI_DOLLAR
        else:
            self.csi_params.append(self.csi_value)
            if ch == ";":
                self.csi_value = 0
            else:
                self._invoke_csi(ch)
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

    def _invoke_csi(self, final: str) -> None:
        self._invoke_csi_byte(ord(final[0]))

    def _invoke_csi_byte(self, final: int) -> None:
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
        if final == 109:
            listener_obj.select_graphic_rendition(params, private)
        elif final == 72 or final == 102:
            listener_obj.cursor_position(p0, p1)
        elif final == 65:
            listener_obj.cursor_up(p0)
        elif final == 66 or final == 101:
            listener_obj.cursor_down(p0)
        elif final == 67 or final == 97:
            listener_obj.cursor_forward(p0)
        elif final == 68:
            listener_obj.cursor_back(p0)
        elif final == 69:
            listener_obj.cursor_down1(p0)
        elif final == 70:
            listener_obj.cursor_up1(p0)
        elif final == 71 or final == 39:
            listener_obj.cursor_to_column(p0)
        elif final == 74:
            listener_obj.erase_in_display(p0, private)
        elif final == 75:
            listener_obj.erase_in_line(p0, private)
        elif final == 64:
            listener_obj.insert_characters(p0)
        elif final == 76:
            listener_obj.insert_lines(p0)
        elif final == 77:
            listener_obj.delete_lines(p0)
        elif final == 83:
            listener_obj.scroll_up(p0)
        elif final == 84:
            listener_obj.scroll_down(p0)
        elif final == 80:
            listener_obj.delete_characters(p0)
        elif final == 88:
            listener_obj.erase_characters(p0)
        elif final == 99:
            listener_obj.report_device_attributes(p0, private)
        elif final == 100:
            listener_obj.cursor_to_line(p0)
        elif final == 103:
            listener_obj.clear_tab_stop(p0, private)
        elif final == 104:
            listener_obj.set_mode(params, private)
        elif final == 108:
            listener_obj.reset_mode(params, private)
        elif final == 110:
            listener_obj.report_device_status(p0, private)
        elif final == 114:
            listener_obj.set_margins(p0, p1)
        else:
            listener_obj.debug(chr(final))
