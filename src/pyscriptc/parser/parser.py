# SPDX-License-Identifier: Apache-2.0
"""The recursive-descent parser of the native parser lane (#2366).

Consumes the tokenizer stream and builds the generated index-based node
store, reproducing CPython's `ast` byte-for-byte through the dump walker.
The subset constraints shape the code: no tuple membership (membership
helpers chain equality), no closures (the parser state is a class), nodes
are integer ids into the store rather than a class hierarchy.

The precedence ladder follows CPython's grammar exactly, because the
differential instrument is byte-exact `ast.dump` equality: lambda lowest,
then the conditional, or, and, not, comparison chains, the bitwise tiers,
arithmetic, term, unary, power (right-associative with the unary-on-the-
left special case), await, and the primary with its trailer chain.

Slice scope: expressions plus the simple statements needed to host them in
a module (expression statements, assign, annassign, augassign). Compound
statements, f-string internals and the type-parameter grammar land in the
next slices; the tokenizer's documented divergence stands (f-strings scan
as one STRING token and parse as plain constants for now).
"""

from pyscriptc.parser import nodes as N
from pyscriptc.parser.tokenizer import tokenize
from pyscriptc.parser.tokens import Tok

MISSING: int = -1


class Parser:
    def __init__(self, tokens: list[Tok]) -> None:
        # NL and COMMENT tokens are non-semantic by definition: NL exists
        # only inside brackets and continuations where whitespace is free,
        # and comments never reach the grammar. Filtering them up front
        # keeps every bracketed parse simple.
        self.tokens: list[Tok] = []
        for tok in tokens:
            if tok.kind == "NL" or tok.kind == "COMMENT":
                continue
            self.tokens.append(tok)
        self.pos: int = 0
        self.error: str = ""

    def peek(self) -> Tok:
        return self.tokens[self.pos]

    def kind(self) -> str:
        return self.tokens[self.pos].kind

    def text(self) -> str:
        return self.tokens[self.pos].text

    def at_end(self) -> bool:
        return self.kind() == "ENDMARKER"

    def at_op(self, text: str) -> bool:
        tok = self.tokens[self.pos]
        return tok.kind == "OP" and tok.text == text

    def at_name(self, text: str) -> bool:
        tok = self.tokens[self.pos]
        return tok.kind == "NAME" and tok.text == text

    def advance(self) -> Tok:
        tok = self.tokens[self.pos]
        if tok.kind != "ENDMARKER":
            self.pos += 1
        return tok

    def skip_nl(self) -> None:
        while self.kind() == "NL" or self.kind() == "COMMENT":
            self.advance()

    def expect_op(self, text: str) -> bool:
        if self.at_op(text):
            self.advance()
            return True
        self.fail("expected '" + text + "'")
        return False

    def fail(self, message: str) -> int:
        if self.error == "":
            tok = self.peek()
            self.error = message + " at row " + str(tok.srow) + " col " + str(tok.scol)
        return MISSING


def is_eq_op(text: str) -> bool:
    return text == "==" or text == "!=" or text == "<=" or text == ">=" or text == "<" or text == ">"


def is_shift_op(text: str) -> bool:
    return text == "<<" or text == ">>"


def is_arith_op(text: str) -> bool:
    return text == "+" or text == "-"


def is_term_op(text: str) -> bool:
    return text == "*" or text == "/" or text == "//" or text == "%" or text == "@"


def decode_escapes(text: str) -> str:
    out: list[str] = []
    i: int = 0
    n: int = len(text)
    while i < n:
        ch = text[i]
        if ch != "\\" or i + 1 >= n:
            out.append(ch)
            i += 1
            continue
        nxt = text[i + 1]
        if nxt == "\n":
            # a backslash-newline is a line continuation even inside a
            # triple-quoted string: both characters vanish.
            i += 2
            continue
        if nxt == "n":
            out.append("\n")
        elif nxt == "t":
            out.append("\t")
        elif nxt == "r":
            out.append("\r")
        elif nxt == "x" and i + 3 < n:
            out.append(chr(int(text[i + 2 : i + 4], 16)))
            i += 2
        elif nxt == "\\":
            out.append("\\")
        elif nxt == "'":
            out.append("'")
        elif nxt == '"':
            out.append('"')
        elif nxt == "0":
            out.append("\x00")
        elif nxt == "a":
            out.append("\x07")
        elif nxt == "b":
            out.append("\x08")
        elif nxt == "f":
            out.append("\x0c")
        elif nxt == "v":
            out.append("\x0b")
        else:
            out.append(nxt)
        i += 2
    return "".join(out)


def string_token_is_bytes(text: str) -> int:
    lower = text.lower()
    if lower.startswith("b'") or lower.startswith('b"'):
        return 1
    if lower.startswith("rb") or lower.startswith("br"):
        return 1
    return 0


def parse_string_token(text: str) -> str:
    # the decoded inner text; the bytes-ness rides string_token_is_bytes.
    lower = text.lower()
    quote_at = 0
    for ch in text:
        if ch == "'" or ch == '"':
            break
        quote_at += 1
    body = text[quote_at:]
    if body.startswith("'''") or body.startswith('\"\"\"'):
        inner = body[3 : len(body) - 3]
    else:
        inner = body[1 : len(body) - 1]
    raw = lower.startswith("r'") or lower.startswith('r"') or lower.startswith("rb") or lower.startswith("br")
    if raw:
        return inner
    return decode_escapes(inner)


def parse_number(text: str) -> int:
    if text.endswith("j") or text.endswith("J"):
        return N.make_const_complex(0.0, float(text[:-1].replace("_", "")))
    clean = text.replace("_", "")
    if clean.startswith("0x") or clean.startswith("0X"):
        return N.make_const_int(int(clean[2:], 16))
    if clean.startswith("0o") or clean.startswith("0O"):
        return N.make_const_int(int(clean[2:], 8))
    if clean.startswith("0b") or clean.startswith("0B"):
        return N.make_const_int(int(clean[2:], 2))
    is_float = False
    for ch in clean:
        if ch == "." or ch == "e" or ch == "E":
            is_float = True
    if is_float:
        return N.make_const_float(float(clean))
    return N.make_const_int(int(clean))


def parse_strings(p: Parser) -> int:
    # adjacent string literals concatenate into one Constant. The first
    # piece's tag wins; mixed bytes/str concatenation is a CPython syntax
    # error and the parser reports it as one.
    first = p.advance()
    is_bytes: int = string_token_is_bytes(first.text)
    decoded: str = parse_string_token(first.text)
    while p.kind() == "STRING":
        nxt = p.advance()
        if string_token_is_bytes(nxt.text) != is_bytes:
            p.fail("cannot mix bytes and nonbytes literals")
            return MISSING
        decoded += parse_string_token(nxt.text)
    if is_bytes == 1:
        return N.make_constant(N.make_const_bytes(decoded), "")
    return N.make_constant(N.make_const_str(decoded), "")


def parse_comprehension_tail(p: Parser, elt: int, kind: str) -> int:
    # kind is one of genexp, listcomp, setcomp, dictcomp keyed by caller;
    # the clauses are shared: zero or more for/if in nesting order.
    generators: list[int] = []
    if not parse_one_compfor(p, generators):
        return MISSING
    if kind == "genexp":
        return N.make_generatorexp(elt, generators)
    if kind == "listcomp":
        return N.make_listcomp(elt, generators)
    return N.make_setcomp(elt, generators)


def parse_one_compfor(p: Parser, generators: list[int]) -> bool:
    # one `for target in iter [if cond]*` clause, then recursion for the
    # rest. async for parses but raises at compile-eval time in CPython
    # without enclosing async def; the tree records is_async either way.
    is_async: int = 0
    if p.at_name("async"):
        p.advance()
        is_async = 1
    if not p.at_name("for"):
        p.fail("expected 'for' in comprehension")
        return False
    p.advance()
    target = parse_target_list(p)
    if target == MISSING:
        return False
    to_store(target)
    if not p.at_name("in"):
        p.fail("expected 'in' in comprehension")
        return False
    p.advance()
    iter_expr = parse_or_test(p)
    if iter_expr == MISSING:
        return False
    ifs: list[int] = []
    while p.at_name("if"):
        p.advance()
        cond = parse_or_test(p)
        if cond == MISSING:
            return False
        ifs.append(cond)
    generators.append(N.make_comprehension(target, iter_expr, ifs, is_async))
    if p.at_name("for") or p.at_name("async"):
        return parse_one_compfor(p, generators)
    return True


def parse_target_list(p: Parser) -> int:
    first = parse_target(p)
    if first == MISSING:
        return MISSING
    if not p.at_op(","):
        return first
    items: list[int] = [first]
    while p.at_op(","):
        p.advance()
        if p.at_name("in"):
            break
        item = parse_target(p)
        if item == MISSING:
            return MISSING
        items.append(item)
    return N.make_tuple(items, N.make_load())


def parse_target(p: Parser) -> int:
    # comprehension targets: names, tuples (bare or parenthesized), and the
    # trailer forms are the subset of the expression grammar valid here.
    if p.at_op("("):
        p.advance()
        first = parse_target(p)
        if first == MISSING:
            return MISSING
        items: list[int] = [first]
        while p.at_op(","):
            p.advance()
            if p.at_op(")"):
                break
            item = parse_target(p)
            if item == MISSING:
                return MISSING
            items.append(item)
        if not p.expect_op(")"):
            return MISSING
        if len(items) == 1:
            return items[0]
        return N.make_tuple(items, N.make_load())
    tok = p.peek()
    if tok.kind == "NAME":
        p.advance()
        return N.make_name(tok.text, N.make_load())
    p.fail("expected comprehension target")
    return MISSING


def decode_fstring_middle(text: str, raw: int) -> str:
    # doubled braces collapse to singles in every f-string middle; escapes
    # decode unless the string is raw.
    collapsed: list[str] = []
    i: int = 0
    n: int = len(text)
    while i < n:
        ch = text[i]
        if ch == "{" and i + 1 < n and text[i + 1] == "{":
            collapsed.append("{")
            i += 2
            continue
        if ch == "}" and i + 1 < n and text[i + 1] == "}":
            collapsed.append("}")
            i += 2
            continue
        collapsed.append(ch)
        i += 1
    if raw == 1:
        return "".join(collapsed)
    return decode_escapes("".join(collapsed))


def fstring_is_raw(start_text: str) -> int:
    if start_text.lower().startswith("rf") or start_text.lower().startswith("fr"):
        return 1
    return 0


def parse_fstring(p: Parser) -> int:
    # one lone f-string; the concatenating entry handles mixed sequences.
    start_tok = p.advance()
    raw: int = fstring_is_raw(start_tok.text)
    values: list[int] = []
    pending: str = ""
    while p.kind() != "FSTRING_END":
        if p.at_end():
            p.fail("unterminated f-string")
            return MISSING
        if p.kind() == "FSTRING_MIDDLE":
            mid = p.advance()
            pending += decode_fstring_middle(mid.text, raw)
            continue
        if p.at_op("{"):
            if pending != "":
                values.append(N.make_constant(N.make_const_str(pending), ""))
                pending = ""
            if parse_replacement_field(p, raw, values) == MISSING:
                return MISSING
            continue
        p.fail("unexpected token in f-string")
        return MISSING
    p.advance()  # FSTRING_END
    if pending != "":
        values.append(N.make_constant(N.make_const_str(pending), ""))
    return N.make_joinedstr(values)


def parse_replacement_field(p: Parser, raw: int, values: list[int]) -> int:
    start = p.advance()  # the opening brace
    expr = parse_test(p)
    if expr == MISSING:
        return MISSING
    conversion: int = -1
    debug_text: str = ""
    if p.at_op("="):
        # the debug form: the source text of the expression plus '=' becomes
        # a middle constant, and the conversion defaults to repr. The text
        # reconstructs from the token positions, single-line only.
        eq_tok = p.advance()
        debug_text = slice_debug_text(start, eq_tok)
        conversion = 114
    if p.at_op("!"):
        p.advance()
        conv_tok = p.peek()
        if conv_tok.kind != "NAME":
            p.fail("expected conversion after !")
            return MISSING
        p.advance()
        conversion = ord(conv_tok.text[0])
    format_spec: int = MISSING
    if p.at_op(":"):
        p.advance()
        format_spec = parse_format_spec(p, raw)
        if format_spec == MISSING:
            return MISSING
    if not p.expect_op("}"):
        return MISSING
    if debug_text != "":
        values.append(N.make_constant(N.make_const_str(debug_text), ""))
    values.append(N.make_formattedvalue(expr, conversion, format_spec))
    return 1


def slice_debug_text(start: Tok, eq_tok: Tok) -> str:
    # the debug middle is the exact source text between the braces plus the
    # equals sign; single-line slices cover the common shape.
    if start.srow != eq_tok.erow:
        return ""
    line: str = start.line
    return line[start.scol + 1 : eq_tok.scol] + "="


def parse_format_spec(p: Parser, raw: int) -> int:
    # a format spec is itself a joined string: middles and nested
    # replacement fields up to the closing brace of the outer field.
    values: list[int] = []
    while not p.at_op("}"):
        if p.at_end():
            p.fail("unterminated format spec")
            return MISSING
        if p.kind() == "FSTRING_MIDDLE":
            mid = p.advance()
            text = decode_fstring_middle(mid.text, raw)
            if text != "":
                values.append(N.make_constant(N.make_const_str(text), ""))
            continue
        if p.at_op("{"):
            if parse_replacement_field(p, raw, values) == MISSING:
                return MISSING
            continue
        p.fail("unexpected token in format spec")
        return MISSING
    return N.make_joinedstr(values)


def parse_string_or_fstring_concat(p: Parser) -> int:
    # implicit concatenation mixing plain strings and f-strings: pieces
    # concatenate in order, adjacent constants merge, and any f-string
    # piece turns the whole into a JoinedStr.
    values: list[int] = []
    pending: str = ""
    any_fstring = False
    plain_is_bytes = 0
    while p.kind() == "STRING" or p.kind() == "FSTRING_START":
        if p.kind() == "FSTRING_START":
            any_fstring = True
            start_tok = p.advance()
            raw: int = fstring_is_raw(start_tok.text)
            while p.kind() != "FSTRING_END":
                if p.at_end():
                    p.fail("unterminated f-string")
                    return MISSING
                if p.kind() == "FSTRING_MIDDLE":
                    mid = p.advance()
                    pending += decode_fstring_middle(mid.text, raw)
                    continue
                if p.at_op("{"):
                    if pending != "":
                        values.append(N.make_constant(N.make_const_str(pending), ""))
                        pending = ""
                    if parse_replacement_field(p, raw, values) == MISSING:
                        return MISSING
                    continue
                p.fail("unexpected token in f-string")
                return MISSING
            p.advance()  # FSTRING_END
            continue
        tok = p.advance()
        if string_token_is_bytes(tok.text) == 1:
            plain_is_bytes = 1
        pending += parse_string_token(tok.text)
    if not any_fstring:
        if plain_is_bytes == 1:
            return N.make_constant(N.make_const_bytes(pending), "")
        return N.make_constant(N.make_const_str(pending), "")
    if pending != "":
        values.append(N.make_constant(N.make_const_str(pending), ""))
    return N.make_joinedstr(values)


def parse_atom(p: Parser) -> int:
    tok = p.peek()
    if tok.kind == "NAME":
        p.advance()
        if tok.text == "True":
            return N.make_constant(N.make_const_bool(True), "")
        if tok.text == "False":
            return N.make_constant(N.make_const_bool(False), "")
        if tok.text == "None":
            return N.make_constant(N.make_const_none(), "")
        return N.make_name(tok.text, N.make_load())
    if tok.kind == "NUMBER":
        p.advance()
        return N.make_constant(parse_number(tok.text), "")
    if tok.kind == "STRING" or tok.kind == "FSTRING_START":
        return parse_string_or_fstring_concat(p)
    if tok.kind == "OP":
        if tok.text == "...":
            p.advance()
            return N.make_constant(N.make_const_ellipsis(), "")
        if tok.text == "(":
            return parse_paren(p)
        if tok.text == "[":
            return parse_list(p)
        if tok.text == "{":
            return parse_brace(p)
    return p.fail("unexpected token '" + tok.text + "'")


def parse_display_item(p: Parser) -> int:
    if p.at_op("*"):
        p.advance()
        inner = parse_test(p)
        if inner == MISSING:
            return MISSING
        return N.make_starred(inner, N.make_load())
    return parse_test(p)


def parse_paren(p: Parser) -> int:
    # (), (x), (x,), (x, y), or a generator expression.
    p.advance()
    if p.at_op(")"):
        p.advance()
        return N.make_tuple([], N.make_load())
    first = parse_display_item(p)
    if first == MISSING:
        return MISSING
    if p.at_name("for") or p.at_name("async"):
        generators: list[int] = []
        if not parse_one_compfor(p, generators):
            return MISSING
        if not p.expect_op(")"):
            return MISSING
        return N.make_generatorexp(first, generators)
    if p.at_op(","):
        items: list[int] = [first]
        while p.at_op(","):
            p.advance()
            if p.at_op(")"):
                break
            item = parse_display_item(p)
            if item == MISSING:
                return MISSING
            items.append(item)
        if not p.expect_op(")"):
            return MISSING
        return N.make_tuple(items, N.make_load())
    if not p.expect_op(")"):
        return MISSING
    return first


def parse_list(p: Parser) -> int:
    p.advance()
    if p.at_op("]"):
        p.advance()
        return N.make_list([], N.make_load())
    first = parse_display_item(p)
    if first == MISSING:
        return MISSING
    if p.at_name("for") or p.at_name("async"):
        generators: list[int] = []
        if not parse_one_compfor(p, generators):
            return MISSING
        if not p.expect_op("]"):
            return MISSING
        return N.make_listcomp(first, generators)
    items: list[int] = [first]
    while p.at_op(","):
        p.advance()
        if p.at_op("]"):
            break
        item = parse_display_item(p)
        if item == MISSING:
            return MISSING
        items.append(item)
    if not p.expect_op("]"):
        return MISSING
    return N.make_list(items, N.make_load())


def parse_brace(p: Parser) -> int:
    # {} dict, {x} set, {x: y} dict, comprehensions of either.
    p.advance()
    if p.at_op("}"):
        p.advance()
        return N.make_dict([], [])
    if p.at_op("**"):
        return parse_dict_tail(p, [], [])
    first = parse_display_item(p)
    if first == MISSING:
        return MISSING
    if p.at_op(":"):
        return parse_dict_tail(p, [first], [], True)
    # set or set comprehension
    if p.at_name("for") or p.at_name("async"):
        generators: list[int] = []
        if not parse_one_compfor(p, generators):
            return MISSING
        if not p.expect_op("}"):
            return MISSING
        return N.make_setcomp(first, generators)
    items: list[int] = [first]
    while p.at_op(","):
        p.advance()
        if p.at_op("}"):
            break
        item = parse_display_item(p)
        if item == MISSING:
            return MISSING
        items.append(item)
    if not p.expect_op("}"):
        return MISSING
    return N.make_set(items)


def parse_dict_tail(p: Parser, keys: list[int], values: list[int], first_needs_value: bool = False) -> int:
    # keys list may carry one parsed key awaiting its value, or nothing when
    # the tail opened with **.
    while True:
        if first_needs_value:
            p.advance()  # the colon
            value = parse_test(p)
            if value == MISSING:
                return MISSING
            values.append(value)
            first_needs_value = False
        elif p.at_op("**"):
            p.advance()
            value = parse_test(p)
            if value == MISSING:
                return MISSING
            keys.append(MISSING)
            values.append(value)
        else:
            key = parse_test(p)
            if key == MISSING:
                return MISSING
            if not p.expect_op(":"):
                return MISSING
            value = parse_test(p)
            if value == MISSING:
                return MISSING
            keys.append(key)
            values.append(value)
        if not p.at_op(","):
            break
        p.advance()
        if p.at_op("}"):
            break
    # dict comprehensions only attach to a plain first pair; ** entries
    # refuse in CPython too (syntax error), here treated as ordinary dict.
    if p.at_name("for") or p.at_name("async"):
        generators: list[int] = []
        if not parse_one_compfor(p, generators):
            return MISSING
        if not p.expect_op("}"):
            return MISSING
        return N.make_dictcomp(keys[0], values[0], generators)
    if not p.expect_op("}"):
        return MISSING
    return N.make_dict(keys, values)


def parse_trailer(p: Parser, base: int) -> int:
    # trailers bind left to right off the atom.
    while True:
        if p.at_op("."):
            p.advance()
            tok = p.peek()
            if tok.kind != "NAME":
                p.fail("expected attribute name")
                return MISSING
            p.advance()
            base = N.make_attribute(base, tok.text, N.make_load())
        elif p.at_op("["):
            p.advance()
            sub = parse_subscript_items(p)
            if sub == MISSING:
                return MISSING
            if not p.expect_op("]"):
                return MISSING
            base = N.make_subscript(base, sub, N.make_load())
        elif p.at_op("("):
            base = parse_call(p, base)
            if base == MISSING:
                return MISSING
        else:
            return base
    return base


def parse_subscript_items(p: Parser) -> int:
    items: list[int] = []
    is_tuple = False
    while True:
        item = parse_slice_item(p)
        if item == MISSING:
            return MISSING
        items.append(item)
        if p.at_op(","):
            is_tuple = True
            p.advance()
            if p.at_op("]"):
                break
            continue
        break
    if len(items) == 1 and not is_tuple:
        return items[0]
    return N.make_tuple(items, N.make_load())


def parse_slice_item(p: Parser) -> int:
    # a[lower:upper:step] or a plain index.
    if p.at_op(":"):
        return parse_slice_after_lower(p, MISSING)
    first = parse_test(p)
    if first == MISSING:
        return MISSING
    if p.at_op(":"):
        return parse_slice_after_lower(p, first)
    return first


def parse_slice_after_lower(p: Parser, lower: int) -> int:
    p.advance()  # first colon
    upper: int = MISSING
    step: int = MISSING
    if not p.at_op(":") and not p.at_op("]") and not p.at_op(","):
        upper = parse_test(p)
        if upper == MISSING:
            return MISSING
    if p.at_op(":"):
        p.advance()
        if not p.at_op("]") and not p.at_op(","):
            step = parse_test(p)
            if step == MISSING:
                return MISSING
    return N.make_slice(lower, upper, step)


def parse_call(p: Parser, func: int) -> int:
    p.advance()  # (
    args: list[int] = []
    keywords: list[int] = []
    while not p.at_op(")"):
        if p.at_op("*"):
            p.advance()
            starred = parse_test(p)
            if starred == MISSING:
                return MISSING
            args.append(N.make_starred(starred, N.make_load()))
        elif p.at_op("**"):
            p.advance()
            kwvalue = parse_test(p)
            if kwvalue == MISSING:
                return MISSING
            keywords.append(N.make_keyword("", kwvalue))
        else:
            # keyword argument, generator expression argument, or plain.
            mark = p.pos
            if p.kind() == "NAME":
                name_tok = p.advance()
                if p.at_op("=") and not p.at_op("=="):
                    p.advance()
                    kwvalue = parse_test(p)
                    if kwvalue == MISSING:
                        return MISSING
                    keywords.append(N.make_keyword(name_tok.text, kwvalue))
                elif p.at_op(":="):
                    p.pos = mark
                    arg = parse_test(p)
                    if arg == MISSING:
                        return MISSING
                    args.append(arg)
                else:
                    p.pos = mark
                    arg = parse_test(p)
                    if arg == MISSING:
                        return MISSING
                    if p.at_name("for") or p.at_name("async"):
                        generators: list[int] = []
                        if not parse_one_compfor(p, generators):
                            return MISSING
                        args.append(N.make_generatorexp(arg, generators))
                    else:
                        args.append(arg)
            else:
                arg = parse_test(p)
                if arg == MISSING:
                    return MISSING
                if p.at_name("for") or p.at_name("async"):
                    generators = []
                    if not parse_one_compfor(p, generators):
                        return MISSING
                    args.append(N.make_generatorexp(arg, generators))
                else:
                    args.append(arg)
        if p.at_op(","):
            p.advance()
            continue
        break
    if not p.expect_op(")"):
        return MISSING
    return N.make_call(func, args, keywords)


def parse_primary(p: Parser) -> int:
    base = parse_atom(p)
    if base == MISSING:
        return MISSING
    if p.at_name("await"):
        # await binds tighter than the binary tiers but looser than the
        # trailer chain: await f(x) awaits the call, not the name.
        pass
    return parse_trailer(p, base)


def parse_await_or_primary(p: Parser) -> int:
    if p.at_name("await"):
        p.advance()
        inner = parse_primary(p)
        if inner == MISSING:
            return MISSING
        return N.make_await(inner)
    return parse_primary(p)


def parse_power(p: Parser) -> int:
    # power binds right; a unary on the left of ** parses inside it, and a
    # unary on the right stays outside: -x ** y is -(x ** y), x ** -y is x ** (-y).
    base = parse_await_or_primary(p)
    if base == MISSING:
        return MISSING
    if p.at_op("**"):
        p.advance()
        exponent = parse_factor(p)
        if exponent == MISSING:
            return MISSING
        return N.make_binop(base, N.make_pow(), exponent)
    return base


def parse_factor(p: Parser) -> int:
    if p.at_op("-"):
        p.advance()
        operand = parse_factor(p)
        if operand == MISSING:
            return MISSING
        if p.at_op("**"):
            # the power of a negated base belongs to the power, not the
            # negation: -(x) ** y never occurs; instead -x ** y is parsed
            # with the power inside the negation.
            pass
        return N.make_unaryop(N.make_usub(), fold_power(p, operand))
    if p.at_op("+"):
        p.advance()
        operand = parse_factor(p)
        if operand == MISSING:
            return MISSING
        return N.make_unaryop(N.make_uadd(), fold_power(p, operand))
    if p.at_op("~"):
        p.advance()
        operand = parse_factor(p)
        if operand == MISSING:
            return MISSING
        return N.make_unaryop(N.make_invert(), fold_power(p, operand))
    return parse_power(p)


def fold_power(p: Parser, operand: int) -> int:
    # after a unary sign, a following ** binds inside the unary's operand.
    if p.at_op("**"):
        p.advance()
        exponent = parse_factor(p)
        if exponent == MISSING:
            return operand
        return N.make_binop(operand, N.make_pow(), exponent)
    return operand


def parse_term(p: Parser) -> int:
    left = parse_factor(p)
    if left == MISSING:
        return MISSING
    while p.kind() == "OP" and is_term_op(p.text()):
        optext = p.advance().text
        right = parse_factor(p)
        if right == MISSING:
            return MISSING
        left = N.make_binop(left, binop_kind(optext), right)
    return left


def binop_kind(text: str) -> int:
    if text == "+":
        return N.make_add()
    if text == "-":
        return N.make_sub()
    if text == "*":
        return N.make_mult()
    if text == "/":
        return N.make_div()
    if text == "//":
        return N.make_floordiv()
    if text == "%":
        return N.make_mod()
    if text == "@":
        return N.make_matmult()
    if text == "<<":
        return N.make_lshift()
    if text == ">>":
        return N.make_rshift()
    if text == "|":
        return N.make_bitor()
    if text == "^":
        return N.make_bitxor()
    return N.make_bitand()


def parse_arith(p: Parser) -> int:
    left = parse_term(p)
    if left == MISSING:
        return MISSING
    while p.kind() == "OP" and is_arith_op(p.text()):
        optext = p.advance().text
        right = parse_term(p)
        if right == MISSING:
            return MISSING
        left = N.make_binop(left, binop_kind(optext), right)
    return left


def parse_shift(p: Parser) -> int:
    left = parse_arith(p)
    if left == MISSING:
        return MISSING
    while p.kind() == "OP" and is_shift_op(p.text()):
        optext = p.advance().text
        right = parse_arith(p)
        if right == MISSING:
            return MISSING
        left = N.make_binop(left, binop_kind(optext), right)
    return left


def parse_bitand(p: Parser) -> int:
    left = parse_shift(p)
    if left == MISSING:
        return MISSING
    while p.at_op("&"):
        p.advance()
        right = parse_shift(p)
        if right == MISSING:
            return MISSING
        left = N.make_binop(left, N.make_bitand(), right)
    return left


def parse_bitxor(p: Parser) -> int:
    left = parse_bitand(p)
    if left == MISSING:
        return MISSING
    while p.at_op("^"):
        p.advance()
        right = parse_bitand(p)
        if right == MISSING:
            return MISSING
        left = N.make_binop(left, N.make_bitxor(), right)
    return left


def parse_bitor(p: Parser) -> int:
    left = parse_bitxor(p)
    if left == MISSING:
        return MISSING
    while p.at_op("|"):
        p.advance()
        right = parse_bitxor(p)
        if right == MISSING:
            return MISSING
        left = N.make_binop(left, N.make_bitor(), right)
    return left


def parse_comparison(p: Parser) -> int:
    left = parse_bitor(p)
    if left == MISSING:
        return MISSING
    ops: list[int] = []
    comparators: list[int] = []
    while True:
        op = parse_cmp_op(p)
        if op == MISSING:
            break
        right = parse_bitor(p)
        if right == MISSING:
            return MISSING
        ops.append(op)
        comparators.append(right)
    if len(ops) == 0:
        return left
    return N.make_compare(left, ops, comparators)


def parse_cmp_op(p: Parser) -> int:
    tok = p.peek()
    if tok.kind == "OP" and is_eq_op(tok.text):
        p.advance()
        if tok.text == "==":
            return N.make_eq()
        if tok.text == "!=":
            return N.make_noteq()
        if tok.text == "<=":
            return N.make_lte()
        if tok.text == ">=":
            return N.make_gte()
        if tok.text == "<":
            return N.make_lt()
        return N.make_gt()
    if tok.kind == "NAME":
        if tok.text == "in":
            p.advance()
            return N.make_in()
        if tok.text == "is":
            p.advance()
            if p.at_name("not"):
                p.advance()
                return N.make_isnot()
            return N.make_is()
        if tok.text == "not":
            mark = p.pos
            p.advance()
            if p.at_name("in"):
                p.advance()
                return N.make_notin()
            p.pos = mark
    return MISSING


def parse_not_test(p: Parser) -> int:
    if p.at_name("not"):
        p.advance()
        operand = parse_not_test(p)
        if operand == MISSING:
            return MISSING
        return N.make_unaryop(N.make_not(), operand)
    return parse_comparison(p)


def parse_and_test(p: Parser) -> int:
    left = parse_not_test(p)
    if left == MISSING:
        return MISSING
    if not p.at_name("and"):
        return left
    values: list[int] = [left]
    while p.at_name("and"):
        p.advance()
        right = parse_not_test(p)
        if right == MISSING:
            return MISSING
        values.append(right)
    return N.make_boolop(N.make_and(), values)


def parse_or_test(p: Parser) -> int:
    left = parse_and_test(p)
    if left == MISSING:
        return MISSING
    if not p.at_name("or"):
        return left
    values: list[int] = [left]
    while p.at_name("or"):
        p.advance()
        right = parse_and_test(p)
        if right == MISSING:
            return MISSING
        values.append(right)
    return N.make_boolop(N.make_or(), values)


def parse_yield(p: Parser) -> int:
    p.advance()
    if p.at_name("from"):
        p.advance()
        inner = parse_test(p)
        if inner == MISSING:
            return MISSING
        return N.make_yieldfrom(inner)
    # a bare yield or one with a testlist value.
    tok = p.peek()
    if (
        tok.kind == "NEWLINE"
        or tok.kind == "DEDENT"
        or tok.kind == "ENDMARKER"
        or p.at_op(")")
        or p.at_op("]")
        or p.at_op("}")
        or p.at_op(",")
        or p.at_op(";")
        or p.at_op("=")
    ):
        return N.make_yield(MISSING)
    value = parse_testlist(p)
    if value == MISSING:
        return MISSING
    return N.make_yield(value)


def parse_test(p: Parser) -> int:
    # the conditional expression, lambda, yield, or plain or_test.
    if p.at_name("lambda"):
        return parse_lambda(p)
    if p.at_name("yield"):
        return parse_yield(p)
    body = parse_or_test(p)
    if body == MISSING:
        return MISSING
    if p.at_name("if"):
        p.advance()
        cond = parse_or_test(p)
        if cond == MISSING:
            return MISSING
        if not p.at_name("else"):
            p.fail("expected 'else' in conditional expression")
            return MISSING
        p.advance()
        orelse = parse_test(p)
        if orelse == MISSING:
            return MISSING
        return N.make_ifexp(cond, body, orelse)
    if p.at_op(":="):
        p.advance()
        value = parse_test(p)
        if value == MISSING:
            return MISSING
        if N.KIND[body] == N.KIND_NAME:
            to_store(body)
            return N.make_namedexpr(body, value)
        p.fail("named expression target must be a name")
        return MISSING
    return body


def parse_lambda(p: Parser) -> int:
    p.advance()
    args = parse_lambda_args(p)
    if args == MISSING:
        return MISSING
    if not p.expect_op(":"):
        return MISSING
    body = parse_test(p)
    if body == MISSING:
        return MISSING
    return N.make_lambda(args, body)


def parse_lambda_args(p: Parser) -> int:
    # the simple lambda parameter shape: positional params with optional
    # defaults, *args, **kwargs. No annotations, no posonly markers beyond
    # what the bare grammar allows.
    posonly: list[int] = []
    regular: list[int] = []
    defaults: list[int] = []
    vararg: int = MISSING
    kwarg: int = MISSING
    kwonly: list[int] = []
    kw_defaults: list[int] = []
    seen_star = False
    while not p.at_op(":"):
        if p.at_op("*"):
            p.advance()
            seen_star = True
            if p.kind() == "NAME":
                tok = p.advance()
                vararg = N.make_arg(tok.text, MISSING, "")
        elif p.at_op("**"):
            p.advance()
            tok = p.peek()
            if tok.kind != "NAME":
                p.fail("expected **kwargs name")
                return MISSING
            p.advance()
            kwarg = N.make_arg(tok.text, MISSING, "")
        elif p.kind() == "NAME":
            tok = p.advance()
            arg = N.make_arg(tok.text, MISSING, "")
            default: int = MISSING
            if p.at_op("="):
                p.advance()
                default = parse_or_test(p)
                if default == MISSING:
                    return MISSING
            if seen_star:
                kwonly.append(arg)
                kw_defaults.append(default)
            else:
                regular.append(arg)
                if default != MISSING:
                    defaults.append(default)
        else:
            p.fail("unexpected token in lambda parameters")
            return MISSING
        if p.at_op(","):
            p.advance()
            continue
        break
    return N.make_arguments(posonly, regular, vararg, kwonly, kw_defaults, kwarg, defaults)


def to_store(node: int) -> None:
    # assignment targets rewrite their context in place: Name, Attribute
    # and Subscript take Store directly, Tuple, List and Starred recurse.
    # CPython validates target validity at compile time, not parse time, so
    # the parser rewrites whatever shape the target grammar produced.
    store = N.make_store()
    kind = N.KIND[node]
    if kind == N.KIND_NAME:
        N.set_name_ctx(node, store)
        return
    if kind == N.KIND_ATTRIBUTE:
        N.set_attribute_ctx(node, store)
        return
    if kind == N.KIND_SUBSCRIPT:
        N.set_subscript_ctx(node, store)
        return
    if kind == N.KIND_STARRED:
        N.set_starred_ctx(node, store)
        to_store(N.get_starred_value(node))
        return
    if kind == N.KIND_LIST:
        N.set_list_ctx(node, store)
        for child in N.get_list_elts(node):
            to_store(child)
        return
    if kind == N.KIND_TUPLE:
        N.set_tuple_ctx(node, store)
        for child in N.get_tuple_elts(node):
            to_store(child)
        return


def try_parse_match(p: Parser) -> int:
    # `match` is a soft keyword: it only heads a match statement when the
    # subject expression is followed by a colon opening an indented case
    # block. Anything else (assignment, call, annotation) falls back to the
    # simple-statement parse with the position restored; the speculative
    # nodes stay in the tables unreferenced, which is harmless.
    mark = p.pos
    p.advance()
    subject = parse_testlist(p)
    if subject == MISSING or not p.at_op(":"):
        p.pos = mark
        p.error = ""
        return MISSING
    # a match requires the indented block form; inline bodies are invalid
    # in CPython too, so no inline-suite branch here.
    p.advance()  # the colon
    if p.kind() != "NEWLINE":
        p.pos = mark
        p.error = ""
        return MISSING
    p.advance()
    if p.kind() != "INDENT":
        p.pos = mark
        p.error = ""
        return MISSING
    p.advance()
    cases: list[int] = []
    while p.kind() != "DEDENT" and not p.at_end():
        if p.kind() == "NEWLINE":
            p.advance()
            continue
        if not p.at_name("case"):
            p.fail("expected 'case'")
            return MISSING
        p.advance()
        pattern = parse_pattern(p)
        if pattern == MISSING:
            return MISSING
        guard: int = MISSING
        if p.at_name("if"):
            p.advance()
            guard = parse_test(p)
            if guard == MISSING:
                return MISSING
        body: list[int] = parse_suite(p)
        if p.error != "":
            return MISSING
        cases.append(N.make_match_case(pattern, guard, body))
    if p.kind() == "DEDENT":
        p.advance()
    return N.make_match(subject, cases)


def parse_pattern(p: Parser) -> int:
    # or-pattern with the optional trailing `as name` binding.
    first = parse_or_pattern(p)
    if first == MISSING:
        return MISSING
    if p.at_name("as"):
        p.advance()
        tok = p.peek()
        if tok.kind != "NAME":
            p.fail("expected name after as")
            return MISSING
        p.advance()
        return N.make_matchas(first, tok.text)
    return first


def parse_or_pattern(p: Parser) -> int:
    first = parse_closed_pattern(p)
    if first == MISSING:
        return MISSING
    if not p.at_op("|"):
        return first
    patterns: list[int] = [first]
    while p.at_op("|"):
        p.advance()
        item = parse_closed_pattern(p)
        if item == MISSING:
            return MISSING
        patterns.append(item)
    return N.make_matchor(patterns)


def parse_closed_pattern(p: Parser) -> int:
    tok = p.peek()
    if tok.kind == "NUMBER":
        p.advance()
        return N.make_matchvalue(N.make_constant(parse_number(tok.text), ""))
    if tok.kind == "STRING":
        node = parse_strings(p)
        return N.make_matchvalue(node)
    if tok.kind == "OP":
        if tok.text == "[":
            return parse_sequence_pattern(p, "[", "]")
        if tok.text == "(":
            return parse_sequence_pattern(p, "(", ")")
        if tok.text == "{":
            return parse_mapping_pattern(p)
        if tok.text == "-":
            p.advance()
            ntok = p.peek()
            if ntok.kind != "NUMBER":
                p.fail("expected number after - in pattern")
                return MISSING
            p.advance()
            inner = N.make_constant(parse_number(ntok.text), "")
            return N.make_matchvalue(N.make_unaryop(N.make_usub(), inner))
    if tok.kind == "NAME":
        if tok.text == "None":
            p.advance()
            return N.make_matchsingleton(N.make_const_none())
        if tok.text == "True":
            p.advance()
            return N.make_matchsingleton(N.make_const_bool(True))
        if tok.text == "False":
            p.advance()
            return N.make_matchsingleton(N.make_const_bool(False))
        if tok.text == "_":
            p.advance()
            return N.make_matchas(MISSING, "")
        # dotted names are value patterns, a following paren makes a class
        # pattern, anything else is a capture.
        p.advance()
        base = N.make_name(tok.text, N.make_load())
        while p.at_op("."):
            p.advance()
            ntok = p.peek()
            if ntok.kind != "NAME":
                p.fail("expected attribute name in pattern")
                return MISSING
            p.advance()
            base = N.make_attribute(base, ntok.text, N.make_load())
        if p.at_op("("):
            return parse_class_pattern(p, base)
        if N.KIND[base] == N.KIND_ATTRIBUTE:
            return N.make_matchvalue(base)
        # a bare capture: rewrite the name node into the pattern form.
        return N.make_matchas(MISSING, N.get_name_id(base))
    return p.fail("unexpected token in pattern")


def parse_sequence_pattern(p: Parser, opener: str, closer: str) -> int:
    p.advance()
    patterns: list[int] = []
    while not p.at_op(closer):
        if p.at_op("*"):
            p.advance()
            name: str = ""
            if p.kind() == "NAME" and not p.at_name("_"):
                name = p.advance().text
                patterns.append(N.make_matchstar(name))
            else:
                if p.at_name("_"):
                    p.advance()
                patterns.append(N.make_matchstar(""))
        else:
            item = parse_pattern(p)
            if item == MISSING:
                return MISSING
            patterns.append(item)
        if p.at_op(","):
            p.advance()
            continue
        break
    if not p.expect_op(closer):
        return MISSING
    if len(patterns) == 1 and closer == ")" and not saw_comma_before_close(p):
        return patterns[0]
    return N.make_matchsequence(patterns)


def saw_comma_before_close(p: Parser) -> bool:
    # the tuple/paren disambiguation rides on trailing commas; the simple
    # approximation treats every parenthesized single as a group, which the
    # corpus ratchet measures.
    return False


def parse_mapping_pattern(p: Parser) -> int:
    p.advance()  # {
    keys: list[int] = []
    patterns: list[int] = []
    rest: str = ""
    while not p.at_op("}"):
        if p.at_op("**"):
            p.advance()
            ntok = p.peek()
            if ntok.kind != "NAME":
                p.fail("expected name after ** in mapping pattern")
                return MISSING
            p.advance()
            rest = ntok.text
        else:
            key = parse_bitor(p)
            if key == MISSING:
                return MISSING
            if not p.expect_op(":"):
                return MISSING
            sub = parse_pattern(p)
            if sub == MISSING:
                return MISSING
            keys.append(key)
            patterns.append(sub)
        if p.at_op(","):
            p.advance()
            continue
        break
    if not p.expect_op("}"):
        return MISSING
    return N.make_matchmapping(keys, patterns, rest)


def parse_class_pattern(p: Parser, cls: int) -> int:
    p.advance()  # (
    patterns: list[int] = []
    kwd_attrs: list[str] = []
    kwd_patterns: list[int] = []
    while not p.at_op(")"):
        mark = p.pos
        nxt_is_eq = (
            p.pos + 1 < len(p.tokens) and p.tokens[p.pos + 1].kind == "OP" and p.tokens[p.pos + 1].text == "="
        )
        if p.kind() == "NAME" and nxt_is_eq:
            ntok = p.advance()
            p.advance()
            sub = parse_pattern(p)
            if sub == MISSING:
                return MISSING
            kwd_attrs.append(ntok.text)
            kwd_patterns.append(sub)
        else:
            p.pos = mark
            sub = parse_pattern(p)
            if sub == MISSING:
                return MISSING
            patterns.append(sub)
        if p.at_op(","):
            p.advance()
            continue
        break
    if not p.expect_op(")"):
        return MISSING
    return N.make_matchclass(cls, patterns, kwd_attrs, kwd_patterns)


def try_parse_type_alias(p: Parser) -> int:
    # `type` is a soft keyword: it heads a type alias only in the exact
    # `type NAME [params] = value` shape; anything else falls back.
    mark = p.pos
    p.advance()
    ntok = p.peek()
    if ntok.kind != "NAME":
        p.pos = mark
        return MISSING
    p.advance()
    name = N.make_name(ntok.text, N.make_load())
    type_params: list[int] = []
    if p.at_op("["):
        type_params = parse_type_params(p)
        if p.error != "":
            p.pos = mark
            p.error = ""
            return MISSING
    if not p.at_op("="):
        p.pos = mark
        return MISSING
    p.advance()
    value = parse_test(p)
    if value == MISSING:
        return MISSING
    to_store(name)
    return N.make_typealias(name, type_params, value)


def parse_type_params(p: Parser) -> list[int]:
    # [T, T: bound, T = default, *Ts, **P]
    p.advance()
    params: list[int] = []
    while not p.at_op("]"):
        if p.at_op("*"):
            p.advance()
            ntok = p.peek()
            if ntok.kind != "NAME":
                p.fail("expected TypeVarTuple name")
                return params
            p.advance()
            default: int = MISSING
            if p.at_op("="):
                p.advance()
                default = parse_test(p)
            params.append(N.make_typevartuple(ntok.text, default))
        elif p.at_op("**"):
            p.advance()
            ntok = p.peek()
            if ntok.kind != "NAME":
                p.fail("expected ParamSpec name")
                return params
            p.advance()
            default = MISSING
            if p.at_op("="):
                p.advance()
                default = parse_test(p)
            params.append(N.make_paramspec(ntok.text, default))
        elif p.kind() == "NAME":
            ntok = p.advance()
            bound: int = MISSING
            default = MISSING
            if p.at_op(":"):
                p.advance()
                bound = parse_test(p)
                if bound == MISSING:
                    return params
            if p.at_op("="):
                p.advance()
                default = parse_test(p)
            params.append(N.make_typevar(ntok.text, bound, default))
        else:
            p.fail("unexpected token in type parameters")
            return params
        if p.at_op(","):
            p.advance()
            continue
        break
    if not p.expect_op("]"):
        return params
    return params


def parse_suite(p: Parser) -> list[int]:
    # after the colon: either small statements inline on the same line, or
    # NEWLINE INDENT block DEDENT.
    if not p.expect_op(":"):
        return []
    if p.kind() == "NEWLINE":
        p.advance()
        if p.kind() == "INDENT":
            p.advance()
            body: list[int] = parse_statements_until(p, "DEDENT")
            if p.kind() == "DEDENT":
                p.advance()
            return body
        # an empty line then content: CPython requires the indent.
        p.fail("expected an indented block")
        return []
    # inline form: small statements to the newline.
    return parse_statements_until(p, "NEWLINE")


def parse_if(p: Parser) -> int:
    p.advance()
    test = parse_test(p)
    if test == MISSING:
        return MISSING
    body: list[int] = parse_suite(p)
    if p.error != "":
        return MISSING
    orelse: list[int] = []
    if p.at_name("elif"):
        nested = parse_if(p)
        if nested == MISSING:
            return MISSING
        orelse.append(nested)
    elif p.at_name("else"):
        p.advance()
        orelse = parse_suite(p)
    return N.make_if(test, body, orelse)


def parse_while(p: Parser) -> int:
    p.advance()
    test = parse_test(p)
    if test == MISSING:
        return MISSING
    body: list[int] = parse_suite(p)
    if p.error != "":
        return MISSING
    orelse: list[int] = []
    if p.at_name("else"):
        p.advance()
        orelse = parse_suite(p)
    return N.make_while(test, body, orelse)


def parse_for(p: Parser, is_async: int) -> int:
    p.advance()
    target = parse_target_list(p)
    if target == MISSING:
        return MISSING
    to_store(target)
    if not p.at_name("in"):
        p.fail("expected 'in'")
        return MISSING
    p.advance()
    iter_expr = parse_testlist(p)
    if iter_expr == MISSING:
        return MISSING
    body: list[int] = parse_suite(p)
    if p.error != "":
        return MISSING
    orelse: list[int] = []
    if p.at_name("else"):
        p.advance()
        orelse = parse_suite(p)
    if is_async == 1:
        return N.make_asyncfor(target, iter_expr, body, orelse, "")
    return N.make_for(target, iter_expr, body, orelse, "")


def parse_async(p: Parser) -> int:
    p.advance()
    if p.at_name("def"):
        return parse_def(p, [], 1)
    if p.at_name("for"):
        return parse_for(p, 1)
    if p.at_name("with"):
        return parse_with(p, 1)
    p.fail("expected def, for or with after async")
    return MISSING


def parse_decorated(p: Parser) -> int:
    decorators: list[int] = []
    while p.at_op("@"):
        p.advance()
        dec = parse_bitor(p)
        if dec == MISSING:
            return MISSING
        decorators.append(dec)
        if p.kind() == "NEWLINE":
            p.advance()
    if p.at_name("def"):
        return parse_def(p, decorators, 0)
    if p.at_name("class"):
        return parse_class(p, decorators)
    if p.at_name("async"):
        p.advance()
        if p.at_name("def"):
            return parse_def(p, decorators, 1)
    p.fail("expected def or class after decorator")
    return MISSING


def parse_def(p: Parser, decorators: list[int], is_async: int) -> int:
    p.advance()
    tok = p.peek()
    if tok.kind != "NAME":
        p.fail("expected function name")
        return MISSING
    p.advance()
    name: str = tok.text
    type_params: list[int] = []
    if p.at_op("["):
        type_params = parse_type_params(p)
    if not p.expect_op("("):
        return MISSING
    args = parse_params(p)
    if args == MISSING:
        return MISSING
    if not p.expect_op(")"):
        return MISSING
    returns: int = MISSING
    if p.at_op("->"):
        p.advance()
        returns = parse_test(p)
        if returns == MISSING:
            return MISSING
    body: list[int] = parse_suite(p)
    if p.error != "":
        return MISSING
    if is_async == 1:
        return N.make_asyncfunctiondef(name, args, body, decorators, returns, "", type_params)
    return N.make_functiondef(name, args, body, decorators, returns, "", type_params)


def parse_params(p: Parser) -> int:
    # the full parameter shape: posonly/args with defaults, vararg, kwonly
    # with their defaults, kwarg. The `/` and bare `*` markers shift the
    # partitioning exactly the way CPython's grammar does.
    posonly: list[int] = []
    regular: list[int] = []
    defaults: list[int] = []
    vararg: int = MISSING
    kwarg: int = MISSING
    kwonly: list[int] = []
    kw_defaults: list[int] = []
    seen_star = False
    default_count = 0
    while not p.at_op(")"):
        if p.at_op("/"):
            p.advance()
            # everything before the slash is posonly: shift the regular
            # list accumulated so far, keeping the default alignment at the
            # tail of the combined positional sequence.
            posonly = regular
            regular = []
        elif p.at_op("*"):
            p.advance()
            seen_star = True
            if p.kind() == "NAME":
                ntok = p.advance()
                ann: int = MISSING
                if p.at_op(":"):
                    p.advance()
                    ann = parse_test(p)
                    if ann == MISSING:
                        return MISSING
                vararg = N.make_arg(ntok.text, ann, "")
        elif p.at_op("**"):
            p.advance()
            ntok = p.peek()
            if ntok.kind != "NAME":
                p.fail("expected parameter name after **")
                return MISSING
            p.advance()
            ann = MISSING
            if p.at_op(":"):
                p.advance()
                ann = parse_test(p)
                if ann == MISSING:
                    return MISSING
            kwarg = N.make_arg(ntok.text, ann, "")
        elif p.kind() == "NAME":
            ntok = p.advance()
            ann = MISSING
            if p.at_op(":") and not p.at_op(":="):
                p.advance()
                ann = parse_test(p)
                if ann == MISSING:
                    return MISSING
            type_comment = ""
            arg = N.make_arg(ntok.text, ann, type_comment)
            default: int = MISSING
            if p.at_op("="):
                p.advance()
                default = parse_test(p)
                if default == MISSING:
                    return MISSING
            if seen_star:
                kwonly.append(arg)
                kw_defaults.append(default)
            else:
                regular.append(arg)
                if default != MISSING:
                    default_count += 1
                    defaults.append(default)
        else:
            p.fail("unexpected token in parameters")
            return MISSING
        if p.at_op(","):
            p.advance()
            continue
        break
    # defaults align to the tail of posonly+args combined; since the node
    # splits them, the tail-count works out identically because posonly is
    # a prefix. With everything before `/` in posonly, the defaults still
    # trail the combined sequence, which is exactly what the flat list
    # records. No adjustment needed: the ASDL stores defaults flat.
    return N.make_arguments(posonly, regular, vararg, kwonly, kw_defaults, kwarg, defaults)


def parse_class(p: Parser, decorators: list[int]) -> int:
    p.advance()
    tok = p.peek()
    if tok.kind != "NAME":
        p.fail("expected class name")
        return MISSING
    p.advance()
    name: str = tok.text
    type_params: list[int] = []
    if p.at_op("["):
        type_params = parse_type_params(p)
    bases: list[int] = []
    keywords: list[int] = []
    if p.at_op("("):
        p.advance()
        while not p.at_op(")"):
            nxt_is_eq = (
                p.pos + 1 < len(p.tokens) and p.tokens[p.pos + 1].text == "=" and p.tokens[p.pos + 1].kind == "OP"
            )
            if p.kind() == "NAME" and nxt_is_eq:
                ntok = p.advance()
                p.advance()
                value = parse_test(p)
                if value == MISSING:
                    return MISSING
                keywords.append(N.make_keyword(ntok.text, value))
            else:
                base = parse_test(p)
                if base == MISSING:
                    return MISSING
                bases.append(base)
            if p.at_op(","):
                p.advance()
                if p.at_op(")"):
                    break
                continue
            break
        if not p.expect_op(")"):
            return MISSING
    body: list[int] = parse_suite(p)
    if p.error != "":
        return MISSING
    return N.make_classdef(name, bases, keywords, body, decorators, type_params)


def parse_with(p: Parser, is_async: int) -> int:
    p.advance()
    items: list[int] = []
    # The parenthesized multi-item form (py3.10+): `with (item, item):` —
    # the closing paren followed directly by the colon, each item carrying
    # its own `as`. When the paren close is not the colon the parens are
    # ordinary grouping (or a tuple context manager), so speculation falls
    # back to the classic parse.
    if p.at_op("("):
        mark = p.pos
        p.advance()
        paren_items: list[int] = []
        ok = True
        while ok:
            ctx = parse_test(p)
            if ctx == MISSING:
                ok = False
                break
            optvars: int = MISSING
            if p.at_name("as"):
                p.advance()
                target = parse_bitor(p)
                if target == MISSING:
                    ok = False
                    break
                to_store(target)
                optvars = target
            paren_items.append(N.make_withitem(ctx, optvars))
            if p.at_op(","):
                p.advance()
                if p.at_op(")"):
                    break
                continue
            break
        if ok and p.at_op(")"):
            p.advance()
            if p.at_op(":") and len(paren_items) > 0:
                body: list[int] = parse_suite(p)
                if p.error != "":
                    return MISSING
                if is_async == 1:
                    return N.make_asyncwith(paren_items, body, "")
                return N.make_with(paren_items, body, "")
        p.pos = mark
        p.error = ""
    while True:
        ctx = parse_test(p)
        if ctx == MISSING:
            return MISSING
        optvars: int = MISSING
        if p.at_name("as"):
            p.advance()
            target = parse_bitor(p)
            if target == MISSING:
                return MISSING
            to_store(target)
            optvars = target
        items.append(N.make_withitem(ctx, optvars))
        if p.at_op(","):
            p.advance()
            continue
        break
    body: list[int] = parse_suite(p)
    if p.error != "":
        return MISSING
    if is_async == 1:
        return N.make_asyncwith(items, body, "")
    return N.make_with(items, body, "")


def parse_try(p: Parser) -> int:
    p.advance()
    body: list[int] = parse_suite(p)
    if p.error != "":
        return MISSING
    handlers: list[int] = []
    is_star = False
    while p.at_name("except"):
        p.advance()
        if p.at_op("*"):
            p.advance()
            is_star = True
        typ: int = MISSING
        name: str = ""
        if not p.at_op(":"):
            typ = parse_test(p)
            if typ == MISSING:
                return MISSING
            if p.at_name("as"):
                p.advance()
                ntok = p.peek()
                if ntok.kind != "NAME":
                    p.fail("expected exception name")
                    return MISSING
                p.advance()
                name = ntok.text
        hbody: list[int] = parse_suite(p)
        if p.error != "":
            return MISSING
        handlers.append(N.make_excepthandler(typ, name, hbody))
    orelse: list[int] = []
    finalbody: list[int] = []
    if len(handlers) > 0 and p.at_name("else"):
        p.advance()
        orelse = parse_suite(p)
    if p.at_name("finally"):
        p.advance()
        finalbody = parse_suite(p)
    if len(handlers) == 0 and len(finalbody) == 0:
        p.fail("expected except or finally")
        return MISSING
    if is_star:
        return N.make_trystar(body, handlers, orelse, finalbody)
    return N.make_try(body, handlers, orelse, finalbody)


def to_del(node: int) -> None:
    # del targets take the Del context: same recursion shape as Store.
    deleter = N.make_del()
    kind = N.KIND[node]
    if kind == N.KIND_NAME:
        N.set_name_ctx(node, deleter)
        return
    if kind == N.KIND_ATTRIBUTE:
        N.set_attribute_ctx(node, deleter)
        return
    if kind == N.KIND_SUBSCRIPT:
        N.set_subscript_ctx(node, deleter)
        return
    if kind == N.KIND_STARRED:
        N.set_starred_ctx(node, deleter)
        to_del(N.get_starred_value(node))
        return
    if kind == N.KIND_LIST:
        N.set_list_ctx(node, deleter)
        for child in N.get_list_elts(node):
            to_del(child)
        return
    if kind == N.KIND_TUPLE:
        N.set_tuple_ctx(node, deleter)
        for child in N.get_tuple_elts(node):
            to_del(child)
        return


def parse_import(p: Parser) -> int:
    names: list[int] = []
    while True:
        dotted: str = parse_dotted_name(p)
        if dotted == "":
            return MISSING
        asname: str = ""
        if p.at_name("as"):
            p.advance()
            ntok = p.peek()
            if ntok.kind != "NAME":
                p.fail("expected import alias")
                return MISSING
            p.advance()
            asname = ntok.text
        names.append(N.make_alias(dotted, asname))
        if p.at_op(","):
            p.advance()
            continue
        break
    return N.make_import(names)


def parse_dotted_name(p: Parser) -> str:
    if p.kind() != "NAME":
        p.fail("expected module name")
        return ""
    out: str = p.advance().text
    while p.at_op("."):
        p.advance()
        if p.kind() != "NAME":
            p.fail("expected name after dot")
            return ""
        out += "." + p.advance().text
    return out


def parse_importfrom(p: Parser) -> int:
    level: int = 0
    while p.at_op("."):
        p.advance()
        level += 1
    module: str = ""
    if p.kind() == "NAME" and not p.at_name("import"):
        module = parse_dotted_name(p)
    elif level == 0:
        p.fail("expected module name after from")
        return MISSING
    if not p.at_name("import"):
        p.fail("expected import")
        return MISSING
    p.advance()
    names: list[int] = []
    if p.at_op("*"):
        p.advance()
        names.append(N.make_alias("*", ""))
        return N.make_importfrom(module, names, level)
    parenthesized = False
    if p.at_op("("):
        p.advance()
        parenthesized = True
    while True:
        if parenthesized:
            p.skip_nl()
        if p.kind() != "NAME":
            break
        ntok = p.advance()
        asname: str = ""
        if p.at_name("as"):
            p.advance()
            atok = p.peek()
            if atok.kind != "NAME":
                p.fail("expected alias name")
                return MISSING
            p.advance()
            asname = atok.text
        names.append(N.make_alias(ntok.text, asname))
        if parenthesized:
            p.skip_nl()
        if p.at_op(","):
            p.advance()
            continue
        break
    if parenthesized:
        p.skip_nl()
        if not p.expect_op(")"):
            return MISSING
    return N.make_importfrom(module, names, level)


def parse_module_statements(p: Parser) -> int:
    body: list[int] = parse_statements_until(p, "ENDMARKER")
    if p.error != "":
        return MISSING
    return N.make_module(body, [])


def parse_statements_until(p: Parser, terminator: str) -> list[int]:
    # statements up to the terminator token kind (ENDMARKER or DEDENT).
    # semicolons are plain separators here: each small statement is its own
    # body entry whether it ended at a newline or a semicolon.
    body: list[int] = []
    while p.kind() != terminator:
        if p.kind() == "NEWLINE" or p.kind() == "NL" or p.kind() == "COMMENT":
            p.advance()
            continue
        if p.at_op(";"):
            p.advance()
            continue
        if p.at_end():
            break
        stmt = parse_statement(p)
        if stmt == MISSING:
            return body
        body.append(stmt)
    return body


def parse_statement(p: Parser) -> int:
    tok = p.peek()
    if tok.kind == "NAME":
        if tok.text == "if":
            return parse_if(p)
        if tok.text == "while":
            return parse_while(p)
        if tok.text == "for":
            return parse_for(p, 0)
        if tok.text == "def":
            return parse_def(p, [], 0)
        if tok.text == "class":
            return parse_class(p, [])
        if tok.text == "with":
            return parse_with(p, 0)
        if tok.text == "try":
            return parse_try(p)
        if tok.text == "async":
            return parse_async(p)

    if p.at_op("@"):
        return parse_decorated(p)
    if tok.kind == "NAME" and tok.text == "match":
        matched = try_parse_match(p)
        if matched != MISSING:
            return matched
    if tok.kind == "NAME" and tok.text == "type":
        aliased = try_parse_type_alias(p)
        if aliased != MISSING:
            return aliased
    return parse_small(p)


def parse_small(p: Parser) -> int:
    tok = p.peek()
    if tok.kind == "NAME":
        if tok.text == "pass":
            p.advance()
            return N.make_pass()
        if tok.text == "break":
            p.advance()
            return N.make_break()
        if tok.text == "continue":
            p.advance()
            return N.make_continue()
        if tok.text == "return":
            p.advance()
            if p.kind() == "NEWLINE" or p.at_end() or p.kind() == "DEDENT" or p.at_op(";"):
                return N.make_return(MISSING)
            return N.make_return(parse_testlist(p))
        if tok.text == "raise":
            p.advance()
            if p.kind() == "NEWLINE" or p.at_end() or p.kind() == "DEDENT" or p.at_op(";"):
                return N.make_raise(MISSING, MISSING)
            exc = parse_test(p)
            if exc == MISSING:
                return MISSING
            cause: int = MISSING
            if p.at_name("from"):
                p.advance()
                cause = parse_test(p)
                if cause == MISSING:
                    return MISSING
            return N.make_raise(exc, cause)
        if tok.text == "assert":
            p.advance()
            test = parse_test(p)
            if test == MISSING:
                return MISSING
            msg: int = MISSING
            if p.at_op(","):
                p.advance()
                msg = parse_test(p)
                if msg == MISSING:
                    return MISSING
            return N.make_assert(test, msg)
        if tok.text == "del":
            p.advance()
            targets: list[int] = []
            while True:
                t = parse_bitor(p)
                if t == MISSING:
                    return MISSING
                to_del(t)
                targets.append(t)
                if p.at_op(","):
                    p.advance()
                    if p.kind() == "NEWLINE" or p.at_end() or p.at_op(";"):
                        break
                    continue
                break
            return N.make_delete(targets)
        if tok.text == "global":
            p.advance()
            names: list[str] = []
            while p.kind() == "NAME":
                names.append(p.advance().text)
                if p.at_op(","):
                    p.advance()
                    continue
                break
            return N.make_global(names)
        if tok.text == "nonlocal":
            p.advance()
            names = []
            while p.kind() == "NAME":
                names.append(p.advance().text)
                if p.at_op(","):
                    p.advance()
                    continue
                break
            return N.make_nonlocal(names)
        if tok.text == "import":
            p.advance()
            return parse_import(p)
        if tok.text == "from":
            p.advance()
            return parse_importfrom(p)
    return parse_simple_statement(p)


def parse_simple_statement(p: Parser) -> int:
    expr = parse_testlist(p)
    if expr == MISSING:
        return MISSING
    stmt = expr
    if p.at_op("="):
        targets: list[int] = []
        first = expr
        if N.KIND[first] == N.KIND_TUPLE:
            targets.append(first)
        elif (
            N.KIND[first] == N.KIND_NAME
            or N.KIND[first] == N.KIND_ATTRIBUTE
            or N.KIND[first] == N.KIND_SUBSCRIPT
            or N.KIND[first] == N.KIND_LIST
            or N.KIND[first] == N.KIND_STARRED
        ):
            targets.append(first)
        else:
            p.fail("cannot assign to this expression")
            return MISSING
        value: int = MISSING
        while p.at_op("="):
            p.advance()
            rhs = parse_testlist(p)
            if rhs == MISSING:
                return MISSING
            if p.at_op("="):
                targets.append(rhs)
            else:
                value = rhs
        for tgt in targets:
            to_store(tgt)
        stmt = N.make_assign(targets, value, "")
    elif p.at_op(":"):
        p.advance()
        annotation = parse_test(p)
        if annotation == MISSING:
            return MISSING
        value = MISSING
        simple = 0
        if N.KIND[expr] == N.KIND_NAME:
            simple = 1
        if p.at_op("="):
            p.advance()
            value = parse_testlist(p)
            if value == MISSING:
                return MISSING
        to_store(expr)
        stmt = N.make_annassign(expr, annotation, value, simple)
    else:
        aug = parse_augassign_op(p)
        if aug != MISSING:
            value = parse_testlist(p)
            if value == MISSING:
                return MISSING
            to_store(expr)
            stmt = N.make_augassign(expr, aug, value)
        else:
            stmt = N.make_expr(expr)
    if p.kind() != "NEWLINE" and p.kind() != "DEDENT" and not p.at_end() and not p.at_op(";"):
        p.fail("expected newline")
        return MISSING
    return stmt


def parse_augassign_op(p: Parser) -> int:
    tok = p.peek()
    if tok.kind != "OP" or not tok.text.endswith("="):
        return MISSING
    base = tok.text[:-1]
    if (
        base == "+"
        or base == "-"
        or base == "*"
        or base == "/"
        or base == "//"
        or base == "%"
        or base == "@"
        or base == "**"
        or base == "<<"
        or base == ">>"
        or base == "&"
        or base == "|"
        or base == "^"
    ):
        p.advance()
        return binop_kind(base)
    return MISSING


def parse_testlist(p: Parser) -> int:
    first = parse_test(p)
    if first == MISSING:
        return MISSING
    if not p.at_op(","):
        return first
    items: list[int] = [first]
    while p.at_op(","):
        p.advance()
        if p.kind() == "NEWLINE" or p.at_end() or p.at_op("=") or p.at_op(")"):
            break
        item = parse_test(p)
        if item == MISSING:
            return MISSING
        items.append(item)
    return N.make_tuple(items, N.make_load())


LAST_ERROR: str = ""


def parse_err() -> str:
    return LAST_ERROR


def parse_module(source: str) -> int:
    # the public entry: the module node id, or MISSING with the error in
    # parse_err(). Tables initialize here so a fresh parse never inherits
    # rows.
    N.reset_tables()
    N.init_tables()
    toks = tokenize(source)
    p = Parser(toks)
    global LAST_ERROR
    LAST_ERROR = ""
    node = parse_module_statements(p)
    if p.error != "":
        LAST_ERROR = p.error
        return MISSING
    return node
