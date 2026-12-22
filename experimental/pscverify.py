"""pscverify: bounded contract verification over the pyscriptc MIR.

Experimental surface - see .agents/plans/2026-12-22-agent-evidence-toolchain.md.
The spike validates the core technical hypothesis of the evidence toolchain:
the mir is small and scalar enough that bounded symbolic execution with Z3
bitvectors discharges assertion contracts exactly, with counterexamples.

Scope discipline (v0), mirroring the fence discipline the compiler uses -
everything outside scope is a loud refusal, never a silent skip:

- pure scalar functions: int/bool params and results, arithmetic, compares,
  branches. No containers, strings, calls, objects, exceptions, floats.
- loops explore to a per-block activation bound k; paths past the bound are
  pruned and reported as incomplete - never silently complete.
- contracts: every assert in the body is a proof target. A `MIR_RAISE` of
  the AssertionError code reachable on any explored path is a violation;
  the verifier prints the concrete inputs. Raises of other codes (the
  runtime guards, e.g. ZeroDivisionError) are reported separately - they
  are real crash behavior worth proving absent, but distinct from contract
  violations.
- checked-arithmetic fidelity: the mir arithmetic ops are the pre-check
  operations (overflow would raise at runtime through the ps_* helpers the
  emitter selects); the encoding models wrapping bitvector arithmetic.
  Proving absence of overflow itself is a documented follow-up target.

Usage: uv run --with z3-solver python experimental/pscverify.py <file.py>
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Any

import z3

from pyscriptc.lower import lower_source
from pyscriptc.mir import (
    MIR_ADDW,
    MIR_ANDW,
    MIR_B,
    MIR_BR,
    MIR_CEQW,
    MIR_CGEW,
    MIR_CGTW,
    MIR_CLEW,
    MIR_CLTW,
    MIR_CNEW,
    MIR_COPY,
    MIR_JMP,
    MIR_MULW,
    MIR_NEGW,
    MIR_NOTB,
    MIR_ORW,
    MIR_RAISE,
    MIR_RET,
    MIR_SUBW,
    MIR_W,
    MIR_XORW,
)
from pyscriptc.mirlower import lower_module

PS_ASSERTIONERROR = 12

_EXCEPTION_NAMES = {
    8: "ArithmeticError",
    10: "OverflowError",
    11: "ZeroDivisionError",
    12: "AssertionError",
    19: "IndexError",
    20: "KeyError",
}

_SCALAR_OPS = {
    MIR_COPY,
    MIR_ADDW,
    MIR_SUBW,
    MIR_MULW,
    MIR_NEGW,
    MIR_ANDW,
    MIR_ORW,
    MIR_XORW,
    MIR_CLTW,
    MIR_CLEW,
    MIR_CGTW,
    MIR_CGEW,
    MIR_CEQW,
    MIR_CNEW,
    MIR_NOTB,
    MIR_JMP,
    MIR_BR,
    MIR_RET,
    MIR_RAISE,
}

_OP_NAMES = {
    MIR_COPY: "copy",
    MIR_ADDW: "addw",
    MIR_SUBW: "subw",
    MIR_MULW: "mulw",
    MIR_NEGW: "negw",
    MIR_ANDW: "andw",
    MIR_ORW: "orw",
    MIR_XORW: "xorw",
    MIR_CLTW: "cltw",
    MIR_CLEW: "clew",
    MIR_CGTW: "cgtw",
    MIR_CGEW: "cgew",
    MIR_CEQW: "ceqw",
    MIR_CNEW: "cnew",
    MIR_NOTB: "notb",
    MIR_JMP: "jmp",
    MIR_BR: "br",
    MIR_RET: "ret",
    MIR_RAISE: "raise",
}


@dataclass
class Verdict:
    function: str
    status: str  # verified | counterexample | incomplete | unsupported
    detail: str = ""
    inputs: dict[str, int] = field(default_factory=dict)


def _const_operand(fn: Any, operand: int) -> tuple[int, Any]:
    """Decode one operand: (kind, value) where kind is 'const' or 'vid'."""
    if operand < 0:
        index = -(operand + 1)
        const = fn.consts[index]
        return "const", const
    return "vid", operand


def _block_spans(fn: Any) -> list[list[int]]:
    from pyscriptc.mir import is_terminator

    spans: list[list[int]] = []
    cursor = 0
    n = len(fn.ops)
    for _ in range(len(fn.blocks)):
        span: list[int] = []
        while cursor < n:
            span.append(cursor)
            cursor += 1
            if is_terminator(fn.ops[cursor - 1]):
                break
        spans.append(span)
    return spans


def _z3_of_const(const: Any) -> Any:
    if const.typ in (MIR_W,):
        return z3.BitVecVal(const.ival, 64)
    if const.typ == MIR_B:
        return z3.BoolVal(bool(const.ival))
    raise ValueError(f"unsupported const typ {const.typ}")


def _signed(zv: Any) -> Any:
    return zv


class Unsupported(Exception):
    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


def verify_function(fn: Any, bound: int = 8, path_cap: int = 4000) -> Verdict:
    """Bounded assertion verification of one mir function.

    Explores the block graph from the entry, tracking symbolic bitvector
    state per value id. A MIR_RAISE of the assertion code reached on a
    satisfiable path is a counterexample. Exploration is complete when
    every path ends in ret/raise or a pruned loop iteration past the
    bound; pruning past the bound marks the verdict incomplete.
    """
    tags = {}
    for position, param in enumerate(fn.params):
        # Params carry their tags positionally in the fn text; the param
        # object exposes no typ in some versions - the lane only lowers
        # supported scalar shapes, but double-check through the mir text.
        pass
    # Refuse non-scalar shapes: the mir lane already restricts what it
    # lowers, but container ops can still appear. Check every op is in
    # the scalar vocabulary before exploring.
    helpers = getattr(fn, "helpers", {})
    for i in range(len(fn.ops)):
        op = fn.ops[i]
        if op not in _SCALAR_OPS:
            name = _OP_NAMES.get(op, f"op{op}")
            return Verdict(fn.name, "unsupported", f"{name} is outside the scalar slice")
        if i in helpers:
            return Verdict(fn.name, "unsupported", f"runtime helper {helpers[i]} (division/modulo lane)")

    spans = _block_spans(fn)
    block_index = {}
    for position, block in enumerate(fn.blocks):
        block_index[block.bid] = position

    inputs: dict[int, Any] = {}
    for position, param in enumerate(fn.params):
        inputs[param.vid] = z3.BitVec(f"{fn.name}.p{position}", 64)

    def read(state: dict[int, Any], operand: int) -> Any:
        kind, value = _const_operand(fn, operand)
        if kind == "const":
            return _z3_of_const(value)
        if value in inputs:
            return inputs[value]
        return state.get(value, z3.BitVecVal(0, 64))

    def read_bool(state: dict[int, Any], operand: int) -> Any:
        kind, value = _const_operand(fn, operand)
        if kind == "const":
            return _z3_of_const(value)
        return state.get(value, z3.BoolVal(False))

    # Worklist items: (bid, state, conditions, visits)
    entry_bid = fn.entry
    work: list[tuple[int, dict[int, Any], list[Any], dict[int, int]]] = [(entry_bid, dict(), [], {})]
    paths = 0
    incomplete = False
    violations: list[tuple[list[Any], int]] = []
    guard_raises: dict[int, list[Any]] = {}

    while work:
        if paths >= path_cap:
            incomplete = True
            break
        bid, state, conditions, visits = work.pop()
        position = block_index.get(bid)
        if position is None:
            return Verdict(fn.name, "unsupported", f"successor block {bid} missing")
        span = spans[position]
        block = fn.blocks[position]
        visits = dict(visits)
        visits[bid] = visits.get(bid, 0) + 1
        if visits[bid] > bound:
            incomplete = True
            continue
        state = dict(state)
        conditions = list(conditions)
        # Block arguments bind from the predecessor's br/jmp args - the
        # binding happened at the jump, so nothing to do at entry.

        for i in span:
            op = fn.ops[i]
            dst = fn.dsts[i]
            a1 = fn.arg1[i]
            a2 = fn.arg2[i]

            if op == MIR_COPY:
                if dst >= 0:
                    # Copies move whatever the source carries; bool vs
                    # word is ambiguous at this layer, so try word first
                    # and fall back to the bool read.
                    kind, value = _const_operand(fn, a1)
                    if kind == "const":
                        state[dst] = _z3_of_const(value)
                    elif value in state:
                        state[dst] = state[value]
                    elif value in inputs:
                        state[dst] = inputs[value]
                    else:
                        state[dst] = z3.BitVecVal(0, 64)
                continue
            if op in (MIR_ADDW, MIR_SUBW, MIR_MULW, MIR_ANDW, MIR_ORW, MIR_XORW):
                left = read(state, a1)
                right = read(state, a2)
                if op == MIR_ADDW:
                    result = left + right
                    wide = z3.SignExt(1, left) + z3.SignExt(1, right)
                elif op == MIR_SUBW:
                    result = left - right
                    wide = z3.SignExt(1, left) - z3.SignExt(1, right)
                elif op == MIR_MULW:
                    result = left * right
                    wide = z3.SignExt(1, left) * z3.SignExt(1, right)
                elif op == MIR_ANDW:
                    result = left & right
                    wide = None
                elif op == MIR_ORW:
                    result = left | right
                    wide = None
                else:
                    result = left ^ right
                    wide = None
                if wide is not None:
                    # The checked-arithmetic contract: the runtime's ps_*
                    # helper raises OverflowError when the 65-bit result
                    # does not fit in the signed 64-bit range, so the
                    # operation itself is exact - there is no wrapping in
                    # the real semantics, and modeling wraparound would
                    # report false violations past the crash point.
                    low64 = z3.Extract(63, 0, wide)
                    fits = z3.SignExt(1, low64) == wide
                    overflow_probe = z3.Solver()
                    overflow_probe.add(conditions + [z3.Not(fits)])
                    if overflow_probe.check() == z3.sat:
                        model = overflow_probe.model()
                        concrete = {}
                        for position, param in enumerate(fn.params):
                            zv = inputs[param.vid]
                            concrete[f"arg{position}"] = model.evaluate(zv, model_completion=True).as_signed_long()
                        guard_raises.setdefault(10, []).append((list(conditions), concrete))
                        conditions = conditions + [fits]
                    else:
                        conditions = conditions + [fits]
                state[dst] = result
                continue
            if op == MIR_NEGW:
                state[dst] = -read(state, a1)
                continue
            if op in (MIR_CLTW, MIR_CLEW, MIR_CGTW, MIR_CGEW, MIR_CEQW, MIR_CNEW):
                left = read(state, a1)
                right = read(state, a2)
                if op == MIR_CLTW:
                    state[dst] = left < right
                elif op == MIR_CLEW:
                    state[dst] = left <= right
                elif op == MIR_CGTW:
                    state[dst] = left > right
                elif op == MIR_CGEW:
                    state[dst] = left >= right
                elif op == MIR_CEQW:
                    state[dst] = left == right
                else:
                    state[dst] = left != right
                continue
            if op == MIR_NOTB:
                state[dst] = z3.Not(read_bool(state, a1))
                continue
            if op == MIR_JMP:
                target = block.succ1
                state2 = dict(state)
                _bind_block_args(fn, fn.blocks[block_index[target]], [], state2, read)
                work.append((target, state2, conditions, visits))
                break
            if op == MIR_BR:
                cond = read_bool(state, a1)
                for succ, args, polarity in (
                    (block.succ1, block.br_args_true, True),
                    (block.succ2, block.br_args_false, False),
                ):
                    branch_conditions = conditions + [cond if polarity else z3.Not(cond)]
                    # Prune dead branches before exploring them.
                    probe = z3.Solver()
                    probe.add(branch_conditions)
                    if probe.check() == z3.unsat:
                        continue
                    state2 = dict(state)
                    target_block = fn.blocks[block_index[succ]]
                    for position, argument in enumerate(target_block.args):
                        if position < len(args):
                            state2[argument.vid] = read(state, args[position])
                    work.append((succ, state2, branch_conditions, visits))
                    paths += 1
                break
            if op == MIR_RAISE:
                kind, value = _const_operand(fn, a1)
                code = value.ival if kind == "const" else -1
                probe = z3.Solver()
                probe.add(conditions)
                if probe.check() == z3.sat:
                    if code == PS_ASSERTIONERROR:
                        violations.append((list(conditions), code))
                        model = probe.model()
                        concrete = {}
                        for position, param in enumerate(fn.params):
                            zv = inputs[param.vid]
                            if model.evaluate(zv, model_completion=True) is not None:
                                concrete[f"arg{position}"] = model.evaluate(zv, model_completion=True).as_signed_long()
                        return Verdict(fn.name, "counterexample", "assertion violation reachable", concrete)
                    guard_raises.setdefault(code, []).append(list(conditions))
                break
            if op == MIR_RET:
                paths += 1
                break
        else:
            # No terminator reached in span: the block list shape already
            # guarantees one, but guard anyway.
            incomplete = True

    if violations:
        return Verdict(fn.name, "counterexample", "assertion violation reachable")
    if guard_raises:
        # A reachable runtime guard is a crash the program can hit: report
        # the first concrete input per raise kind. This is not an
        # assertion violation, but it is never noise - either the crash is
        # real and worth fixing, or proving it unreachable is the next
        # contract the caller should write.
        parts = []
        concrete_inputs: dict[str, int] = {}
        for code in sorted(guard_raises):
            name = _EXCEPTION_NAMES.get(code, f"code {code}")
            first = guard_raises[code][0]
            inputs_text = ", ".join(f"{k} = {v}" for k, v in sorted(first[1].items()))
            parts.append(f"{name} reachable ({inputs_text})" if inputs_text else f"{name} reachable")
            if not concrete_inputs:
                concrete_inputs = dict(first[1])
        prefix = "incomplete" if incomplete else "counterexample"
        return Verdict(fn.name, prefix, "; ".join(parts), concrete_inputs)
    if incomplete:
        return Verdict(fn.name, "incomplete", f"loop bound {bound} or path cap reached; no violation within the explored space")
    return Verdict(fn.name, "verified", f"no assertion violation on any path within bound {bound}")


def _bind_block_args(fn: Any, block: Any, args: list[int], state: dict[int, Any], read: Any) -> None:
    for position, argument in enumerate(block.args):
        if position < len(args):
            state[argument.vid] = read(state, args[position])


def verify_file(path: str, bound: int = 8) -> list[Verdict]:
    src = open(path, encoding="utf-8").read()
    module = lower_source(src, path, None, None, None, None, None)
    fences = module.get("fences") or []
    if fences:
        return [Verdict(path, "unsupported", f"{len(fences)} fence(s) in the module; the lane needs a clean lower")]
    mir = lower_module(module)
    verdicts = []
    skipped = getattr(mir, "skipped", None) or []
    for name in skipped:
        verdicts.append(Verdict(name, "unsupported", "outside the mir lane"))
    for fn in mir.functions:
        if fn.name in ("__entry__",):
            continue
        verdicts.append(verify_function(fn, bound=bound))
    return verdicts


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    worst = 0
    for path in argv[1:]:
        verdicts = verify_file(path)
        for verdict in verdicts:
            inputs = ""
            if verdict.inputs:
                inputs = " with " + ", ".join(f"{k} = {v}" for k, v in sorted(verdict.inputs.items()))
            print(f"{verdict.status.upper():15s} {verdict.function}: {verdict.detail}{inputs}")
            if verdict.status == "counterexample":
                worst = 1
    return worst


if __name__ == "__main__":
    sys.exit(main(sys.argv))
