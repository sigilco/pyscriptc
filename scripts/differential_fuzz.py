#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Differential fuzzing over the compilable subset (#2326 lane 2).

Generates random small programs from a typed grammar that is compilable by
construction, runs each under the pinned CPython oracle and the natively
compiled binary, and byte-compares stdout, stderr and exit code. A difference
is a candidate divergence; the failing program saves verbatim for triage.

The grammar deliberately steers around the numbered divergences — rediscovering
ledger entries is noise, not signal:

* ints stay small (|v| < 2^20 arithmetic depth limited) so i64 overflow
  (divergence 1) cannot fire;
* float shapes use bounded non-whole constants and nonzero divisors whose
  results stay below the exponent-notation magnitudes of divergences 36/61;
* mutation-aliasing shapes (divergences 50/51) are not generated: a container
  is either mutated or aliased, never both — the generator simply never
  aliases containers at all;
* dict mutation during iteration (divergence 126) is not generated: loops
  over containers never mutate the iterated container.

What remains is the dense semantic core the rearchitecture must not break:
arithmetic precedence and coercion, str method semantics, container indexing
and iteration, comparisons and boolean logic, control flow. Everything prints,
so every computed value is byte-compared.

    uv run python scripts/differential_fuzz.py --seeds 0-99 --out findings/
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

STR_POOL = ["abc", "Hello World", "x", "aBc dEf", "  pad  ", "a,b,c", "", "zxy", "caf\u00e9", "\u00df", "aAbB"]
INT_POOL = [0, 1, 2, 3, 5, 7, -3, 10, 17, 100]


class Gen:
    """Typed random program generator. Every expression carries its type."""

    def __init__(self, rng: random.Random):
        self.rng = rng
        self.lines: list[str] = []
        self.ind = 0
        self.counters = 0

    def emit(self, line: str) -> None:
        self.lines.append("    " * self.ind + line)

    # -- expressions, each returning (source, type) --

    def int_expr(self, depth: int) -> str:
        r = self.rng
        if depth <= 0 or r.random() < 0.35:
            return str(r.choice(INT_POOL))
        roll = r.random()
        if roll < 0.25:
            # floored division and modulo, the classic sign-semantics bug
            # farm. Divisors are nonzero literals: ZeroDivisionError is a
            # valid outcome both sides produce, but noise in the fuzzer.
            op = r.choice(["//", "%"])
            divisor = r.choice([2, 3, -2, -3, 5, -7])
            return f"({self.int_expr(depth - 1)} {op} {divisor})"
        op = r.choice(["+", "-", "*"])
        left = self.int_expr(depth - 1)
        right = self.int_expr(depth - 1)
        # small bounded arithmetic: depth caps the value growth
        return f"({left} {op} {right})"

    def small_int(self) -> str:
        return str(self.rng.randint(0, 4))

    def str_expr(self, depth: int) -> str:
        """A str-typed expression — ONLY str. find/count/len live in int_expr,
        startswith/endswith in bool_expr: the subset refuses type confusion at
        compile time, so the grammar never produces it."""
        r = self.rng
        if depth <= 0 or r.random() < 0.4:
            return repr(r.choice(STR_POOL))
        choice = r.random()
        if choice < 0.3:
            return f"({self.str_expr(depth - 1)} + {self.str_expr(depth - 1)})"
        if choice < 0.5:
            method = r.choice(["upper", "lower", "capitalize", "title", "strip", "swapcase"])
            return f"{self.str_expr(depth - 1)}.{method}()"
        if choice < 0.62:
            old = repr(r.choice(["a", "b", "x", " "]))
            new = repr(r.choice(["X", "yy", ""]))
            return f"{self.str_expr(depth - 1)}.replace({old}, {new})"
        if choice < 0.72:
            return f"{repr(r.choice(['-', ', ', '']))}.join([{self.str_expr(0)}, {self.str_expr(0)}])"
        if choice < 0.84:
            return f"({self.str_expr(depth - 1)} * {self.small_int()})"
        if choice < 0.9:
            conversion = r.choice(["hex", "oct", "bin", "str", "to_bytes"])
            if conversion == "to_bytes":
                length = r.choice([1, 2])
                endian = r.choice(['"big"', '"little"'])
                return f"({r.randint(0, 255)}).to_bytes({length}, {endian}).hex()"
            return f"{conversion}({self.int_expr(1)})"
        # slicing: the base must be str-typed, and this branch is the one
        # place nested slicing is safe because the recursion is bounded
        base = self.str_expr(depth - 1)
        if base.startswith("(") and "[" in base:
            base = repr(r.choice(STR_POOL))  # no slice-of-slice: keep the shape simple
        lo = r.randint(0, 3)
        hi = r.randint(lo, 6)
        return f"{base}[{lo}:{hi}]"

    def int_expr_full(self, depth: int) -> str:
        """int-typed, including the str methods that answer ints."""
        r = self.rng
        if depth > 0 and r.random() < 0.4:
            choice = r.random()
            if choice < 0.4:
                return f"len({self.str_expr(depth - 1)})"
            if choice < 0.7:
                method = r.choice(["find", "count"])
                return f"{self.str_expr(depth - 1)}.{method}({repr(r.choice(['a', 'b', 'x', 'l', ' ']))})"
            return f"len({self.str_expr(0)}.split({repr(r.choice([',', ' ']))}))"
        if depth > 0 and r.random() < 0.3:
            choice = r.random()
            if choice < 0.4:
                op = r.choice(["&", "|", "^", "<<", ">>"])
                shift = r.randint(1, 3) if op in ("<<", ">>") else None
                right = str(shift) if shift is not None else str(r.randint(1, 15))
                return f"({self.int_expr(depth - 1)} {op} {right})"
            if choice < 0.5:
                return f"abs({self.int_expr(depth - 1)})"
            if choice < 0.62:
                return f"divmod({self.int_expr(depth - 1)}, {r.choice([2, 3, 5])})[0]"
            if choice < 0.74:
                base = r.randint(0, 5)
                exponent = r.randint(0, 3)
                if r.random() < 0.5:
                    return f"pow({base}, {exponent})"
                return f"pow({base}, {exponent}, {r.choice([5, 7, 11])})"
            if choice < 0.84:
                method = r.choice(["bit_length", "bit_count"])
                positive = r.choice([1, 2, 3, 5, 7, 10, 17, 100])
                return f"({positive}).{method}()"
            if choice < 0.92:
                raw = r.choice(["bytes([1, 0])", "bytes([255, 0])", "bytes([0, 1])"])
                endian = r.choice(['"big"', '"little"'])
                return f"int.from_bytes({raw}, {endian})"
            return f"max({self.int_expr(1)}, {self.int_expr(1)}) + min({self.int_expr(1)}, {self.int_expr(1)})"
        return self.int_expr(depth)

    def bool_expr(self, depth: int) -> str:
        r = self.rng
        if depth <= 0 or r.random() < 0.4:
            left = self.int_expr(1)
            op = r.choice(["<", "<=", ">", ">=", "==", "!="])
            right = self.int_expr(1)
            return f"({left} {op} {right})"
        choice = r.random()
        if choice < 0.4:
            op = r.choice(["and", "or"])
            return f"({self.bool_expr(depth - 1)} {op} {self.bool_expr(depth - 1)})"
        if choice < 0.6:
            return f"(not {self.bool_expr(depth - 1)})"
        if choice < 0.7:
            return f"({repr(r.choice(['a', 'x', 'z']))} in {self.str_expr(1)})"
        if choice < 0.85:
            method = r.choice(["startswith", "endswith"])
            return f"{self.str_expr(1)}.{method}({repr(r.choice(['a', 'H', 'x', ' ']))})"
        left = self.str_expr(1)
        op = r.choice(["==", "!=", "<", ">"])
        return f"({left} {op} {self.str_expr(1)})"

    # -- statements --

    def print_stmt(self, depth: int = 2) -> None:
        kind = self.rng.random()
        if kind < 0.45:
            self.emit(f"print(repr({self.str_expr(depth)}))")
        elif kind < 0.8:
            self.emit(f"print({self.int_expr_full(depth)})")
        else:
            self.emit(f"print({self.bool_expr(depth)})")

    def if_stmt(self) -> None:
        self.emit(f"if {self.bool_expr(2)}:")
        self.ind += 1
        self.print_stmt()
        self.ind -= 1
        if self.rng.random() < 0.6:
            self.emit("else:")
            self.ind += 1
            self.print_stmt()
            self.ind -= 1

    def for_range_stmt(self) -> None:
        self.counters += 1
        var = f"i{self.counters}"
        limit = self.rng.randint(1, 5)
        self.emit(f"for {var} in range({limit}):")
        self.ind += 1
        choice = self.rng.random()
        if choice < 0.5:
            self.emit(f"print({var} * {self.int_expr(1)} + {self.int_expr(1)})")
        elif choice < 0.8:
            self.emit(f"print(repr(str({var}) + {self.str_expr(1)}))")
        else:
            self.emit(f"print({var} % 2 == 0, {var})")
        self.ind -= 1

    def list_stmt(self) -> None:
        self.counters += 1
        var = f"xs{self.counters}"
        n = self.rng.randint(2, 4)
        elems = ", ".join(str(self.rng.randint(-20, 20)) for _ in range(n))
        self.emit(f"{var}: list[int] = [{elems}]")
        choice = self.rng.random()
        if choice < 0.3:
            self.emit(f"print(sorted({var}), len({var}))")
        elif choice < 0.5:
            self.emit(f"{var}.append({self.int_expr(1)})")
            self.emit(f"print({var}, len({var}))")
        elif choice < 0.7:
            self.emit(f"print({var}[0], {var}[-1], sum({var}))")
        elif choice < 0.78:
            idx = self.rng.randint(-2, 1)
            self.emit(f"print({var}[{idx}], {var}.count({var}[0]))")
        elif choice < 0.9:
            self.emit(f"print(list(reversed({var})), min({var}), max({var}))")
        else:
            self.counters += 1
            it = f"x{self.counters}"
            self.emit(f"for {it} in {var}:")
            self.ind += 1
            self.emit(f"print({it} * 2)")
            self.ind -= 1

    def dict_stmt(self) -> None:
        self.counters += 1
        var = f"d{self.counters}"
        keys = self.rng.sample(["a", "b", "c", "k", "z"], self.rng.randint(2, 3))
        items = ", ".join(f"{repr(k)}: {self.rng.randint(0, 50)}" for k in keys)
        self.emit(f"{var}: dict[str, int] = {{{items}}}")
        choice = self.rng.random()
        if choice < 0.4:
            key = self.rng.choice(keys)
            self.emit(f"print({var}[{repr(key)}], len({var}), sorted({var}))")
        elif choice < 0.7:
            self.emit(f"{var}[{repr('new')}] = {self.int_expr(1)}")
            self.emit(f"print(len({var}), {repr('new') in var if False else repr('new')} in {var})")
        elif choice < 0.85:
            self.emit(f"print(sorted({var}.keys()), sorted({var}.values()))")
        else:
            # insertion-order iteration: the object-model semantics the
            # rearchitecture must not break - sorted() would hide the order
            self.counters += 1
            kk = f"k{self.counters}"
            self.emit(f"for {kk} in {var}:")
            self.ind += 1
            self.emit(f"print({kk}, {var}[{kk}])")
            self.ind -= 1

    def while_stmt(self) -> None:
        self.counters += 1
        var = f"n{self.counters}"
        start = self.rng.randint(3, 8)
        self.emit(f"{var}: int = {start}")
        self.emit(f"while {var} > 0:")
        self.ind += 1
        choice = self.rng.random()
        if choice < 0.5:
            self.emit(f"print({var} * {self.int_expr(1)})")
        else:
            self.emit(f"print({var} % {self.rng.choice([2, 3])}, {var})")
        self.emit(f"{var} = {var} - {self.rng.randint(1, 2)}")
        self.ind -= 1

    def str_iter_stmt(self) -> None:
        self.counters += 1
        ch = f"c{self.counters}"
        word = repr(self.rng.choice(STR_POOL))
        self.emit(f"for {ch} in {word}:")
        self.ind += 1
        self.emit(f"print(repr({ch}.upper()), ord({ch}) % 7)")
        self.ind -= 1

    def nested_list_stmt(self) -> None:
        self.counters += 1
        var = f"grid{self.counters}"
        rows = self.rng.randint(2, 3)
        cols = self.rng.randint(2, 3)
        body = ", ".join("[" + ", ".join(str(self.rng.randint(0, 20)) for _ in range(cols)) + "]" for _ in range(rows))
        self.emit(f"{var}: list[list[int]] = [{body}]")
        ri = self.rng.randint(0, rows - 1)
        ci = self.rng.randint(0, cols - 1)
        choice = self.rng.random()
        if choice < 0.5:
            self.emit(f"print({var}[{ri}][{ci}], len({var}), len({var}[0]))")
        else:
            self.emit(f"print(sum({var}[{ri}]), sum({var}[-1]))")

    def exception_stmt(self) -> None:
        """Caught-and-printed exception round-trips. The grammar only emits
        the shapes probe-verified byte-exact: ValueError/IndexError/KeyError/
        ZeroDivisionError caught, type name and str(e) printed. Uncaught
        exceptions never generate (their report rendering is divergence
        territory until traceback parity lands)."""
        self.counters += 1
        shape = self.rng.random()
        if shape < 0.3:
            bad = repr(self.rng.choice(["zz", "1.2.3", "", "abc"]))
            self.emit("try:")
            self.ind += 1
            self.emit(f"print(int({bad}))")
            self.ind -= 1
            self.emit("except ValueError as e:")
            self.ind += 1
            self.emit('print("ve", type(e).__name__, str(e))')
            self.ind -= 1
        elif shape < 0.55:
            self.counters += 1
            var = f"xs{self.counters}"
            n = self.rng.randint(1, 3)
            self.emit(f"{var}: list[int] = [{', '.join(str(i) for i in range(n))}]")
            self.emit("try:")
            self.ind += 1
            self.emit(f"print({var}[{n + self.rng.randint(0, 5)}])")
            self.ind -= 1
            self.emit("except IndexError as e:")
            self.ind += 1
            self.emit('print("ie", str(e))')
            self.ind -= 1
        elif shape < 0.8:
            self.counters += 1
            var = f"dc{self.counters}"
            self.emit(f'{var}: dict[str, int] = {{"k": {self.rng.randint(0, 9)}}}')
            self.emit("try:")
            self.ind += 1
            self.emit(f'print({var}["missing{self.rng.randint(0, 9)}"])')
            self.ind -= 1
            self.emit("except KeyError:")
            self.ind += 1
            self.emit('print("ke caught")')
            self.ind -= 1
        else:
            msg = repr(self.rng.choice(STR_POOL[:5]))
            self.emit("try:")
            self.ind += 1
            self.emit(f"raise ValueError({msg})")
            self.ind -= 1
            self.emit("except ValueError as e:")
            self.ind += 1
            self.emit('print("custom", str(e))')
            self.ind -= 1

    def mutation_stmt(self) -> None:
        """Single-ownership container mutation: append/insert/pop/setitem on
        a list, key assignment and del on a dict, augmented assignment on
        scalars. Never aliases — mutation-aliasing shapes are the documented
        divergences 50/51 the grammar steers around. This is the semantic
        core the memory-management rearchitecture must preserve byte-exact."""
        self.counters += 1
        shape = self.rng.random()
        if shape < 0.4:
            var = f"m{self.counters}"
            vals = [str(self.rng.randint(0, 20)) for _ in range(self.rng.randint(2, 4))]
            self.emit(f"{var}: list[int] = [{', '.join(vals)}]")
            self.emit(f"{var}.append({self.rng.randint(0, 20)})")
            choice = self.rng.random()
            if choice < 0.4:
                self.emit(f"{var}.insert(0, {self.rng.randint(0, 20)})")
                # the mutation completes before the observation: printing
                # the object and popping it inside one print is the
                # object-identity shape of divergences 50/51.
                self.emit(f"print({var}.pop())")
                self.emit(f"print({var})")
            elif choice < 0.7:
                self.emit(f"{var}[0] = {self.rng.randint(50, 99)}")
                self.emit(f"print({var}, len({var}))")
            else:
                self.emit(f"print({var}.pop(0))")
                self.emit(f"print({var})")
        elif shape < 0.75:
            var = f"dm{self.counters}"
            k1 = self.rng.choice(["a", "b", "x"])
            k2 = self.rng.choice(["c", "d"])
            self.emit(f'{var}: dict[str, int] = {{"{k1}": {self.rng.randint(0, 9)}}}')
            self.emit(f'{var}["{k2}"] = {self.rng.randint(0, 9)}')
            self.emit(f'{var}["{k1}"] = {self.rng.randint(10, 19)}')
            if self.rng.random() < 0.5:
                self.emit(f'del {var}["{k2}"]')
                self.emit(f"print({var}, len({var}))")
            else:
                self.emit(f"print({var}, sorted({var}))")
        else:
            var = f"n{self.counters}"
            self.emit(f"{var}: int = {self.rng.randint(1, 9)}")
            self.emit(f"{var} += {self.rng.randint(1, 9)}")
            self.emit(f"{var} *= {self.rng.randint(2, 3)}")
            if self.rng.random() < 0.5:
                self.emit(f"{var} -= {self.rng.randint(1, 5)}")
            self.emit(f"print({var})")

    def loop_control_stmt(self) -> None:
        """Loop break/continue shapes: the control-flow edges the object
        model and ARC insertion must keep byte-exact."""
        self.counters += 1
        if self.rng.random() < 0.6:
            var = f"lc{self.counters}"
            item = f"lx{self.counters}"
            vals = [1, 2, 3, 4, 5]
            skip = self.rng.choice([2, 3])
            stop = self.rng.choice([4, 5])
            self.emit(f"{var}: list[int] = [{', '.join(str(v) for v in vals)}]")
            self.emit(f"for {item} in {var}:")
            self.ind += 1
            self.emit(f"if {item} == {skip}:")
            self.ind += 1
            self.emit("continue")
            self.ind -= 1
            self.emit(f"if {item} == {stop}:")
            self.ind += 1
            self.emit("break")
            self.ind -= 1
            self.emit(f"print({item})")
            self.ind -= 1
            self.emit(f'print("end", len({var}))')
        else:
            var = f"lw{self.counters}"
            skip = self.rng.choice([2, 3])
            stop = self.rng.choice([4, 5])
            self.emit(f"{var}: int = 0")
            self.emit(f"while {var} < 5:")
            self.ind += 1
            self.emit(f"{var} += 1")
            self.emit(f"if {var} == {skip}:")
            self.ind += 1
            self.emit("continue")
            self.ind -= 1
            self.emit(f"if {var} == {stop}:")
            self.ind += 1
            self.emit("break")
            self.ind -= 1
            self.emit(f"print({var})")
            self.ind -= 1
            self.emit(f'print("wend", {var})')

    def tuple_stmt(self) -> None:
        """Tuple indexing, len and homogeneous iteration."""
        self.counters += 1
        var = f"tp{self.counters}"
        if self.rng.random() < 0.55:
            vals = [self.rng.randint(0, 20) for _ in range(3)]
            total = f"tt{self.counters}"
            item = f"tx{self.counters}"
            self.emit(f"{var}: tuple[int, int, int] = ({vals[0]}, {vals[1]}, {vals[2]})")
            self.emit(f"{total}: int = 0")
            self.emit(f"for {item} in {var}:")
            self.ind += 1
            self.emit(f"{total} = {total} + {item}")
            self.ind -= 1
            self.emit(f"print({total}, {var}[0], len({var}))")
        else:
            first = self.rng.randint(0, 20)
            word = self.rng.choice(["a", "xy", "zip"])
            last = self.rng.randint(20, 50)
            self.emit(f'{var}: tuple[int, str, int] = ({first}, "{word}", {last})')
            self.emit(f"print({var}[-1], {var}[1], len({var}))")

    def set_stmt(self) -> None:
        """Set membership, sorted observation and single-ownership mutation."""
        self.counters += 1
        var = f"st{self.counters}"
        use_text = self.rng.random() < 0.45
        if use_text:
            vals = self.rng.sample(["a", "b", "c", "k"], 2)
            extra = self.rng.choice(["d", "z"])
            missing = self.rng.choice(["q", "zz"])
            render = repr
        else:
            int_vals = self.rng.sample([1, 2, 3, 5, 8], 2)
            vals = [str(v) for v in int_vals]
            extra = str(self.rng.choice([4, 9]))
            missing = str(self.rng.choice([6, 7]))
            render = str
        typ = "str" if use_text else "int"
        self.emit(f"{var}: set[{typ}] = {{{', '.join(render(v) for v in vals)}}}")
        choice = self.rng.random()
        if choice < 0.35:
            self.emit(f"print(len({var}), {render(vals[0])} in {var}, sorted({var}))")
        elif choice < 0.7:
            self.emit(f"{var}.add({render(extra)})")
            self.emit(f"print(sorted({var}), len({var}))")
        else:
            self.emit(f"{var}.discard({render(vals[0])})")
            self.emit(f"print(len({var}), sorted({var}), {render(vals[0])} in {var}, {render(missing)} in {var})")

    def format_stmt(self) -> None:
        """Formatting and bytes shapes, probe-verified byte-exact: str.format
        with positional/spec fields, percent formatting, f-string conversion
        specifiers, bytes indexing/hex/concat."""
        shape = self.rng.random()
        if shape < 0.3:
            n = self.rng.randint(0, 99)
            spec = self.rng.choice(["x", "o", "b"])
            self.emit(f'print(f"{{{n}:{spec}}}")')
        elif shape < 0.55:
            w = self.rng.randint(3, 6)
            n = self.rng.randint(0, 99)
            align = self.rng.choice(["", "<", ">"])
            pad = self.rng.choice(["", "0"])
            self.emit(f'print(f"{{{n}:{pad}{align}{w}d}}")')
        elif shape < 0.8:
            n = self.rng.randint(0, 20)
            s = repr(self.rng.choice(STR_POOL[:6]))
            self.emit(f'print("%d|%s|%03d" % ({n}, {s}, {n + 1}))')
        else:
            self.counters += 1
            var = f"b{self.counters}"
            content = "".join(self.rng.choice("abcx") for _ in range(self.rng.randint(2, 4)))
            self.emit(f'{var}: bytes = b"{content}"')
            choice = self.rng.random()
            if choice < 0.5:
                self.emit(f"print(len({var}), {var}[0], {var}.hex())")
            else:
                self.emit(f'print({var} + b"z", {var} * 2)')

    def methods_stmt(self) -> None:
        """The dense object-model method surface, probe-verified byte-exact:
        list sort/reverse/count/index, dict keys/values/items/get, str
        split/find/strip/replace/case/justify. The semantics the memory
        rearchitecture must preserve byte-exact."""
        shape = self.rng.random()
        if shape < 0.25:
            self.counters += 1
            var = f"lm{self.counters}"
            vals = [str(self.rng.randint(0, 9)) for _ in range(3)]
            self.emit(f"{var}: list[int] = [{', '.join(vals)}]")
            self.emit(f"{var}.sort()")
            choice = self.rng.random()
            if choice < 0.5:
                self.emit(f"print({var}, {var}.count({vals[0]}))")
            else:
                self.emit(f"{var}.reverse()")
                self.emit(f"print({var}, len({var}))")
        elif shape < 0.5:
            self.counters += 1
            var = f"dg{self.counters}"
            k1, k2 = self.rng.sample(["a", "b", "c"], 2)
            self.emit(f'{var}: dict[str, int] = {{"{k1}": {self.rng.randint(0, 9)}, "{k2}": {self.rng.randint(0, 9)}}}')
            choice = self.rng.random()
            if choice < 0.5:
                self.emit(f"print(sorted({var}.keys()), sorted({var}.values()))")
            else:
                self.emit(f'print({var}.get("{k1}", 0), {var}.get("zz", 9))')
        elif shape < 0.75:
            s = repr(self.rng.choice(["a,b,c", "x,y,,z", "p,q,r,s"]))
            choice = self.rng.random()
            if choice < 0.4:
                self.emit(f'print({s}.split(","))')
            elif choice < 0.7:
                self.emit(f'print({s}.find("b"), {s}.find("zz"), {s}.startswith("a"))')
            else:
                self.emit(f'print({s}.replace(",", "-"), {s}.count(","))')
        else:
            s = repr(self.rng.choice(["abc", "AbC dE", "  pad  "]))
            choice = self.rng.random()
            if choice < 0.4:
                self.emit(f"print({s}.upper(), {s}.lower())")
            elif choice < 0.7:
                self.emit(f"print(repr({s}.strip()), len({s}.strip()))")
            else:
                w = self.rng.randint(5, 8)
                self.emit(f'print({s}.ljust({w}, "."), {s}.rjust({w}, "."))')

    def iteration_adapter_stmt(self) -> None:
        """Iterator adapters and mapping-item loops, probe-verified byte-exact.

        These shapes stress iteration desugaring and tuple ownership without
        mutating the iterated container, so they stay clear of divergence 126.
        """
        self.counters += 1
        shape = self.rng.random()
        if shape < 0.28:
            var = f"ea{self.counters}"
            vals = self.rng.sample(["a", "bb", "c"], 2)
            index = f"ei{self.counters}"
            item = f"ev{self.counters}"
            self.emit(f"{var}: list[str] = [{', '.join(repr(v) for v in vals)}]")
            self.emit(f"for {index}, {item} in enumerate({var}, 1):")
            self.ind += 1
            self.emit(f"print({index}, {item}, len({var}))")
            self.ind -= 1
        elif shape < 0.55:
            left = f"za{self.counters}"
            right = f"zb{self.counters}"
            num = f"zn{self.counters}"
            text = f"zt{self.counters}"
            nums = [str(self.rng.randint(0, 9)) for _ in range(2)]
            words = self.rng.sample(["x", "yy", "z"], 2)
            self.emit(f"{left}: list[int] = [{', '.join(nums)}]")
            self.emit(f"{right}: list[str] = [{', '.join(repr(w) for w in words)}]")
            self.emit(f"for {num}, {text} in zip({left}, {right}, strict=True):")
            self.ind += 1
            self.emit(f"print({num}, {text})")
            self.ind -= 1
        elif shape < 0.78:
            var = f"rv{self.counters}"
            item = f"rx{self.counters}"
            vals = [str(self.rng.randint(0, 9)) for _ in range(3)]
            self.emit(f"{var}: list[int] = [{', '.join(vals)}]")
            self.emit(f"for {item} in reversed({var}):")
            self.ind += 1
            self.emit(f"print({item})")
            self.ind -= 1
        else:
            var = f"di{self.counters}"
            key = f"dk{self.counters}"
            value = f"dv{self.counters}"
            k1, k2 = self.rng.sample(["a", "b", "c"], 2)
            first = self.rng.randint(0, 9)
            second = self.rng.randint(10, 19)
            self.emit(f'{var}: dict[str, int] = {{"{k1}": {first}, "{k2}": {second}}}')
            self.emit(f"for {key}, {value} in {var}.items():")
            self.ind += 1
            self.emit(f"print({key}, {value})")
            self.ind -= 1

    def slicing_stmt(self) -> None:
        """Negative and stepped slicing plus list slice assignment."""
        self.counters += 1
        shape = self.rng.random()
        if shape < 0.45:
            text = self.rng.choice(["abcdef", "reversal", "xyzzyx"])
            var = f"ss{self.counters}"
            self.emit(f'{var}: str = "{text}"')
            form = self.rng.random()
            if form < 0.5:
                self.emit(f"print({var}[-3:], {var}[:-2], len({var}))")
            else:
                self.emit(f"print({var}[::-1], {var}[4:1:-1])")
        elif shape < 0.75:
            var = f"sl{self.counters}"
            vals = [str(self.rng.randint(0, 9)) for _ in range(4)]
            self.emit(f"{var}: list[int] = [{', '.join(vals)}]")
            self.emit(f"print({var}[1:], {var}[:-1], {var}[::-1])")
        else:
            var = f"sa{self.counters}"
            vals = [str(self.rng.randint(0, 9)) for _ in range(4)]
            repl = [str(self.rng.randint(20, 29)) for _ in range(3)]
            self.emit(f"{var}: list[int] = [{', '.join(vals)}]")
            self.emit(f"{var}[1:3] = [{', '.join(repl)}]")
            self.emit(f"print({var}, len({var}))")

    def comprehension_stmt(self) -> None:
        """Comprehension and generator-expression shapes in the compilable subset."""
        self.counters += 1
        shape = self.rng.random()
        if shape < 0.27:
            var = f"lc{self.counters}"
            mul = self.rng.randint(2, 4)
            vals = [str(self.rng.randint(0, 5)) for _ in range(3)]
            self.emit(f"{var}: list[int] = [x * {mul} for x in [{', '.join(vals)}]]")
            self.emit(f"print({var}, [x + 1 for x in {var} if x > {mul}])")
        elif shape < 0.50:
            var = f"dc{self.counters}"
            words = self.rng.sample(["a", "bb", "ccc"], 2)
            self.emit(f"{var}: dict[str, int] = {{x: len(x) for x in [{', '.join(repr(w) for w in words)}]}}")
            self.emit(f"print({var}, sorted({var}))")
        elif shape < 0.72:
            var = f"sc{self.counters}"
            vals = [str(self.rng.randint(1, 8)) for _ in range(4)]
            self.emit(f"{var}: set[int] = {{x % 3 for x in [{', '.join(vals)}]}}")
            self.emit(f"print(sorted({var}), len({var}))")
        elif shape < 0.88:
            vals = [str(self.rng.randint(1, 5)) for _ in range(3)]
            self.emit(f"print(sum(x * x for x in [{', '.join(vals)}]))")
        else:
            outer = f"nc{self.counters}"
            first = [str(self.rng.randint(0, 4)) for _ in range(2)]
            second = [str(self.rng.randint(5, 9))]
            self.emit(f"{outer}: list[list[int]] = [[{', '.join(first)}], [{', '.join(second)}]]")
            self.emit(f"print([y for x in {outer} for y in x])")

    def control_surface_stmt(self) -> None:
        """Control-flow and assignment forms widened after probe verification.

        Chained comparisons, conditional expressions, tuple unpacking, multiple
        assignment, loop `else`, subscript augmented assignment, truthiness and
        `try`/`except`/`else`/`finally` exercise control-flow graph edges
        without entering traceback-rendering divergence territory.
        """
        self.counters += 1
        shape = self.rng.random()
        if shape < 0.2:
            var = f"cf{self.counters}"
            first = self.rng.randint(0, 3)
            second = first + 1
            third = second + 1
            self.emit(f"{var}: int = {first}")
            self.emit(f"print({var} < {second} < {third}, {var} < {second} != {third}, {third} > {second} > {var})")
            self.emit(f'print(10 if {var} < {second} else 20, "yes" if {var} == {second} else "no")')
        elif shape < 0.4:
            base = self.rng.randint(0, 8)
            self.emit(f"ua{self.counters}, ub{self.counters} = {base}, {base + 1}")
            self.emit(f"uc{self.counters}, ud{self.counters} = ({base + 2}, {base + 3})")
            self.emit(f"ue{self.counters}: int = 0")
            self.emit(f"uf{self.counters}: int = 0")
            self.emit(f"ue{self.counters} = uf{self.counters} = {base + 4}")
            values = ", ".join(f"{name}{self.counters}" for name in ("ua", "ub", "uc", "ud", "ue", "uf"))
            self.emit(f"print({values})")
        elif shape < 0.6:
            bad = self.rng.random() < 0.5
            text = "x" if bad else str(self.rng.randint(2, 9))
            self.emit("try:")
            self.ind += 1
            self.emit(f'print(int("{text}"))')
            self.ind -= 1
            self.emit("except ValueError as e:")
            self.ind += 1
            self.emit('print("bad", type(e).__name__)')
            self.ind -= 1
            self.emit("else:")
            self.ind += 1
            self.emit('print("else")')
            self.ind -= 1
            self.emit("finally:")
            self.ind += 1
            self.emit('print("fin")')
            self.ind -= 1
        elif shape < 0.8:
            var = f"le{self.counters}"
            item = f"li{self.counters}"
            self.emit(f"{var}: list[int] = [0, 1]")
            self.emit(f"for {item} in {var}:")
            self.ind += 1
            self.emit(f"print({item})")
            self.ind -= 1
            self.emit("else:")
            self.ind += 1
            self.emit('print("done")')
            self.ind -= 1
            self.emit(f"for {item} in [0, 1, 2]:")
            self.ind += 1
            self.emit(f"if {item} == 1:")
            self.ind += 1
            self.emit("break")
            self.ind -= 1
            self.emit(f"print({item})")
            self.ind -= 1
            self.emit("else:")
            self.ind += 1
            self.emit('print("no-break")')
            self.ind -= 1
        elif shape < 0.9:
            stem = f"od{self.counters}"
            self.emit(f"{stem}: list[int] = [1, 2]")
            self.emit(f"oc{self.counters}: list[int] = {stem}.copy()")
            self.emit(f"oc{self.counters}.append(3)")
            self.emit(f"om{self.counters}: list[int] = {stem} * 2")
            self.emit(f"print({stem}, oc{self.counters}, om{self.counters})")
            self.emit(f'dd{self.counters}: dict[str, int] = {{"a": 1}}')
            self.emit(f'dd{self.counters}.update({{"b": 2}})')
            self.emit(f'print(dd{self.counters}.pop("a"), dd{self.counters}, len(dd{self.counters}))')
            self.emit(f'bd{self.counters}: bytes = b"abc"')
            self.emit(f'ds{self.counters}: str = bd{self.counters}.decode("ascii")')
            self.emit(f'print(ds{self.counters}, ds{self.counters}.encode("ascii"), bd{self.counters}.hex())')
            self.emit(f"da{self.counters}: int = 2")
            self.emit(f"assert da{self.counters} == 2")
            self.emit('print("ok")')
            self.emit(f"dw{self.counters}: int = 0")
            self.emit(f"while dw{self.counters} < 2:")
            self.ind += 1
            self.emit(f"print(dw{self.counters})")
            self.emit(f"dw{self.counters} += 1")
            self.ind -= 1
            self.emit("else:")
            self.ind += 1
            self.emit('print("done")')
            self.ind -= 1
        else:
            var = f"sa{self.counters}"
            vals = [str(self.rng.randint(0, 4)) for _ in range(2)]
            bump = self.rng.randint(3, 7)
            self.emit(f"{var}: list[int] = [{', '.join(vals)}]")
            self.emit(f"{var}[0] += {bump}")
            self.emit(f"print({var})")
            self.emit(f"if {var}:")
            self.ind += 1
            self.emit('print("yes")')
            self.ind -= 1
            self.emit("else:")
            self.ind += 1
            self.emit('print("no")')
            self.ind -= 1
            empty = f"se{self.counters}"
            self.emit(f"{empty}: list[int] = []")
            self.emit(f"if {empty}:")
            self.ind += 1
            self.emit('print("yes")')
            self.ind -= 1
            self.emit("else:")
            self.ind += 1
            self.emit('print("no")')
            self.ind -= 1

    def method_tail_stmt(self) -> None:
        """The extended bytes/str/list/builtin method surface, byte-exact in probes."""
        self.counters += 1
        shape = self.rng.random()
        if shape < 0.2:
            var = f"bt{self.counters}"
            content = "".join(self.rng.choice("abc") for _ in range(5))
            self.emit(f'{var}: bytes = b"{content}"')
            self.emit(f'print({var}.find(b"b"), {var}.count(b"a"), {var}.startswith(b"a"), {var}.endswith(b"c"))')
            self.emit(f'print({var}.replace(b"a", b"z"), len({var}.split(b"b")))')
            self.emit(f'print({var}.rfind(b"b"), {var}.rsplit(b"b", 1))')
        elif shape < 0.4:
            word = self.rng.choice(["abc123", "ABC", "x"])
            self.emit(f'print("{word}".isalpha(), "{word}".isdigit(), "{word}".isalnum(), "{word}".isspace())')
            width = self.rng.randint(3, 5)
            self.emit(f'print("7".zfill({width}), "x".center(5, "-"))')
        elif shape < 0.58:
            text = self.rng.choice(["a,b,c,d", "p,q,r", "x,y"])
            self.emit(f'print("{text}".partition(","), "{text}".rsplit(",", 1))')
            self.emit(f'print("{text}".split(",", 1), "{text}".splitlines())')
            self.emit('print("a\\nb\\n".partition(","), "a\\nb\\n".rpartition(","))')
            self.emit('print("a\\nb\\n".splitlines())')
        elif shape < 0.76:
            var = f"lt{self.counters}"
            vals = [str(self.rng.randint(0, 9)) for _ in range(3)]
            extra = self.rng.randint(10, 19)
            self.emit(f"{var}: list[int] = [{', '.join(vals)}]")
            self.emit(f"{var}.insert(1, {extra})")
            self.emit(f"print({var}, {var}.index({vals[1]}))")
            self.emit(f"{var}.remove({extra})")
            self.emit(f"print({var})")
        elif shape < 0.9:
            var = f"ab{self.counters}"
            vals = [str(self.rng.randint(0, 4)) for _ in range(3)]
            self.emit(f"{var}: list[int] = [{', '.join(vals)}]")
            self.emit(f"print(sum({var}), any({var}), all({var}))")
        else:
            words = self.rng.sample(["aaa", "b", "cc"], 3)
            self.emit(f"print(min({words!r}, key=len), max({words!r}, key=len))")
            vals = [str(self.rng.randint(0, 9)) for _ in range(3)]
            self.emit(f"print(sorted([{', '.join(vals)}], reverse=True))")

    def helper_defs(self) -> str:
        """Small typed helpers the probe calls across function boundaries.

        The ownership-transfer shapes ARC insertion lives in stay first; the
        widened tail covers object construction/method calls, default and
        keyword calls, tuple returns, recursion, closures, generators and
        module-level class dispatch. Verified byte-exact shapes only.
        """
        parts: list[str] = []
        shape = self.rng.random()
        if shape < 0.2:
            mul = self.rng.randint(2, 3)
            parts.append(
                "def make_values(n: int) -> list[int]:\n"
                "    out: list[int] = []\n"
                "    for i in range(n):\n"
                f"        out.append(i * {mul})\n"
                "    return out\n"
            )
            parts.append(
                "def total_of(xs: list[int]) -> int:\n"
                "    total: int = 0\n"
                "    for x in xs:\n"
                "        total += x\n"
                "    return total\n"
            )
            self.helper_kind = "make_consume"
        elif shape < 0.36:
            extra = self.rng.randint(10, 99)
            parts.append(f"def push_extra(xs: list[int]) -> None:\n    xs.append({extra})\n")
            self.helper_kind = "mutate_param"
        elif shape < 0.5:
            suffix = self.rng.choice(["!", "?", "."])
            parts.append(f'def shout(s: str) -> str:\n    return s.upper() + "{suffix}"\n')
            self.helper_kind = "transform"
        elif shape < 0.62:
            start = self.rng.randint(1, 4)
            step = self.rng.randint(2, 5)
            parts.append(
                "class FuzzCounter:\n"
                "    def __init__(self, x: int) -> None:\n"
                "        self.x = x\n"
                "    def bump(self, n: int) -> int:\n"
                "        self.x += n\n"
                "        return self.x\n"
            )
            self.helper_kind = "object_model"
            self.helper_start = start
            self.helper_step = step
        elif shape < 0.72:
            parts.append("def total_with_defaults(a: int, b: int = 3, c: int = 5) -> int:\n    return a + b * c\n")
            parts.append("def pair_after(n: int) -> tuple[int, int]:\n    return n + 1, n + 2\n")
            self.helper_kind = "call_forms"
        elif shape < 0.8:
            parts.append("def fact(n: int) -> int:\n    if n <= 1:\n        return 1\n    return n * fact(n - 1)\n")
            self.helper_kind = "recursion"
        elif shape < 0.86:
            parts.append("from typing import Callable\n")
            parts.append(
                "def make_adder(n: int) -> Callable[[int], int]:\n"
                "    def add(x: int) -> int:\n"
                "        return x + n\n"
                "    return add\n"
            )
            parts.append(
                "def bump_counter() -> int:\n"
                "    total: int = 1\n"
                "    def bump() -> None:\n"
                "        nonlocal total\n"
                "        total += 2\n"
                "    bump()\n"
                "    return total\n"
            )
            self.helper_kind = "closure"
        elif shape < 0.93:
            parts.append(
                "def even_gen(n: int):\n    i: int = 0\n    while i < n:\n        yield i * 2\n        i += 1\n"
            )
            self.helper_kind = "generator"
        else:
            parts.append(
                "class FuzzBase:\n"
                "    def __init__(self, x: int) -> None:\n"
                "        self.x = x\n"
                "    def val(self) -> int:\n"
                "        return self.x + 1\n"
            )
            parts.append("class FuzzChild(FuzzBase):\n    def val(self) -> int:\n        return self.x + 2\n")
            parts.append(
                "class FuzzProp:\n"
                "    def __init__(self, x: int) -> None:\n"
                "        self.x = x\n"
                "    @property\n"
                "    def double(self) -> int:\n"
                "        return self.x * 2\n"
            )
            parts.append(
                "class FuzzStatic:\n"
                "    scale: int = 3\n"
                "    @classmethod\n"
                "    def make(cls, x: int) -> int:\n"
                "        return x * cls.scale\n"
                "    @staticmethod\n"
                "    def twice(x: int) -> int:\n"
                "        return x * 2\n"
            )
            self.helper_kind = "class_dispatch"
        return "\n".join(parts)

    def call_helper_stmt(self) -> None:
        kind = getattr(self, "helper_kind", "")
        self.counters += 1
        var = f"hv{self.counters}"
        if kind == "make_consume":
            n = self.rng.randint(2, 4)
            self.emit(f"{var}: list[int] = make_values({n})")
            self.emit(f"print({var}, total_of({var}))")
        elif kind == "mutate_param":
            vals = ", ".join(str(self.rng.randint(0, 9)) for _ in range(2))
            self.emit(f"{var}: list[int] = [{vals}]")
            self.emit(f"push_extra({var})")
            self.emit(f"print({var}, len({var}))")
        elif kind == "transform":
            word = repr(self.rng.choice(STR_POOL[:6]))
            self.emit(f"print(shout({word}), shout(shout({word})[0:1]))")
        elif kind == "object_model":
            start = getattr(self, "helper_start", 1)
            step = getattr(self, "helper_step", 2)
            self.emit(f"{var} = FuzzCounter({start})")
            self.emit(f"print({var}.bump({step}), {var}.x)")
        elif kind == "call_forms":
            n = self.rng.randint(1, 4)
            self.emit(f"print(total_with_defaults({n}), total_with_defaults({n}, 2), total_with_defaults({n}, c=2))")
            self.emit(f"pa{self.counters}, pb{self.counters} = pair_after({n})")
            self.emit(f"print(pa{self.counters}, pb{self.counters}, pair_after({n + 1}))")
        elif kind == "recursion":
            self.emit(f"print(fact({self.rng.randint(3, 5)}))")
        elif kind == "closure":
            n = self.rng.randint(2, 4)
            self.emit(f"{var} = make_adder({n})")
            self.emit(f"print({var}({n + 1}), bump_counter())")
        elif kind == "generator":
            total = f"gt{self.counters}"
            item = f"gx{self.counters}"
            self.emit(f"{total}: int = 0")
            self.emit(f"for {item} in even_gen({self.rng.randint(3, 5)}):")
            self.ind += 1
            self.emit(f"{total} += {item}")
            self.ind -= 1
            self.emit(f"print({total})")
        elif kind == "class_dispatch":
            base = f"cb{self.counters}"
            n = self.rng.randint(2, 5)
            self.emit(f"{base}: FuzzBase = FuzzChild({n})")
            self.emit(
                f"print({base}.val(), FuzzBase({n}).val(), FuzzProp({n}).double, "
                f"FuzzStatic.make({n}), FuzzStatic.twice({n}))"
            )

    def nested_container_mutation_stmt(self) -> None:
        """Nested container indexing and single-ownership mutation shapes."""
        self.counters += 1
        grid = f"ng{self.counters}"
        first = self.rng.randint(0, 4)
        second = self.rng.randint(5, 9)
        bump = self.rng.randint(2, 5)
        self.emit(f"{grid}: list[list[int]] = [[{first}, {first + 1}], [{second}, {second + 1}]]")
        self.emit(f"{grid}[0][1] += {bump}")
        self.emit(f"print({grid}, {grid}[-1][0])")
        mapping = f"nd{self.counters}"
        extra = self.rng.randint(10, 19)
        self.emit(f'{mapping}: dict[str, list[int]] = {{"a": [{first}, {first + 1}]}}')
        self.emit(f'{mapping}["a"].append({extra})')
        self.emit(f'print({mapping}["a"], len({mapping}))')

    def float_stmt(self) -> None:
        """Bounded float arithmetic, conversion and container shapes.

        The constants stay below the exponent-notation magnitudes of
        divergences 36/61 and the divisors are nonzero literals, so the
        comparison exercises arithmetic and ownership semantics rather than
        rediscovering the ledgered spelling gaps.
        """
        self.counters += 1
        first = f"fa{self.counters}"
        second = f"fb{self.counters}"
        smalls = [0.25, 0.5, 0.75, 1.25, 1.5, 1.75]
        a = self.rng.choice(smalls + [-v for v in smalls])
        b = self.rng.choice(smalls)
        divisor = self.rng.choice([0.25, 0.5, 1.0, 1.5])
        self.emit(f"{first}: float = {a!r}")
        self.emit(f"{second}: float = {b!r}")
        shape = self.rng.random()
        if shape < 0.28:
            self.emit(f"print({first} + {second}, {first} - {second}, {first} * {second}, {first} / {divisor!r})")
            self.emit(f"print(-{first}, abs(-{first}), {first} // {divisor!r}, {first} % {divisor!r})")
        elif shape < 0.55:
            whole = self.rng.randint(1, 3)
            self.emit(f'print(int({first}), float({whole}), str({first}) + "x")')
            self.emit(f"print(round({first}, 1), round({first}), round({first} + 0.05, 1))")
            self.emit(f"print({first}.is_integer(), (2.0).is_integer())")
        elif shape < 0.78:
            whole = self.rng.randint(1, 3)
            base = self.rng.choice([0.5, 1.5])
            self.emit(f"print(1 / 2, 3 / 2, {first} + {whole}, {whole} * {second})")
            self.emit(f"print(min({first}, {second}), max({first}, {second}), pow({base!r}, 2))")
            self.emit(f"print(divmod({first}, {divisor!r}))")
        else:
            third = self.rng.choice(smalls)
            extra = self.rng.choice(smalls)
            values = f"fl{self.counters}"
            item = f"fx{self.counters}"
            mapping = f"fd{self.counters}"
            self.emit(f"{values}: list[float] = [{first}, {second}, {third!r}]")
            self.emit(f"print(sum({values}), min({values}), max({values}), sorted({values}))")
            self.emit(f"{values}.append({extra!r})")
            self.emit(f"print({values}, len({values}), {values}[0])")
            self.emit(f"for {item} in {values}:")
            self.ind += 1
            self.emit(f"print({item} * 2.0)")
            self.ind -= 1
            self.emit(f'{mapping}: dict[str, float] = {{"a": {first}, "b": {second}}}')
            self.emit(f'print({mapping}["a"], sorted({mapping}), {mapping}.get("zz", 2.5))')

    def nested_exception_stmt(self) -> None:
        """Nested caught-exception control flow outside traceback divergence territory."""
        self.counters += 1
        bad = self.rng.choice(["x", "zz", ""])
        good = self.rng.randint(2, 9)
        self.emit("try:")
        self.ind += 1
        self.emit("try:")
        self.ind += 1
        self.emit(f'print(int("{bad}"))')
        self.ind -= 1
        self.emit("except KeyError as e:")
        self.ind += 1
        self.emit('print("inner", type(e).__name__)')
        self.ind -= 1
        self.ind -= 1
        self.emit("except ValueError as e:")
        self.ind += 1
        self.emit('print("outer", type(e).__name__)')
        self.ind -= 1
        self.emit("try:")
        self.ind += 1
        self.emit(f'print(int("{good}"))')
        self.ind -= 1
        self.emit("except ValueError:")
        self.ind += 1
        self.emit('print("bad")')
        self.ind -= 1
        self.emit("else:")
        self.ind += 1
        self.emit('print("inner-else")')
        self.ind -= 1

    def generate(self) -> str:
        helper_src = self.helper_defs()
        n = self.rng.randint(4, 8)
        for _ in range(n):
            pick = self.rng.random()
            if pick < 0.26:
                self.print_stmt()
            elif pick < 0.28:
                self.nested_container_mutation_stmt()
            elif pick < 0.38:
                self.if_stmt()
            elif pick < 0.47:
                self.for_range_stmt()
            elif pick < 0.53:
                self.list_stmt()
            elif pick < 0.57:
                self.while_stmt()
            elif pick < 0.60:
                self.str_iter_stmt()
            elif pick < 0.63:
                self.nested_list_stmt()
            elif pick < 0.66:
                self.exception_stmt()
            elif pick < 0.69:
                self.mutation_stmt()
            elif pick < 0.72:
                self.format_stmt()
            elif pick < 0.75:
                self.methods_stmt()
            elif pick < 0.78:
                self.loop_control_stmt()
            elif pick < 0.81:
                self.tuple_stmt()
            elif pick < 0.84:
                self.set_stmt()
            elif pick < 0.87:
                self.dict_stmt()
            elif pick < 0.90:
                self.iteration_adapter_stmt()
            elif pick < 0.93:
                self.slicing_stmt()
            elif pick < 0.955:
                self.comprehension_stmt()
            elif pick < 0.97:
                self.method_tail_stmt()
            elif pick < 0.98:
                self.control_surface_stmt()
            elif pick < 0.99:
                self.nested_exception_stmt()
            else:
                self.nested_container_mutation_stmt()
        self.call_helper_stmt()
        # Appending the float shape after the existing grammar consumes no
        # entropy earlier, so the established seed pins keep their meanings
        # while every generated program also exercises the float surface.
        self.float_stmt()
        body = "\n".join(self.lines)
        return (
            "# SPDX-License-Identifier: Apache-2.0\n"
            '"""Generated by scripts/differential_fuzz.py (#2326 lane 2)."""\n\n\n'
            + helper_src
            + "\n\ndef probe_main() -> None:\n"
            + "\n".join("    " + line for line in body.splitlines())
            + "\n\n\nprobe_main()\n"
        )


def generate_program(seed: int) -> str:
    return Gen(random.Random(seed)).generate()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", default="0-99", help="seed range, e.g. 0-99 or a single seed")
    parser.add_argument("--out", type=Path, default=Path("fuzz-findings"), help="where diverging programs save")
    parser.add_argument("--emit", type=int, metavar="SEED", help="print the program of one seed and exit")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args(argv)

    if args.emit is not None:
        print(generate_program(args.emit))
        return 0

    # Lazy import: the heavy runner machinery lives in the lane runner so the
    # generator stays importable on its own.
    runner = Path(__file__).with_name("differential_fuzz_run.py")
    import subprocess

    cmd = [sys.executable, str(runner), "--seeds", args.seeds, "--out", str(args.out), "--workers", str(args.workers)]
    return subprocess.run(cmd, cwd=Path(__file__).resolve().parents[1]).returncode


if __name__ == "__main__":
    sys.exit(main())
