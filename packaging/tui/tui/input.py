# SPDX-License-Identifier: Apache-2.0
"""tui.input - streaming terminal input decoding.

The seam reads bytes; this module owns input policy. It is a resumable
byte-at-a-time decoder rather than the old two-byte arrow reader, so split
escape sequences, bracketed paste and terminal replies keep their state across
read boundaries. Generalized multi-arm unions are not a compile-native shape
yet, so events are a closed tagged record: `kind` selects the arm and the
unused scalar fields stay zero or empty.
"""

EV_NONE = 0
EV_KEY = 1
EV_TEXT = 2
EV_MOUSE = 3
EV_PASTE = 4
EV_FOCUS = 5
EV_RESIZE = 6
EV_REPLY = 7
EV_EOF = 8
EV_WAKE = 9

K_UP = 1000
K_DOWN = 1001
K_RIGHT = 1002
K_LEFT = 1003
K_ENTER = 1004
K_ESC = 1005
K_HOME = 1006
K_END = 1007
K_INSERT = 1008
K_DELETE = 1009
K_PGUP = 1010
K_PGDN = 1011
K_F1 = 1012
K_F2 = 1013
K_F3 = 1014
K_F4 = 1015
K_F5 = 1016
K_F6 = 1017
K_F7 = 1018
K_F8 = 1019
K_F9 = 1020
K_F10 = 1021
K_F11 = 1022
K_F12 = 1023
K_BACKTAB = 1024
K_EOF = -1

MOD_SHIFT = 1
MOD_ALT = 2
MOD_CTRL = 4
MOD_SUPER = 8

MOUSE_PRESS = 1
MOUSE_RELEASE = 2

_STATE_GROUND = 0
_STATE_ESC = 1
_STATE_CSI = 2
_STATE_SS3 = 3
_STATE_X10_BUTTON = 4
_STATE_X10_X = 5
_STATE_X10_Y = 6
_STATE_PASTE = 7


class InputEvent:
    """One terminal input event.

    `kind` is one of the EV_* constants. Key events use `key` and `mods`;
    text and paste use `text`; mouse uses `x`, `y`, `button`, `action` and
    `mods`; focus uses `value` (1 in, 0 out); resize uses `x`/`y`; terminal
    replies keep their full sequence in `text`; wake events carry no payload.
    """

    kind: int
    key: int
    text: str
    x: int
    y: int
    button: int
    action: int
    mods: int
    value: int

    def __init__(
        self,
        kind: int,
        key: int,
        text: str,
        x: int,
        y: int,
        button: int,
        action: int,
        mods: int,
        value: int,
    ) -> None:
        self.kind = kind
        self.key = key
        self.text = text
        self.x = x
        self.y = y
        self.button = button
        self.action = action
        self.mods = mods
        self.value = value


def make_event(kind: int) -> InputEvent:
    return InputEvent(kind, 0, "", 0, 0, 0, 0, 0, 0)


def key_event(key: int, mods: int) -> InputEvent:
    ev = make_event(EV_KEY)
    ev.key = key
    ev.mods = mods
    return ev


def text_event(text: str, mods: int) -> InputEvent:
    ev = make_event(EV_TEXT)
    ev.text = text
    ev.mods = mods
    return ev


class Utf8Decoder:
    """Small incremental UTF-8 decoder, byte in and at most one char out."""

    need: int
    cp: int
    min_cp: int

    def __init__(self) -> None:
        self.need = 0
        self.cp = 0
        self.min_cp = 0

    def feed(self, byte: int) -> str:
        if self.need == 0:
            if byte < 0x80:
                return chr(byte)
            if byte < 0xC0:
                return ""
            if byte < 0xE0:
                self.cp = byte & 0x1F
                self.need = 1
                self.min_cp = 0x80
                return ""
            if byte < 0xF0:
                self.cp = byte & 0x0F
                self.need = 2
                self.min_cp = 0x800
                return ""
            self.cp = byte & 0x07
            self.need = 3
            self.min_cp = 0x10000
            return ""
        if byte < 0x80 or byte >= 0xC0:
            self.need = 0
            self.cp = 0
            self.min_cp = 0
            return ""
        self.cp = (self.cp << 6) | (byte & 0x3F)
        self.need -= 1
        if self.need == 0:
            cp = self.cp
            min_cp = self.min_cp
            self.cp = 0
            self.min_cp = 0
            if cp < min_cp or cp > 0x10FFFF or (0xD800 <= cp and cp <= 0xDFFF):
                return ""
            return chr(cp)
        return ""


def _params(text: str) -> list[int]:
    out: list[int] = []
    if text == "":
        return out
    for part in text.split(";"):
        if part == "":
            out.append(0)
        elif part.isdigit():
            out.append(int(part))
        else:
            out.append(0)
    return out


def _param(params: list[int], index: int) -> int:
    if index < len(params):
        return params[index]
    return 0


def _mods(params: list[int], index: int) -> int:
    encoded = _param(params, index)
    if encoded <= 1:
        return 0
    return encoded - 1


def _prefix(full: str, part: str) -> bool:
    return full[: len(part)] == part


class InputDecoder:
    """Incremental decoder for terminal input protocols.

    Covered shapes: printable UTF-8 text, CSI and SS3 navigation/function
    keys with xterm modifiers, basic Kitty `CSI u` keys, X10 and SGR mouse,
    bracketed paste, focus in/out, cursor-position/device terminal replies,
    and injected resize events. EOF is represented by the caller, not hidden
    inside the byte stream.
    """

    state: int
    csi_buf: str
    paste_parts: list[str]
    paste_pending: str
    x10_button: int
    x10_x: int
    text_utf8: Utf8Decoder
    paste_utf8: Utf8Decoder

    def __init__(self) -> None:
        self.state = _STATE_GROUND
        self.csi_buf = ""
        self.paste_parts = []
        self.paste_pending = ""
        self.x10_button = 0
        self.x10_x = 0
        self.text_utf8 = Utf8Decoder()
        self.paste_utf8 = Utf8Decoder()

    def inject_resize(self, cols: int, rows: int) -> InputEvent:
        ev = make_event(EV_RESIZE)
        ev.x = cols
        ev.y = rows
        return ev

    def flush(self) -> InputEvent:
        """Answer a pending lone ESC as a key after a poll timeout."""
        if self.state == _STATE_ESC:
            self.state = _STATE_GROUND
            return key_event(K_ESC, 0)
        return make_event(EV_NONE)

    def feed_byte(self, byte: int) -> InputEvent:
        if self.state == _STATE_PASTE:
            return self._paste_byte(byte)
        if self.state == _STATE_ESC:
            return self._esc_byte(byte)
        if self.state == _STATE_CSI:
            return self._csi_byte(byte)
        if self.state == _STATE_SS3:
            return self._ss3_byte(byte)
        if self.state == _STATE_X10_BUTTON:
            self.x10_button = byte - 32
            self.state = _STATE_X10_X
            return make_event(EV_NONE)
        if self.state == _STATE_X10_X:
            self.x10_x = byte - 32
            self.state = _STATE_X10_Y
            return make_event(EV_NONE)
        if self.state == _STATE_X10_Y:
            y = byte - 32
            self.state = _STATE_GROUND
            ev = make_event(EV_MOUSE)
            ev.x = self.x10_x
            ev.y = y
            ev.button = self.x10_button & 3
            ev.mods = (self.x10_button >> 2) & 7
            ev.action = MOUSE_RELEASE if self.x10_button & 3 == 3 else MOUSE_PRESS
            return ev
        return self._ground_byte(byte)

    def _ground_byte(self, byte: int) -> InputEvent:
        if byte == 0x1B:
            self.state = _STATE_ESC
            return make_event(EV_NONE)
        if byte == 0x9B:
            self.state = _STATE_CSI
            self.csi_buf = ""
            return make_event(EV_NONE)
        if byte == 0x8F:
            self.state = _STATE_SS3
            return make_event(EV_NONE)
        if byte == 13 or byte == 10:
            return key_event(K_ENTER, 0)
        if byte < 32 or byte == 127:
            return key_event(byte, 0)
        text = self.text_utf8.feed(byte)
        if text != "":
            return text_event(text, 0)
        return make_event(EV_NONE)

    def _esc_byte(self, byte: int) -> InputEvent:
        self.state = _STATE_GROUND
        if byte == ord("["):
            self.state = _STATE_CSI
            self.csi_buf = ""
            return make_event(EV_NONE)
        if byte == ord("O"):
            self.state = _STATE_SS3
            return make_event(EV_NONE)
        if byte == 13 or byte == 10:
            return key_event(K_ENTER, MOD_ALT)
        if 32 <= byte and byte < 127:
            return text_event(chr(byte), MOD_ALT)
        return key_event(K_ESC, 0)

    def _csi_byte(self, byte: int) -> InputEvent:
        if 0x40 <= byte and byte <= 0x7E:
            final = chr(byte)
            raw = self.csi_buf
            self.csi_buf = ""
            self.state = _STATE_GROUND
            return self._finish_csi(raw, final)
        if byte < 0x20 or byte == 0x7F:
            return make_event(EV_NONE)
        self.csi_buf += chr(byte)
        return make_event(EV_NONE)

    def _ss3_byte(self, byte: int) -> InputEvent:
        self.state = _STATE_GROUND
        ch = chr(byte)
        if ch == "A":
            return key_event(K_UP, 0)
        if ch == "B":
            return key_event(K_DOWN, 0)
        if ch == "C":
            return key_event(K_RIGHT, 0)
        if ch == "D":
            return key_event(K_LEFT, 0)
        if ch == "H":
            return key_event(K_HOME, 0)
        if ch == "F":
            return key_event(K_END, 0)
        if ch == "P":
            return key_event(K_F1, 0)
        if ch == "Q":
            return key_event(K_F2, 0)
        if ch == "R":
            return key_event(K_F3, 0)
        if ch == "S":
            return key_event(K_F4, 0)
        return make_event(EV_NONE)

    def _finish_csi(self, raw: str, final: str) -> InputEvent:
        private = ""
        body = raw
        if len(body) > 0:
            first = body[0]
            if first == "<" or first == "?" or first == ">" or first == "!":
                private = first
                body = body[1:]
        params = _params(body)

        if final == "M" and raw == "":
            self.state = _STATE_X10_BUTTON
            return make_event(EV_NONE)
        if final == "I":
            ev = make_event(EV_FOCUS)
            ev.value = 1
            return ev
        if final == "O":
            ev = make_event(EV_FOCUS)
            ev.value = 0
            return ev
        if final == "A" or final == "B" or final == "C" or final == "D":
            key = K_UP
            if final == "B":
                key = K_DOWN
            elif final == "C":
                key = K_RIGHT
            elif final == "D":
                key = K_LEFT
            return key_event(key, _mods(params, 1))
        if final == "H":
            return key_event(K_HOME, _mods(params, 1))
        if final == "F":
            return key_event(K_END, _mods(params, 1))
        if final == "Z":
            return key_event(K_BACKTAB, MOD_SHIFT)
        if final == "~":
            number = _param(params, 0)
            mods = _mods(params, 1)
            key = self._tilde_key(number)
            if key != 0:
                return key_event(key, mods)
            if number == 200:
                self.state = _STATE_PASTE
                self.paste_parts = []
                self.paste_pending = ""
                self.paste_utf8 = Utf8Decoder()
                return make_event(EV_NONE)
            return make_event(EV_NONE)
        if final == "u":
            code = _param(params, 0)
            mods = _mods(params, 1)
            if 32 <= code and code != 127:
                return text_event(chr(code), mods)
            return key_event(code, mods)
        if private == "<" and (final == "M" or final == "m"):
            ev = make_event(EV_MOUSE)
            ev.button = _param(params, 0) & 3
            ev.x = _param(params, 1)
            ev.y = _param(params, 2)
            ev.action = MOUSE_PRESS if final == "M" else MOUSE_RELEASE
            ev.mods = (_param(params, 0) >> 2) & 7
            return ev
        if final == "R":
            ev = make_event(EV_REPLY)
            ev.text = "\x1b[" + raw + final
            ev.y = _param(params, 0)
            ev.x = _param(params, 1)
            return ev
        if final == "c" or final == "y" or private == "?" or private == ">":
            ev = make_event(EV_REPLY)
            ev.text = "\x1b[" + raw + final
            return ev
        return make_event(EV_NONE)

    def _tilde_key(self, number: int) -> int:
        if number == 1 or number == 7:
            return K_HOME
        if number == 4 or number == 8:
            return K_END
        if number == 2:
            return K_INSERT
        if number == 3:
            return K_DELETE
        if number == 5:
            return K_PGUP
        if number == 6:
            return K_PGDN
        if number == 11:
            return K_F1
        if number == 12:
            return K_F2
        if number == 13:
            return K_F3
        if number == 14:
            return K_F4
        if number == 15:
            return K_F5
        if number == 17:
            return K_F6
        if number == 18:
            return K_F7
        if number == 19:
            return K_F8
        if number == 20:
            return K_F9
        if number == 21:
            return K_F10
        if number == 23:
            return K_F11
        if number == 24:
            return K_F12
        return 0

    def _paste_byte(self, byte: int) -> InputEvent:
        end = "\x1b[201~"
        if self.paste_pending != "":
            self.paste_pending += chr(byte)
            if self.paste_pending == end:
                text = "".join(self.paste_parts)
                self.state = _STATE_GROUND
                self.paste_parts = []
                self.paste_pending = ""
                ev = make_event(EV_PASTE)
                ev.text = text
                return ev
            if len(self.paste_pending) < len(end) and _prefix(end, self.paste_pending):
                return make_event(EV_NONE)
            pending = self.paste_pending
            self.paste_pending = ""
            i = 0
            while i < len(pending):
                piece = self.paste_utf8.feed(ord(pending[i]))
                if piece != "":
                    self.paste_parts.append(piece)
                i += 1
            return make_event(EV_NONE)
        if byte == 0x1B:
            self.paste_pending = "\x1b"
            return make_event(EV_NONE)
        piece = self.paste_utf8.feed(byte)
        if piece != "":
            self.paste_parts.append(piece)
        return make_event(EV_NONE)
