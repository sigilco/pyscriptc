"""The PEP 701 f-string sub-scanner of the tokenizer (#2366).

Separated from tokenizer.py because the machinery is its own state machine:
the scan runs over the remaining source flattened into one text (a
triple-quoted f-string spans physical lines), and nested f-strings inside
replacement fields recurse. The scanner is a class rather than nested
closures because the compilable subset cannot lower mutually recursive
closures; method dispatch carries the same recursion natively.
"""

from pyscriptc.parser.tokens import Tok

OPENERS = "([{"
CLOSERS = ")]}"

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


def _is_name_start(ch: str) -> bool:
    return ch == "_" or ch.isalpha()


def _is_name_char(ch: str) -> bool:
    return ch == "_" or ch.isalnum()


class FScan:
    """One f-string scan over the flattened remaining source."""

    def __init__(self, lines: list[str], row: int, line_text: str) -> None:
        self.tokens: list[Tok] = []
        self.line_text: str = line_text
        tail_lines: list[str] = lines[row - 1 :]
        self.flat: str = "".join(tail_lines)
        self.rows_base: list[int] = []
        acc: int = 0
        for ln in tail_lines:
            self.rows_base.append(acc)
            acc += len(ln)
        self.row: int = row

    def emit(self, kind: str, text: str, start: tuple[int, int], end: tuple[int, int]) -> None:
        self.tokens.append(Tok(kind, text, start[0], start[1], end[0], end[1], self.line_text))

    def coord(self, pos: int) -> tuple[int, int]:
        r: int = 0
        for i in range(len(self.rows_base)):
            if self.rows_base[i] <= pos:
                r = i
        return (self.row + r, pos - self.rows_base[r])

    def prefix_at(self, p: int) -> int:
        c0: str = self.flat[p : p + 1].lower()
        c1: str = self.flat[p + 1 : p + 2].lower()
        c2: str = self.flat[p + 2 : p + 3]
        if c0 == "r" or c0 == "b" or c0 == "u" or c0 == "f":
            if c1 == "'" or c1 == '"':
                return 1
            pair: str = c0 + c1
            if pair == "rb" or pair == "br" or pair == "fr" or pair == "rf" or pair == "fb" or pair == "bf":
                if c2 == "'" or c2 == '"':
                    return 2
        return -1

    def scan_plain_string(self, p: int) -> int:
        start: int = p
        pre: int = self.prefix_at(p)
        if pre > 0:
            p += pre
        quote: str = self.flat[p : p + 1]
        triple: bool = self.flat[p : p + 3] == "'''" or self.flat[p : p + 3] == '"""'
        qlen: int = 3 if triple else 1
        closer: str = quote * qlen
        p += qlen
        while p < len(self.flat):
            ch: str = self.flat[p]
            if not triple and (ch == "\n" or ch == "\r"):
                break
            if ch == "\\":
                p += 2
                continue
            if triple and self.flat[p : p + 3] == closer:
                p += 3
                break
            if not triple and ch == quote:
                p += 1
                break
            p += 1
        self.emit("STRING", self.flat[start:p], self.coord(start), self.coord(p))
        return p

    def scan_number(self, p: int) -> int:
        start: int = p
        n: int = len(self.flat)
        two: str = self.flat[p : p + 2].lower()
        if two == "0x" or two == "0o" or two == "0b":
            base: str = self.flat[p + 1].lower()
            p += 2
            while p < n:
                ch: str = self.flat[p]
                if ch.isdigit() or ch == "_" or (base == "x" and ch.lower() in "abcdef"):
                    p += 1
                else:
                    break
        else:
            saw_dot: bool = False
            saw_exp: bool = False
            while p < n:
                ch = self.flat[p]
                if ch.isdigit() or ch == "_":
                    p += 1
                    continue
                if ch == "." and not saw_dot and not saw_exp:
                    saw_dot = True
                    p += 1
                    continue
                if (ch == "e" or ch == "E") and not saw_exp:
                    nxt: str = self.flat[p + 1 : p + 2]
                    after: str = self.flat[p + 2 : p + 3]
                    if nxt.isdigit() or ((nxt == "+" or nxt == "-") and after.isdigit()):
                        saw_exp = True
                        p += 2
                        continue
                    break
                break
        if p < n and (self.flat[p] == "j" or self.flat[p] == "J"):
            p += 1
        self.emit("NUMBER", self.flat[start:p], self.coord(start), self.coord(p))
        return p

    def scan_expr(self, p: int) -> int:
        """Tokenize one replacement-field expression; return the terminator pos."""
        depth: int = 0
        while p < len(self.flat):
            ch: str = self.flat[p]
            if ch == " " or ch == "\t" or ch == "\n" or ch == "\r":
                p += 1
                continue
            if ch == "#":
                nl: int = self.flat.find("\n", p)
                if nl < 0:
                    nl = len(self.flat)
                self.emit("COMMENT", self.flat[p:nl], self.coord(p), self.coord(nl))
                p = nl
                continue
            if ch == "'" or ch == '"' or self.prefix_at(p) >= 0:
                pre: int = self.prefix_at(p)
                if pre >= 0 and "f" in self.flat[p : p + pre].lower():
                    p = self.scan_one(p)
                else:
                    p = self.scan_plain_string(p)
                continue
            if ch.isdigit() or (ch == "." and self.flat[p + 1 : p + 2].isdigit()):
                p = self.scan_number(p)
                continue
            if _is_name_start(ch):
                q: int = p
                while q < len(self.flat) and _is_name_char(self.flat[q]):
                    q += 1
                self.emit("NAME", self.flat[p:q], self.coord(p), self.coord(q))
                p = q
                continue
            if ch == "}" and depth == 0:
                return p
            if ch == ":" and depth == 0:
                return p
            if ch == "=" and depth == 0 and self.flat[p + 1 : p + 2] != "=":
                return p
            if ch == "!" and depth == 0 and self.flat[p + 1 : p + 2] in "rsa":
                self.emit("OP", "!", self.coord(p), self.coord(p + 1))
                self.emit("NAME", self.flat[p + 1], self.coord(p + 1), self.coord(p + 2))
                p += 2
                continue
            matched: str = ""
            for op in OPERATORS:
                if self.flat[p : p + len(op)] == op:
                    matched = op
                    break
            if matched:
                if matched in OPENERS:
                    depth += 1
                elif matched in CLOSERS:
                    depth -= 1
                self.emit("OP", matched, self.coord(p), self.coord(p + len(matched)))
                p += len(matched)
                continue
            if ch == "!":
                self.emit("OP", "!", self.coord(p), self.coord(p + 1))
                p += 1
                continue
            self.emit("ERRORTOKEN", ch, self.coord(p), self.coord(p + 1))
            p += 1
        return p

    def scan_spec(self, p: int) -> int:
        """Scan a format spec: middle text plus nested replacement fields.

        A middle segment that follows a nested replacement field is emitted
        even when empty - the oracle keeps the empty FSTRING_MIDDLE there.
        """
        seg_start: int = p
        depth: int = 0
        after_field: bool = False
        while p < len(self.flat):
            ch: str = self.flat[p]
            if ch == "{" and depth == 0 and self.flat[p + 1 : p + 2] != "{":
                if p > seg_start:
                    self.emit("FSTRING_MIDDLE", self.flat[seg_start:p], self.coord(seg_start), self.coord(p))
                self.emit("OP", "{", self.coord(p), self.coord(p + 1))
                p += 1
                p = self.scan_expr(p)
                if self.flat[p : p + 1] == ":":
                    self.emit("OP", ":", self.coord(p), self.coord(p + 1))
                    p += 1
                    p = self.scan_spec(p)
                if self.flat[p : p + 1] == "}":
                    self.emit("OP", "}", self.coord(p), self.coord(p + 1))
                    p += 1
                seg_start = p
                after_field = True
                continue
            if ch == "{" and self.flat[p + 1 : p + 2] == "{":
                p += 2
                after_field = False
                continue
            if ch == "}" and depth == 0:
                if self.flat[p + 1 : p + 2] == "}":
                    p += 2
                    continue
                if p > seg_start or after_field:
                    self.emit("FSTRING_MIDDLE", self.flat[seg_start:p], self.coord(seg_start), self.coord(p))
                return p
            after_field = False
            p += 1
        if p > seg_start or after_field:
            self.emit("FSTRING_MIDDLE", self.flat[seg_start:p], self.coord(seg_start), self.coord(p))
        return p

    def scan_middle(self, p: int, closer: str, raw: bool, triple: bool) -> int:
        qlen: int = len(closer)
        seg_start: int = p
        while p < len(self.flat):
            if self.flat[p : p + qlen] == closer:
                if p > seg_start:
                    self.emit("FSTRING_MIDDLE", self.flat[seg_start:p], self.coord(seg_start), self.coord(p))
                self.emit("FSTRING_END", self.flat[p : p + qlen], self.coord(p), self.coord(p + qlen))
                return p + qlen
            ch: str = self.flat[p]
            if ch == "\\":
                if raw:
                    p += 1
                else:
                    p += 2
                continue
            if not triple and (ch == "\n" or ch == "\r"):
                break
            if ch == "{":
                if self.flat[p + 1 : p + 2] == "{":
                    self.emit("FSTRING_MIDDLE", self.flat[seg_start:p] + "{", self.coord(seg_start), self.coord(p + 1))
                    p += 2
                    seg_start = p
                    continue
                if p > seg_start:
                    self.emit("FSTRING_MIDDLE", self.flat[seg_start:p], self.coord(seg_start), self.coord(p))
                self.emit("OP", "{", self.coord(p), self.coord(p + 1))
                p += 1
                p = self.scan_expr(p)
                if self.flat[p : p + 1] == "=":
                    self.emit("OP", "=", self.coord(p), self.coord(p + 1))
                    p += 1
                    save: int = p
                    while self.flat[p : p + 1] == " " or self.flat[p : p + 1] == "\t":
                        p += 1
                    if self.flat[p : p + 1] == "!" and self.flat[p + 1 : p + 2] in "rsa":
                        self.emit("OP", "!", self.coord(p), self.coord(p + 1))
                        self.emit("NAME", self.flat[p + 1], self.coord(p + 1), self.coord(p + 2))
                        p += 2
                    elif self.flat[p : p + 1] != "}" and self.flat[p : p + 1] != ":":
                        p = save
                if self.flat[p : p + 1] == ":":
                    self.emit("OP", ":", self.coord(p), self.coord(p + 1))
                    p += 1
                    p = self.scan_spec(p)
                while self.flat[p : p + 1] == " " or self.flat[p : p + 1] == "\t":
                    p += 1
                if self.flat[p : p + 1] == "}":
                    self.emit("OP", "}", self.coord(p), self.coord(p + 1))
                    p += 1
                seg_start = p
                continue
            if ch == "}":
                if self.flat[p + 1 : p + 2] == "}":
                    self.emit("FSTRING_MIDDLE", self.flat[seg_start:p] + "}", self.coord(seg_start), self.coord(p + 1))
                    p += 2
                    seg_start = p
                    continue
                p += 1
                continue
            p += 1
        if p > seg_start:
            self.emit("FSTRING_MIDDLE", self.flat[seg_start:p], self.coord(seg_start), self.coord(p))
        return p

    def scan_one(self, p: int) -> int:
        """Scan one f-string starting at p; return pos past the close."""
        start: int = p
        pre: int = self.prefix_at(p)
        if pre > 0:
            p += pre
        prefix: str = self.flat[start:p]
        raw: bool = "r" in prefix.lower()
        quote: str = self.flat[p : p + 1]
        triple: bool = self.flat[p : p + 3] == "'''" or self.flat[p : p + 3] == '"""'
        qlen: int = 3 if triple else 1
        closer: str = quote * qlen
        start_end: int = p + qlen
        self.emit("FSTRING_START", self.flat[start:start_end], self.coord(start), self.coord(start_end))
        return self.scan_middle(start_end, closer, raw, triple)


def scan_fstring(
    lines: list[str],
    row: int,
    col: int,
    line_text: str,
) -> tuple[list[Tok], int, int]:
    """Scan one f-string starting at (row, col) within the physical lines.

    Returns the tokens and the (end_row, end_col) just past the closing
    quote, so the caller can resume the outer scan there.
    """
    scanner = FScan(lines, row, line_text)
    end: int = scanner.scan_one(col)
    final: tuple[int, int] = scanner.coord(end)
    return scanner.tokens, final[0], final[1]
