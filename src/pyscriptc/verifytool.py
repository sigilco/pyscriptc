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

The container slice: list[int] joins the scalars. Cells model aliasing
exactly - a copy shares the cell id, so mutation through either name is
visible to both. Lengths carry the capacity assumption [0, 2^31), the
documented line between machine-reachable behavior and theoretical
i64max noise. seqget/seqset model Python negative indexing and the
IndexError crash; newseq/seqpush/seqlen round out the vocabulary.
Contents are z3 arrays, quantified lazily - verification covers every
list of every length within the capacity assumption.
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
    MIR_CALL,
    MIR_CEQW,
    MIR_CGEW,
    MIR_CGTW,
    MIR_CLEW,
    MIR_CLTW,
    MIR_CNEW,
    MIR_COPY,
    MIR_JMP,
    MIR_MAP_GET,
    MIR_MAP_HAS,
    MIR_MAP_LEN,
    MIR_MAP_PUT,
    MIR_MULW,
    MIR_NEGW,
    MIR_NEWSEQ,
    MIR_NOTB,
    MIR_ORW,
    MIR_RAISE,
    MIR_RET,
    MIR_SEQGET,
    MIR_SEQLEN,
    MIR_SEQPUSH,
    MIR_SEQSET,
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
    MIR_NEWSEQ,
    MIR_SEQGET,
    MIR_SEQSET,
    MIR_SEQPUSH,
    MIR_SEQLEN,
    MIR_CALL,
    MIR_MAP_PUT,
    MIR_MAP_GET,
    MIR_MAP_HAS,
    MIR_MAP_LEN,
}

_OP_NAMES = {
    MIR_COPY: "copy",
    MIR_NEWSEQ: "newseq",
    MIR_SEQGET: "seqget",
    MIR_SEQSET: "seqset",
    MIR_SEQPUSH: "seqpush",
    MIR_SEQLEN: "seqlen",
    MIR_CALL: "call",
    MIR_MAP_PUT: "map_put",
    MIR_MAP_GET: "mapget",
    MIR_MAP_HAS: "maphas",
    MIR_MAP_LEN: "maplen",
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


def verify_function(fn: Any, bound: int = 8, path_cap: int = 4000, requires: tuple = ()) -> Verdict:
    """Bounded assertion verification of one mir function.

    Explores the block graph from the entry, tracking symbolic bitvector
    state per value id. A MIR_RAISE of the assertion code reached on a
    satisfiable path is a counterexample. Exploration is complete when
    every path ends in ret/raise or a pruned loop iteration past the
    bound; pruning past the bound marks the verdict incomplete.
    """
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
            name = helpers[i].split(" ")[0]
            if name not in ("floordiv", "mod", "imod"):
                return Verdict(fn.name, "unsupported", f"runtime helper {helpers[i]} outside the modeled division lane")
        if op == MIR_SEQGET and fn.arg3[i] != 0:
            return Verdict(
                fn.name, "unsupported", "seqget over non-int elements - the container slice models list[int] only"
            )
        if op == MIR_MAP_GET and fn.arg3[i] != 0:
            return Verdict(
                fn.name, "unsupported", "mapget over non-int values - the dict slice models dict[int, int] only"
            )
        if op == MIR_CALL and fn.callees.get(fn.arg1[i]) != "rt:ps_map_new_k":
            return Verdict(
                fn.name, "unsupported", f"call @{fn.callees.get(fn.arg1[i], '?')} outside the dict-construction lane"
            )

    spans = _block_spans(fn)
    block_index = {}
    for position, block in enumerate(fn.blocks):
        block_index[block.bid] = position

    inputs: dict[int, Any] = {}
    input_list: list[Any] = []
    cell_counter = [0]
    cell_lens: dict[int, Any] = {}

    def fresh_cell(length: Any, label: str, kind: str = "seq") -> tuple[int, Any, Any]:
        # The "open" kind exists because mir parameters carry only the
        # pointer tag - whether a p-typed parameter is a list or a dict is
        # invisible until the first container op. An open cell carries both
        # arrays and pins to seq or map at first use; mixed use is a loud
        # refusal. Constructions (newseq, map_new) know their kind directly.
        cell_counter[0] += 1
        cid = cell_counter[0]
        arr = z3.Array(f"{fn.name}.c{cid}.{label}", z3.BitVecSort(64), z3.BitVecSort(64))
        if kind == "open":
            present = z3.Array(f"{fn.name}.c{cid}.p{label}", z3.BitVecSort(64), z3.BoolSort())
            return cid, (kind, length, arr, present)
        if kind == "map":
            present = z3.K(z3.BitVecSort(64), z3.BoolVal(False))
            return cid, (kind, length, arr, present)
        return cid, (kind, length, arr, None)

    initial_state: dict[int, Any] = {}
    initial_cells: dict[int, tuple[Any, Any]] = {}
    param_len_by_pos: dict[int, Any] = {}
    for position, param in enumerate(fn.params):
        if getattr(param, "typ", 0) == 5:
            # A list parameter is an abstract cell: unconstrained contents,
            # a length constrained only to be non-negative. Verification is
            # over every possible list of every length - no bound needed,
            # because array theory quantifies over contents lazily.
            length = z3.BitVec(f"{fn.name}.len{position}", 64)
            cid, cellval = fresh_cell(length, "param", kind="open")
            initial_state[param.vid] = ("cell", cid)
            initial_cells[cid] = cellval
            cell_lens[cid] = length
            param_len_by_pos[position] = length
        else:
            inputs[param.vid] = z3.BitVec(f"{fn.name}.p{position}", 64)
        while len(input_list) <= position:
            input_list.append(None)
        if param.vid in inputs:
            input_list[position] = inputs[param.vid]

    # The requires assumptions: contract expressions are written against
    # the source parameter names, and the caller passes them as a
    # (param_names, expressions) pair. They seed every path's conditions.
    seed: list[Any] = []
    param_names, expressions = requires
    for expression in expressions:
        env = {name: input_list[pos] for pos, name in enumerate(param_names) if pos < len(input_list)}
        lenenv = {name: param_len_by_pos[pos] for pos, name in enumerate(param_names) if pos in param_len_by_pos}
        env["__lenenv__"] = lenenv
        seed.append(eval_contract(expression, env, fn.name))
    for length in cell_lens.values():
        # The capacity assumption: real lists are bounded by memory, so
        # lengths live in [0, 2^31). Without it every push is a theoretical
        # i64max overflow no machine can reach - noise, not signal.
        seed.append(z3.And(length >= 0, length < (1 << 31)))

    def concrete_inputs(model: Any) -> dict[str, int]:
        concrete: dict[str, int] = {}
        for position, param in enumerate(fn.params):
            if param.vid in inputs:
                zv = inputs[param.vid]
                concrete[f"arg{position}"] = model.evaluate(zv, model_completion=True).as_signed_long()
            elif position in param_len_by_pos:
                lv = model.evaluate(param_len_by_pos[position], model_completion=True)
                concrete[f"arg{position}_len"] = lv.as_signed_long()
        return concrete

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

    # Worklist items: (bid, state, cells, conditions, visits). state maps a
    # vid either to a scalar z3 expr or to a ("cell", id) pair; cells maps
    # the id to its current (length, array) version. Copies share the cell
    # id, which is exactly aliasing: mutation versions the cell once and
    # every alias reads the new version.
    entry_bid = fn.entry
    work: list[tuple[int, dict[int, Any], dict[int, tuple[Any, Any]], list[Any], dict[int, int]]] = [
        (entry_bid, dict(initial_state), dict(initial_cells), list(seed), {})
    ]
    paths = 0
    incomplete = False
    violations: list[tuple[list[Any], int]] = []
    guard_raises: dict[int, list[Any]] = {}

    while work:
        if paths >= path_cap:
            incomplete = True
            break
        bid, state, cells, conditions, visits = work.pop()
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
        cells = dict(cells)
        conditions = list(conditions)
        # Block arguments bind from the predecessor's br/jmp args - the
        # binding happened at the jump, so nothing to do at entry.

        for i in span:
            op = fn.ops[i]
            dst = fn.dsts[i]
            a1 = fn.arg1[i]
            a2 = fn.arg2[i]

            if op == MIR_COPY and i in fn.helpers and dst >= 0:
                name = fn.helpers[i].split(" ")[0]
                left = read(state, a1)
                right = read(state, a2)
                # Runtime contract of the division lane: zero divisor is the
                # ZeroDivisionError crash, and the i64-min/-1 pair is the
                # OverflowError crash - both modeled as guard raises exactly
                # like checked arithmetic, never as silent wraparound.
                for probe_conditions, code in (
                    ([right == 0], 11),
                    ([right != 0, z3.And(left == z3.BitVecVal(-(1 << 63), 64), right == z3.BitVecVal(-1, 64))], 10),
                ):
                    probe = z3.Solver()
                    probe.add(conditions + probe_conditions)
                    if probe.check() == z3.sat:
                        model = probe.model()
                        concrete = concrete_inputs(model)
                        guard_raises.setdefault(code, []).append((list(conditions), concrete))
                conditions = conditions + [
                    right != 0,
                    z3.Not(z3.And(left == z3.BitVecVal(-(1 << 63), 64), right == z3.BitVecVal(-1, 64))),
                ]
                # Python floors toward negative infinity; z3 sdiv truncates
                # toward zero. The correction subtracts one when the
                # truncated remainder is nonzero and the signs differ.
                quot = left / right
                rem = z3.SRem(left, right)
                signs_differ = (left < 0) != (right < 0)
                floored = quot - z3.If(z3.And(rem != 0, signs_differ), z3.BitVecVal(1, 64), z3.BitVecVal(0, 64))
                if name == "floordiv":
                    state[dst] = floored
                else:
                    state[dst] = left - right * floored
                continue
            if op == MIR_COPY:
                if dst >= 0:
                    if a2 == 5:
                        # A pointer copy moves the cell reference itself -
                        # this IS aliasing, and the shared cell id is what
                        # makes mutation through either name visible to both.
                        kind, value = _const_operand(fn, a1)
                        if kind != "const" and value in state:
                            state[dst] = state[value]
                        continue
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
            if op == MIR_NEWSEQ:
                # arg1 is the allocation capacity - no semantic content -
                # and arg2 the initial length. Contents start unconstrained
                # because the construction is immediately followed by the
                # seqset writes that fill it.
                length = read(state, a2)
                cid, cellval = fresh_cell(length, "new")
                cells[cid] = cellval
                state[dst] = ("cell", cid)
                continue
            if op in (MIR_SEQGET, MIR_SEQSET, MIR_SEQPUSH, MIR_SEQLEN):
                kind, seqvid = _const_operand(fn, a1)
                binding = state.get(seqvid) if kind != "const" else None
                if not (isinstance(binding, tuple) and binding[0] == "cell"):
                    return Verdict(fn.name, "unsupported", "seq op on a value with no cell")
                cid = binding[1]
                if cid not in cells:
                    return Verdict(fn.name, "unsupported", "seq op on a cell that never materialized")
                cellval = cells[cid]
                if cellval[0] == "open":
                    cellval = ("seq", cellval[1], cellval[2], None)
                    cells[cid] = cellval
                if cellval[0] != "seq":
                    return Verdict(fn.name, "unsupported", "seq op on a dict cell - mixed container types")
                _, len_e, arr, _present = cellval
                if op == MIR_SEQLEN:
                    state[dst] = len_e
                    continue
                if op == MIR_SEQPUSH:
                    value = read(state, a2)
                    cells[cid] = ("seq", len_e + 1, z3.Store(arr, len_e, value), None)
                    continue
                index = read(state, a2)
                # Python indexing: a negative index counts back from the
                # end, and either way an out-of-range index is the runtime's
                # IndexError crash - a guard raise, modeled exactly like the
                # arithmetic crashes.
                effective = z3.If(index < 0, index + len_e, index)
                out_of_range = z3.Or(effective < 0, effective >= len_e)
                probe = z3.Solver()
                probe.add(conditions + [out_of_range])
                if probe.check() == z3.sat:
                    model = probe.model()
                    concrete = {}
                    for position, param in enumerate(fn.params):
                        if param.vid in inputs:
                            if param.vid in inputs:
                                zv = inputs[param.vid]
                                concrete[f"arg{position}"] = model.evaluate(zv, model_completion=True).as_signed_long()
                    guard_raises.setdefault(19, []).append((list(conditions), concrete))
                conditions = conditions + [z3.Not(out_of_range)]
                if op == MIR_SEQGET:
                    state[dst] = arr[effective]
                else:
                    value = read(state, fn.arg3[i])
                    cells[cid] = ("seq", len_e, z3.Store(arr, effective, value), None)
                continue
            if op == MIR_CALL:
                # The only admitted call: rt:ps_map_new_k, an empty dict
                # construction. Keys and values both model as i64 words -
                # the gates in the pre-scan keep non-int values out, and
                # the key-type gap is documented in the module docstring.
                cid, cellval = fresh_cell(z3.BitVecVal(0, 64), "map", kind="map")
                cells[cid] = cellval
                state[dst] = ("cell", cid)
                continue
            if op in (MIR_MAP_PUT, MIR_MAP_GET, MIR_MAP_HAS, MIR_MAP_LEN):
                kind, mapvid = _const_operand(fn, a1)
                binding = state.get(mapvid) if kind != "const" else None
                if not (isinstance(binding, tuple) and binding[0] == "cell"):
                    return Verdict(fn.name, "unsupported", "map op on a value with no cell")
                cid = binding[1]
                if cid not in cells:
                    return Verdict(fn.name, "unsupported", "map op on a cell that never materialized")
                cellval = cells[cid]
                if cellval[0] == "open":
                    cellval = ("map", cellval[1], cellval[2], cellval[3])
                    cells[cid] = cellval
                if cellval[0] != "map":
                    return Verdict(fn.name, "unsupported", "map op on a list cell - mixed container types")
                _, len_e, contents, present = cellval
                if op == MIR_MAP_LEN:
                    state[dst] = len_e
                    continue
                key = read(state, a2)
                if op == MIR_MAP_HAS:
                    state[dst] = z3.Select(present, key)
                    continue
                if op == MIR_MAP_PUT:
                    value = read(state, fn.arg3[i])
                    was_present = z3.Select(present, key)
                    one = z3.BitVecVal(1, 64)
                    zero = z3.BitVecVal(0, 64)
                    cells[cid] = (
                        "map",
                        len_e + z3.If(was_present, zero, one),
                        z3.Store(contents, key, value),
                        z3.Store(present, key, z3.BoolVal(True)),
                    )
                    continue
                # MAP_GET: a missing key is the runtime's KeyError crash,
                # modeled exactly like the IndexError lane.
                missing = z3.Not(z3.Select(present, key))
                probe = z3.Solver()
                probe.add(conditions + [missing])
                if probe.check() == z3.sat:
                    model = probe.model()
                    concrete = concrete_inputs(model)
                    guard_raises.setdefault(20, []).append((list(conditions), concrete))
                conditions = conditions + [z3.Select(present, key)]
                state[dst] = z3.Select(contents, key)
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
                        concrete = concrete_inputs(model)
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
                work.append((target, state2, dict(cells), conditions, visits))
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
                    work.append((succ, state2, dict(cells), branch_conditions, visits))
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
                        concrete = concrete_inputs(model)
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
        return Verdict(
            fn.name, "incomplete", f"loop bound {bound} or path cap reached; no violation within the explored space"
        )
    return Verdict(fn.name, "verified", f"no assertion violation on any path within bound {bound}")


def _bind_block_args(fn: Any, block: Any, args: list[int], state: dict[int, Any], read: Any) -> None:
    for position, argument in enumerate(block.args):
        if position < len(args):
            state[argument.vid] = read(state, args[position])


def extract_requires(src: str) -> tuple[str, dict[str, list[Any]]]:
    """Split leading `requires(...)` statements out of every function body.

    The contract spelling is valid executable Python: under CPython a
    contracts library enforces it at runtime, and here the verifier reads
    it as an assumption. The mir lane cannot lower the call (it names a
    library function outside the scalar slice), so extraction rewrites the
    source through the AST: unparse keeps the rest of the program
    byte-semantics-identical while the requires expressions ride the
    verifier's own channel. Only leading contiguous requires statements
    count - a requires anywhere else is a loud refusal at evaluation.
    """
    import ast

    tree = ast.parse(src)
    # The contract names import from the runtime module under CPython;
    # the verifier consumes the statements itself, so the import lines
    # strip out of the rewritten source - the mir lane has no module to
    # resolve them against, and they carry no runtime meaning here.
    tree.body = [
        stmt
        for stmt in tree.body
        if not (isinstance(stmt, ast.ImportFrom) and any(name.name in ("requires", "ensures") for name in stmt.names))
    ]
    contracts: dict[str, list[Any]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        exprs: list[Any] = []
        body = list(node.body)
        # Skip the docstring position.
        start = 0
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            start = 1
        index = start
        while index < len(body):
            stmt = body[index]
            if (
                isinstance(stmt, ast.Expr)
                and isinstance(stmt.value, ast.Call)
                and isinstance(stmt.value.func, ast.Name)
                and stmt.value.func.id == "requires"
            ):
                if len(stmt.value.args) != 1:
                    raise Unsupported(f"{node.name}: requires takes exactly one condition")
                exprs.append(stmt.value.args[0])
                index += 1
                continue
            break
        if exprs:
            contracts[node.name] = exprs
            del body[start:index]
            if not body:
                body.append(ast.Expr(value=ast.Constant(value=0)))
            node.body = body
        # ensures(cond) before a return is a postcondition spelled as a
        # statement; under the verifier it is the same target as an assert,
        # so the rewrite is literal.
        for position, stmt in enumerate(node.body):
            if (
                isinstance(stmt, ast.Expr)
                and isinstance(stmt.value, ast.Call)
                and isinstance(stmt.value.func, ast.Name)
                and stmt.value.func.id == "ensures"
                and len(stmt.value.args) == 1
            ):
                node.body[position] = ast.Assert(test=stmt.value.args[0], msg=None)
    return ast.unparse(tree), contracts


def eval_contract(expr: Any, env: dict[str, Any], fname: str) -> Any:
    """Translate one requires expression AST into a z3 constraint.

    The vocabulary is deliberately small and loud: names bound to the
    function's parameters, int constants, arithmetic, comparisons
    including chains, boolean operators. Anything else is a refusal, not
    a silent weakening of the contract.
    """
    import ast

    if isinstance(expr, ast.BoolOp):
        values = [eval_contract(v, env, fname) for v in expr.values]
        if isinstance(expr.op, ast.And):
            return z3.And(*values)
        if isinstance(expr.op, ast.Or):
            return z3.Or(*values)
        raise Unsupported(f"{fname}: boolean operator in requires")
    if isinstance(expr, ast.UnaryOp):
        if isinstance(expr.op, ast.Not):
            return z3.Not(eval_contract(expr.operand, env, fname))
        if isinstance(expr.op, ast.USub):
            return -eval_contract(expr.operand, env, fname)
        raise Unsupported(f"{fname}: unary operator in requires")
    if isinstance(expr, ast.BinOp):
        left = eval_contract(expr.left, env, fname)
        right = eval_contract(expr.right, env, fname)
        if isinstance(expr.op, ast.Add):
            return left + right
        if isinstance(expr.op, ast.Sub):
            return left - right
        if isinstance(expr.op, ast.Mult):
            return left * right
        if isinstance(expr.op, ast.Mod):
            raise Unsupported(f"{fname}: modulo in requires needs the division lane")
        if isinstance(expr.op, ast.FloorDiv):
            raise Unsupported(f"{fname}: floordiv in requires needs the division lane")
        raise Unsupported(f"{fname}: operator in requires")
    if isinstance(expr, ast.Compare):
        if len(expr.ops) != len(expr.comparators):
            raise Unsupported(f"{fname}: malformed comparison")
        left = eval_contract(expr.left, env, fname)
        clauses = []
        for op, comparator in zip(expr.ops, expr.comparators, strict=True):
            right = eval_contract(comparator, env, fname)
            if isinstance(op, ast.Lt):
                clauses.append(left < right)
            elif isinstance(op, ast.LtE):
                clauses.append(left <= right)
            elif isinstance(op, ast.Gt):
                clauses.append(left > right)
            elif isinstance(op, ast.GtE):
                clauses.append(left >= right)
            elif isinstance(op, ast.Eq):
                clauses.append(left == right)
            elif isinstance(op, ast.NotEq):
                clauses.append(left != right)
            else:
                raise Unsupported(f"{fname}: comparison in requires")
            left = right
        return z3.And(*clauses)
    if isinstance(expr, ast.Call):
        if (
            isinstance(expr.func, ast.Name)
            and expr.func.id == "len"
            and len(expr.args) == 1
            and isinstance(expr.args[0], ast.Name)
        ):
            target = expr.args[0].id
            lenenv = env.get("__lenenv__", {})
            if target in lenenv:
                return lenenv[target]
            raise Unsupported(f"{fname}: len() in requires names '{target}', not a list parameter")
        raise Unsupported(f"{fname}: Call in requires")
    if isinstance(expr, ast.Name):
        if expr.id not in env:
            raise Unsupported(f"{fname}: requires names '{expr.id}', not a parameter")
        return env[expr.id]
    if isinstance(expr, ast.Constant):
        if isinstance(expr.value, bool):
            return z3.BoolVal(expr.value)
        if isinstance(expr.value, int):
            return z3.BitVecVal(expr.value, 64)
        raise Unsupported(f"{fname}: constant of type {type(expr.value).__name__} in requires")
    raise Unsupported(f"{fname}: {type(expr).__name__} in requires")


def verify_file(path: str, bound: int = 8) -> list[Verdict]:
    src = open(path, encoding="utf-8").read()
    try:
        rewritten, contracts = extract_requires(src)
    except Unsupported as refusal:
        return [Verdict(path, "unsupported", refusal.what)]
    module = lower_source(rewritten, path, None, None, None, None, None)
    fences = module.get("fences") or []
    # Fences attribute per function: a fence inside one function makes
    # that function unsupported, but module-level entry fences (the
    # __main__ printing harness of a probe, say) must not poison the
    # verification of the clean functions beside it.
    fences_by_fn: dict[str, str] = {}
    for fence in fences:
        fname = fence.get("function", "?") if isinstance(fence, dict) else "?"
        if fname not in ("main", "?", "__entry__"):
            fences_by_fn.setdefault(fname, fence.get("message", "fence") if isinstance(fence, dict) else str(fence))
    mir = lower_module(module)
    # The IR carries the source parameter names the contract expressions
    # reference; the mir param list only carries value ids.
    ir_params: dict[str, list[str]] = {}
    from pyscriptc.tacc import tacc

    for ir_fn in tacc(module, "functions"):
        names = [tacc(param, "name") for param in tacc(ir_fn, "params")]
        ir_params[tacc(ir_fn, "name")] = names
    verdicts = []
    skipped = getattr(mir, "skipped", None) or []
    for name in skipped:
        verdicts.append(Verdict(name, "unsupported", "outside the mir lane"))
    for fn in mir.functions:
        if fn.name in ("__entry__",):
            continue
        if fn.name in fences_by_fn:
            verdicts.append(Verdict(fn.name, "unsupported", f"fenced in the lowerer: {fences_by_fn[fn.name]}"))
            continue
        expressions = contracts.get(fn.name, [])
        names = ir_params.get(fn.name, [])
        try:
            verdicts.append(verify_function(fn, bound=bound, requires=(names, expressions)))
        except Unsupported as refusal:
            verdicts.append(Verdict(fn.name, "unsupported", refusal.what))
    return verdicts


def prove_files(paths: list[str], bound: int = 8, out: Any = None) -> int:
    """Verify files, print verdicts, return 1 on any counterexample else 0.

    Unsupported and incomplete are honest reporting, not failures: the exit
    code answers exactly one question - did anything provably break?
    """
    import sys as _sys

    stream = out if out is not None else _sys.stdout
    worst = 0
    for path in paths:
        verdicts = verify_file(path, bound=bound)
        for verdict in verdicts:
            inputs = ""
            if verdict.inputs:
                inputs = " with " + ", ".join(f"{k} = {v}" for k, v in sorted(verdict.inputs.items()))
            print(f"{verdict.status.upper():15s} {verdict.function}: {verdict.detail}{inputs}", file=stream)
            if verdict.status == "counterexample":
                worst = 1
    return worst


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    return prove_files(list(argv[1:]))


if __name__ == "__main__":
    sys.exit(main(sys.argv))
