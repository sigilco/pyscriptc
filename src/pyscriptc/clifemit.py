"""CLIF emission from the 3AC MIR: the dev-tier backend's emitter.

The dev-tier lane of the rearchitecture (epic #2337, issue #2299): where
`miremit.py` re-slotifies the SSA MIR into allocas to stay byte-identical
with the direct LLVM emitter, this emitter writes cranelift's text format
SSA-native — MIR value ids map one-to-one onto CLIF values, block
arguments map onto CLIF block parameters, and `MIR_COPY` is an alias, not
an instruction. `ps-clif-driver` (packaging/ps-clif-driver) compiles the
text to an object; the dev tier links it against the same runtime objects
the LLVM lane uses.

The scalar slice, first: int/float arithmetic with the checked-overflow
raiser spelled inline (`sadd_overflow` and friends branching to one
shared trap block per function), comparisons, conversions, and control
flow. Object operations raise `ClifError` — the dev-tier driver falls
back to the LLVM lane for a function whose MIR they touch, exactly the
strangler shape the MIR lane itself grew in.

Notes on the encoding:

- Constants materialize once at the top of the entry block, so their
  definitions dominate every use no matter which block reads them.
- A checked-arithmetic op splits its block: the overflow flag branches
  to the shared trap block or to a fresh continuation block carrying
  the rest of the MIR block's stream. Fragmentation preserves dominance
  because the fragments stay in program order and no MIR jump targets
  the middle of a block.
- `ps_raise_code` is noreturn in the runtime but cranelift does not know
  the signature as such, so the trap block ends in `trap int_ovf` —
  unreachable in practice, there to satisfy the terminator rule.
"""

from __future__ import annotations

from typing import Any

from pyscriptc.mir import (
    MIR_ADDD,
    MIR_ADDW,
    MIR_ANDW,
    MIR_B,
    MIR_BR,
    MIR_CEQD,
    MIR_CEQW,
    MIR_CGED,
    MIR_CGEW,
    MIR_CGTD,
    MIR_CGTW,
    MIR_CLED,
    MIR_CLEW,
    MIR_CLTD,
    MIR_CLTW,
    MIR_CNED,
    MIR_CNEW,
    MIR_COPY,
    MIR_D,
    MIR_EXTWD,
    MIR_JMP,
    MIR_MULD,
    MIR_MULW,
    MIR_NEGD,
    MIR_NEGW,
    MIR_NOP,
    MIR_NOTB,
    MIR_ORW,
    MIR_RAISE,
    MIR_RET,
    MIR_SUBD,
    MIR_SUBW,
    MIR_VOID,
    MIR_W,
    MIR_XORW,
    MirFunction,
    MirModule,
    const_index,
    is_const_ref,
    is_terminator,
    op_name,
)
from pyscriptc.mirlower import _param_tag


class ClifError(Exception):
    """A MIR shape the CLIF emitter does not cover yet."""


_CLIF_TYPE = {MIR_W: "i64", MIR_D: "f64", MIR_B: "i8"}

_CHECKED_W = {MIR_ADDW: "sadd_overflow", MIR_SUBW: "ssub_overflow", MIR_MULW: "smul_overflow"}
_FLOAT_BIN = {MIR_ADDD: "fadd", MIR_SUBD: "fsub", MIR_MULD: "fmul"}
_INT_CC = {
    MIR_CLTW: "slt",
    MIR_CLEW: "sle",
    MIR_CGTW: "sgt",
    MIR_CGEW: "sge",
    MIR_CEQW: "eq",
    MIR_CNEW: "ne",
}
_FLOAT_CC = {
    MIR_CLTD: "lt",
    MIR_CLED: "le",
    MIR_CGTD: "gt",
    MIR_CGED: "ge",
    MIR_CEQD: "eq",
    MIR_CNED: "ne",
}
_BITWISE = {MIR_ANDW: "band", MIR_ORW: "bor", MIR_XORW: "bxor"}

# The exception code the inline overflow trap raises. The runtime's
# EXCEPTIONS table numbers OverflowError; the mir emitter spells it
# through the same `ps_raise_code` helper. Code 1 is OverflowError in
# the runtime table.
_OVERFLOW_CODE = 1


def _spans(fn: MirFunction) -> list:
    """The (start, end) instruction index spans of each block, in
    construction order — the same walk `miremit._index_fn` does."""
    spans = []
    start = 0
    for i in range(len(fn.ops)):
        if is_terminator(fn.ops[i]):
            spans.append((start, i))
            start = i + 1
    if start < len(fn.ops):
        spans.append((start, len(fn.ops) - 1))
    return spans


class ClifFunctionEmitter:
    """One function's worth of CLIF text."""

    def __init__(self, fn: MirFunction, hir_fn: dict[str, Any] | None = None, slot_count: int = 0) -> None:
        self.fn = fn
        # The slot value types: params carry their tags on the MIR; locals
        # recover theirs from the HIR type kinds in the lowerer's allocation
        # order (none-typed locals take no slot, exactly as in miremit).
        self.slot_type: dict[int, int] = {p.vid: p.typ for p in fn.params}
        if hir_fn is not None:
            vid = len(fn.params)
            for local in hir_fn.get("locals", []):
                kind = local.get("type", {}).get("kind", "int")
                if kind == "none":
                    continue
                self.slot_type[vid] = _param_tag(kind)
                vid += 1
            slot_count = vid - len(fn.params)
        self.slot_count = slot_count
        self.lines: list[str] = []
        self.alias: dict[int, int] = {}
        # CLIF value numbers: MIR vids pass through unchanged (they are
        # unique per function), and constants plus temporaries allocate
        # above the largest vid in use.
        top = 0
        for vid in [p.vid for p in fn.params]:
            top = max(top, vid)
        for i in range(len(fn.ops)):
            for operand in (fn.dsts[i], fn.arg1[i], fn.arg2[i]):
                if operand >= 0:
                    top = max(top, operand)
        for block in fn.blocks:
            for arg in block.args:
                top = max(top, arg.vid)
            for operand in block.br_args_true + block.br_args_false:
                if operand >= 0:
                    top = max(top, operand)
        self.counter = top + 1
        self.const_vals: dict[int, int] = {}
        self.need_raise = False
        self.cont_counter = 1000
        # The name-slot value ids: one per parameter mirrored in, then one
        # per local, allocated contiguously after the params (the lowerer's
        # allocation order, recomputed in `miremit` the same way). Copies
        # into them are stores; reads are loads. Everything else is SSA.
        self.slot_lo = len(fn.params)
        self.slot_hi = len(fn.params) + slot_count

    def is_slot(self, vid: int) -> bool:
        return self.slot_lo <= vid < self.slot_hi

    def ss_of(self, vid: int) -> int:
        return vid - self.slot_lo

    def fresh(self) -> int:
        vid = self.counter
        self.counter += 1
        return vid

    def resolve(self, operand: int) -> int:
        """The CLIF value number an operand reads: consts materialize,
        copies chase the alias chain. A slot vid is a resolver error —
        slots read through `load`, never as SSA values."""
        if is_const_ref(operand):
            index = const_index(operand)
            if index not in self.const_vals:
                raise ClifError(f"constant pool index {index} read before materialization")
            return self.const_vals[index]
        seen = set()
        vid = operand
        while vid in self.alias:
            if vid in seen:
                raise ClifError("copy alias cycle")
            seen.add(vid)
            vid = self.alias[vid]
        if self.is_slot(vid):
            raise ClifError(f"slot vid {vid} read as an SSA value")
        return vid

    def read_operand(self, operand: int, lines: list[str], typ: int = MIR_W) -> int:
        """The CLIF value of an operand, materializing a stack load when
        the operand names a name slot."""
        if is_const_ref(operand):
            return self.resolve(operand)
        vid = operand
        while vid in self.alias:
            vid = self.alias[vid]
        if self.is_slot(vid):
            out = self.fresh()
            load_typ = self.slot_type.get(vid, typ)
            lines.append(f"    v{out} = stack_load.{_CLIF_TYPE[load_typ]} ss{self.ss_of(vid)}")
            return out
        return self.resolve(operand)

    def materialize_consts(self) -> list[str]:
        """The entry-block constant definitions, one per pool entry."""
        lines: list[str] = []
        for index, const in enumerate(self.fn.consts):
            vid = self.fresh()
            self.const_vals[index] = vid
            if const.typ == MIR_W:
                lines.append(f"    v{vid} = iconst.i64 {const.ival}")
            elif const.typ == MIR_B:
                lines.append(f"    v{vid} = iconst.i8 {const.ival}")
            elif const.typ == MIR_D:
                # cranelift's float text format is the hexadecimal floating
                # notation (0x1.8000000000000p0), not the raw IEEE bits:
                # float.hex() spells exactly that, exact by construction.
                # nan and inf have no hex form in python; cranelift parses
                # their decimal spellings.
                dval = const.dval
                if dval != dval or dval in (float("inf"), float("-inf")):
                    lines.append(f"    v{vid} = f64const {dval!r}")
                else:
                    # python spells the exponent sign with a plus (p+0)
                    # where cranelift parses only the bare digits (p0).
                    lines.append(f"    v{vid} = f64const {dval.hex().replace('p+', 'p')}")
            else:
                raise ClifError(f"constant type tag {const.typ} outside the scalar slice")
        return lines

    def operand_type(self, operand: int) -> int:
        """Best-effort type tag of an operand for spelling conversion ops."""
        return MIR_W

    def emit(self) -> str:
        fn = self.fn
        result = "" if fn.result == MIR_VOID else f" -> {_CLIF_TYPE[fn.result]}"
        params = ", ".join(_CLIF_TYPE[p.typ] for p in fn.params)
        header = f"function %{fn.name}({params}){result} {{"
        lines = [header]
        # The extern preamble: ps_raise_code for the overflow trap.
        lines.append("    fn0 = %ps_raise_code(i32)")
        for slot in range(self.slot_count):
            lines.append(f"    ss{slot} = explicit_slot 8, align=8")
        lines.append("")

        spans = _spans(fn)
        # Entry first: cranelift reads the first block as the entry, and
        # the function parameters are its block parameters.
        order = list(range(len(fn.blocks)))
        entry_index = -1
        for idx, block in enumerate(fn.blocks):
            if block.bid == fn.entry:
                entry_index = idx
        if entry_index < 0:
            raise ClifError(f"function {fn.name}: entry block id {fn.entry} missing")
        order.remove(entry_index)
        order.insert(0, entry_index)

        for out_pos, block_index in enumerate(order):
            block = fn.blocks[block_index]
            start, end = spans[block.bid] if block.bid < len(spans) else (0, -1)
            if out_pos == 0:
                param_text = ", ".join(f"v{p.vid}: {_CLIF_TYPE[p.typ]}" for p in fn.params)
                lines.append(f"block{block.bid}({param_text}):")
                lines.extend(self.materialize_consts())
            else:
                arg_text = ", ".join(f"v{a.vid}: {_CLIF_TYPE[a.typ]}" for a in block.args)
                if arg_text:
                    lines.append(f"block{block.bid}({arg_text}):")
                else:
                    lines.append(f"block{block.bid}:")
            self.emit_instrs(fn, start, end, lines)

        # The shared overflow trap block, if any checked op referenced it.
        if self.used_trap:
            lines.append(f"block{self.trap_block}:")
            code = self.fresh()
            lines.append(f"    v{code} = iconst.i32 {_OVERFLOW_CODE}")
            lines.append(f"    call fn0(v{code})")
            lines.append("    trap int_ovf")

        lines.append("}")
        return "\n".join(lines) + "\n"

    used_trap = False
    trap_block = 900

    def emit_instrs(self, fn: MirFunction, start: int, end: int, lines: list[str]) -> None:
        i = start
        while start <= i <= end:
            op = fn.ops[i]
            dst = fn.dsts[i]
            a1 = fn.arg1[i]
            a2 = fn.arg2[i]
            if op == MIR_NOP:
                i += 1
                continue
            if op == MIR_COPY:
                if self.is_slot(dst):
                    value = self.read_operand(a1, lines)
                    lines.append(f"    stack_store v{value}, ss{self.ss_of(dst)}")
                elif is_const_ref(a1):
                    self.alias[dst] = self.resolve(a1)
                else:
                    src_vid = a1
                    while src_vid in self.alias:
                        src_vid = self.alias[src_vid]
                    if self.is_slot(src_vid):
                        # A copy out of a slot snapshots the value at this
                        # program point: the temp is SSA-frozen while the
                        # slot keeps mutating.
                        self.alias[dst] = self.read_operand(a1, lines)
                    else:
                        self.alias[dst] = self.resolve(a1)
                i += 1
                continue
            if op in _CHECKED_W:
                flag = self.fresh()
                cont = self.cont_counter
                self.cont_counter += 1
                ra = self.read_operand(a1, lines)
                rb = self.read_operand(a2, lines)
                lines.append(f"    v{dst}, v{flag} = {_CHECKED_W[op]} v{ra}, v{rb}")
                lines.append(f"    brif v{flag}, block{self.trap_block}, block{cont}")
                lines.append("")
                lines.append(f"block{cont}:")
                self.used_trap = True
                i += 1
                continue
            if op == MIR_NEGW:
                zero = self.fresh()
                flag = self.fresh()
                cont = self.cont_counter
                self.cont_counter += 1
                lines.append(f"    v{zero} = iconst.i64 0")
                lines.append(f"    v{dst}, v{flag} = ssub_overflow v{zero}, v{self.read_operand(a1, lines)}")
                lines.append(f"    brif v{flag}, block{self.trap_block}, block{cont}")
                lines.append("")
                lines.append(f"block{cont}:")
                self.used_trap = True
                i += 1
                continue
            if op in _FLOAT_BIN:
                ra = self.read_operand(a1, lines, MIR_D)
                rb = self.read_operand(a2, lines, MIR_D)
                lines.append(f"    v{dst} = {_FLOAT_BIN[op]} v{ra}, v{rb}")
                i += 1
                continue
            if op == MIR_NEGD:
                lines.append(f"    v{dst} = fneg v{self.read_operand(a1, lines, MIR_D)}")
                i += 1
                continue
            if op in _INT_CC:
                lines.append(
                    f"    v{dst} = icmp {_INT_CC[op]} v{self.read_operand(a1, lines)}, v{self.read_operand(a2, lines)}"
                )
                i += 1
                continue
            if op in _FLOAT_CC:
                ra = self.read_operand(a1, lines, MIR_D)
                rb = self.read_operand(a2, lines, MIR_D)
                lines.append(f"    v{dst} = fcmp {_FLOAT_CC[op]} v{ra}, v{rb}")
                i += 1
                continue
            if op in _BITWISE:
                lines.append(
                    f"    v{dst} = {_BITWISE[op]} v{self.read_operand(a1, lines)}, v{self.read_operand(a2, lines)}"
                )
                i += 1
                continue
            if op == MIR_EXTWD:
                lines.append(f"    v{dst} = fcvt_from_sint.f64 v{self.read_operand(a1, lines)}")
                i += 1
                continue
            if op == MIR_NOTB:
                one = self.fresh()
                lines.append(f"    v{one} = iconst.i8 1")
                lines.append(f"    v{dst} = bxor v{self.read_operand(a1, lines)}, v{one}")
                i += 1
                continue
            if op == MIR_RET:
                if a2 == MIR_VOID:
                    lines.append("    return")
                else:
                    lines.append(f"    return v{self.read_operand(a1, lines)}")
                i += 1
                continue
            if op == MIR_JMP:
                target = fn.blocks[a1]
                if target.args:
                    jump_args = ", ".join(f"v{self.read_operand(a.vid, lines)}" for a in target.args)
                    lines.append(f"    jump block{a1}({jump_args})")
                else:
                    lines.append(f"    jump block{a1}")
                i += 1
                continue
            if op == MIR_BR:
                block = self.block_of(fn, i)
                true_args = ", ".join(f"v{self.read_operand(x, lines)}" for x in block.br_args_true)
                false_args = ", ".join(f"v{self.read_operand(x, lines)}" for x in block.br_args_false)
                true_target = f"block{block.succ1}({true_args})" if true_args else f"block{block.succ1}"
                false_target = f"block{block.succ2}({false_args})" if false_args else f"block{block.succ2}"
                lines.append(f"    brif v{self.read_operand(a1, lines)}, {true_target}, {false_target}")
                i += 1
                continue
            if op == MIR_RAISE:
                lines.append(f"    call fn0(v{self.read_operand(a1, lines)})")
                lines.append("    trap int_ovf")
                i += 1
                continue
            raise ClifError(f"op {op_name(op)} outside the CLIF scalar slice")

    def block_of(self, fn: MirFunction, instr: int):
        spans = _spans(fn)
        for bid, (start, end) in enumerate(spans):
            if start <= instr <= end:
                return fn.blocks[bid]
        raise ClifError(f"instruction {instr} in no block")


def emit_clif_function(fn: MirFunction, hir_fn: dict[str, Any] | None = None, slot_count: int = 0) -> str:
    """The CLIF text of one lowered function. `hir_fn` is the lowered IR
    function the MIR came from: its locals carry the type kinds the slot
    loads and stores are typed by (a float local loads as f64, an int as
    i64). `slot_count` is the fallback when no IR is at hand."""
    return ClifFunctionEmitter(fn, hir_fn, slot_count).emit()


def emit_clif_module(module: MirModule, hir_module: dict[str, Any] | None = None) -> str:
    """The CLIF text of a lowered module: every function, in order.

    The HIR module is where the local type kinds live; without it the slot
    loads fall back to the integer type, correct only for int-only slices.
    """
    if module.skipped:
        raise ClifError(f"functions outside the slice: {', '.join(module.skipped)}")
    hir_fns: dict[str, dict[str, Any]] = {}
    if hir_module is not None:
        for hf in hir_module.get("functions", []):
            hir_fns[hf.get("name", "")] = hf
    chunks = [emit_clif_function(fn, hir_fns.get(fn.name)) for fn in module.functions]
    return "\n".join(chunks)
