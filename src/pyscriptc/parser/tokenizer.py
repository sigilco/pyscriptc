"""The full-Python tokenizer of the native parser lane (#2366).

Written in the compilable subset: the same file runs under python3 in
development and compiles native for deployment. The output mirrors
`tokenize.generate_tokens` 5-tuples so the oracle comparison in the
differential harness is a plain structural equality check.

The architecture follows CPython's generate_tokens: physical lines are read
one at a time, a position cursor scans each line, and the continuation state
(paren depth, multi-line string, backslash) decides whether an end of line
is a NEWLINE, an NL, or nothing at all.

Slice-one scope: f-strings scan as one STRING token rather than the PEP 701
FSTRING_START/MIDDLE/END sequence; the harness records that as the known
divergence family and the parity ratchet measures everything else.
"""

from dataclasses import dataclass

from pyscriptc.parser.fstrings import scan_fstring
from pyscriptc.parser.tokens import Tok

TABSIZE = 8

# Longest first so a multi-char operator wins over any prefix of itself.
OPERATORS: tuple[str, ...] = (
    "**=",
    "//=",
    "<<=",
    ">>=",
    "...",
    ":=",
    "!=",
    "==",
    "<=",
    ">=",
    "<<",
    ">>",
    "**",
    "//",
    "->",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "@=",
    "&=",
    "|=",
    "^=",
    "+",
    "-",
    "*",
    "/",
    "%",
    "@",
    "&",
    "|",
    "^",
    "~",
    "<",
    ">",
    "=",
    "(",
    ")",
    "[",
    "]",
    "{",
    "}",
    ",",
    ":",
    ";",
    ".",
)

OPENERS = "([{"
CLOSERS = ")]}"


@dataclass
class ScanState:
    lines: list[str]
    tokens: list[Tok]
    indents: list[int]
    parenlevel: int
    lnum: int
    pos: int
    max: int
    line: str
    contline: str
    needcont: bool
    contstr: str
    strstart: tuple[int, int]
    code_on_line: bool


def _is_name_start(ch: str) -> bool:
    return ch == "_" or ch.isalpha()


def _is_name_char(ch: str) -> bool:
    return ch == "_" or ch.isalnum()


def _altcol(indent: str) -> int:
    col = 0
    for ch in indent:
        if ch == "\t":
            col = (col // TABSIZE + 1) * TABSIZE
        elif ch == "\f":
            col = 0
        else:
            col += 1
    return col


CODE_KINDS = ["NAME", "NUMBER", "STRING", "OP", "FSTRING_START", "FSTRING_END"]


def _emit(st: ScanState, kind: str, text: str, start: tuple[int, int], end: tuple[int, int], line: str) -> None:
    if kind in CODE_KINDS:
        st.code_on_line = True
    st.tokens.append(Tok(kind, text, start[0], start[1], end[0], end[1], line))


def _readline(st: ScanState) -> str:
    if st.lnum < len(st.lines):
        out = st.lines[st.lnum]
        st.lnum += 1
        return out
    return ""


def _split_physical_lines(source: str) -> list[str]:
    """Split on \r\n, \r and \n only - NOT str.splitlines, which also breaks
    on unicode line boundaries (\\x85, \\u2028, ...) that are ordinary string
    content to the Python tokenizer."""
    out: list[str] = []
    i = 0
    n = len(source)
    while i < n:
        j = i
        while j < n and source[j] not in ("\n", "\r"):
            j += 1
        if j < n:
            if source[j] == "\r" and source[j + 1 : j + 2] == "\n":
                out.append(source[i : j + 2])
                i = j + 2
            else:
                out.append(source[i : j + 1])
                i = j + 1
        else:
            out.append(source[i:j])
            i = j
    return out


def tokenize(source: str) -> list[Tok]:
    """Tokenize full Python source into the oracle-compatible token stream."""
    lines = _split_physical_lines(source)
    st = ScanState(
        lines=lines,
        tokens=[],
        indents=[0],
        parenlevel=0,
        lnum=0,
        pos=0,
        max=0,
        line="",
        contline="",
        needcont=False,
        contstr="",
        strstart=(0, 0),
        code_on_line=False,
    )
    while True:
        if st.pos >= st.max:
            # end of the current physical line: read the next one
            if st.contstr:
                # inside a multi-line string
                line = _readline(st)
                if line == "":
                    # EOF inside string: CPython raises; emit the partial as-is
                    _emit(st, "ERRORTOKEN", st.contstr, st.strstart, (st.lnum, len(st.contstr)), "")
                    break
                st.contstr += line
                if st.contline:
                    st.contline += line
                endmatch = _string_close_index(st.contstr)
                if endmatch >= 0:
                    text = st.contstr[:endmatch]
                    tok_line = st.contline if st.contline else text
                    erow = st.strstart[0] + text.count("\n")
                    tail = text.rsplit("\n", 1)[-1]
                    ecol = len(tail)
                    _emit(st, "STRING", text, st.strstart, (erow, ecol), tok_line)
                    consumed = endmatch - (len(st.contstr) - len(line))
                    st.contstr = ""
                    st.needcont = False
                    st.contline = ""
                    st.line = line
                    st.pos = consumed
                    st.max = len(line)
                    continue
                continue
            line = _readline(st)
            if line == "":
                break
            st.line = line
            st.pos = 0
            st.max = len(line)
            if st.contline:
                st.contline += line
            if st.parenlevel == 0 and not st.contline:
                # measure indentation unless the line is blank or comment-only
                i = 0
                while i < len(line) and line[i] in " \t\f":
                    i += 1
                rest = line[i : i + 1]
                if rest not in ("\n", "\r", "#", ""):
                    indent_text = line[:i]
                    col = _altcol(indent_text)
                    if col > st.indents[-1]:
                        st.indents.append(col)
                        _emit(st, "INDENT", indent_text, (st.lnum, 0), (st.lnum, i), line)
                    elif col < st.indents[-1]:
                        while len(st.indents) > 1 and col < st.indents[-1]:
                            st.indents.pop()
                            _emit(st, "DEDENT", "", (st.lnum, i), (st.lnum, i), line)
            continue
        ch = st.line[st.pos]
        row = st.lnum
        col = st.pos
        line = st.line
        start = (row, col)
        if ch in " \t\f":
            st.pos += 1
            continue
        if ch == "#":
            end = st.max
            while end > st.pos and st.line[end - 1] in ("\n", "\r"):
                end -= 1
            text = st.line[st.pos : end]
            _emit(st, "COMMENT", text, start, (row, end), line if not st.contline else st.contline)
            st.pos = end
            continue
        if ch in ("\n", "\r"):
            eol_len = 2 if ch == "\r" and st.line[st.pos : st.pos + 2] == "\r\n" else 1
            text = st.line[st.pos : st.pos + eol_len]
            eol_end: tuple[int, int] = (row, col + eol_len)
            if st.parenlevel > 0 or st.needcont:
                _emit(st, "NL", text[-1:] if text.endswith("\n") else text, start, eol_end, line)
            else:
                kind = "NEWLINE" if st.code_on_line else "NL"
                _emit(st, kind, text if text else "\n", start, eol_end, line)
            st.pos += eol_len
            if st.pos >= st.max:
                st.contline = ""
            st.code_on_line = False
            continue
        if ch == "\\":
            nxt = st.line[st.pos : st.pos + 2]
            if len(nxt) == 2 and nxt[1] in ("\n", "\r") or (len(nxt) == 1 and st.pos + 1 >= st.max):
                # explicit line continuation: silent, joins the logical line
                if not st.contline:
                    st.contline = st.line
                st.pos = st.max
                continue
            _emit(st, "ERRORTOKEN", ch, start, (row, col + 1), line)
            st.pos += 1
            continue
        if ch in ("'", '"') or _string_prefix(st.line, st.pos) >= 0:
            prefix = _string_prefix(st.line, st.pos)
            pre_text: str = st.line[st.pos : st.pos + max(prefix, 0)].lower() if prefix >= 0 else ""
            if "f" in pre_text:
                ftoks, end_row, end_col = scan_fstring(st.lines, row, col, st.line)
                for ftok in ftoks:
                    st.tokens.append(ftok)
                st.code_on_line = True
                st.lnum = end_row
                st.line = st.lines[end_row - 1] if end_row - 1 < len(st.lines) else ""
                st.pos = end_col
                st.max = len(st.line)
            else:
                _scan_string(st, row, col)
            continue
        if ch.isdigit() or (ch == "." and st.line[st.pos + 1 : st.pos + 2].isdigit()):
            _scan_number(st, row, col)
            continue
        if _is_name_start(ch):
            start_pos = st.pos
            while st.pos < st.max and _is_name_char(st.line[st.pos]):
                st.pos += 1
            text = st.line[start_pos : st.pos]
            _emit(st, "NAME", text, start, (row, st.pos), line)
            continue
        matched = ""
        for op in OPERATORS:
            if st.line[st.pos : st.pos + len(op)] == op:
                matched = op
                break
        if matched:
            if matched in OPENERS:
                st.parenlevel += 1
            elif matched in CLOSERS:
                if st.parenlevel > 0:
                    st.parenlevel -= 1
            _emit(st, "OP", matched, start, (row, col + len(matched)), line)
            st.pos += len(matched)
            continue
        if ch == ".":
            _emit(st, "OP", ".", start, (row, col + 1), line)
            st.pos += 1
            continue
        _emit(st, "ERRORTOKEN", ch, start, (row, col + 1), line)
        st.pos += 1
    # EOF: unwind the indentation stack and close
    final = (st.lnum + 1, 0)
    if st.tokens and st.tokens[-1].kind == "NEWLINE" or (st.tokens and st.tokens[-1].kind in ("NL", "COMMENT")):
        final = (st.lnum + 1, 0)
    else:
        if st.tokens and st.tokens[-1].kind not in ("NEWLINE", "NL"):
            last = st.tokens[-1]
            _emit(st, "NEWLINE", "", (last.erow, last.ecol), (last.erow, last.ecol + 1), last.line)
            final = (last.erow + 1, 0)
    while len(st.indents) > 1:
        st.indents.pop()
        _emit(st, "DEDENT", "", final, final, "")
    _emit(st, "ENDMARKER", "", final, final, "")
    return st.tokens


def _is_quote(ch: str) -> bool:
    return ch == "'" or ch == '"'


def _string_prefix(line: str, pos: int) -> int:
    """Length of a valid string prefix at pos, or -1 when absent."""
    c0: str = line[pos : pos + 1].lower()
    c1: str = line[pos + 1 : pos + 2].lower()
    c2: str = line[pos + 2 : pos + 3]
    if c0 == "r" or c0 == "b" or c0 == "u" or c0 == "f":
        if _is_quote(c1):
            return 1
        pair: str = c0 + c1
        if pair in ("rb", "br", "fr", "rf", "fb", "bf") and _is_quote(c2):
            return 2
    return -1


def _string_close_index(text: str) -> int:
    """Index just past the closer of the string accumulating in text, or -1.

    text starts at the opening quote (or prefix). Mirrors the scan loop of
    _scan_string but over the accumulated buffer; used for the continuation
    reads of a multi-line string.
    """
    i = 0
    low: str = text[:2].lower()
    if len(low) == 2 and low in ("rb", "br", "fr", "rf", "fb", "bf") and text[2:3] in ("'", '"'):
        i = 2
    elif text[:1].lower() in ("r", "b", "u", "f") and text[1:2] in ("'", '"'):
        i = 1
    is_raw: bool = "r" in text[:i].lower()
    quote = text[i : i + 1]
    if text[i : i + 3] in ("'''", '"""'):
        closer = quote * 3
        i += 3
        while i < len(text):
            ch = text[i]
            if ch == "\\" and not is_raw:
                i += 2
                continue
            if ch == "\\":
                i += 2
                continue
            if text[i : i + 3] == closer:
                return i + 3
            i += 1
        return -1
    i += 1
    while i < len(text):
        ch = text[i]
        if ch in ("\n", "\r"):
            return -1
        if ch == "\\":
            i += 2
            continue
        if ch == quote:
            return i + 1
        i += 1
    return -1


def _scan_string(st: ScanState, row: int, col: int) -> None:
    start = st.pos
    i = start
    low: str = st.line[i : i + 2].lower()
    if len(low) == 2 and low in ("rb", "br", "fr", "rf", "fb", "bf") and st.line[i + 2 : i + 3] in ("'", '"'):
        i += 2
    elif st.line[i : i + 1].lower() in ("r", "b", "u", "f") and st.line[i + 1 : i + 2] in ("'", '"'):
        i += 1
    quote = st.line[i : i + 1]
    triple = st.line[i : i + 3] in ("'''", '"""')
    if triple:
        closer = quote * 3
        body = i + 3
    else:
        closer = quote
        body = i + 1
    j = body
    closed_end = -1
    while j < st.max:
        ch = st.line[j]
        if not triple and ch in ("\n", "\r"):
            break
        if ch == "\\":
            j += 2
            continue
        if triple:
            if st.line[j : j + 3] == closer:
                closed_end = j + 3
                break
            j += 1
            continue
        if ch == quote:
            closed_end = j + 1
            break
        j += 1
    if closed_end >= 0:
        text = st.line[start:closed_end]
        _emit(st, "STRING", text, (row, col), (row, closed_end), st.line if not st.contline else st.contline)
        st.pos = closed_end
        return
    if triple:
        # the string continues on following lines
        st.contstr = st.line[start:]
        st.strstart = (row, col)
        st.needcont = True
        if not st.contline:
            st.contline = st.line
        st.pos = st.max
        return
    # unterminated single-line string: CPython yields an ERRORTOKEN at the quote
    _emit(st, "ERRORTOKEN", st.line[start : start + 1], (row, col), (row, col + 1), st.line)
    st.pos = start + 1


def _scan_number(st: ScanState, row: int, col: int) -> None:
    i = st.pos
    line = st.line
    n = st.max
    start = i
    if line[i : i + 2].lower() in ("0x", "0o", "0b"):
        base: str = line[i + 1].lower()
        i += 2
        while i < n and (line[i].isdigit() or line[i] == "_" or (base == "x" and line[i].lower() in "abcdef")):
            i += 1
    else:
        saw_dot = False
        saw_exp = False
        while i < n:
            ch = line[i]
            if ch.isdigit() or ch == "_":
                i += 1
                continue
            if ch == "." and not saw_dot and not saw_exp:
                nxt = line[i + 1 : i + 2]
                if nxt == "" or nxt.isdigit() or nxt in " \t\n\r,)]}:=+-*/%@&|^~<>;":
                    saw_dot = True
                    i += 1
                    continue
                break
            if ch in "eE" and not saw_exp:
                nxt = line[i + 1 : i + 2]
                if nxt.isdigit() or (nxt in "+-" and line[i + 2 : i + 3].isdigit()):
                    saw_exp = True
                    i += 1
                    if line[i] in "+-" or True:
                        pass
                    i += 1
                    if line[i - 1] in "+-":
                        pass
                    continue
                break
            break
    if i < n and line[i] in "jJ":
        i += 1
    _emit(st, "NUMBER", line[start:i], (row, col), (row, i), line)
    st.pos = i


def dump(tokens: list[Tok]) -> str:
    """Stable text rendering for the differential harness."""
    out: list[str] = []
    for tok in tokens:
        out.append(f"{tok.kind}|{tok.text!r}|{tok.srow},{tok.scol}|{tok.erow},{tok.ecol}")
    return "\n".join(out) + "\n"
