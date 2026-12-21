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
        self.tokens: list[Tok] = tokens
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
    if tok.kind == "STRING":
        return parse_strings(p)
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


def parse_paren(p: Parser) -> int:
    # (), (x), (x,), (x, y), or a generator expression.
    p.advance()
    if p.at_op(")"):
        p.advance()
        return N.make_tuple([], N.make_load())
    first = parse_test(p)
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
            item = parse_test(p)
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
    first = parse_test(p)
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
        item = parse_test(p)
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
    first = parse_test(p)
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
        item = parse_test(p)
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


def parse_test(p: Parser) -> int:
    # the conditional expression, lambda, or plain or_test.
    if p.at_name("lambda"):
        return parse_lambda(p)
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


def parse_module_statements(p: Parser) -> int:
    # slice scope: expression statements and assignments at module level,
    # NEWLINE-separated, through ENDMARKER.
    body: list[int] = []
    while not p.at_end():
        if p.kind() == "NEWLINE" or p.kind() == "NL" or p.kind() == "COMMENT":
            p.advance()
            continue
        stmt = parse_simple_statement(p)
        if stmt == MISSING:
            return MISSING
        body.append(stmt)
    return N.make_module(body, [])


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
    if p.kind() == "NEWLINE":
        p.advance()
    elif not p.at_end():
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
