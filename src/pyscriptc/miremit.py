"""LLVM emission from the 3AC MIR: the R4 leaf slice's backend lane.

The lane mirrors `emit/llvm/_driver.py`'s `emit_llvm` contract at the module
seam. Since the rc-word insertion the lanes are semantically paired rather
than byte-identical: both carry the discipline, with lane-specific ordering.
The MIR lane is a
strangler lane: an env var opts in, the direct path stays the default, and
a function outside the slice is refused here rather than half-emitted
(`mirlower.lower_module` reports the skipped names; `emit_llvm_mir` raises
rather than silently dropping one).

How byte-identity holds. The direct emitter is slot-shaped: every local is
an `alloca` plus a `store`/`load` pair per access. The MIR is value-shaped:
the lowerer's SSA shadows mean a name's live value is one MIR value id.
The emitter recovers the direct path's shape by counting, per MIR value,
its uses that are *reads from a name* (the `shadow` re-materializations the
lowerer emits as `MIR_COPY`): a value the body reads more than once gets
one alloca and one `store` per definition plus a `load` per read, in the
same instruction order the direct walk produces; a single-use value stays
a plain temp. Everything else is mechanical: the op vocabulary renders
one-to-one onto the direct emitter's helper calls (`ps.iadd` and friends
for the checked `w` arithmetic, plain `add`/`fadd` spellings, `icmp`/`fcmp`
for the compares), and block boundaries land on the same labels because the
lowerer's `emit_if` mirrors `_stmts.emit_if`'s label order (then, else,
merge).

The runtime side is not re-implemented: the header, the declaration table,
the helper bodies and the format globals come from the same `emit/llvm/`
modules the direct path uses, so a runtime change moves both lanes
together.
"""

from __future__ import annotations

from typing import Any, Dict

from pyscriptc.dwarf import DwarfEmitter
from pyscriptc.emit._ir import (
    _class_fields,
    _counted_class_fields,
    _field_name,
    _field_type,
    _fn_symbol,
    _items,
    _llvm_bytes,
    _llvm_double,
    _llvm_field_type,
    _llvm_type,
    _name_list,
    _opt_module_fallback,
    _opt_str,
    _opt_str_or_none,
    _safe,
)
from pyscriptc.emit._mir_in import plan_module
from pyscriptc.emit.llvm._driver import Emitter
from pyscriptc.emit.llvm._tupkey import TupleKeyMixin
from pyscriptc.errors import IRError
from pyscriptc.ir import assert_same_cpython
from pyscriptc.mir import (
    MIR_ADDD,
    MIR_ADDW,
    MIR_ANDW,
    MIR_B,
    MIR_BR,
    MIR_CALL,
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
    MIR_EXCCODE,
    MIR_EXCCUR,
    MIR_EXCISA,
    MIR_EXTWD,
    MIR_FLOWLD,
    MIR_GETATTR,
    MIR_INITCALL,
    MIR_JMP,
    MIR_MAP_GET,
    MIR_MAP_HAS,
    MIR_MAP_LEN,
    MIR_MAP_PUT,
    MIR_MULD,
    MIR_MULW,
    MIR_NEGD,
    MIR_NEGW,
    MIR_NEWOBJ,
    MIR_NEWSEQ,
    MIR_NOTB,
    MIR_ORW,
    MIR_P,
    MIR_RAISE,
    MIR_RAISEEXC,
    MIR_RAISEMSG,
    MIR_RERAISE,
    MIR_RET,
    MIR_RETLOD,
    MIR_S,
    MIR_SEQGET,
    MIR_SEQLEN,
    MIR_SEQPUSH,
    MIR_SEQSET,
    MIR_SETATTR,
    MIR_SUBD,
    MIR_SUBW,
    MIR_TRYCALL,
    MIR_TRYICMP,
    MIR_TRYNE,
    MIR_TRYPACK,
    MIR_UNREACH,
    MIR_VOID,
    MIR_W,
    MIR_XORW,
    MirBlock,
    MirConst,
    MirFunction,
    MirModule,
    const_index,
    copy_result_type,
    is_const_ref,
    is_terminator,
    op_arity,
    op_result_type,
)
from pyscriptc.mirlower import _param_tag
from pyscriptc.tacc import tacc, tget, thas, tset

# The MIR lane switch. One variable, three values the contract names:
#   PYSC_MIR=1  (MIR_ON)  force the MIR lane
#   PYSC_MIR=0  (MIR_OFF) force the direct emitter (the post-flip escape hatch)
#   unset/empty           the default, MIR_DEFAULT (on since v0.9.0)
# The owner-signed default flip is the one-line change `MIR_DEFAULT = True`.
# Callers must read the default only through `mir_opt_in()`; the CLI call
# site in `cli/_main.py` is the other reader.
MIR_ENV = "PYSC_MIR"
MIR_ON = "1"
MIR_OFF = "0"
MIR_DEFAULT = True

# The `icmp` predicate of each word comparison op, and the `fcmp` predicate
# of each double comparison op. The keys line up with `mirlower`'s tables.
# The runtime composites whose argument positions never keep the object
# past the call: insert retains the value, pop transfers a member out, the
# scans and sums are pure reads, and str.join borrows both the receiver
# and the sequence it walks. Positions are the call_args indexes.
_RT_BORROW_POSITIONS: Dict[str, tuple[int, ...]] = {
    "rt:ps_seq_insert_obj": (0,),
    # The bytearray family (issue #2503): every receiver/source position
    # is a borrow. Constructors copy into the fresh result, reads only
    # scan the packed bytes, and the mutations write through the stable
    # header without keeping a second reference to it.
    "rt:ps_ba_copy_ba": (0,),
    "rt:ps_ba_from_ints": (0,),
    "rt:ps_ba_get": (0,),
    "rt:ps_ba_append": (0,),
    "rt:ps_ba_set": (0,),
    "rt:ps_seq_clear_i64": (0,),
    "rt:ps_seq_clear_f64": (0,),
    "rt:ps_seq_clear_buf": (0,),
    "rt:ps_seq_clear_obj": (0,),
    "rt:ps_seq_pop_obj": (0,),
    "rt:ps_seq_pop_i64": (0,),
    "rt:ps_seq_pop_f64": (0,),
    "rt:ps_dict_keys": (0,),
    "rt:ps_dict_values": (0,),
    "rt:ps_dict_items": (0,),
    "dict.items": (0,),
    # Union cells are borrowed by every projection and tag test. The
    # constructors are absent deliberately: the object payload position is
    # retained into the fresh cell, so that argument does escape into the
    # union's ownership graph.
    "rt:ps_union_bool": (0,),
    "rt:ps_union_int": (0,),
    "rt:ps_union_float": (0,),
    "rt:ps_union_get_buf": (0,),
    "rt:ps_union_ptr": (0,),
    "rt:ps_union_is": (0,),
    "rt:ps_union_scalar_is": (0,),
    # Exact-layout tests are pseudo-symbols whose class name follows a
    # colon in the callee table. Both read the object for the comparison
    # and never keep it.
    "rt:ps_obj_layout_is": (0,),
    "rt:ps_union_obj_layout_is": (0,),
    "rt:ps_iter_new": (0,),
    "rt:ps_iter_seq": (0,),
    "rt:ps_iter_idx": (0,),
    "rt:ps_iter_set_idx": (0,),
    "rt:ps_seq_repeat": (0,),
    # Concat borrows both operands the way repeat borrows its receiver:
    # the runtime copies the cells into the fresh result and never keeps
    # either source sequence past the call.
    "rt:ps_seq_concat": (0, 1),
    "rt:ps_sum_i64": (0,),
    "rt:ps_sum_f64": (0,),
    "rt:ps_seq_has_i64": (0,),
    "rt:ps_seq_has_f64": (0,),
    "rt:ps_seq_has_buf": (0,),
    "str.join": (0, 1),
    # The tuple row accessors of slice (d): each reads a field off the row
    # at position 0 and never escapes the row itself - what the read
    # produces carries its own counting (the str/object field reads
    # retain in the emission exactly like a getattr).
    "head.int": (0,),
    "head.str": (0,),
    "rows.int": (0,),
    "wide.int": (0,),
    "rt:ps_seq_slice": (0,),
    "rt:ps_copy_map": (0,),
    "rt:ps_sorted_i64": (0,),
    "rt:ps_sorted_f64": (0,),
    "rt:ps_sorted_buf": (0,),
    "rt:ps_seq_reverse": (0,),
    "rt:ps_seq_sort_i64": (0,),
    "rt:ps_seq_sort_f64": (0,),
    "rt:ps_seq_sort_buf": (0,),
    "rt:ps_min_i64": (0,),
    "rt:ps_max_i64": (0,),
    "rt:ps_min_f64": (0,),
    "rt:ps_max_f64": (0,),
    "rt:ps_seq_extend": (0, 1),
    "rt:ps_seq_index_i64": (0,),
    "rt:ps_seq_index_f64": (0,),
    "rt:ps_seq_count_i64": (0,),
    "rt:ps_seq_count_f64": (0,),
    "rt:ps_seq_insert_i64": (0,),
    "rt:ps_seq_insert_f64": (0,),
    "rt:ps_seq_remove_i64": (0,),
    "rt:ps_seq_remove_f64": (0,),
    "rt:ps_map_del": (0, 1),
    "rt:ps_seq_del": (0,),
    "rt:ps_map_del_owning": (0, 1),
    "rt:ps_map_update": (0, 1),
    "seq_repr": (0,),
    "map_repr": (0,),
}


# The lane callees that need no borrow-table entry, with the reason each is
# safe without one, so the completeness test in tests/test_borrow_positions.py
# can tell a deliberate exclusion from a forgotten one. The rot this guards
# is the silent kind: an admission lands in mirlower, the container argument
# escapes through the unlisted call, and the function's whole teardown walk
# vanishes - the leak only surfaces when someone measures the right shape.
# Every key here is the MIR callee spelling, the same key the borrow table
# carries.
def _rt_borrow_positions(callee: str) -> tuple[int, ...]:
    """The borrow positions of a runtime callee, including pseudo-symbols.

    Exact-layout tests carry the class name after a colon (`rt:ps_obj_layout_is:Cat`).
    The suffix is dispatch metadata, not part of the ABI contract, so the
    borrow table key is the colon-free runtime entry.
    """
    positions = _RT_BORROW_POSITIONS.get(callee)
    if positions is not None:
        return positions
    for prefix in ("rt:ps_obj_layout_is:", "rt:ps_union_obj_layout_is:"):
        if callee.startswith(prefix):
            return _RT_BORROW_POSITIONS.get(prefix[:-1], ())
    return ()


_RT_BORROW_EXEMPT: Dict[str, str] = {
    # Constructors: they receive no container argument at all - the map or
    # sequence they build is the result, not an input.
    "rt:ps_map_new": "constructor: no container argument",
    "rt:ps_map_new_k": "constructor: no container argument",
    # Scalar-shape calls whose arguments are never containers.
    "rt:ps_global_get_i64": "scalar global read: no container argument",
    "rt:ps_global_get_ptr": "scalar global read: no container argument",
    "rt:ps_int_from_base": "scalar conversion: no container argument",
    "rt:ps_int_from_bytes": "scalar conversion: no container argument",
    "rt:ps_math_sqrt": "scalar math: no container argument",
    "rt:ps_str_format": "str formatting: the container never reaches the call",
    # Structural lowerings: these symbols name the IR-level callee the
    # admission tests match, but the MIR the lane emits is the structural op
    # (seqpush, seqget) the escape scan already handles positionally - no
    # MIR_CALL exists to borrow against.
    "rt:ps_list_push": "lowers to structural seqpush, never an rt call",
    # repr/spec helpers whose only lane presence is the print admission;
    # the container they read is borrowed, and they ARE in the borrow table
    # under the bare callee spelling the lowering emits - the rt: spelling
    # never appears in a MIR.
    "rt:ps_seq_repr": "the MIR callee is the bare seq_repr spelling",
    "rt:ps_map_repr": "the MIR callee is the bare map_repr spelling",
}


_ICMP_W = {
    MIR_CLTW: "slt",
    MIR_CLEW: "sle",
    MIR_CGTW: "sgt",
    MIR_CGEW: "sge",
    MIR_CEQW: "eq",
    MIR_CNEW: "ne",
}
_FCMP_D = {
    MIR_CLTD: "olt",
    MIR_CLED: "ole",
    MIR_CGTD: "ogt",
    MIR_CGED: "oge",
    MIR_CEQD: "oeq",
    MIR_CNED: "une",
}

# The checked-helper arithmetic ops: `ps.iadd` and friends raise on
# overflow, so they render as calls, not as plain LLVM arithmetic.
_HELPER_W = {MIR_ADDW: "iadd", MIR_SUBW: "isub", MIR_MULW: "imul", MIR_NEGW: "ineg"}

# The plain arithmetic spellings, per tag.
_LLVM_W = {
    MIR_ADDW: "add",
    MIR_SUBW: "sub",
    MIR_MULW: "mul",
    MIR_NEGW: "sub",
    MIR_ANDW: "and",
    MIR_ORW: "or",
    MIR_XORW: "xor",
}
_LLVM_D = {MIR_ADDD: "fadd", MIR_SUBD: "fsub", MIR_MULD: "fmul", MIR_NEGD: "fneg"}


# The op spec's arity, result-type and terminator facets live in `mir.py`
# behind the `op_arity`/`op_result_type`/`is_terminator` accessors: the
# module-level tables there bind global slots, and slots do not ride the
# package export table a cross-module import resolves against, while
# functions do.


def mir_opt_in() -> bool:
    """Whether this process should emit through the MIR lane.

    `PYSC_MIR=0` is always off. Unset or empty follows `MIR_DEFAULT`
    (today: off). Any other nonempty value, including `PYSC_MIR=1`, is on.
    """
    value = _env(MIR_ENV)
    if value == MIR_OFF:
        return False
    if value == "":
        return MIR_DEFAULT
    return True


def _env(name: str) -> str:
    import os

    return os.environ.get(name, "")


def _param_reg(name: str) -> str:
    # LLVM values and block labels share the per-function namespace, so a
    # parameter named `entry` collides with the entry block at assembly
    # time (#1901). Parameter registers carry a prefix the block labeler
    # never emits.
    return _safe("pv_" + name)


def _param_borrow_summary(
    module: MirModule, shell_fns: set[str] | None = None, seed: Dict[str, set[int]] | None = None
) -> Dict[str, set[int]]:
    """The callee parameter positions whose uses are borrow-or-retained.

    The interprocedural kernel of the escaping-container discipline: a
    call argument in a qualifying position never moves ownership away
    from the caller unbalanced, so passing a counted owner there keeps
    the owner's scope-exit release sound. The qualifying uses:

    - container-position borrows and plain reads: the value never
      outlives the call.
    - value-position stores into sequences and maps (MIR_SEQPUSH,
      MIR_SEQSET, MIR_MAP_PUT): retain-at-store always fires, so the
      object lives on inside the storing container with its own count,
      independent of the caller's reference.
    - returns from shell-returning functions (the names in shell_fns):
      the return handoff increfs, so the caller of that callee receives
      a count of its own.

    Attribute stores, key positions, passing the value into further
    calls, and every unknown op stay disqualifying: attribute stores are
    not proven retaining, and pass-through chains need the transitive
    fixpoint the stage-3 frontier documents.
    """
    if shell_fns is None:
        shell_fns = set()
    if seed is None:
        seed = {}
    by_name: Dict[str, Any] = {}
    for fn in module.functions:
        by_name[fn.name] = fn
    # First pass: per position, the disqualifying uses that are not
    # pass-throughs (hard escapes) and the pass-through edges into other
    # MIR-lane user functions. A pass-through into a qualifying position
    # is itself benign: the chain bottoms out in a borrow, a retained
    # store or a shell return, and every link is balanced.
    hard: Dict[str, Dict[int, bool]] = {}
    chains: Dict[str, Dict[int, list[tuple[str, int]]]] = {}
    for fn in module.functions:
        copy_dst_src: Dict[int, int] = {}
        fwd: Dict[int, set[int]] = {}
        for i in range(len(fn.ops)):
            if fn.ops[i] != MIR_COPY:
                continue
            dst = fn.dsts[i]
            src = fn.arg1[i]
            if dst < 0 or src < 0:
                continue
            copy_dst_src[dst] = src
            edges = fwd.get(src)
            if edges is None:
                edges = set()
                fwd[src] = edges
            edges.add(dst)
        hard[fn.name] = {}
        chains[fn.name] = {}
        for position, param in enumerate(fn.params):
            closure: set[int] = set()
            stack = [param.vid]
            while stack:
                cur = stack.pop()
                if cur in closure:
                    continue
                closure.add(cur)
                stack.extend(fwd.get(cur, set()))
            escaped = False
            pass_edges: list[tuple[str, int]] = []
            for i in range(len(fn.ops)):
                op = fn.ops[i]
                if op == MIR_COPY:
                    continue
                operands: list[int] = []
                if op == MIR_CALL or op == MIR_INITCALL:
                    pass
                elif op == MIR_SEQGET or op == MIR_MAP_GET:
                    operands.extend((fn.arg1[i], fn.arg2[i]))
                elif op == MIR_GETATTR:
                    operands.append(fn.arg1[i])
                elif op == MIR_SEQSET or op == MIR_SETATTR or op == MIR_MAP_PUT:
                    operands.extend((fn.arg1[i], fn.arg2[i], fn.arg3[i] if i < len(fn.arg3) else -1))
                elif op == MIR_JMP:
                    pass
                elif op == MIR_BR:
                    operands.append(fn.arg1[i])
                elif op == MIR_NEWSEQ or op == MIR_RETLOD or op == MIR_FLOWLD or op == MIR_EXCCODE or op == MIR_EXCCUR:
                    pass
                else:
                    operands.extend((fn.arg1[i], fn.arg2[i]))
                for operand in operands:
                    if operand < 0 or operand not in closure:
                        continue
                    seq_container = op == MIR_SEQLEN or op == MIR_SEQGET or op == MIR_SEQSET or op == MIR_SEQPUSH
                    map_container = op == MIR_MAP_GET or op == MIR_MAP_PUT or op == MIR_MAP_LEN or op == MIR_MAP_HAS
                    if (seq_container or map_container) and operand == fn.arg1[i]:
                        continue
                    if op in (MIR_MAP_GET, MIR_MAP_HAS, MIR_MAP_PUT) and operand == fn.arg2[i]:
                        # A tuple key is packed field-wise before the map
                        # operation; packing borrows the object rather than
                        # moving it into the row.
                        continue
                    if (op == MIR_GETATTR or op == MIR_SETATTR) and operand == fn.arg1[i]:
                        # The object position of an attribute op is a pure
                        # use of the parameter, the same shape the escape
                        # scan exempts: the record is borrowed, never moved.
                        continue
                    if op == MIR_SEQPUSH and operand == fn.arg2[i]:
                        # Value-position store: retain-at-store always
                        # fires, so the object keeps a count of its own
                        # inside the container past the callee's exit.
                        continue
                    if (op == MIR_SEQSET or op == MIR_MAP_PUT) and len(fn.arg3) > i and operand == fn.arg3[i]:
                        continue
                    if op == MIR_RET and operand == fn.arg1[i] and fn.name in shell_fns:
                        # The return handoff of a shell-returning
                        # function increfs the object, so the caller of
                        # this callee receives a count of its own.
                        continue
                    escaped = True
                    break
                if escaped:
                    break
                if op == MIR_CALL:
                    callee = fn.callees.get(fn.arg1[i], "")
                    target = by_name.get(callee)
                    for arg_position, arg in enumerate(fn.call_args.get(i, [])):
                        if arg < 0 or arg not in closure:
                            continue
                        if arg_position in _rt_borrow_positions(callee):
                            # The container position of the borrowing runtime
                            # composites: the scan or mutation never keeps the
                            # container past the call, the same exemption the
                            # escape scan applies.
                            continue
                        if (
                            target is not None
                            and not callee.startswith("cls.")
                            and not callee.startswith("rt:")
                            and arg_position < len(target.params)
                        ):
                            pass_edges.append((callee, arg_position))
                        elif target is None and callee in seed and not callee.startswith("rt:"):
                            # A chain into a direct-lane callee whose
                            # borrow positions the IR scan proved: the edge
                            # resolves against the seed in the fixpoint.
                            pass_edges.append((callee, arg_position))
                        else:
                            escaped = True
                            break
                elif fn.call_args.get(i):
                    for arg in fn.call_args.get(i, []):
                        if arg < 0 or arg not in closure:
                            continue
                        escaped = True
                        break
                if escaped:
                    break
            hard[fn.name][position] = escaped
            chains[fn.name][position] = pass_edges
    # The pass-through fixpoint: a position qualifies when it has no hard
    # escape and every chain target qualifies. Seeds are the chain-free
    # positions; each round propagates one link up the chain. Pure cyclic
    # chains with no terminal use stay unqualified (the leak-safe
    # direction); landing them soundly is the greatest-fixpoint refinement
    # the frontier can revisit if real programs need it.
    out: Dict[str, set[int]] = {}
    for fn in module.functions:
        out[fn.name] = set()
    for seed_name, seed_positions in seed.items():
        if seed_name not in out:
            out[seed_name] = set(seed_positions)
    changed = True
    rounds = len(module.functions) + 1
    while changed and rounds > 0:
        changed = False
        rounds -= 1
        for fn in module.functions:
            for position in range(len(fn.params)):
                if position in out[fn.name] or hard[fn.name][position]:
                    continue
                edges = chains[fn.name][position]
                if all(eposition in out.get(ecallee, set()) for ecallee, eposition in edges):
                    out[fn.name].add(position)
                    changed = True
    return out


_DL_PURE_BUILTINS = frozenset(
    {
        "print",
        "len",
        "str",
        "repr",
        "int",
        "float",
        "bool",
        "type",
        "isinstance",
        "hash",
        "ord",
        "chr",
        "abs",
        "min",
        "max",
        "sum",
        "round",
        "sorted",
        "reversed",
        "enumerate",
        "range",
        "any",
        "all",
        "zip",
        "hex",
        "oct",
        "bin",
        "divmod",
        "pow",
    }
)


def _dl_each_stmt(stmts: Any, visit: Any) -> None:
    for stmt in stmts or []:
        visit(stmt)
        for key in ("then", "else", "body", "orelse", "finalbody"):
            sub = tget(stmt, key)
            if sub:
                _dl_each_stmt(sub, visit)
        handlers = tget(stmt, "handlers")
        if handlers:
            for handler in handlers:
                _dl_each_stmt(tget(handler, "body"), visit)


def _dl_any_carrier(expr: Any, carriers: set) -> bool:
    """Whether a carrier name reference appears anywhere in the tree -
    the unknown-shape fallback, context blind."""
    if expr is None or isinstance(expr, (str, int, bool)):
        return False
    if isinstance(expr, list):
        for item in expr:
            if _dl_any_carrier(item, carriers):
                return True
        return False
    if not hasattr(expr, "keys"):
        return False
    if tget(expr, "kind") == "name" and tget(expr, "id") in carriers:
        return True
    for key in expr.keys():
        if key in ("kind", "span", "type", "id"):
            continue
        if _dl_any_carrier(tget(expr, key), carriers):
            return True
    return False


def _dl_expr_escape(expr: Any, carriers: set, proven: Dict[str, set], dangerous: bool) -> bool:
    """Whether a carrier reference in `expr` sits in an ownership-moving
    position for a direct-lane callee. `dangerous` is the inherited
    context: the value position of a store, a return, a display element or
    an unproven call argument. Direct lane stores never retain, so every
    position that moves the object into memory which outlives the call is
    disqualifying - only pure reads are benign."""
    if expr is None or isinstance(expr, (str, int, bool)):
        return False
    if not hasattr(expr, "keys"):
        return False
    kind = tget(expr, "kind")
    if kind == "name":
        return dangerous and tget(expr, "id") in carriers
    if kind == "const":
        return False
    if kind == "call":
        callee = tget(expr, "callee")
        args = tget(expr, "args") or []
        # The callee tree carries the receiver of a builtin-type method:
        # a pure read of the object, never a move.
        if _dl_expr_escape(callee, carriers, proven, False):
            return True
        ckind = tget(callee, "kind")
        cname = tget(callee, "name") or ""
        for pos, arg in enumerate(args):
            if ckind == "builtin" and cname in _DL_PURE_BUILTINS:
                pos_dangerous = False
            elif ckind == "function" and pos in proven.get(cname, set()):
                pos_dangerous = False
            else:
                pos_dangerous = True
            if _dl_expr_escape(arg, carriers, proven, pos_dangerous):
                return True
        return False
    if kind in ("list", "tuple", "dict", "set"):
        # Display elements move the object into a fresh container the
        # direct lane never counts: always a dangerous position.
        for key in expr.keys():
            if key in ("kind", "span", "type"):
                continue
            child = tget(expr, key)
            if isinstance(child, list):
                for item in child:
                    if _dl_expr_escape(item, carriers, proven, True):
                        return True
                    if isinstance(item, list):
                        for pair in item:
                            if _dl_expr_escape(pair, carriers, proven, True):
                                return True
            elif _dl_expr_escape(child, carriers, proven, True):
                return True
        return False
    if kind in ("binary", "compare", "boolop", "unary", "cast", "contains", "attr", "subscript", "ternary"):
        # Pure reads: the object is inspected, never moved. Nested
        # dangerous positions (a call argument inside an operand) still
        # surface through their own context.
        for key in expr.keys():
            if key in ("kind", "span", "type"):
                continue
            child = tget(expr, key)
            if isinstance(child, list):
                for item in child:
                    if _dl_expr_escape(item, carriers, proven, False):
                        return True
            elif _dl_expr_escape(child, carriers, proven, False):
                return True
        return False
    # Unknown shapes refuse the benefit of the doubt: any carrier
    # reference at all disqualifies.
    return _dl_any_carrier(expr, carriers)


def _direct_lane_borrow_summary(module: Dict[str, Any], mir_names: set) -> Dict[str, set]:
    """The borrow positions of user functions and methods the mir lane
    does not lower - the direct-lane twin of `_param_borrow_summary`.

    Class methods never mir-lower, so the mir kernel's callee summaries
    never cover them, and every object passed to any method escaped -
    the dominant real-world memory hole, since `r = Rec(); r.m()` in a
    mir-lane loop dropped the whole slot out of the counting discipline.
    The scan here proves the common case directly on the IR body: a
    parameter whose uses are pure reads (attribute access, comparisons,
    iteration, passing into already-proven borrow positions) never moves
    ownership anywhere, because the direct lane neither retains nor
    consumes - so the caller's teardown of the argument's owner slot is
    balanced. Positions that move the object into memory which outlives
    the call stay disqualifying: store values (field, item, display
    element), returns (the mir caller would treat the alias as owned
    while the callee never increfs - a double-free), unproven call
    arguments, and global bindings. The pass-through fixpoint mirrors
    the mir kernel's: seeds are positions with no escaping use, each
    round admits positions whose call edges all land in proven ones.
    """
    bodies: Dict[str, Any] = {}
    for fn in tget(module, "functions") or []:
        fname = tget(fn, "name")
        if fname not in mir_names:
            bodies[fname] = fn
    for cls in _items(module, "classes"):
        cls_name = _opt_str(cls, "name")
        for method in _items(cls, "methods"):
            bodies["cls." + cls_name + "." + _opt_str(method, "name")] = method

    def param_escapes(entry: Any, position: int, proven: Dict[str, set]) -> bool:
        params = tget(entry, "params") or []
        if position >= len(params):
            return True
        pname = tget(params[position], "name")
        local_names = set()
        for local in tget(entry, "locals") or []:
            local_names.add(tget(local, "name"))
        for param in params:
            local_names.add(tget(param, "name"))
        # Carrier propagation: `x = self` and copies of copies. A bare
        # name copy is the only shape that carries the object itself -
        # every other expression produces a borrow or a new object.
        carriers = {pname}
        assigns: list[Any] = []
        _dl_each_stmt(tget(entry, "body"), lambda s: assigns.append(s) if tacc(s, "kind") == "assign" else None)
        changed = True
        rounds = len(assigns) + 1
        while changed and rounds > 0:
            changed = False
            rounds -= 1
            for stmt in assigns:
                target = tget(stmt, "target")
                value = tget(stmt, "value")
                if (
                    isinstance(target, str)
                    and target not in carriers
                    and target in local_names
                    and tget(value, "kind") == "name"
                    and tget(value, "id") in carriers
                ):
                    carriers.add(target)
                    changed = True
        escaped = False

        def visit(stmt: Any) -> None:
            nonlocal escaped
            if escaped:
                return
            kind = tget(stmt, "kind")
            if kind == "assign":
                target = tget(stmt, "target")
                value = tget(stmt, "value")
                if tget(value, "kind") == "name" and tget(value, "id") in carriers:
                    # A bare copy: benign into a local, a stash into
                    # anything else (a global binding).
                    if not isinstance(target, str) or target not in local_names:
                        escaped = True
                    return
                if _dl_expr_escape(value, carriers, proven, False):
                    escaped = True
                return
            if kind == "return":
                value = tget(stmt, "value")
                if value is not None and _dl_expr_escape(value, carriers, proven, True):
                    escaped = True
                return
            if kind == "setattr":
                if _dl_expr_escape(tget(stmt, "object"), carriers, proven, False):
                    escaped = True
                    return
                if _dl_expr_escape(tget(stmt, "value"), carriers, proven, True):
                    escaped = True
                return
            if kind == "setitem":
                if _dl_expr_escape(tget(stmt, "container"), carriers, proven, False):
                    escaped = True
                    return
                if _dl_expr_escape(tget(stmt, "index"), carriers, proven, False):
                    escaped = True
                    return
                if _dl_expr_escape(tget(stmt, "value"), carriers, proven, True):
                    escaped = True
                return
            if kind in ("expr", "raise"):
                sub = tget(stmt, "expr")
                if sub is None:
                    sub = tget(stmt, "value")
                if _dl_expr_escape(sub, carriers, proven, False):
                    escaped = True
                return
            if kind in ("if", "while"):
                if _dl_expr_escape(tget(stmt, "cond"), carriers, proven, False):
                    escaped = True
                return
            if kind in ("pass", "break", "continue", "try"):
                return
            # Unknown statement shapes: context-blind refusal.
            for key in stmt.keys() if hasattr(stmt, "keys") else []:
                if key in ("kind", "span"):
                    continue
                if _dl_any_carrier(tget(stmt, key), carriers):
                    escaped = True
                    return

        _dl_each_stmt(tget(entry, "body"), visit)
        return escaped

    out: Dict[str, set] = {name: set() for name in bodies}
    changed = True
    rounds = len(bodies) + 1
    while changed and rounds > 0:
        changed = False
        rounds -= 1
        for name, entry in bodies.items():
            params = tget(entry, "params") or []
            for position in range(len(params)):
                if position in out[name]:
                    continue
                if not param_escapes(entry, position, out):
                    out[name].add(position)
                    changed = True
    return out


class MirEmitter(TupleKeyMixin):
    """One module's MIR-to-LLVM walk. The MIR was verified before this runs.

    The field table is spelled as class-level bare annotations: the census
    lowerer collects fields from the `__init__` body, but its AnnAssign
    statement shape is not lowered, so a `self.x: T = ...` assignment fences
    every later `self.x` read. The bare-name form registers the field
    without a statement to lower.
    """

    module: Dict[str, Any]
    dwarf: DwarfEmitter | None
    wasm: int
    # `--emit lib`/`--emit binding` visibility state, the same flags the
    # direct emitter's `emit` records: in library mode every definition
    # but `pyscriptc_main` is `hidden`, in binding mode they stay visible.
    # Stored as ints: bool fields are not lowered.
    library: int
    binding: int
    # The emitted symbol to the IR function name (main -> ps.user.main),
    # rebuilt per function walk below.
    _symbol_fn: Dict[str, str]
    out: list[str]
    globals: list[str]
    needed: set[str]
    abi_decls: Dict[str, tuple[str, list[str]]]
    tid: int
    # Per-function walk state.
    fn: MirFunction | None
    reg: Dict[int, str]
    slot_vid: Dict[str, int]
    slot_vid_set: set[int]
    # Each name slot's MIR tag, from the IR local's declared kind — the
    # same `_param_tag` mapping the lowerer's store/load_slot uses. A slot
    # the body never writes (a try-arm binding that stays unread, or a
    # desugar temp the lane never stores to, like a dead break flag) has
    # no defining MIR instruction, so the alloca cannot recover its tag
    # from the op stream and reads this table instead.
    slot_tag: Dict[int, int]
    # Per-function lookup tables, rebuilt by `_index_fn` on every
    # `emit_function`: the first instruction index defining each value id,
    # each block's inclusive instruction span, and each instruction's block
    # id. Without them the tag/span/block walks below scan the whole op
    # stream per call, which is quadratic on a function with thousands of
    # blocks (a 500-try body lowers to ~4500).
    _dst_index: Dict[int, int]
    _spans: list[tuple[int, int]]
    _instr_block: list[int]
    _ir_fn_cache: Dict[str, Dict[str, Any]]
    # Per-function str state: `_str_seq` is the ordered list of `@ps.str.N`
    # indices the direct emitter's body for the function being spliced
    # references — one per `string_value` materialization, in emission
    # order — and `_str_n` counts this function's materializations, which
    # is the order the MIR lane's str constants consume them.
    # `_hoisted` collects the `%ps.str` staging allocas a non-entry
    # block's str slot read would hoist into the entry block.
    _str_seq: list[int]
    _str_n: int
    _hoisted: list[str]
    _in_entry: int
    # The return-slot and flow-slot allocas of the function being walked:
    # the try callsite ops read them (`MIR_RETLOD`, `MIR_FLOWLD`,
    # `MIR_TRYCALL`). None when the function has no return value.
    _ret_reg: str | None
    _flow_reg: str | None

    def __init__(self, module: Dict[str, Any], dwarf: DwarfEmitter | None, wasm: bool = False) -> None:
        self.module = module
        self.dwarf = dwarf
        self.wasm = 1 if wasm else 0
        self.library = 0
        self.binding = 0
        functions: list[Dict[str, Any]] = tacc(module, "functions")
        symbols: Dict[str, str] = {}
        for fn in functions:
            fn_name: str = tacc(fn, "name")
            symbols[_fn_symbol(fn_name)] = fn_name
        self._symbol_fn = symbols
        self.out = []
        self.globals = []
        self.needed = set()
        self.abi_decls = {}
        self.tid = 0
        # Per-function walk state.
        self.fn = None
        self.reg = {}
        self.slot_vid = {}
        self.slot_vid_set = set()
        self.slot_tag = {}
        self.slot_type = {}
        self.slot_name = {}
        self._str_seq = []
        self._str_n = 0
        self._hoisted = []
        self._in_entry = 1
        self._ret_reg = None
        self._flow_reg = None
        self._ir_fn_cache = {}
        self._dst_index = {}
        self.class_index = {_opt_str(cls, "name"): cls for cls in _items(module, "classes")}
        self._spans = []
        self._instr_block = []
        self._used_vids_cache: Dict[str, set[int]] = {}
        self._seqget_lid = 0
        self._seqset_lid = 0
        self._seqpush_lid = 0

    # ---- module driver ----

    def emit(self, call: str | None, args: list[Any], standalone: bool, library: bool, binding: bool = False) -> str:
        self.library = 1 if library else 0
        self.binding = 1 if binding else 0
        # The B11 adapter owns the per-function MIR-or-direct decision and
        # records each fallback; `plan["mir"]` is the same `MirModule`
        # `lower_module` produced, so the splice below is unchanged.
        plan = plan_module(self.module)
        mir_module: MirModule = tacc(plan, "mir")
        by_name = {fn.name: fn for fn in mir_module.functions}
        # The strangler seam: in-slice functions emit from the MIR, the
        # rest ride the direct emitter. One Emitter renders the whole
        # module shape (classes, the entry point, the runtime tables); the
        # direct path's per-function bodies the MIR covers are replaced by
        # the MIR lane's text. The counting discipline means the lanes
        # are semantically paired, not byte-identical.
        wasm_flag = self.wasm != 0
        emitter: Emitter = Emitter(self.module, self.dwarf, wasm=wasm_flag)
        direct = emitter.emit(call, args, standalone, library=library, binding=binding)
        if not mir_module.functions:
            return direct
        # The format-global interning reads the direct walk's complete
        # global table: the splice replaces bodies only, so the globals
        # and declarations the direct emitter rendered for the same
        # functions are already final. Seeding keeps `format_global`'s
        # dedup on the same symbols the direct path picked (a `@ps.fmt.s`
        # suffix collision across the slice boundary would otherwise
        # reference a global the direct walk defined for other bytes).
        self.globals = list(emitter.globals)
        return self._splice(direct, mir_module, by_name)

    def _splice(self, direct: str, mir_module: MirModule, by_name: dict[str, MirFunction]) -> str:
        """Replace the direct text of each in-slice function with the MIR lane's.

        Function bodies are top-level `define ... }` blocks in emission
        order; the splice swaps the body lines in place, so the runtime
        header, the entry point and the trailing shims the direct path
        produces stay untouched.
        """
        shell_fns: set[str] = set()
        for mir_fn in mir_module.functions:
            ir_fn = self._ir_fn_or_none(mir_fn.name)
            if ir_fn is None:
                continue
            ret: Dict[str, Any] = tacc(ir_fn, "returnType")
            if tacc(ret, "kind") in ("list", "dict"):
                shell_fns.add(mir_fn.name)
        mir_names = {mir_fn.name for mir_fn in mir_module.functions}
        dl_summary = _direct_lane_borrow_summary(self.module, mir_names)
        self._param_borrows = _param_borrow_summary(mir_module, shell_fns, seed=dl_summary)
        for dl_name, dl_positions in dl_summary.items():
            if dl_name not in self._param_borrows:
                self._param_borrows[dl_name] = dl_positions
        lines = direct.split("\n")
        out: list[str] = []
        i = 0
        n = len(lines)
        while i < n:
            line = lines[i]
            name = self._define_name(line)
            if name is not None and name in by_name:
                body_start = i
                i += 1
                while i < n and lines[i] != "}":
                    i += 1
                self._str_seq = _str_refs(lines[body_start:i])
                i += 1
                out.extend(self.emit_function_lines(by_name[name]))
                continue
            out.append(line)
            i += 1
        spliced = "\n".join(out)
        # The splice-time walk can need symbols the direct walk never used
        # (the discipline is no longer byte-identical across the lanes).
        # Declarations and interned globals are module-shaped state, not
        # body text, so they land back at the module head after the bodies
        # swap. Without this merge a MIR-only helper references an
        # undefined symbol.
        defined_globals = set()
        declared = set()
        for line in spliced.split("\n"):
            if " = " in line and line.startswith("@"):
                defined_globals.add(line.split(" = ", 1)[0])
            if line.startswith("declare ") and " @" in line:
                symbol = line.split(" @", 1)[1].split("(", 1)[0]
                declared.add(symbol)
        missing_globals = [g for g in self.globals if g.startswith("@") and g.split(" = ", 1)[0] not in defined_globals]
        missing_decls = []
        for line in self._abi_lines():
            symbol = line.split(" @", 1)[1].split("(", 1)[0]
            if symbol not in declared:
                missing_decls.append(line)
        if not missing_globals and not missing_decls:
            return spliced
        lines = spliced.split("\n")
        if missing_globals:
            at = 0
            while at < len(lines) and not lines[at].startswith("declare "):
                at += 1
            lines[at:at] = missing_globals
        if missing_decls:
            at = 0
            while at < len(lines) and not lines[at].startswith("define "):
                at += 1
            lines[at:at] = missing_decls
        return "\n".join(lines)

    def _define_name(self, line: str) -> str | None:
        """The user-function name of a `define` line, or None."""
        if not line.startswith("define ") or not line.endswith("{"):
            return None
        at = line.find(" @")
        if at < 0:
            return None
        rest = line[at + 2 :]
        paren = rest.find("(")
        if paren < 0:
            return None
        name = rest[:paren]
        # A user function the symbol table knows resolves first: the user's
        # own `main` emits as `ps.user.main` (the C entry point owns the
        # bare symbol), and the runtime-helper exclusion below would
        # otherwise swallow it - leaving the most common program shape,
        # `def main(): ...; main()`, entirely out of the MIR lane.
        if name in self._symbol_fn:
            return self._symbol_fn[name]
        # The entry points and the runtime helpers are not user functions.
        if name in ("main", "__main_argc_argv", "pyscriptc_main") or name.startswith("ps."):
            return None
        return self._symbol_fn.get(name, name)

    def emit_function_lines(self, fn: MirFunction) -> list[str]:
        """The MIR lane's lines for one function, without the trailing blank."""
        marker = len(self.out)
        self._str_n = 0
        self._hoisted = []
        self.emit_function(fn)
        lines = self.out[marker:]
        self.out = self.out[:marker]
        while lines and lines[-1] == "":
            lines.pop()
        return lines

    # ---- function bodies ----

    def emit_function(self, fn: MirFunction) -> None:
        self.fn = fn
        self.tid = 0
        self.reg = {}
        self._index_fn(fn)
        ir_fn = self._ir_fn(fn.name)
        # The slot value ids follow the lowerer's allocation: one per
        # parameter, then one per local. Recomputing here keeps the emitter
        # independent of the lowerer's internals.
        self.slot_vid = {}
        self.slot_vid_set = set()
        self.slot_tag = {}
        fns: list[Dict[str, Any]] = tacc(ir_fn, "params")
        vid: int = len(fns)
        locs: list[Dict[str, Any]] = tacc(ir_fn, "locals")
        seen: set[int] = self.slot_vid_set
        for local in locs:
            lname: str = tacc(local, "name")
            ltyp: Dict[str, Any] = tacc(local, "type")
            lkind: str = tacc(ltyp, "kind")
            if lkind == "none":
                # A None-typed local is the singleton: the direct path
                # registers it with no slot and no alloca, so it takes no
                # value id here either.
                continue
            tset(self.slot_vid, lname, vid)
            tset(self.slot_tag, vid, _param_tag(lkind))
            tset(self.slot_type, vid, ltyp)
            tset(self.slot_name, vid, lname)
            seen.add(vid)
            self.slot_vid_set = seen
            vid += 1
        # Copy chains carry the slot's static type: the operand a store
        # reads is usually a copy of the typed slot, not the slot vid
        # itself, and the shell-element test at the store sites types the
        # container through this env. Iterate to the fixpoint so chains of
        # copies through loop blocks all resolve.
        changed = True
        while changed:
            changed = False
            for i in range(len(fn.ops)):
                if fn.ops[i] != MIR_COPY:
                    continue
                src = fn.arg1[i]
                dst = fn.dsts[i]
                if dst < 0:
                    continue
                # Gap-fill only, never overwrite: copy edges in a cycle
                # otherwise ping-pong distinct type objects forever. The
                # edge types both ways because a display construction
                # feeds its stores directly (`seqpush v2` reads the
                # constructor result, not the slot copy), so the
                # construction vid carries the slot's type backward too.
                typ = self.slot_type.get(src)
                if typ is not None and self.slot_type.get(dst) is None:
                    tset(self.slot_type, dst, typ)
                    changed = True
                back = self.slot_type.get(dst)
                if back is not None and self.slot_type.get(src) is None:
                    tset(self.slot_type, src, back)
                    changed = True
        # Ownership provenance for the object-member store discipline.
        # The container's reference is always created (retain at the
        # store), but the post-store consume is only correct when the
        # operand is a genuine construction temporary: the evaluator's
        # reference exists exactly once per construction, and when the
        # construction is copied into a slot the SLOT owns it. Consuming
        # then would end the variable's own reference - the premature
        # free behind the CI shard corruption. Reads (seqget results)
        # are borrowed and never appear in either set, so they are never
        # consumed.
        cons_vids: set[int] = set()
        fwd_edges: Dict[int, list[int]] = {}
        back_edges: Dict[int, list[int]] = {}
        for i in range(len(fn.ops)):
            if fn.ops[i] == MIR_NEWSEQ and fn.dsts[i] >= 0:
                cons_vids.add(fn.dsts[i])
            if fn.ops[i] in (MIR_NEWOBJ, MIR_INITCALL) and fn.dsts[i] >= 0:
                # Class constructions are the same ownership shape: the
                # fresh record carries count 1 from the construction
                # store, and the evaluator's reference is exactly one.
                cons_vids.add(fn.dsts[i])
            if fn.ops[i] == MIR_GETATTR and fn.dsts[i] >= 0:
                # The object-field read owns exactly one reference (the
                # emission retains because the register outlives the
                # statement): the same ownership shape a construction
                # carries, so a store of the read result consumes rather
                # than retain-copying one more.
                try:
                    cls_name, field_name = self._class_field_key(fn, fn.arg2[i])
                    field, _findex = self._mir_field(cls_name, field_name)
                    if tacc(_field_type(field), "kind") in ("list", "dict", "class", "union"):
                        cons_vids.add(fn.dsts[i])
                except IRError:
                    pass
            if fn.ops[i] == MIR_CALL and fn.dsts[i] >= 0:
                callee = fn.callees.get(fn.arg1[i], "")
                if callee in (
                    "rt:ps_map_new",
                    "rt:ps_map_new_k",
                    "rt:ps_ba_zero",
                    "rt:ps_ba_from_ints",
                    "rt:ps_ba_copy_ba",
                    "rt:ps_seq_pop_obj",
                    "rt:ps_dict_keys",
                    "rt:ps_dict_values",
                    "rt:ps_dict_items",
                    "dict.items",
                    "rt:ps_seq_slice",
                    "rt:ps_seq_concat",
                    "rt:ps_seq_repeat",
                    "rt:ps_copy_map",
                    "rt:ps_union_new_bool",
                    "rt:ps_union_new_int",
                    "rt:ps_union_new_float",
                    "rt:ps_union_new_str",
                    "rt:ps_union_new_bytes",
                    "rt:ps_union_new_ptr",
                    "rt:ps_union_ptr",
                    "rt:ps_iter_new",
                    "rt:ps_sorted_i64",
                    "rt:ps_sorted_f64",
                    "rt:ps_sorted_buf",
                    "str.split",
                    "str.rsplit",
                    "str.splitlines",
                ):
                    # ps_seq_pop_obj is a pseudo-construction: the transfer hands
                    # the caller exactly one owned reference, the same shape a
                    # construction produces. The str split family joins it: the
                    # runtime builds the result fresh for the caller out of
                    # freshly copied member strings. The copy-chain capture
                    # analysis then decides whether a store may consume it.
                    cons_vids.add(fn.dsts[i])
                elif not fn.helpers.get(i) and self._callee_shell_return(callee):
                    # A user-function call result under the uniform return
                    # contract: the callee increfs every shell it returns, so
                    # the caller receives exactly one owned reference - the
                    # construction shape, narrowed to the container shell
                    # types whose ownership the lane models.
                    cons_vids.add(fn.dsts[i])
            if fn.ops[i] == MIR_COPY and fn.dsts[i] >= 0:
                fwd_edges.setdefault(fn.arg1[i], []).append(fn.dsts[i])
                back_edges.setdefault(fn.dsts[i], []).append(fn.arg1[i])
        temp_prov: set[int] = set()
        stack = list(cons_vids)
        while stack:
            cur = stack.pop()
            if cur in temp_prov:
                continue
            if cur in self.slot_vid_set and cur not in cons_vids:
                continue
            temp_prov.add(cur)
            stack.extend(fwd_edges.get(cur, ()))
        captured: set[int] = set()
        # A capture through the compiler's `.ps_seq_` iteration temp is not
        # an ownership transfer: the hidden store retains its value (the
        # temp aliases a source that lives on), so the construction's own
        # reference survives independently and must stay consumable - the
        # dict_keys materialization feeding `for k in d` leaks otherwise.
        # The hidden set is computed in `_find_nonescaping_str_seqs` after
        # this walk; the name prefix is the same test it applies.
        hidden_slots = {vid for vid in self.slot_vid_set if self.slot_name.get(vid, "").startswith(".ps_seq_")}
        stack = list(self.slot_vid_set - hidden_slots)
        while stack:
            cur = stack.pop()
            for src in back_edges.get(cur, ()):
                if src in hidden_slots:
                    continue
                if src not in captured:
                    captured.add(src)
                    stack.append(src)
        self._obj_consumable = temp_prov - captured
        self._obj_provenance = temp_prov
        self._nonescape_str_seqs, self._hidden_str_seqs = self._find_nonescaping_str_seqs(fn)
        self._counted_str_seqs = self._nonescape_str_seqs | self._hidden_str_seqs
        # The store-transfer lineage walk: a value reaches its store
        # through copies of copies, and the pass-through chain carries the
        # construction's own reference when every backward copy-edge
        # terminal is a construction. Counted slots are opaque borrow
        # terminals: their own store already consumed or retained the
        # reference, so passing transparently through one would consume a
        # reference already consumed there. Non-counted slots are
        # transparent pass-throughs: their plain stores consume nothing.
        # Anything else - member reads, params, unknown producers - is a
        # borrow the store must retain. Mixed provenance retains:
        # leak-safe, never corrupt.
        transfer_lineage: set[int] = set()
        for start in list(back_edges):
            terms: set[str] = set()
            stack2 = [start]
            seen2: set[int] = set()
            while stack2:
                cur = stack2.pop()
                if cur in seen2:
                    continue
                seen2.add(cur)
                if cur in self._counted_str_seqs and cur != start:
                    terms.add("borrow")
                    continue
                srcs = back_edges.get(cur, ())
                if not srcs:
                    terms.add("cons" if cur in temp_prov else "borrow")
                else:
                    stack2.extend(srcs)
            if terms == {"cons"}:
                transfer_lineage.add(start)
        self._obj_transfer_lineage = transfer_lineage
        # Transfer-once per construction root: two stores sourcing the
        # same construction with no counted slot between them would each
        # move the same instance's ownership — the double-transfer the
        # aliasing gate used to reject whole owners for. The first store
        # in program order claims the root and transfers; every later
        # store of the same lineage retains. The claim is static per
        # store op: a loop re-executes the same op for each round's
        # fresh construction, so per-op granularity still transfers
        # every instance exactly once. A store whose root set overlaps
        # a claimed root retains even when some of its roots are
        # unclaimed: the instance that arrives may be the claimed one,
        # and the unclaimed root's register reference stays orphaned —
        # leak-safe, never corrupt.
        claimed_roots: set[int] = set()
        retain_override: set[int] = set()
        for i in range(len(fn.ops)):
            if fn.ops[i] != MIR_COPY:
                continue
            dst = fn.dsts[i]
            src = fn.arg1[i]
            if dst < 0 or src < 0 or dst not in self.slot_vid_set or dst in self._hidden_str_seqs:
                continue
            if src not in transfer_lineage and src not in temp_prov:
                continue
            roots: set[int] = set()
            seen3: set[int] = set()
            stack3 = [src]
            while stack3:
                cur = stack3.pop()
                if cur in seen3:
                    continue
                seen3.add(cur)
                if cur in self._counted_str_seqs and cur != src:
                    continue
                srcs = back_edges.get(cur, ())
                if not srcs:
                    if cur in cons_vids:
                        roots.add(cur)
                else:
                    stack3.extend(srcs)
            if not roots:
                continue
            if roots & claimed_roots:
                retain_override.add(i)
            else:
                claimed_roots.update(roots)
        self._obj_retain_override = retain_override
        # One alloca per name slot, in the locals order the direct walk
        # uses, the return slot for a non-void function, then the flow
        # slot: the direct path's allocation sequence, inside the entry
        # block.
        ret_type: Dict[str, Any] = tacc(ir_fn, "returnType")
        ret: str = _llvm_type(ret_type)
        plist: list[str] = []
        for p in fns:
            p_type: Dict[str, Any] = tacc(p, "type")
            p_name: str = tacc(p, "name")
            plist.append(f"{_llvm_type(p_type)} %{_param_reg(p_name)}")
        symbol = _fn_symbol(fn.name)
        out: list[str] = self.out
        # The direct path's visibility rule (`FuncsMixin.emit_function`):
        # library mode hides every definition but `pyscriptc_main`, binding
        # mode leaves them all visible. The spliced define must carry the
        # same linkage or the archive exports the module namespace.
        visibility: str = "hidden " if (self.library != 0 and self.binding == 0) else ""
        out.append(f"define {visibility}{ret} @{symbol}({', '.join(plist)}) {{")
        out.append("entry:")
        for slot_vid in self._slot_vids():
            tset(self.reg, slot_vid, self.tmp_reg())
            self.line(f"{self.reg[slot_vid]} = alloca {_mem_llvm(self._slot_tag(slot_vid))}")
            if self._slot_tag(slot_vid) == MIR_S:
                # The rc-word discipline (stage 2 of #2337): the first store
                # must find a null pair so the rebind release is a no-op.
                len_z = self.tmp_reg()
                data_z = self.tmp_reg()
                self.line(f"{len_z} = getelementptr %ps.buf, ptr {self.reg[slot_vid]}, i32 0, i32 0")
                self.line(f"store i64 0, ptr {len_z}")
                self.line(f"{data_z} = getelementptr %ps.buf, ptr {self.reg[slot_vid]}, i32 0, i32 1")
                self.line(f"store ptr null, ptr {data_z}")
            elif slot_vid in self._counted_str_seqs:
                # The first rebind teardown must find no container.
                self.line(f"store ptr null, ptr {self.reg[slot_vid]}")
        if ret != "void":
            ret_reg = self.tmp_reg()
            self._ret_reg = ret_reg
            self.line(f"{ret_reg} = alloca {ret}")
        flow_reg = self.tmp_reg()
        self._flow_reg = flow_reg
        self.line(f"{flow_reg} = alloca i32")
        transient_releases = self._transient_release_map(fn)
        self._in_entry = 1
        for i in self._span(0):
            self.emit_instr(fn, i)
            for transient_vid in transient_releases.get(i, ()):
                self._release_obj_value(self.operand(fn, transient_vid))
        self._in_entry = 0
        for bid in range(1, len(fn.blocks)):
            out.append(f"{self._label(bid)}:")
            for i in self._span(bid):
                self.emit_instr(fn, i)
                for transient_vid in transient_releases.get(i, ()):
                    self._release_obj_value(self.operand(fn, transient_vid))
        if self._hoisted:
            # A str slot read inside a non-entry block stages its widened
            # `%ps.str` value through an alloca the direct path hoists to
            # the entry block, just before the entry terminator. The MIR
            # lane collects the same allocas during the walk and lands
            # them at the same spot.
            start = 0
            for index in range(len(out) - 1, -1, -1):
                if out[index] == "entry:":
                    start = index
                    break
            at = len(out)
            for index in range(start + 1, len(out)):
                text = out[index]
                if text.startswith("  br ") or text.startswith("  ret ") or text == "  unreachable":
                    at = index
                    break
            out[at:at] = self._hoisted
        out.append("}")
        out.append("")
        self.out = out

    def _ir_fn(self, name: str) -> Dict[str, Any]:
        cached = self._ir_fn_cache.get(name)
        if cached is not None:
            return cached
        functions: list[Dict[str, Any]] = tacc(self.module, "functions")
        found: Dict[str, Any] | None = None
        for fn in functions:
            fn_name: str = tacc(fn, "name")
            if fn_name == name:
                found = fn
                break
        if found is None:
            # A `cls.<name>.__init__` callee names a class method record: the
            # direct emitter flattens methods into `self.functions` under that
            # spelling, and the method record carries the same params and
            # returnType the call rendering reads.
            for cls in _items(self.module, "classes"):
                cls_name: str = _opt_str(cls, "name")
                for method in _items(cls, "methods"):
                    if "cls." + cls_name + "." + _opt_str(method, "name") == name:
                        found = method
                        break
                if found is not None:
                    break
        if found is None:
            raise IRError(f"no IR function {name} behind the MIR")
        tset(self._ir_fn_cache, name, found)
        return found

    def _ir_fn_or_none(self, name: str) -> Dict[str, Any] | None:
        try:
            return self._ir_fn(name)
        except IRError:
            return None

    def _callee_shell_return(self, callee: str) -> bool:
        # Whether a user-function call result is a pseudo-construction of
        # the ps_seq_pop_obj shape: the callee is a plain module-level
        # function whose static return type is a container shell, so the
        # uniform return contract applies - the callee increfs the object
        # it returns and the caller receives exactly one owned reference.
        # Class instances, iterators and the resumable machinery stay out:
        # their ownership is the frame's own, and widening to them needs
        # the design the stage-3 frontier documents. Methods stay out of
        # this slice too (their `cls.` spelling) - plain functions first.
        if callee.startswith("cls.") or callee.startswith("rt:"):
            return False
        ir_fn = self._ir_fn_or_none(callee)
        if ir_fn is None:
            return False
        ret: Dict[str, Any] = tacc(ir_fn, "returnType")
        if tacc(ret, "kind") in ("list", "dict", "union"):
            return True
        # Scalar-only class returns join the contract in slice (b) of the
        # step-3 layout program: the callee increfs exactly as it does for
        # the container shells, so the caller receives one owned reference.
        return tacc(ret, "kind") == "class" and self._scalar_only_class(tacc(ret, "name"))

    def _fn_returns_shell(self, fn: MirFunction) -> bool:
        ir_fn = self._ir_fn_or_none(fn.name)
        if ir_fn is None:
            return False
        ret: Dict[str, Any] = tacc(ir_fn, "returnType")
        if tacc(ret, "kind") in ("list", "dict", "union"):
            return True
        return tacc(ret, "kind") == "class" and self._scalar_only_class(tacc(ret, "name"))

    def _slot_vids(self) -> list[int]:
        """The name-slot value ids, in locals order (the alloca order)."""
        current = self.fn
        if current is None:
            raise IRError("no function walk is active")
        ir_fn = self._ir_fn(current.name)
        names: list[str] = []
        walk_locals: list[Dict[str, Any]] = tacc(ir_fn, "locals")
        for local in walk_locals:
            lname: str = tacc(local, "name")
            ltyp: Dict[str, Any] = tacc(local, "type")
            lkind: str = tacc(ltyp, "kind")
            if lkind == "none":
                # The None singleton has no slot, so it takes no alloca.
                continue
            names.append(lname)
        vids: list[int] = []
        for name in names:
            vid = self.slot_vid.get(name)
            if vid is not None:
                vids.append(vid)
        return vids

    def _seq_release_names(self, vid: int) -> tuple[str, str]:
        flavor = self._teardown_flavor(self.slot_type.get(vid))
        if flavor == "map_objects":
            return "ps_map_release_objects", "ps_map_release_objects_rebind"
        if flavor == "iter_objects":
            return "ps_iter_release_objects", "ps_iter_release_objects_rebind"
        if flavor == "class_objects":
            return "ps_obj_release", "ps_obj_release_rebind"
        return f"ps_seq_release_{flavor}", f"ps_seq_release_{flavor}_rebind"

    def _teardown_flavor(self, typ: Any) -> str:
        flavor = self._seq_release_flavor(typ)
        if flavor:
            return flavor
        if tacc(typ, "kind") == "union":
            # The union cell is rc-first and its layout walker releases the
            # payload shape it holds, so the shell discipline is exactly the
            # object one: countdown plus layout-directed teardown.
            return "class_objects"
        if tacc(typ, "kind") == "class" and self._scalar_only_class(tacc(typ, "name")):
            # Scalar-only class instances (slice (b) of the step-3 layout
            # program): every field is int/float/bool, so no member memory
            # is owed and the release is the bare countdown plus free the
            # runtime's user-layout fallback performs. The counting is the
            # shells' own discipline unchanged - construction provenance,
            # retain at the store, reads borrowed - sound here because no
            # container or object-field path admits class values yet:
            # `_shell_val_container`/`_shell_elem_container` exclude the
            # class kind and a class-typed field disqualifies the owner
            # from this admission, so the instance only ever lives in
            # slots. json model instances stay out regardless: the json
            # surface keeps the whole function out of the mir lane.
            return "class_objects"
        if tacc(typ, "kind") == "bytearray":
            # The mutable byte sequence (issue #2477): packed byte cells are
            # scalar storage, so the teardown is the scalar-sequence walk -
            # the data buffer frees with the shell and no member memory is
            # owed. The object IS a sequence header, so the same release
            # entry points apply verbatim.
            return "scalars"
        if tacc(typ, "kind") == "iter":
            # The iterator shell: ps_iter_release_objects ends the retain
            # the constructor took on the source sequence and frees the
            # record. The cursor is scalar state, nothing else walks.
            return "iter_objects"
        if tacc(typ, "kind") != "dict":
            return ""
        # Every dict admits: ps_map_release_objects keys its row walk off
        # the runtime kind tags, which are leak-safe by construction -
        # val_kind 2 only walks when the cell really is a shell pointer,
        # str kinds only when the cell is a PsBuf, and the untagged
        # legacy constructors default val_kind to 0 so rows written
        # through untyped paths simply skip the walk. The shell and its
        # arrays release unconditionally either way, so a fully scalar
        # or empty map frees exactly its shell: the {1: 2} display and
        # the d = {} accumulator shapes, ~450 bytes a round each. tuple
        # values stay excluded by the kind tags - no rc word.
        return "map_objects"

    def _seq_release_flavor(self, typ: Any) -> str:
        # The teardown entry point the element kind implies: str/bytes cells
        # release each member's backing, scalar members are inline and free
        # with the shell. Object-member recursion is the next stage-3
        # increment — until it lands those element types stay uncounted.
        if tacc(typ, "kind") != "list":
            return ""
        elem = tacc(typ, "elem")
        if elem is None:
            return ""
        kind = tacc(elem, "kind")
        if kind in ("str", "bytes"):
            return "strs"
        if kind in ("int", "float", "bool"):
            return "scalars"
        if kind in ("list", "dict", "set"):
            # The coherent object slice: the emission retains what a store
            # keeps and consumes the evaluator's reference after, the
            # teardown walk ends exactly the container's reference, and reads stay
            # borrowed end to end - sound because zero-init, rebind and
            # scope-exit releases only ever touch construction-provenance
            # slots, never read-fed ones.
            return "objects"
        if kind == "class":
            # Slice (d) of the step-3 layout program: tuple classes are
            # rc-first records since slice (a) and the items rows are born
            # counted, so the object teardown walk ends each row's own
            # reference exactly like a container element's. The historical
            # exclusion's rationale ("their records carry no rc word") is
            # what the layout program retired. User classes as elements
            # stay out: their member discipline is the slice (c) surface.
            name: str = tacc(elem, "name")
            if name.startswith("tuple_"):
                return "objects"
            return ""
        return ""

    def _find_nonescaping_str_seqs(self, fn: MirFunction) -> tuple[set[int], set[int]]:
        """The list[str] slots whose container cannot escape this function.

        This is the stage-2 proof carve-out, deliberately conservative: a
        user-visible alias or any use outside the sequence's borrow surface
        disqualifies the slot. The compiler's `.ps_seq_N` iteration temporary
        is the one alias that does not disqualify it; the temporary is
        compiler-owned and counted, because rebinding the source inside the
        loop must leave the sequence the loop reads alive. The teardown frees
        the shell as well as the members once the counted aliases drop to
        zero; generalized escaping-container destruction is still stage 3.
        """
        vids = self._slot_vids()
        # A parameter slot is never a teardown candidate: the sequence the
        # caller passed belongs to the caller, so the callee's slot is a
        # borrowed alias no matter how local its uses are. Counting it as
        # an owner freed the caller's sequence at scope exit — the generic
        # instantiation lane's use-after-free.
        param_vids = {param.vid for param in fn.params}
        strseqs: set[int] = set()
        hidden: set[int] = set()
        for vid in vids:
            typ = self.slot_type.get(vid)
            if typ is None or not self._teardown_flavor(typ):
                continue
            name = self.slot_name.get(vid, "")
            if name.startswith("_ps_"):
                # A compiler-generated borrow temporary (the defaultdict
                # subscript expansion's `_ps_dfd_N` copies and kin): the
                # value belongs to the user slot it was copied from, the
                # temporary never retains, and counting it as an owner
                # releases the container once per copy - the "release of
                # dead map" double-free.
                continue
            if name.startswith(".ps_seq_") or name.startswith(".ps_src_") or name.startswith(".ps_oth_"):
                # The compiler's iteration aliases, whatever the desugar
                # family: `.ps_seq_` is the plain loop temp, `.ps_src_` and
                # `.ps_oth_` are the union/intersection desugar's operand
                # copies. All three are borrow aliases of a source that
                # lives on - the store must retain (the hidden discipline)
                # or the scope-exit release eats the owner's reference.
                hidden.add(vid)
            elif vid not in param_vids:
                strseqs.add(vid)
        if not strseqs:
            return set(), set(hidden)
        copy_src: Dict[int, int] = {}
        copies: list[tuple[int, int]] = []
        for i in range(len(fn.ops)):
            if fn.ops[i] != MIR_COPY:
                continue
            dst = fn.dsts[i]
            src = fn.arg1[i]
            if dst >= 0 and src >= 0:
                copy_src[dst] = src
                copies.append((dst, src))

        slot_sources: Dict[int, set[int]] = {}
        for dst, src in copies:
            if dst in self.slot_vid_set:
                owners = slot_sources.get(src)
                if owners is None:
                    owners = set()
                    slot_sources[src] = owners
                owners.add(dst)
        # Cached for the return-handoff walk: the incref ahead of the
        # scope-exit decrefs must fire exactly when the returned value's
        # chain reaches a counted owner, and the proof's own edges are the
        # only walk that agrees with the ownership analysis by
        # construction.
        self._esc_copy_src = copy_src
        self._esc_slot_sources = slot_sources

        construction_vids: set[int] = set()
        for i in range(len(fn.ops)):
            if fn.ops[i] == MIR_NEWSEQ and fn.dsts[i] >= 0:
                construction_vids.add(fn.dsts[i])
            elif fn.ops[i] == MIR_CALL and fn.dsts[i] >= 0:
                # A dict display constructs through the runtime constructor
                # call rather than a dedicated op: `rt:ps_map_new` is the
                # same always-fresh uniquely-owned producer class. A
                # shell-returning user-function call joins it under the
                # uniform return contract.
                callee = fn.callees.get(fn.arg1[i], "")
                if callee in (
                    "rt:ps_map_new",
                    "rt:ps_map_new_k",
                    "rt:ps_dict_keys",
                    "rt:ps_dict_values",
                    "rt:ps_dict_items",
                    "dict.items",
                    "rt:ps_seq_slice",
                    "rt:ps_seq_concat",
                    "rt:ps_seq_repeat",
                    "rt:ps_copy_map",
                    "rt:ps_iter_new",
                    "rt:ps_union_new_bool",
                    "rt:ps_union_new_int",
                    "rt:ps_union_new_float",
                    "rt:ps_union_new_str",
                    "rt:ps_union_new_bytes",
                    "rt:ps_union_new_ptr",
                    "rt:ps_union_ptr",
                    "rt:ps_sorted_i64",
                    "rt:ps_sorted_f64",
                    "rt:ps_sorted_buf",
                    "str.split",
                    "str.rsplit",
                    "str.splitlines",
                ):
                    construction_vids.add(fn.dsts[i])
                elif not fn.helpers.get(i) and self._callee_shell_return(callee):
                    construction_vids.add(fn.dsts[i])

        copy_srcs: Dict[int, set[int]] = {}
        for dst, src in copies:
            srcs = copy_srcs.get(dst)
            if srcs is None:
                srcs = set()
                copy_srcs[dst] = srcs
            srcs.add(src)

        def classes(vid: int) -> set[int]:
            # Reachability over the copy/store graph, iterative: the
            # recursion branched at every level, so cyclic SSA shapes blew
            # up exponentially despite the depth cap.
            out: set[int] = set()
            seen: set[int] = set()
            stack = [vid]
            while stack:
                cur = stack.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                if cur in self.slot_vid_set:
                    out.add(cur)
                src = copy_src.get(cur)
                if src is not None:
                    stack.append(src)
                # The pointer lanes keep the producer's SSA value alive after
                # it stores into a slot (`xs = []; return xs` can return the
                # newseq register itself). That register names the same
                # object as the slot, so escape analysis must follow the
                # store backwards too.
                stack.extend(slot_sources.get(cur, set()))
            return out

        # The user-alias rejection the aliasing gate used to apply here is
        # retired: it existed because two slot copies of the same
        # construction both transferred the evaluator's one reference —
        # the double-transfer behind `tmp = [..]; ys = tmp` leaking or
        # worse. The store emission now discriminates ownership per site
        # and the transfer-once pass claims each construction root for
        # exactly one store, so aliased owners balance per slot: the
        # first copy transfers, later copies retain, and each slot's
        # rebind and scope-exit releases end exactly what it holds.
        # Escape through any alias stays disqualifying through the use
        # scan below, whose classes walk reaches every aliased owner.
        accepted: set[int] = set(strseqs)

        # A slot whose value flows from a parameter is never a teardown
        # candidate either: the sequence the caller passed belongs to the
        # caller, so the callee's slot is a borrowed alias no matter how
        # local its uses are. The parameter's value id is not the slot's —
        # the binding is a copy — so the exclusion follows the copy graph,
        # and it must walk every value id: the parameter itself is not a
        # slot, so the slot-only classes set never names it.
        def reaches_param(vid: int) -> bool:
            seen: set[int] = set()
            stack = [vid]
            while stack:
                cur = stack.pop()
                if cur in seen:
                    continue
                if cur in param_vids:
                    return True
                seen.add(cur)
                src = copy_src.get(cur)
                if src is not None:
                    stack.append(src)
                stack.extend(slot_sources.get(cur, set()))
            return False

        def construction_only(vid: int) -> bool:
            # A teardown owner may only release memory it uniquely owns.
            # Until generalized member counting lands, a container read
            # (map lookup, sequence get) hands out a borrowed reference to
            # memory the container owns — releasing it is the "release of
            # dead sequence" double-free — and a producer of unknown shape
            # is borrowed until proven otherwise. The one producer class
            # that is always a fresh, uniquely-owned sequence is display
            # construction, so every terminal of the owner's copy graph
            # must be a construction result. This is the escaping-producer
            # rule applied to the shell itself.
            # Producer-chain walk, copy edges only: the reverse store
            # edges of the escape walk close a construction↔slot cycle
            # (the display's register stores into the slot it produces)
            # that would swallow every terminal. The multimap matters:
            # a slot rebound in a loop carries one construction per
            # round, and the singlemap keeps only the last.
            seen: set[int] = set()
            stack = [vid]
            terminals = 0
            while stack:
                cur = stack.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                upstream = copy_srcs.get(cur)
                if not upstream:
                    terminals += 1
                    if cur not in construction_vids and cur != vid:
                        return False
                else:
                    stack.extend(upstream)
            return terminals > 0

        keep: set[int] = set()
        for owner in accepted:
            # The per-store-site emission discriminates transfer (construction
            # provenance) from retain (everything borrowed), so the teardown
            # release is balanced whatever the producer shape: the borrowed
            # member a loop target receives retains at the store, and the
            # rebind release ends exactly the previous reference. The
            # construction-only gate predated that emission rule. Parameters
            # stay excluded: the call interface binds them without a store,
            # so nothing ever retains the caller's reference for the callee.
            if not reaches_param(owner):
                keep.add(owner)
        accepted = keep

        # A slot captured into a try outline's env is packed by NAME (the
        # operands never reach the value scan above), so the capture is
        # invisible to every vid-based walk and the exclusion reads the
        # helpers entries directly. Two capture classes stay out of the
        # counting discipline: the compiler's `.ps_` machinery temporaries
        # (the spread temp the splat packing bare-copies the sequence
        # into - a second counted owner of the same object is the
        # double-release), and every slot the body writes, because the
        # outline's stores through the env pointers are bare memory
        # writes the parent's ownership counting cannot see. A slot the
        # body only reads is a borrowed alias the counting tolerates:
        # the outline's reads never consume, so the parent's transfer,
        # rebind and scope-exit releases stay balanced - the read-only
        # capture is what lets try-region containers count at all.
        captured: set[int] = set()
        for entry in fn.helpers.values():
            parts = entry.strip().split(" ")
            if not parts or parts[0] != "trypack":
                continue
            written = False
            for name in parts[1:]:
                if name == ";w":
                    written = True
                    continue
                if not written and not name.startswith(".ps_"):
                    continue
                vid = self.slot_vid.get(name)
                if vid is not None:
                    captured.add(vid)
        if captured:
            accepted = {owner for owner in accepted if owner not in captured}
            # A hidden iteration alias the outline captures is out of the
            # counting discipline too: every store into it happens inside
            # the outline as a bare memory write, so the retain the hidden
            # discipline expects never fires and the scope-exit release
            # would end a reference nobody owns. The source's own counting
            # covers the object; the alias is a borrow end to end.
            hidden = {vid for vid in hidden if vid not in captured}
        if not accepted:
            return set(), set(hidden)
        escaped: set[int] = set()
        for i in range(len(fn.ops)):
            op = fn.ops[i]
            if op == MIR_COPY:
                continue
            operands: list[int] = []
            if op == MIR_CALL or op == MIR_INITCALL:
                # The callee and result tag ride arg1/arg2; only the
                # out-of-band argument list carries values.
                pass
            elif op == MIR_SEQGET or op == MIR_MAP_GET:
                operands.extend((fn.arg1[i], fn.arg2[i]))
            elif op == MIR_GETATTR:
                operands.append(fn.arg1[i])
            elif op == MIR_SEQSET or op == MIR_SETATTR or op == MIR_MAP_PUT:
                operands.extend((fn.arg1[i], fn.arg2[i], fn.arg3[i] if i < len(fn.arg3) else -1))
            elif op == MIR_JMP:
                pass
            elif op == MIR_BR:
                # arg2 is successor bookkeeping, not a value operand.
                operands.append(fn.arg1[i])
            elif op == MIR_NEWSEQ or op == MIR_RETLOD or op == MIR_FLOWLD or op == MIR_EXCCODE or op == MIR_EXCCUR:
                pass
            else:
                operands.extend((fn.arg1[i], fn.arg2[i]))
            borrowed_containers: set[int] = set()
            if op == MIR_CALL:
                # The mutation composites borrow their container argument:
                # insert retains the value, pop transfers a member out, and
                # neither keeps the sequence itself past the call. The
                # membership scans are pure reads of the same shape, and
                # str.join borrows both the receiver and the sequence.
                borrow_positions = _rt_borrow_positions(fn.callees.get(fn.arg1[i], ""))
                call0 = fn.call_args.get(i, [])
                for pos in borrow_positions:
                    if pos < len(call0):
                        borrowed_containers.add(call0[pos])
            for arg in fn.call_args.get(i, []):
                operands.append(arg)
            for operand in operands:
                if operand < 0:
                    continue
                if operand in borrowed_containers:
                    continue
                owners = classes(operand) & accepted
                if not owners:
                    continue
                seq_container_op = op == MIR_SEQLEN or op == MIR_SEQGET or op == MIR_SEQSET or op == MIR_SEQPUSH
                map_container_op = op == MIR_MAP_GET or op == MIR_MAP_PUT or op == MIR_MAP_LEN or op == MIR_MAP_HAS
                if (seq_container_op or map_container_op) and operand == fn.arg1[i]:
                    continue
                if op in (MIR_MAP_GET, MIR_MAP_HAS, MIR_MAP_PUT) and operand == fn.arg2[i]:
                    # The key position borrows the tuple object: emission
                    # packs a separate runtime record field-wise, so the
                    # object itself never moves into the map.
                    continue
                if (op == MIR_GETATTR or op == MIR_SETATTR) and operand == fn.arg1[i]:
                    # The object position of an attribute op is a pure use:
                    # the read borrows the record and the write borrows it
                    # too - neither moves the instance's ownership anywhere.
                    # The stored value (arg3 of setattr) is NOT exempted:
                    # attribute stores are not proven retaining, so a shell
                    # or instance written into a field still escapes. Methods
                    # stay escaping in slice (b): they emit direct-lane,
                    # where no ownership counting exists to audit, so a
                    # stashed self would dangle past the scope-exit free.
                    continue
                if op == MIR_RET:
                    # The return handoff is an ownership transfer, not an
                    # escape: the incref the ret emission places ahead of
                    # the scope-exit decrefs keeps the returned reference
                    # alive across them, so the caller receives exactly one
                    # owned reference and the callee's own counting closes.
                    continue
                if op in (MIR_CALL, MIR_INITCALL) and operand in fn.call_args.get(i, []):
                    # The interprocedural borrow kernel: an argument in a
                    # position the callee's summary proves borrow-only
                    # cannot outlive the call, so the escape is benign.
                    # Everything else stays disqualifying - a direct-lane
                    # callee counts nothing, and attribute stores are not
                    # yet proven retaining.
                    callee = fn.callees.get(fn.arg1[i])
                    positions = [k for k, v in enumerate(fn.call_args.get(i, [])) if v == operand]
                    borrows = getattr(self, "_param_borrows", {}).get(callee or "", set())
                    if callee is not None and positions and all(k in borrows for k in positions):
                        # Every position the value occupies is borrow-only:
                        # one escaping twin would move the ownership no
                        # matter what the others prove.
                        continue
                if op == MIR_SEQPUSH and operand == fn.arg2[i] and self._shell_elem_container(fn.arg1[i]):
                    # An owning store: the incref the store emission places
                    # counts the reference the container keeps, so the
                    # owner's own reference still ends at scope exit. The
                    # predicate is the store emission's own - a store that
                    # would not retain keeps its escape disqualifying.
                    continue
                if op == MIR_SEQSET and operand == fn.arg3[i] and self._shell_elem_container(fn.arg1[i]):
                    continue
                if op == MIR_MAP_PUT and operand == fn.arg3[i] and self._shell_val_container(fn.arg1[i]):
                    continue
                if op == MIR_SETATTR and operand == fn.arg2[i] and self._shell_field_store(fn.arg3[i]):
                    # An owning object-field store: the retain the store
                    # emission places counts the reference the field keeps,
                    # so the owner's own reference still ends at scope exit.
                    continue
                escaped.update(owners)
        proven = accepted - escaped
        # Hidden iteration aliases are counted whether or not their source
        # qualifies for teardown. On an escaping source the retain/release
        # pair is balanced and harmless; on a proven source it is what keeps
        # the loop's original sequence alive across a rebind. Control-flow
        # merges can give one alias several possible owners, and counting
        # must not depend on proving that set small.
        return proven, set(hidden)

    def _shell_field_store(self, field_vid: int) -> bool:
        """Whether a MIR_SETATTR field id stores into an owning object field."""
        fn = self.fn
        if fn is None:
            return False
        cls_name, field_name = self._class_field_key(fn, field_vid)
        try:
            field, _index = self._mir_field(cls_name, field_name)
        except IRError:
            return False
        return tacc(_field_type(field), "kind") in ("list", "dict", "class", "union")

    def _slot_tag(self, vid: int) -> int:
        """The MIR tag of a name slot's alloca.

        A slot the body defines carries its tag on the defining `MIR_COPY`;
        a slot with no definition at all (an unread try-arm binding) falls
        back to the declared local kind's tag.
        """
        index = self._dst_index.get(vid)
        if index is not None:
            fn = self.fn
            if fn is not None:
                return copy_result_type(fn, index)
        tag = self.slot_tag.get(vid)
        if tag is not None:
            return tag
        raise IRError(f"no definition of v{vid}")

    def _tag_of(self, vid: int) -> int:
        index = self._dst_index.get(vid)
        if index is None:
            raise IRError(f"no definition of v{vid}")
        fn = self.fn
        if fn is None:
            raise IRError("no function walk is active")
        return copy_result_type(fn, index)

    def _index_fn(self, fn: MirFunction) -> None:
        """One pass over the op stream: dst index, block spans, instr->block.

        A block closes on its terminator, so the spans line up with
        `fn.blocks` construction order — the same walk `_span` used to
        redo from the top for every block.
        """
        dst_index: Dict[int, int] = {}
        spans: list[tuple[int, int]] = []
        instr_block: list[int] = []
        start = 0
        bid = 0
        for i in range(len(fn.ops)):
            dst = fn.dsts[i]
            if dst >= 0 and dst not in dst_index:
                tset(dst_index, dst, i)
            instr_block.append(bid)
            if is_terminator(fn.ops[i]):
                spans.append((start, i))
                start = i + 1
                bid += 1
        if start < len(fn.ops):
            # A trailing unterminated tail rides the last block's span,
            # matching the old `_span` walk's `cursor` stop at `n`.
            spans.append((start, len(fn.ops) - 1))
        self._dst_index = dst_index
        self._spans = spans
        self._instr_block = instr_block

    def _span(self, bid: int) -> list[int]:
        """The instruction indexes of block `bid` (construction order spans)."""
        start, end = self._spans[bid]
        return list(range(start, end + 1))

    def _label(self, bid: int) -> str:
        """The direct path's label spelling of MIR block `bid`.

        Blocks with a hint (`while.cond` and friends, spelled by the
        lowerer) render `L<n>.<hint>`. Unhinted blocks append as entry,
        then (then, else, merge) per `if` in source order; `lid` counts 3
        per `if` starting at 1, exactly the direct emitter's `fresh()`
        sequence.
        """
        if bid == 0:
            return "entry"
        fn = self.fn
        if fn is None:
            raise IRError("no function walk is active")
        block = fn.blocks[bid]
        hint: str = block.hint
        if hint:
            # A lowered block carries the direct path's label number (the
            # `fresh()` sequence the lowerer replays), so a block nested
            # inside an arm keeps the number the direct emitter gave it.
            lid: int = block.label_id
            if lid > 0:
                return f"L{lid}.{hint}"
            return f"L{bid}.{hint}"
        k, which = divmod(bid - 1, 3)
        return f"L{3 * k + which + 1}.{'then' if which == 0 else 'else' if which == 1 else 'merge'}"

    def _emit_scope_exit_decrefs_mir(self) -> None:
        """The scope-exit rule of the rc-word discipline in the MIR lane:
        every str name slot decrefs in reverse binding order, the direct
        path's `_emit_scope_exit_decrefs` mirrored per slot vid. The null
        pair of a never-assigned binding releases as a no-op."""
        vids = self._slot_vids()
        if not vids:
            return
        declared = False
        for vid in reversed(vids):
            slot = self.reg[vid]
            if vid in self._counted_str_seqs:
                release, _rebind = self._seq_release_names(vid)
                old_container = self.tmp_reg()
                self.line(f"{old_container} = load ptr, ptr {slot}")
                self._abi_decl(release, "void", ["ptr"])
                self.line(f"call void @{release}(ptr {old_container})")
                continue
            if self._slot_tag(vid) != MIR_S:
                continue
            if not declared:
                self._abi_decl("ps_rt_str_release", "void", ["ptr"])
                declared = True
            data_ptr = self.tmp_reg()
            old = self.tmp_reg()
            self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 1")
            self.line(f"{old} = load ptr, ptr {data_ptr}")
            self.line(f"call void @ps_rt_str_release(ptr {old})")

    def emit_instr(self, fn: MirFunction, i: int) -> None:
        op = fn.ops[i]
        dst = fn.dsts[i]
        a1 = fn.arg1[i]
        a2 = fn.arg2[i]
        a3 = fn.arg3[i] if i < len(fn.arg3) else -1
        if op == MIR_RET:
            # A void return reads no operand and renders `ret void`; a
            # value return renders the value's type and the value. The
            # operand materializes before the scope-exit decrefs: a
            # returned binding's read carries the ownership the handoff
            # passes to the caller, so its incref must exist before the
            # binding's own release runs.
            if a2 == MIR_VOID:
                self._emit_scope_exit_decrefs_mir()
                self.line("ret void")
                return
            llvm = self.llvm_of(fn, a1)
            value = self.operand(fn, a1)
            if llvm == "ptr" and self._fn_returns_shell(fn):
                # The return handoff of the uniform ownership contract. A
                # construction temporary transfers its one evaluator-owned
                # reference directly; anything else is a borrow or a slot's
                # own reference, so it increfs before the scope-exit release
                # runs. Every ptr value such a function can return is
                # rc-first.
                if a1 not in self._obj_consumable:
                    self._retain_obj_value(value)
            self._emit_scope_exit_decrefs_mir()
            self.line(f"ret {llvm} {value}")
            return
        if op == MIR_JMP:
            self.line(f"br label %{self._label(a1)}")
            return
        if op == MIR_RAISE:
            code = self.operand(fn, a1)
            self.line(f"call void @ps_raise_code(i32 {code}) noreturn")
            self.line("unreachable")
            return
        if op == MIR_RAISEMSG:
            # `raise E("msg")`: the direct `emit_raise` message arm —
            # the str operand materializes, its buffer parts extract,
            # then the `ps_raise_msg` call.
            needed = self.needed
            needed.add("exc")
            self.needed = needed
            code = self.operand(fn, a1)
            message = self.operand(fn, a2)
            length, ptr = self._buf_parts(message)
            self.line(f"call void @ps_raise_msg(i32 {code}, i64 {length}, ptr {ptr}) noreturn")
            self.line("unreachable")
            return
        if op == MIR_BR:
            block = self._block_of(fn, i)
            self.line(
                f"br i1 {self.operand(fn, a1)}, label %{self._label(block.succ1)}, label %{self._label(block.succ2)}"
            )
            return
        if op == MIR_COPY:
            entry = fn.helpers.get(i)
            if entry is not None:
                helper = entry.split(" ")[0]
                tag = int(entry.split(" ")[1])
                if helper.startswith("str_cmp_"):
                    self._emit_str_cmp(fn, dst, a1, a2, helper)
                    return
                if helper.startswith("ifcmp_"):
                    # The exact int/float compare: the helper name carries
                    # the predicate, the operands are the int and the float
                    # normalized int-first, and the runtime helper reads
                    # the operator as the small enum the direct path's
                    # `_emit_int_float_compare` documents.
                    ops = {"lt": 0, "le": 1, "gt": 2, "ge": 3, "eq": 4, "ne": 5}
                    opcode = ops[helper.rsplit("_", 1)[1]]
                    av = self.operand(fn, a1)
                    fv = self.operand(fn, a2)
                    reg = self.tmp_reg()
                    self._abi_decl("ps_cmp_int_float", "i64", ["i64", "double", "i32"])
                    self.line(f"{reg} = call i64 @ps_cmp_int_float(i64 {av}, double {fv}, i32 {opcode})")
                    bit = self.tmp_reg()
                    self.line(f"{bit} = icmp ne i64 {reg}, 0")
                    tset(self.reg, dst, bit)
                    return
                if helper == "str_contains" or helper == "str_ncontains":
                    self._emit_str_contains(fn, dst, a1, a2, helper == "str_ncontains")
                    return
                if helper == "strconcat":
                    # The consumption rule of the rc-word discipline: the
                    # concat borrows both operands, so the references the
                    # evaluation owned end when the result exists.
                    needed = self.needed
                    needed.add(helper)
                    self.needed = needed
                    llvm = _tag_llvm(tag)
                    left = self.operand(fn, a1)
                    right = self.operand(fn, a2)
                    reg = self.tmp_reg()
                    self.line(f"{reg} = call {llvm} @ps.{helper}({llvm} {left}, {llvm} {right})")
                    self._abi_decl("ps_rt_str_release", "void", ["ptr"])
                    for operand in (left, right):
                        optr = self.tmp_reg()
                        self.line(f"{optr} = extractvalue %ps.str {operand}, 1")
                        self.line(f"call void @ps_rt_str_release(ptr {optr})")
                    tset(self.reg, dst, reg)
                    return
                needed: set[str] = self.needed
                needed.add(helper)
                self.needed = needed
                llvm = _tag_llvm(tag)
                args = [self.operand(fn, x) for x in (a1, a2)]
                rendered = ", ".join(f"{llvm} {arg}" for arg in args)
                reg = self.tmp_reg()
                self.line(f"{reg} = call {llvm} @ps.{helper}({rendered})")
                tset(self.reg, dst, reg)
                return
            if dst in self.slot_vid_set:
                # A store: the destination is a name slot. A str store
                # narrows the `%ps.str` value to the 16-byte `%ps.buf`
                # prefix the slot holds, the way the direct path's
                # `store` does.
                if self._slot_tag(dst) == MIR_S:
                    self._store_str_slot(fn, dst, a1)
                    return
                if dst in self._counted_str_seqs:
                    value = self.operand(fn, a1)
                    release, rebind_release = self._seq_release_names(dst)
                    if dst in self._hidden_str_seqs:
                        # The compiler's iteration alias is an owning reference:
                        # rebinding the source list inside the loop must leave
                        # the sequence the loop is reading alive. A consumable
                        # construction temporary instead transfers: nothing
                        # owns the register past the store, so the retain
                        # would leave the construction reference orphaned -
                        # the dict_keys materialization feeding `for k in d`.
                        if a1 not in self._obj_consumable:
                            self._abi_decl("ps_seq_retain", "void", ["ptr"])
                            self.line(f"call void @ps_seq_retain(ptr {value})")
                        old_container = self.tmp_reg()
                        self.line(f"{old_container} = load ptr, ptr {self.reg[dst]}")
                        self._abi_decl(release, "void", ["ptr"])
                        self.line(f"call void @{release}(ptr {old_container})")
                    else:
                        # The store discriminates per value provenance, the
                        # same rule the hidden alias path applies: a
                        # consumable construction temporary transfers (the
                        # evaluator's reference moves into the slot), and
                        # everything else is a borrow the store must retain -
                        # member reads feeding loop targets, copies of other
                        # slots, iteration members. The rebind release then
                        # ends exactly the slot's own previous reference.
                        unowned = a1 not in self._obj_transfer_lineage and a1 not in self._obj_provenance
                        old_container = self.tmp_reg()
                        self.line(f"{old_container} = load ptr, ptr {self.reg[dst]}")
                        if unowned or i in self._obj_retain_override:
                            # The rebind store of an unchanged object is a
                            # semantic no-op: the slot already owns exactly
                            # that reference, so the retain takes the same
                            # identity guard the release carries. A loop
                            # re-executing the store op on an unchanged
                            # object otherwise leaks one reference per
                            # iteration - the consume-in-inner-loop shape.
                            self._abi_decl("ps_shell_retain_if_neq", "void", ["ptr", "ptr"])
                            self.line(f"call void @ps_shell_retain_if_neq(ptr {old_container}, ptr {value})")
                        self._abi_decl(rebind_release, "void", ["ptr", "ptr"])
                        self.line(f"call void @{rebind_release}(ptr {old_container}, ptr {value})")
                    self.line(f"store ptr {value}, ptr {self.reg[dst]}")
                    return
                self.line(f"store {_tag_llvm(self._slot_tag(dst))} {self.operand(fn, a1)}, ptr {self.reg[dst]}")
                return
            # A copy whose source is a name slot is a read: the lowerer
            # emits one copy per slot read, in source order, so the loads
            # land in the same order the direct walk produces. A str read
            # widens the `%ps.buf` cell back to `%ps.str` through
            # `ps_str_counts`, the direct path's `_widen_cell`.
            if a1 in self.slot_vid_set:
                if self._tag_of(dst) == MIR_S:
                    tset(self.reg, dst, self._widen_str_slot(a1))
                    return
                llvm = _tag_llvm(self._tag_of(dst))
                reg = self.tmp_reg()
                self.line(f"{reg} = load {llvm}, ptr {self.reg[a1]}")
                tset(self.reg, dst, reg)
                return
            tset(self.reg, dst, self.operand(fn, a1))
            return
        if op == MIR_NEWSEQ:
            needed = self.needed
            needed.add("seq")
            self.needed = needed
            reg = self.tmp_reg()
            # The kind operand is unconditional: the lowerer always emits
            # it, and the -1 sentinel doubles as const_ref(0) — a constant
            # of pool index 0 — so no sentinel test can tell them apart
            # (mir.py's none_ref invariant: a slot the op reads always
            # carries the constant).
            self._abi_decl("ps_seq_new_k", "ptr", ["i64", "i64", "i32"])
            elemsz = self.operand(fn, a1)
            count = self.operand(fn, a2)
            kind = self.operand(fn, a3)
            self.line(f"{reg} = call ptr @ps_seq_new_k(i64 {elemsz}, i64 {count}, i32 {kind})")
            tset(self.reg, dst, reg)
            return
        if op == MIR_SEQLEN:
            needed = self.needed
            needed.add("seq")
            self.needed = needed
            container = self.operand(fn, a1)
            reg = self.tmp_reg()
            self.line(f"{reg} = call i64 @ps_seq_len(ptr {container})")
            tset(self.reg, dst, reg)
            return
        if op == MIR_SEQGET:
            needed = self.needed
            needed.add("seq")
            self.needed = needed
            tag: int = a3
            if self._emit_seqget_scalar_fast(fn, dst, a1, a2, tag):
                return
            out_slot: str = self._mir_alloca(_mem_llvm(tag))
            container = self.operand(fn, a1)
            self.line(f"call void @ps_seq_get(ptr {container}, i64 {self.operand(fn, a2)}, ptr {out_slot})")
            if tag == MIR_S:
                # A str element lands in the cell as the 16-byte `%ps.buf`
                # prefix; the read widens it back the way `_widen_cell` does.
                tset(self.reg, dst, self._widen_str_cell(out_slot))
                return
            llvm: str = _tag_llvm(tag)
            reg = self.tmp_reg()
            self.line(f"{reg} = load {llvm}, ptr {out_slot}")
            tset(self.reg, dst, reg)
            return
        if op == MIR_SEQSET:
            needed = self.needed
            needed.add("seq")
            self.needed = needed
            value_tag: int = self._operand_tag(fn, a3)
            value = self.operand(fn, a3)
            if self._emit_seqset_scalar_fast(fn, a1, a2, value, value_tag):
                return
            slot: str = self._own_stash_cell_tag(value_tag, value)
            if value_tag == MIR_S:
                self._abi_decl("ps_seq_set_str", "void", ["ptr", "i64", "ptr"])
                container = self.operand(fn, a1)
                index = self.operand(fn, a2)
                self.line(f"call void @ps_seq_set_str(ptr {container}, i64 {index}, ptr {slot})")
                self._release_str_value(value)
            else:
                shell_member = value_tag == MIR_P and self._shell_elem_container(a1)
                if shell_member:
                    self._retain_obj_value(value)
                self.line(f"call void @ps_seq_set(ptr {self.operand(fn, a1)}, i64 {self.operand(fn, a2)}, ptr {slot})")
                if shell_member and a3 in self._obj_consumable:
                    self._release_obj_value(value)
            return
        if op == MIR_SEQPUSH:
            needed = self.needed
            needed.add("seq")
            self.needed = needed
            value_tag = self._operand_tag(fn, a2)
            value = self.operand(fn, a2)
            slot = self._own_stash_cell_tag(value_tag, value)
            shell_member = value_tag == MIR_P and self._shell_elem_container(a1)
            if shell_member:
                self._retain_obj_value(value)
            if not self._emit_seqpush_scalar_fast(fn, a1, value, slot, value_tag):
                self.line(f"call void @ps_seq_push(ptr {self.operand(fn, a1)}, ptr {slot})")
            if value_tag == MIR_S:
                self._release_str_value(value)
            if shell_member and a2 in self._obj_consumable:
                self._release_obj_value(value)
            return
        if op == MIR_MAP_PUT:
            needed = self.needed
            needed.add("map")
            self.needed = needed
            key_tag = self._operand_tag(fn, a2)
            key = self.operand(fn, a2)
            key_slot = self._stash_map_key_tag(fn, i, a2, key_tag, key, True)
            val_tag = self._operand_tag(fn, a3)
            val = self.operand(fn, a3)
            val_slot = self._own_stash_cell_tag(val_tag, val)
            shell_val = val_tag == MIR_P and self._shell_val_container(a1)
            if shell_val:
                self._retain_obj_value(val)
            if shell_val:
                # The object-valued owning put: the overwrite path ends
                # the container reference of the replaced shell - the
                # replacement-release half of the removal discipline.
                self._abi_decl("ps_map_put_owning_obj", "void", ["ptr", "ptr", "ptr"])
                mapval = f"ptr {key_slot}, ptr {val_slot}"
                self.line(f"call void @ps_map_put_owning_obj(ptr {self.operand(fn, a1)}, {mapval})")
            elif key_tag == MIR_S or val_tag == MIR_S:
                self._abi_decl("ps_map_put_owning", "void", ["ptr", "ptr", "ptr"])
                self.line(f"call void @ps_map_put_owning(ptr {self.operand(fn, a1)}, ptr {key_slot}, ptr {val_slot})")
            else:
                self.line(f"call void @ps_map_put(ptr {self.operand(fn, a1)}, ptr {key_slot}, ptr {val_slot})")
            if key_tag == MIR_S:
                self._release_str_value(key)
            if val_tag == MIR_S:
                self._release_str_value(val)
            if shell_val and a3 in self._obj_consumable:
                self._release_obj_value(val)
            return
        if op == MIR_MAP_GET:
            self._emit_map_get(fn, i, dst, a1, a2, a3)
            return
        if op == MIR_MAP_HAS:
            self._emit_map_has(fn, i, dst, a1, a2)
            return
        if op == MIR_MAP_LEN:
            needed = self.needed
            needed.add("map")
            self.needed = needed
            reg = self.tmp_reg()
            self.line(f"{reg} = call i64 @ps_map_len(ptr {self.operand(fn, a1)})")
            tset(self.reg, dst, reg)
            return
        if op == MIR_CALL:
            self._emit_call(fn, i, dst, a1, a2)
            if dst >= 0 and self._dead_counted_result(fn, i, dst):
                # A counted call result nobody reads: the uniform contract's
                # incref (or the constructor's own fresh reference) has no
                # other consumer, so the release must fire right at the drop
                # or the object leaks once per call - the expression-
                # statement discard shape (`tag_row(row, j)` as a statement).
                self._release_obj_value(self.operand(fn, dst))
            return
        if op == MIR_NEWOBJ:
            self._emit_newobj(fn, dst, a1)
            return
        if op == MIR_INITCALL:
            self._emit_initcall(fn, i, dst, a1)
            return
        if op == MIR_SETATTR:
            self._emit_setattr(fn, a1, a2, a3)
            return
        if op == MIR_GETATTR:
            self._emit_getattr(fn, dst, a1, a2)
            return
        if op == MIR_TRYPACK:
            self._emit_trypack(fn, dst)
            return
        if op == MIR_TRYCALL:
            self._emit_trycall(fn, dst, a1)
            return
        if op == MIR_FLOWLD:
            needed = self.needed
            needed.add("exc")
            self.needed = needed
            flow_reg = self._flow_reg
            if flow_reg is None:
                raise IRError("flow load outside a function with a flow slot")
            reg = self.tmp_reg()
            self.line(f"{reg} = load i32, ptr {flow_reg}")
            tset(self.reg, dst, reg)
            return
        if op == MIR_TRYICMP:
            needed = self.needed
            needed.add("exc")
            self.needed = needed
            reg = self.tmp_reg()
            self.line(f"{reg} = icmp eq i32 {self.operand(fn, a1)}, {self.operand(fn, a2)}")
            tset(self.reg, dst, reg)
            return
        if op == MIR_TRYNE:
            needed = self.needed
            needed.add("exc")
            self.needed = needed
            reg = self.tmp_reg()
            self.line(f"{reg} = icmp ne i32 {self.operand(fn, a1)}, 0")
            tset(self.reg, dst, reg)
            return
        if op == MIR_EXCCODE:
            needed = self.needed
            needed.add("exc")
            self.needed = needed
            reg = self.tmp_reg()
            self.line(f"{reg} = call i32 @ps_exc_code()")
            tset(self.reg, dst, reg)
            return
        if op == MIR_EXCISA:
            needed = self.needed
            needed.add("exc")
            self.needed = needed
            reg = self.tmp_reg()
            self.line(f"{reg} = call i32 @ps_exc_isa(i32 {self.operand(fn, a1)}, i32 {self.operand(fn, a2)})")
            tset(self.reg, dst, reg)
            return
        if op == MIR_RETLOD:
            needed = self.needed
            needed.add("exc")
            self.needed = needed
            ret_reg = self._ret_reg
            if ret_reg is None:
                raise IRError("return-slot load in a void function")
            tag = fn.arg2[i]
            reg = self.tmp_reg()
            self.line(f"{reg} = load {_tag_llvm(tag)}, ptr {ret_reg}")
            tset(self.reg, dst, reg)
            return
        if op == MIR_EXCCUR:
            needed = self.needed
            needed.add("exc")
            self.needed = needed
            reg = self.tmp_reg()
            self.line(f"{reg} = call ptr @ps_exc_current()")
            tset(self.reg, dst, reg)
            return
        if op == MIR_RERAISE:
            needed = self.needed
            needed.add("exc")
            self.needed = needed
            self.line("call void @ps_reraise() noreturn")
            self.line("unreachable")
            return
        if op == MIR_RAISEEXC:
            needed = self.needed
            needed.add("exc")
            self.needed = needed
            self.line(f"call void @ps_raise_exc(ptr {self.operand(fn, a1)}) noreturn")
            self.line("unreachable")
            return
        if op == MIR_UNREACH:
            self.line("unreachable")
            return
        if op in _HELPER_W:
            needed = self.needed
            needed.add(_HELPER_W[op])
            self.needed = needed
            # The checked helpers are unary (`ps.ineg`) or binary
            # (`ps.iadd`); the arity table says which, and the unused
            # operand slot of a unary op carries the `-1` sentinel that
            # must not render as an argument.
            args = [self.operand(fn, a1)]
            if op_arity(op) == 2:
                args.append(self.operand(fn, a2))
            rendered = ", ".join(f"i64 {arg}" for arg in args)
            reg = self.tmp_reg()
            self.line(f"{reg} = call i64 @ps.{_HELPER_W[op]}({rendered})")
            tset(self.reg, dst, reg)
            return
        if op == MIR_NOTB:
            value = self.operand(fn, a1)
            reg = self.tmp_reg()
            self.line(f"{reg} = xor i1 {value}, true")
            tset(self.reg, dst, reg)
            return
        if op == MIR_EXTWD:
            # `int_to_float`: the direct path's `sitofp i64 v to double`.
            value = self.operand(fn, a1)
            reg = self.tmp_reg()
            self.line(f"{reg} = sitofp i64 {value} to double")
            tset(self.reg, dst, reg)
            return
        if op in _LLVM_W:
            left = self.operand(fn, a1)
            right = self.operand(fn, a2)
            reg = self.tmp_reg()
            self.line(f"{reg} = {_LLVM_W[op]} i64 {left}, {right}")
            tset(self.reg, dst, reg)
            return
        if op in _LLVM_D:
            left = self.operand(fn, a1)
            reg = self.tmp_reg()
            if op == MIR_NEGD:
                # `fneg` is unary: the second operand slot carries the
                # unused-operand sentinel, not a value.
                self.line(f"{reg} = fneg double {left}")
            else:
                right = self.operand(fn, a2)
                self.line(f"{reg} = {_LLVM_D[op]} double {left}, {right}")
            tset(self.reg, dst, reg)
            return
        if op in _ICMP_W:
            left = self.operand(fn, a1)
            right = self.operand(fn, a2)
            reg = self.tmp_reg()
            lt = self._operand_tag(fn, a1)
            rt = self._operand_tag(fn, a2)
            if lt == MIR_P and rt == MIR_P:
                # Class identity equality is a pointer compare. Ordering and
                # structural class compares never enter this word-op slice.
                self.line(f"{reg} = icmp {_ICMP_W[op]} ptr {left}, {right}")
                tset(self.reg, dst, reg)
                return
            if lt == MIR_B or rt == MIR_B:
                # Bool operands are i1 in the lane: a bool-equality compare
                # needs the i1 width (the groupby key comparison), and a
                # mixed bool/int compare first widens the bool exactly like
                # CPython's bool-as-int arithmetic does.
                if lt == MIR_B and rt == MIR_B:
                    self.line(f"{reg} = icmp {_ICMP_W[op]} i1 {left}, {right}")
                    tset(self.reg, dst, reg)
                    return
                if lt == MIR_B:
                    zreg = self.tmp_reg()
                    self.line(f"{zreg} = zext i1 {left} to i64")
                    left = zreg
                if rt == MIR_B:
                    zreg = self.tmp_reg()
                    self.line(f"{zreg} = zext i1 {right} to i64")
                    right = zreg
            self.line(f"{reg} = icmp {_ICMP_W[op]} i64 {left}, {right}")
            tset(self.reg, dst, reg)
            return
        if op in _FCMP_D:
            left = self.operand(fn, a1)
            right = self.operand(fn, a2)
            reg = self.tmp_reg()
            self.line(f"{reg} = fcmp {_FCMP_D[op]} double {left}, {right}")
            tset(self.reg, dst, reg)
            return
        raise IRError(f"the MIR leaf slice cannot emit op {op}")

    def _emit_trypack(self, fn: MirFunction, dst: int) -> None:
        """`MIR_TRYPACK`: the `[N x ptr]` env array the outline binds.

        The slot names ride the helpers entry (`trypack n1 n2 ...`), in
        the sorted order the direct path's `_used_names` walk produced;
        the return slot trails them for a non-void function, the
        `_env_pointers` shape. An empty pointer list packs `null` with no
        lines, the direct `_pack_ptrs` early return.
        """
        needed = self.needed
        needed.add("exc")
        self.needed = needed
        entry = fn.helpers.get(self._instr_index(fn, dst))
        names: list[str] = []
        if entry is not None:
            for token in entry.strip().split(" ")[1:]:
                if token == ";w":
                    break
                names.append(token)
        ptrs: list[str] = []
        for name in names:
            slot_vid = self.slot_vid.get(name)
            if slot_vid is None:
                raise IRError(f"try env names a slot the function does not have: {name}")
            ptrs.append(self.reg[slot_vid])
        ir_fn = self._ir_fn(fn.name)
        ret_type: Dict[str, Any] = tacc(ir_fn, "returnType")
        ret_kind: str = tacc(ret_type, "kind")
        if ret_kind != "none":
            ret_reg = self._ret_reg
            if ret_reg is None:
                raise IRError("try env of a non-void function has no return slot")
            ptrs.append(ret_reg)
        if not ptrs:
            tset(self.reg, dst, "null")
            return
        env = self._mir_alloca(f"[{len(ptrs)} x ptr]")
        for index in range(len(ptrs)):
            ptr = ptrs[index]
            if index == 0:
                dest = env
            else:
                dest = self.tmp_reg()
                self.line(f"{dest} = getelementptr ptr, ptr {env}, i64 {index}")
            self.line(f"store ptr {ptr}, ptr {dest}")
        tset(self.reg, dst, env)

    def _emit_trycall(self, fn: MirFunction, dst: int, env: int) -> None:
        """`MIR_TRYCALL`: `ps_try_call(outline, env, flow_ptr)`; the
        outline symbol rides the helpers entry (`trycall ps.try.N`)."""
        needed = self.needed
        needed.add("exc")
        self.needed = needed
        flow_reg = self._flow_reg
        if flow_reg is None:
            raise IRError("try call outside a function with a flow slot")
        index = self._instr_index(fn, dst)
        entry = fn.helpers.get(index)
        outline = "?"
        if entry is not None:
            outline = entry.split(" ")[1]
        reg = self.tmp_reg()
        self.line(f"{reg} = call i32 @ps_try_call(ptr @{outline}, ptr {self.operand(fn, env)}, ptr {flow_reg})")
        tset(self.reg, dst, reg)

    def _instr_index(self, fn: MirFunction, dst: int) -> int:
        """The instruction index defining `dst` (the helpers key)."""
        index = self._dst_index.get(dst)
        if index is None:
            raise IRError(f"no definition of v{dst}")
        return index

    def _shell_elem_container(self, vid: int) -> bool:
        # Whether the container vid's static type is a list whose elements
        # are rc-first objects (list/dict/set shells, and tuple classes
        # since slice (d) of the step-3 layout program - their records are
        # rc-first since slice (a) and the items rows are born counted).
        # Only slot types are available in the MIR - a temporary container
        # carries no type and falls back to the leak-safe uncounted
        # default.
        typ = self.slot_type.get(vid)
        if typ is None or tacc(typ, "kind") != "list":
            return False
        elem = tacc(typ, "elem")
        if elem is None:
            return False
        ekind = tacc(elem, "kind")
        if ekind in ("list", "dict", "set"):
            return True
        if ekind == "class":
            name = tacc(elem, "name")
            return isinstance(name, str) and name.startswith("tuple_")
        return False

    def _shell_val_container(self, vid: int) -> bool:
        # The dict twin: values that are rc-first shells.
        typ = self.slot_type.get(vid)
        if typ is None or tacc(typ, "kind") != "dict":
            return False
        val = tacc(typ, "value")
        if val is None:
            return False
        return tacc(val, "kind") in ("list", "dict", "set")

    def _ret_counted_owner(self, vid: int) -> bool:
        # Whether the returned value's copy/store chain reaches a counted
        # teardown owner. The walk mirrors the escape analysis's `classes`
        # exactly - the singlemap copy edges plus the reverse slot-store
        # edges - because the incref must exist precisely where the
        # scope-exit release will fire: a miss frees the caller's result,
        # an extra is a leak in the safe direction.
        copy_src: Dict[int, int] = getattr(self, "_esc_copy_src", {})
        slot_sources: Dict[int, set[int]] = getattr(self, "_esc_slot_sources", {})
        seen: set[int] = set()
        stack = [vid]
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            if cur in self._counted_str_seqs:
                return True
            src = copy_src.get(cur)
            if src is not None:
                stack.append(src)
            stack.extend(slot_sources.get(cur, set()))
        return False

    def _retain_obj_value(self, value: str) -> None:
        # The owning-store incref of the object slice: emitted only where
        # the container's static element type is a shell kind, so the value
        # is provably rc-first - never a tuple-key record.
        self._abi_decl("ps_obj_retain", "void", ["ptr"])
        self.line(f"call void @ps_obj_retain(ptr {value})")

    def _release_obj_value(self, value: str) -> None:
        self._abi_decl("ps_obj_release", "void", ["ptr"])
        self.line(f"call void @ps_obj_release(ptr {value})")

    def _retain_str_value(self, value: str) -> None:
        ptr = self.tmp_reg()
        self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
        self._abi_decl("ps_rt_str_retain", "void", ["ptr"])
        self.line(f"call void @ps_rt_str_retain(ptr {ptr})")

    def _release_str_value(self, value: str) -> None:
        ptr = self.tmp_reg()
        self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
        self._abi_decl("ps_rt_str_release", "void", ["ptr"])
        self.line(f"call void @ps_rt_str_release(ptr {ptr})")

    def _dead_counted_result(self, fn: MirFunction, i: int, dst: int) -> bool:
        """Whether a `MIR_CALL` result is counted at construction and dead
        on arrival: nobody reads the value anywhere in the function, so
        the reference the callee handed over (or the runtime constructor
        produced) is the only one, and dropping it without a release is
        the discarded-result leak. The release must fire right at the
        drop point: the frame's scope-exit teardown never sees the
        temporary because it is bound to no slot.
        """
        if dst in self.slot_vid_set:
            return False
        callee = fn.callees.get(fn.arg1[i], "")
        counted = callee in (
            "rt:ps_map_new",
            "rt:ps_map_new_k",
            "rt:ps_ba_zero",
            "rt:ps_ba_from_ints",
            "rt:ps_ba_copy_ba",
            "rt:ps_seq_pop_obj",
            "str.split",
            "str.rsplit",
            "str.splitlines",
        )
        if not counted and not fn.helpers.get(i) and self._callee_shell_return(callee):
            counted = True
        if not counted:
            return False
        used = self._used_vids_cache.get(fn.name)
        if used is None:
            used = self._collect_used_vids(fn)
            self._used_vids_cache[fn.name] = used
        return dst not in used

    def _collect_used_vids(self, fn: MirFunction) -> set[int]:
        """Every value id the function reads, precisely per op encoding.

        The operand slots are not universally value references: `MIR_BR`
        packs the false-target block id in `arg2`, `MIR_JMP` the target in
        `arg1`, `MIR_CALL` the result type tag in `arg2`, `MIR_COPY` the
        type tag in `arg2`, `MIR_RET` the void tag in `arg2` and
        `MIR_SEQGET` the result tag in `arg3`. A blanket scan reads those
        small ints as phantom uses of the low value ids they collide
        with, hiding genuinely dead results; a scan that skips real uses
        would release live values. Branch block arguments
        (`br_args_true`/`br_args_false`) are genuine value reads living
        outside the operand slots, so they are folded in.
        """
        used: set[int] = set()
        for j in range(len(fn.ops)):
            op = fn.ops[j]
            a1 = fn.arg1[j]
            a2 = fn.arg2[j]
            a3 = fn.arg3[j] if j < len(fn.arg3) else -1
            if a1 >= 0 and op != MIR_JMP:
                used.add(a1)
            if a2 >= 0 and op != MIR_BR and op != MIR_CALL and op != MIR_COPY and op != MIR_RET:
                used.add(a2)
            if a3 >= 0 and op != MIR_SEQGET:
                used.add(a3)
            for arg in fn.call_args.get(j, []):
                if arg >= 0:
                    used.add(arg)
        for block in fn.blocks:
            for arg in list(block.br_args_true) + list(block.br_args_false):
                if arg >= 0:
                    used.add(arg)
        return used

    def _transient_release_map(self, fn: MirFunction) -> Dict[int, list[int]]:
        """op-index -> construction vids to release after that op.

        A construction temporary consumed only by reads - `sorted(xs)[0]`,
        `xs[:][0]` - is never copied into an owning slot, so neither the
        store transfer nor the scope-exit teardown ever balances its
        construction reference: it leaks once per evaluation. The release
        is sound when the whole derivation closure provably dies inside
        the one block that constructed the temp: the container itself may
        only feed the read ops (a copy, a call argument or a mutation of
        the container is an ownership event the existing discipline
        owns), the borrowed elements may copy into slots freely (the slot
        store retains them, so they outlive the container correctly), and
        every use of every derived temporary must sit in the same block so
        the last-use point is exact. Anything else keeps the conservative
        leak rather than risk a use-after-free.
        """
        counted_calls = (
            "rt:ps_union_new_bool",
            "rt:ps_union_new_int",
            "rt:ps_union_new_float",
            "rt:ps_union_new_str",
            "rt:ps_union_new_bytes",
            "rt:ps_union_new_ptr",
            "rt:ps_union_ptr",
            "rt:ps_map_new",
            "rt:ps_map_new_k",
            "rt:ps_seq_pop_obj",
            "rt:ps_dict_keys",
            "rt:ps_dict_values",
            "rt:ps_seq_slice",
            "rt:ps_copy_map",
            "rt:ps_iter_new",
            "rt:ps_sorted_i64",
            "rt:ps_sorted_f64",
            "rt:ps_sorted_buf",
            "str.split",
            "str.rsplit",
            "str.splitlines",
        )

        compare_ops = (
            MIR_CLTW,
            MIR_CLEW,
            MIR_CGTW,
            MIR_CGEW,
            MIR_CEQW,
            MIR_CNEW,
            MIR_CLTD,
            MIR_CLED,
            MIR_CGTD,
            MIR_CGED,
            MIR_CEQD,
            MIR_CNED,
        )

        def is_read_op(op: int) -> bool:
            return (
                op == MIR_SEQGET
                or op == MIR_SEQLEN
                or op == MIR_MAP_GET
                or op == MIR_MAP_LEN
                or op == MIR_MAP_HAS
                or op == MIR_GETATTR
                or op in compare_ops
            )

        mutation_ops = (MIR_SEQSET, MIR_SEQPUSH, MIR_MAP_PUT)
        release_at: Dict[int, list[int]] = {}
        n = len(fn.ops)

        def operands_of(j: int) -> list[int]:
            op_j = fn.ops[j]
            out: list[int] = []
            if fn.arg1[j] >= 0 and op_j != MIR_JMP:
                out.append(fn.arg1[j])
            skip_a2 = op_j == MIR_BR or op_j == MIR_CALL or op_j == MIR_COPY or op_j == MIR_RET
            if fn.arg2[j] >= 0 and not skip_a2:
                out.append(fn.arg2[j])
            a3j = fn.arg3[j] if j < len(fn.arg3) else -1
            if a3j >= 0 and op_j not in (MIR_SEQGET, MIR_MAP_GET, MIR_GETATTR):
                out.append(a3j)
            out.extend(a for a in fn.call_args.get(j, []) if a >= 0)
            return out

        for d in range(n):
            vid = fn.dsts[d]
            if vid < 0 or vid in self.slot_vid_set:
                continue
            is_cons = fn.ops[d] == MIR_NEWSEQ
            if fn.ops[d] == MIR_GETATTR:
                # The object-field read owns exactly one reference (the
                # emission's retain) and the result is a temporary - the
                # same ownership shape a construction carries, so the
                # borrow-death release applies with the same soundness
                # rules: len(rec.tags) and kin end the reference at the
                # last borrow use instead of leaking it per round.
                try:
                    cls_name, field_name = self._class_field_key(fn, fn.arg2[d])
                    field, _findex = self._mir_field(cls_name, field_name)
                    if tacc(_field_type(field), "kind") in ("list", "dict", "class", "union"):
                        is_cons = True
                except IRError:
                    pass
            if fn.ops[d] == MIR_CALL:
                callee = fn.callees.get(fn.arg1[d], "")
                if callee in counted_calls or (not fn.helpers.get(d) and self._callee_shell_return(callee)):
                    is_cons = True
            if not is_cons:
                continue
            if d >= len(self._instr_block):
                continue
            block = self._instr_block[d]
            # The derivation closure of temporaries: slot copies end the
            # chain because the slot owns (and retains) what it stores.
            closure = {vid}
            grew = True
            field_read = fn.ops[d] == MIR_GETATTR
            while grew:
                grew = False
                for j in range(d + 1, n):
                    dst_j = fn.dsts[j]
                    if dst_j < 0 or dst_j in closure or dst_j in self.slot_vid_set:
                        continue
                    # An object-field read owns exactly one reference.
                    # Values derived from it carry references of their own
                    # (a nested field read retains again), so only copies
                    # extend that reference's closure; following every
                    # derivation would stretch the release into successor
                    # blocks through scalar tag tests and lose it.
                    if field_read and fn.ops[j] != MIR_COPY:
                        continue
                    if any(o in closure for o in operands_of(j)):
                        closure.add(dst_j)
                        grew = True
            ok = True
            last_use = -1
            for j in range(d + 1, n):
                uses = [o for o in operands_of(j) if o in closure]
                if not uses:
                    continue
                op_j = fn.ops[j]
                if vid in uses:
                    # The container itself only feeds the read ops and the
                    # mutation container positions, and only in its first
                    # operand position. The mutation ops borrow the
                    # container exactly like the reads: seqpush/seqset/
                    # map_put never keep the container past the op, so the
                    # owned reference the object-field read took still dies
                    # at the last use - the rec.tags.append shape. The
                    # value position is not exempted: pushing the container
                    # into itself is an ownership event, caught by the
                    # first-operand test.
                    if op_j == MIR_INITCALL:
                        # The constructor's init call is a user method, and
                        # the direct lane it emits in does NOT retain at
                        # field stores: the bare write means a stashed
                        # argument stays owned by the instance (the layout
                        # teardown releases it), so releasing the caller's
                        # construction reference at the call would
                        # double-free. Only positions the direct-lane
                        # borrow proof certifies die at the call.
                        callee = fn.callees.get(fn.arg1[j], "")
                        call0 = fn.call_args.get(j, [])
                        proven = getattr(self, "_param_borrows", {}).get(callee, set())
                        positions = [k for k, v in enumerate(call0) if v == vid]
                        if vid not in call0 or not positions or not all(k in proven for k in positions):
                            ok = False
                            break
                    elif op_j == MIR_CALL:
                        # Only user-function and user-method borrow-proven
                        # positions qualify. rt: runtime calls do NOT: a
                        # construction root feeding any runtime call already
                        # dies exactly once through the transfer-once
                        # machinery, so a transient release here double-fires
                        # (the keys sequence feeding ps_iter_new was released
                        # twice and the iterator walked freed memory).
                        callee = fn.callees.get(fn.arg1[j], "")
                        call0 = fn.call_args.get(j, [])
                        borrow_vids: set[int] = set()
                        if (
                            vid not in borrow_vids
                            and vid in call0
                            and not callee.startswith("rt:")
                            and fn.helpers.get(j) is None
                            and self._ir_fn_or_none(callee) is not None
                        ):
                            # A user-function or user-method call argument
                            # dies at the call only where the callee's
                            # parameter positions are proven borrows: the
                            # direct lane never retains at field stores,
                            # so a stashed argument is owned by the stashing
                            # object (whose teardown releases it) and
                            # releasing the construction reference here
                            # would double-free. Proven-borrow positions
                            # never move the object anywhere - reads,
                            # comparisons, iteration - so the construction
                            # reference dies exactly once, at the call.
                            proven = getattr(self, "_param_borrows", {}).get(callee, set())
                            positions = [k for k, v in enumerate(call0) if v == vid]
                            if positions and all(k in proven for k in positions):
                                borrow_vids = borrow_vids | {vid}
                        if vid not in borrow_vids:
                            ok = False
                            break
                    elif op_j in compare_ops:
                        # Both compare positions are pure reads: identity
                        # equality never keeps either object past the icmp.
                        pass
                    elif not (is_read_op(op_j) or op_j in mutation_ops) or fn.arg1[j] != vid:
                        ok = False
                        break
                derived_uses = [u for u in uses if u != vid]
                if derived_uses and op_j in mutation_ops:
                    ok = False
                    break
                if j >= len(self._instr_block) or self._instr_block[j] != block:
                    ok = False
                    break
                if op_j == MIR_RET:
                    # A returned closure value escapes the function: the
                    # caller contract owns it, never this release.
                    ok = False
                    break
                if op_j in (MIR_BR, MIR_JMP):
                    # The branch condition is fully evaluated before the
                    # jump and block-argument escapes are already
                    # disqualified, so the terminator is no hazard - but
                    # no instruction may follow it, so it cannot be the
                    # release point either.
                    continue
                last_use = max(last_use, j)
            if not ok or last_use < 0:
                continue
            for blk in fn.blocks:
                if any(a in closure for a in list(blk.br_args_true) + list(blk.br_args_false)):
                    ok = False
                    break
            if not ok:
                continue
            release_at.setdefault(last_use, []).append(vid)
        return release_at

    def _emit_call(self, fn: MirFunction, i: int, dst: int, callee_vid: int, tag: int) -> None:
        """A `MIR_CALL`: the callee's symbol, the args, the result type.

        The callee value id resolves through the function's callee table
        (name -> symbol via `_fn_symbol`, the direct emitter's spelling);
        the arguments ride `call_args` and each renders with its own LLVM
        type from the IR, byte-for-byte the direct `call_function`'s
        argument text. A void call renders bare and returns nothing; a
        value call takes a fresh temp.
        """
        name: str = fn.callees[callee_vid]
        marker: str | None = fn.helpers.get(i)
        if marker == "print":
            # The builtin `print` marks its call out of band: a user
            # function named `print` shares the callee-table name, so the
            # name alone cannot tell the two apart.
            self._emit_print(fn, i, fn.call_args[i])
            return
        if name.startswith("rt:"):
            # A runtime-ABI call: the `rt:` prefix marks a `ps_*` symbol
            # the lowerer admitted, not a module function name.
            self._emit_rt_call(fn, i, dst, name[3:], tag)
            return
        if marker is not None and marker.startswith("builtin:"):
            self._emit_builtin_call(fn, i, dst, fn.call_args[i], marker[len("builtin:") :])
            return
        if marker is not None and marker.startswith("abi "):
            self._emit_abi_call(fn, i, dst, tag, fn.call_args[i], marker[len("abi ") :])
            return
        if marker == "strget":
            self._emit_strget(fn, dst, fn.call_args[i])
            return
        if marker is not None and marker.startswith("method:"):
            self._emit_method_call(fn, i, dst, fn.call_args[i], marker[len("method:") :])
            return
        if marker is not None and marker.startswith("format:"):
            self._emit_format_call(fn, i, dst, fn.call_args[i], int(marker[len("format:") :]))
            return
        ir_fn: Dict[str, Any] = self._ir_fn(name)
        ret_type: Dict[str, Any] = tacc(ir_fn, "returnType")
        ret: str = _llvm_type(ret_type)
        ir_params: list[Dict[str, Any]] = tacc(ir_fn, "params")
        args_i: list[int] = fn.call_args[i]
        values: list[str] = []
        for position in range(len(args_i)):
            values.append(self.operand(fn, args_i[position]))
        counted: list[str] = []
        for position in range(len(args_i)):
            param: Dict[str, Any] = tacc(ir_params, position)
            p_type: Dict[str, Any] = tacc(param, "type")
            if tacc(p_type, "kind") in ("str", "bytes"):
                counted.append(values[position])
                self._retain_str_value(values[position])
        parts: list[str] = []
        for position in range(len(args_i)):
            param = tacc(ir_params, position)
            p_type = tacc(param, "type")
            parts.append(f"{_llvm_type(p_type)} {values[position]}")
        symbol: str = _fn_symbol(name)
        rendered: str = ", ".join(parts)
        reg = ""
        if ret == "void":
            self.line(f"call void @{symbol}({rendered})")
        else:
            reg = self.tmp_reg()
            self.line(f"{reg} = call {ret} @{symbol}({rendered})")
        for value in counted:
            self._release_str_value(value)
        if ret == "void":
            return
        tset(self.reg, dst, reg)

    def _emit_print(self, fn: MirFunction, i: int, args_i: list[int]) -> None:
        """The `print` builtin's emission: the direct `_print_one` walk.

        The slice admits scalar and str arguments (the slice test
        refuses every other kind before this runs), so the value
        spellings are the arms of `_print_one`: an int is one `printf`
        with the `%lld` format global, a bool selects between the
        `True`/`False` globals and prints through `%s`, a float renders
        `ps_f64_str` and the `%.*s` pair, a str extracts its length and
        data pointer for the same `%.*s` pair. The separator and the
        terminator match the defaults (space, newline); the slice test
        refuses `sep=`/`end=`.

        The argument kinds come from the MIR tags, not from the IR: a
        `MIR_W` is an int, a `MIR_B` a bool, a `MIR_D` a float and a
        `MIR_S` a str, the same tags the leaf slice admits.
        `self.needed`,
        `self.globals` and `self.abi_decls` are the same stores the
        direct emitter reads, so the declarations land identically.
        """
        needed: set[str] = self.needed
        needed.add("printf")
        self.needed = needed
        for position in range(len(args_i)):
            if position:
                self._print_fmt("space", b" ")
            value: str = self.operand(fn, args_i[position])
            tag: int = self._operand_tag(fn, args_i[position])
            if tag == MIR_B:
                picked = self.tmp_reg()
                self.line(
                    f"{picked} = select i1 {value}, ptr {self.format_global('boolT', b'True')}, "
                    f"ptr {self.format_global('boolF', b'False')}"
                )
                self._print_fmt("s", b"%s", [f"ptr {picked}"])
            elif tag == MIR_D:
                out = self._buf_out("ps_f64_str", [f"double {value}"])
                length, ptr = self._buf_parts(out)
                self._abi_decl("ps_f64_str", "void", ["double", "ptr"])
                self._print_fmt("str", b"%.*s", [f"i64 {length}", f"ptr {ptr}"])
                self._release_str_value(out)
            elif tag == MIR_S:
                length, ptr = self._buf_parts(value)
                self._print_fmt("str", b"%.*s", [f"i64 {length}", f"ptr {ptr}"])
            else:
                self._print_fmt("int", b"%lld", [f"i64 {value}"])
            if tag == MIR_S:
                # `print` borrows the argument; the reference the argument
                # evaluation owned ends once its text is written.
                self._release_str_value(value)
        self._print_fmt("nl", b"\n")

    def _operand_tag(self, fn: MirFunction, operand: int) -> int:
        """The value tag of an operand: a constant reads the pool; a value
        reads the tag of the instruction that defined it."""
        if is_const_ref(operand):
            const = fn.consts[const_index(operand)]
            return const.typ
        return self._def_tag(operand)

    def _emit_builtin_call(self, fn: MirFunction, i: int, dst: int, args_i: list[int], name: str) -> None:
        """An admitted builtin call's emission: the direct `emit_builtin` arms.

        `len` of a str is the code-point count (field 2); `str` renders an
        int through `ps_i64_str`, a float through `ps_f64_str` and a bool
        through the `True`/`False` select aggregate; `int` of a str reads
        `ps_int_from_bytes` off the buffer parts and `int` of a float
        calls `ps_float_to_int`. Each spelling matches the direct
        emitter's line order.
        """
        value: str = self.operand(fn, args_i[0])
        vtag: int = self._operand_tag(fn, args_i[0])
        if name == "len":
            reg = self.tmp_reg()
            self.line(f"{reg} = extractvalue %ps.str {value}, 2")
            if vtag == MIR_S:
                self._release_str_value(value)
            tset(self.reg, dst, reg)
            return
        if name == "str":
            if vtag == MIR_S:
                tset(self.reg, dst, value)
                return
            if vtag == MIR_B:
                t_len = self.tmp_reg()
                t_ptr = self.tmp_reg()
                self.line(f"{t_len} = select i1 {value}, i64 4, i64 5")
                self.line(
                    f"{t_ptr} = select i1 {value}, ptr {self.immortal_global('boolT', b'True')}, "
                    f"ptr {self.immortal_global('boolF', b'False')}"
                )
                agg = self.tmp_reg()
                p1 = self.tmp_reg()
                p2 = self.tmp_reg()
                ret = self.tmp_reg()
                self.line(f"{agg} = insertvalue %ps.str poison, i64 {t_len}, 0")
                self.line(f"{p1} = insertvalue %ps.str {agg}, ptr {t_ptr}, 1")
                self.line(f"{p2} = insertvalue %ps.str {p1}, i64 {t_len}, 2")
                self.line(f"{ret} = insertvalue %ps.str {p2}, i32 1, 3")
                tset(self.reg, dst, ret)
                return
            symbol = "ps_i64_str" if vtag == MIR_W else "ps_f64_str"
            piece = "i64" if vtag == MIR_W else "double"
            self._abi_decl(symbol, "void", [piece, "ptr"])
            tset(self.reg, dst, self._buf_out(symbol, [f"{piece} {value}"]))
            return
        # name == "int"
        if vtag == MIR_B:
            reg = self.tmp_reg()
            self.line(f"{reg} = zext i1 {value} to i64")
            tset(self.reg, dst, reg)
            return
        if vtag == MIR_S:
            self._abi_decl("ps_int_from_bytes", "i64", ["i64", "ptr"])
            length, ptr = self._buf_parts(value)
            reg = self.tmp_reg()
            self.line(f"{reg} = call i64 @ps_int_from_bytes(i64 {length}, ptr {ptr})")
            self._release_str_value(value)
            tset(self.reg, dst, reg)
            return
        needed: set[str] = self.needed
        needed.add("math")
        self.needed = needed
        reg = self.tmp_reg()
        self.line(f"{reg} = call i64 @ps_float_to_int(double {value})")
        tset(self.reg, dst, reg)

    def _emit_abi_call(self, fn: MirFunction, i: int, dst: int, tag: int, args_i: list[int], symbol: str) -> None:
        """A `builtins` module call's emission: the direct `_emit_abi` walk.

        Each argument renders its C pieces off the MIR tag (a str splits
        into length and data pointer through `_buf_parts`, the scalars
        spell directly); the return kind rides the call's result tag — a
        str return goes through `_buf_out`'s buffer shape, a scalar
        return through a plain `call`.
        """
        rendered: list[str] = []
        types: list[str] = []
        for arg_i in args_i:
            value = self.operand(fn, arg_i)
            vtag = self._operand_tag(fn, arg_i)
            if vtag == MIR_S:
                length, ptr = self._buf_parts(value)
                rendered.append(f"i64 {length}")
                rendered.append(f"ptr {ptr}")
                types.append("i64")
                types.append("ptr")
            elif vtag == MIR_D:
                rendered.append(f"double {value}")
                types.append("double")
            elif vtag == MIR_P:
                # A heap pointer (the container repr calls' list/dict
                # argument): the direct `_c_pieces` spells `ptr`.
                rendered.append(f"ptr {value}")
                types.append("ptr")
            else:
                rendered.append(f"i64 {value}")
                types.append("i64")
        if tag == MIR_S:
            abi_params: list[str] = list(types)
            abi_params.append("ptr")
            self._abi_decl(symbol, "void", abi_params)
            tset(self.reg, dst, self._buf_out(symbol, rendered))
        else:
            ret = "i64" if tag == MIR_W else "double"
            self._abi_decl(symbol, ret, types)
            reg = self.tmp_reg()
            self.line(f"{reg} = call {ret} @{symbol}({', '.join(rendered)})")
            tset(self.reg, dst, reg)
        for arg_i in args_i:
            if self._operand_tag(fn, arg_i) == MIR_S:
                self._release_str_value(self.operand(fn, arg_i))

    def _emit_seqget_scalar_fast(self, fn: MirFunction, dst: int, a1: int, a2: int, tag: int) -> bool:
        """An inline scalar list read in the MIR lane.

        The sequence object layout is fixed (rc, len, elem size, data). A
        numeric inner loop otherwise pays one opaque `ps_seq_get` call for
        every element. This lane keeps the same index normalization and
        IndexError message, then loads the scalar cell in line.
        """
        if tag not in (MIR_W, MIR_D, MIR_B):
            return False
        seq = self.operand(fn, a1)
        index = self.operand(fn, a2)
        llvm = _tag_llvm(tag)
        len_ptr = self.tmp_reg()
        self.line(f"{len_ptr} = getelementptr i8, ptr {seq}, i64 8")
        length = self.tmp_reg()
        self.line(f"{length} = load i64, ptr {len_ptr}")
        negative = self.tmp_reg()
        self.line(f"{negative} = icmp slt i64 {index}, 0")
        adjustment = self.tmp_reg()
        self.line(f"{adjustment} = select i1 {negative}, i64 {length}, i64 0")
        normalized = self.tmp_reg()
        self.line(f"{normalized} = add i64 {index}, {adjustment}")
        inbounds = self.tmp_reg()
        self.line(f"{inbounds} = icmp ult i64 {normalized}, {length}")
        self._seqget_lid += 1
        bad = f"Lps.seqget{self._seqget_lid}.bad"
        good = f"Lps.seqget{self._seqget_lid}.ok"
        self.line(f"br i1 {inbounds}, label %{good}, label %{bad}")
        self._in_entry = 0
        self.out.append(f"{bad}:")
        self.line("call void @ps_seq_index_error() noreturn")
        self.line("unreachable")
        self.out.append(f"{good}:")
        data_slot = self.tmp_reg()
        self.line(f"{data_slot} = getelementptr i8, ptr {seq}, i64 24")
        data = self.tmp_reg()
        self.line(f"{data} = load ptr, ptr {data_slot}")
        cell = self.tmp_reg()
        self.line(f"{cell} = getelementptr {llvm}, ptr {data}, i64 {normalized}")
        value = self.tmp_reg()
        self.line(f"{value} = load {llvm}, ptr {cell}")
        tset(self.reg, dst, value)
        return True

    def _emit_seqset_scalar_fast(self, fn: MirFunction, a1: int, a2: int, value: str, tag: int) -> bool:
        """An inline scalar list write in the MIR lane.

        The store is direct only for flat scalar cells. A write also drops
        the #382 membership index when one exists; testing the cached slot
        in line keeps that invalidation call out of ordinary numeric lists.
        """
        if tag not in (MIR_W, MIR_D, MIR_B):
            return False
        # Unlike a scalar read, a scalar write must know the container's
        # static element type: `MIR_SEQSET` does not carry it, and an Any or
        # object cell is wider than the scalar SSA value. Only slot types are
        # available in the MIR; a temporary container falls back to the
        # runtime cell copy, exactly like the shell-ownership proof above.
        typ = self.slot_type.get(a1)
        if typ is None or tacc(typ, "kind") != "list":
            return False
        elem = tacc(typ, "elem")
        if elem is None:
            return False
        expected = {"int": MIR_W, "float": MIR_D, "bool": MIR_B}.get(tacc(elem, "kind"))
        if expected is None or tag != expected:
            return False
        seq = self.operand(fn, a1)
        index = self.operand(fn, a2)
        llvm = _tag_llvm(tag)
        len_ptr = self.tmp_reg()
        self.line(f"{len_ptr} = getelementptr i8, ptr {seq}, i64 8")
        length = self.tmp_reg()
        self.line(f"{length} = load i64, ptr {len_ptr}")
        negative = self.tmp_reg()
        self.line(f"{negative} = icmp slt i64 {index}, 0")
        adjustment = self.tmp_reg()
        self.line(f"{adjustment} = select i1 {negative}, i64 {length}, i64 0")
        normalized = self.tmp_reg()
        self.line(f"{normalized} = add i64 {index}, {adjustment}")
        inbounds = self.tmp_reg()
        self.line(f"{inbounds} = icmp ult i64 {normalized}, {length}")
        self._seqset_lid += 1
        bad = f"Lps.seqset{self._seqset_lid}.bad"
        good = f"Lps.seqset{self._seqset_lid}.ok"
        invalidate = f"Lps.seqset{self._seqset_lid}.invalidate"
        done = f"Lps.seqset{self._seqset_lid}.done"
        self.line(f"br i1 {inbounds}, label %{good}, label %{bad}")
        self._in_entry = 0
        self.out.append(f"{bad}:")
        self.line("call void @ps_seq_index_error() noreturn")
        self.line("unreachable")
        self.out.append(f"{good}:")
        data_slot = self.tmp_reg()
        self.line(f"{data_slot} = getelementptr i8, ptr {seq}, i64 24")
        data = self.tmp_reg()
        self.line(f"{data} = load ptr, ptr {data_slot}")
        cell = self.tmp_reg()
        self.line(f"{cell} = getelementptr {llvm}, ptr {data}, i64 {normalized}")
        self.line(f"store {llvm} {value}, ptr {cell}")
        idx_slot = self.tmp_reg()
        self.line(f"{idx_slot} = getelementptr i8, ptr {seq}, i64 40")
        idx = self.tmp_reg()
        self.line(f"{idx} = load ptr, ptr {idx_slot}")
        has_idx = self.tmp_reg()
        self.line(f"{has_idx} = icmp ne ptr {idx}, null")
        self.line(f"br i1 {has_idx}, label %{invalidate}, label %{done}")
        self.out.append(f"{invalidate}:")
        self._abi_decl("ps_seq_index_invalidate", "void", ["ptr"])
        self.line(f"call void @ps_seq_index_invalidate(ptr {seq})")
        self.line(f"br label %{done}")
        self.out.append(f"{done}:")
        return True

    def _emit_seqpush_scalar_fast(self, fn: MirFunction, a1: int, value: str, slot: str, tag: int) -> bool:
        """An inline scalar list append in the MIR lane.

        Only the no-growth, no-membership-index case is inlined. Growth and
        indexed sequences keep the runtime call, whose overflow, reserve and
        incremental index behavior stays untouched.
        """
        if tag not in (MIR_W, MIR_D, MIR_B):
            return False
        typ = self.slot_type.get(a1)
        if typ is None or tacc(typ, "kind") != "list":
            return False
        elem = tacc(typ, "elem") if thas(typ, "elem") else None
        if elem is None or not thas(elem, "kind"):
            return False
        expected = {"int": MIR_W, "float": MIR_D, "bool": MIR_B}.get(tacc(elem, "kind"))
        if expected is None or tag != expected:
            return False
        seq = self.operand(fn, a1)
        llvm = _tag_llvm(tag)
        len_ptr = self.tmp_reg()
        self.line(f"{len_ptr} = getelementptr i8, ptr {seq}, i64 8")
        length = self.tmp_reg()
        self.line(f"{length} = load i64, ptr {len_ptr}")
        cap_ptr = self.tmp_reg()
        self.line(f"{cap_ptr} = getelementptr i8, ptr {seq}, i64 32")
        cap = self.tmp_reg()
        self.line(f"{cap} = load i64, ptr {cap_ptr}")
        idx_slot = self.tmp_reg()
        self.line(f"{idx_slot} = getelementptr i8, ptr {seq}, i64 40")
        idx = self.tmp_reg()
        self.line(f"{idx} = load ptr, ptr {idx_slot}")
        room = self.tmp_reg()
        self.line(f"{room} = icmp ult i64 {length}, {cap}")
        no_idx = self.tmp_reg()
        self.line(f"{no_idx} = icmp eq ptr {idx}, null")
        can_inline = self.tmp_reg()
        self.line(f"{can_inline} = and i1 {room}, {no_idx}")
        self._seqpush_lid += 1
        fast = f"Lps.seqpush{self._seqpush_lid}.fast"
        fallback = f"Lps.seqpush{self._seqpush_lid}.call"
        done = f"Lps.seqpush{self._seqpush_lid}.done"
        self.line(f"br i1 {can_inline}, label %{fast}, label %{fallback}")
        self._in_entry = 0
        self.out.append(f"{fast}:")
        data_slot = self.tmp_reg()
        self.line(f"{data_slot} = getelementptr i8, ptr {seq}, i64 24")
        data = self.tmp_reg()
        self.line(f"{data} = load ptr, ptr {data_slot}")
        cell = self.tmp_reg()
        self.line(f"{cell} = getelementptr {llvm}, ptr {data}, i64 {length}")
        self.line(f"store {llvm} {value}, ptr {cell}")
        next_len = self.tmp_reg()
        self.line(f"{next_len} = add i64 {length}, 1")
        self.line(f"store i64 {next_len}, ptr {len_ptr}")
        self.line(f"br label %{done}")
        self.out.append(f"{fallback}:")
        self._abi_decl("ps_seq_push", "void", ["ptr", "ptr"])
        self.line(f"call void @ps_seq_push(ptr {seq}, ptr {slot})")
        self.line(f"br label %{done}")
        self.out.append(f"{done}:")
        return True

    def _emit_strget(self, fn: MirFunction, dst: int, args_i: list[int]) -> None:
        """A str subscript: the direct `emit_subscript` str arm.

        Both operands render first (the string value, then the index —
        the direct walk's `emit_expr` order), then the string's buffer
        parts extract and the `ps_str_get` buffer-out call runs. The
        generic abi walk cannot spell this: it would extract the string
        parts before the index's own lines, reordering the emits.
        """
        needed: set[str] = self.needed
        needed.add("str")
        self.needed = needed
        seq: str = self.operand(fn, args_i[0])
        index: str = self.operand(fn, args_i[1])
        length, ptr = self._buf_parts(seq)
        self._abi_decl("ps_str_get", "void", ["i64", "ptr", "i64", "ptr"])
        out = self._buf_out("ps_str_get", [f"i64 {length}", f"ptr {ptr}", f"i64 {index}"])
        self._release_str_value(seq)
        tset(self.reg, dst, out)

    def _print_fmt(self, name: str, data: bytes, args: list[str] | None = None) -> None:
        """The direct `_print_fmt`'s stdout spelling (the slice prints to stdout only)."""
        fmt = self.format_global(name, data)
        call_args: list[str] = []
        if args is not None:
            call_args = list(args)
        parts: list[str] = [f"ptr {fmt}"]
        if data.startswith(b"%.*s"):
            self._abi_decl("ps_stream_write", "void", ["ptr", "ptr", "i64"])
            self._abi_decl("ps_stdout_stream", "ptr", [])
            stream = self.tmp_reg()
            self.line(f"{stream} = call ptr @ps_stdout_stream()")
            tail = data[4:]
            alen = ""
            for index in range(len(call_args)):
                arg = call_args[index]
                if index % 2 == 0:
                    alen = arg[4:]
                else:
                    self.line(f"call void @ps_stream_write(ptr {stream}, ptr {arg[4:]}, i64 {alen})")
            if tail:
                self._print_fmt("plain", tail)
            return
        for index in range(len(call_args)):
            parts.append(call_args[index])
        rendered = ", ".join(parts)
        self.line(f"call i32 (ptr, ...) @printf({rendered})")

    def format_global(self, name: str, data: bytes) -> str:
        """The direct emitter's format-global interning: same symbol, same dedup."""
        base = f"@ps.fmt.{name}"
        body = f'private unnamed_addr constant [{len(data) + 1} x i8] c"{_llvm_bytes(data)}"'
        defined = {g.split(" = ", 1)[0] for g in self.globals}
        symbol = base
        suffix = 0
        while symbol in defined and f"{symbol} = {body}" not in self.globals:
            suffix += 1
            symbol = f"{base}.{suffix}"
        if symbol not in defined:
            globals_: list[str] = self.globals
            globals_.append(f"{symbol} = {body}")
        return symbol

    def immortal_global(self, name: str, data: bytes) -> str:
        """The direct emitter's immortal format constant, same symbol and body."""
        base = f"@ps.fmti.{name}"
        word = (1 << 63) | 0xFFFFFFFF | (1 << 32)
        prefix = bytes(word.to_bytes(8, "little"))
        n = len(data)
        body = f'private unnamed_addr constant [{n + 9} x i8] c"{_llvm_bytes(prefix + data)}", align 8'
        defined = {g.split(" = ", 1)[0] for g in self.globals}
        symbol = base
        suffix = 0
        while symbol in defined and f"{symbol} = {body}" not in self.globals:
            suffix += 1
            symbol = f"{base}.{suffix}"
        if symbol not in defined:
            self.globals.append(f"{symbol} = {body}")
        return f"getelementptr inbounds ([{n + 9} x i8], ptr {symbol}, i64 0, i64 8)"

    def _buf_out(self, symbol: str, args: list[str]) -> str:
        """The direct `_buf_out`'s spelling: alloca, call, the four loads, the scan.

        The buffer alloca hoists into the entry block the way the direct
        emitter's `_alloca` does: an alloca inside a loop body would
        grow the stack per iteration, so the allocation happens once per
        call and the block reuses it.
        """
        out = self._mir_alloca("%ps.str")
        # The buffer pointer rides last, the direct `_buf_out`'s argument
        # order: the runtime writes the 16-byte prefix through it.
        call_args: list[str] = list(args)
        call_args.append(f"ptr {out}")
        self.line(f"call void @{symbol}({', '.join(call_args)})")
        count_ptr = self.tmp_reg()
        flags_ptr = self.tmp_reg()
        length = self.tmp_reg()
        raw_ptr = self.tmp_reg()
        data_ptr = self.tmp_reg()
        self.line(f"{length} = load i64, ptr {out}")
        self.line(f"{raw_ptr} = getelementptr %ps.str, ptr {out}, i32 0, i32 1")
        self.line(f"{data_ptr} = load ptr, ptr {raw_ptr}")
        self.line(f"{count_ptr} = getelementptr %ps.str, ptr {out}, i32 0, i32 2")
        self.line(f"{flags_ptr} = getelementptr %ps.str, ptr {out}, i32 0, i32 3")
        self._abi_decl("ps_str_counts", "void", ["i64", "ptr", "ptr", "ptr"])
        self.line(f"call void @ps_str_counts(i64 {length}, ptr {data_ptr}, ptr {count_ptr}, ptr {flags_ptr})")
        reg = self.tmp_reg()
        self.line(f"{reg} = load %ps.str, ptr {out}")
        return reg

    def _buf_parts(self, value: str) -> tuple[str, str]:
        length = self.tmp_reg()
        ptr = self.tmp_reg()
        self.line(f"{length} = extractvalue %ps.str {value}, 0")
        self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
        return length, ptr

    def _abi_decl(self, symbol: str, ret: str, params: list[str]) -> None:
        tset(self.abi_decls, symbol, (ret, params))

    def _emit_rt_call(self, fn: MirFunction, i: int, dst: int, symbol: str, tag: int) -> None:
        """A runtime-ABI call: the direct emitter's `_emit_abi`/`_emit_math`
        shape, spelled from the operand tags.

        Two passes mirror the direct order: every argument's value
        renders first (a str const materializes here, in argument order),
        then each str argument's `(length, data)` extract pair, then the
        call. The result renders by the call's tag: `i64`/`double`/`ptr`
        calls take a fresh temp, a bool result is the `i32` call plus the
        `icmp ne` flag, and a void call renders bare.
        """
        args_i: list[int] = fn.call_args[i]
        values: list[str] = []
        tags: list[int] = []
        for position in range(len(args_i)):
            operand: int = args_i[position]
            otag: int = self._operand_tag(fn, operand)
            values.append(self.operand(fn, operand))
            tags.append(otag)
        parts: list[str] = []
        for position in range(len(args_i)):
            otag = tags[position]
            value = values[position]
            if otag == MIR_S:
                length: str = self.tmp_reg()
                ptr: str = self.tmp_reg()
                self.line(f"{length} = extractvalue %ps.str {value}, 0")
                self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
                parts.append(f"i64 {length}")
                parts.append(f"ptr {ptr}")
            elif otag == MIR_D:
                parts.append(f"double {value}")
            elif otag == MIR_P:
                parts.append(f"ptr {value}")
            elif otag == MIR_W:
                parts.append(f"i64 {value}")
            elif otag == MIR_B:
                # Runtime integer parameters are word-wide; a bool argument
                # zero-extends into that ABI the way the direct lane's flag
                # conversion does.
                widened = self.tmp_reg()
                self.line(f"{widened} = zext i1 {value} to i64")
                parts.append(f"i64 {widened}")
            else:
                raise IRError(f"cannot pass MIR tag {otag} to a runtime call")
        if symbol == "ps_union_get_buf":
            # The buffer projection is the runtime's out-param form: the
            # union borrow is the only input and `_buf_out` appends the
            # PsBuf out pointer. The backing arrives retained.
            self._abi_decl(symbol, "void", ["ptr", "ptr"])
            tset(self.reg, dst, self._buf_out(symbol, [f"ptr {values[0]}"]))
            if tags[0] == MIR_P and args_i[0] in self._obj_consumable:
                self._release_obj_value(values[0])
            return
        if symbol.startswith("ps_union_obj_layout_is:") or symbol.startswith("ps_obj_layout_is:"):
            # The class name rides in the pseudo-symbol because layout ids
            # are emitter-side numbering. Resolve it to the real runtime
            # entry plus the numeric layout id, the direct lane's shape.
            base, class_name = symbol.split(":", 1)
            _ = self._mir_class_rc_word(class_name)
            layout = self._mir_layout_ids.get(class_name, 0)
            self._abi_decl(base, "i32", ["ptr", "i64"])
            raw_layout = self.tmp_reg()
            self.line(f"{raw_layout} = call i32 @{base}(ptr {values[0]}, i64 {layout})")
            bit_layout = self.tmp_reg()
            self.line(f"{bit_layout} = icmp ne i32 {raw_layout}, 0")
            tset(self.reg, dst, bit_layout)
            if tags[0] == MIR_P and args_i[0] in self._obj_consumable:
                self._release_obj_value(values[0])
            return
        if symbol == "ps_dict_items":
            # Slice (d) of the step-3 layout program: the rows pack at
            # byte offsets read off the element tuple class's LLVM layout,
            # the direct lane's null-GEP recipe mirrored exactly. The
            # class name rides the helper marker (`items <name>`) because
            # the mir carries no type information of its own. The fifth
            # argument is the class's rc word: the rows are born counted
            # and the seq owns them through its object cell kind.
            marker: str = fn.helpers.get(i, "")
            tname: str = marker[len("items ") :] if marker.startswith("items ") else ""
            if not tname:
                raise IRError("ps_dict_items without the tuple-class marker")
            size_ptr = self.tmp_reg()
            size = self.tmp_reg()
            self.line(f"{size_ptr} = getelementptr %cls.{tname}, ptr null, i64 1")
            self.line(f"{size} = ptrtoint ptr {size_ptr} to i64")
            voff_ptr = self.tmp_reg()
            voff = self.tmp_reg()
            self.line(f"{voff_ptr} = getelementptr %cls.{tname}, ptr null, i32 0, i32 2")
            self.line(f"{voff} = ptrtoint ptr {voff_ptr} to i64")
            koff_ptr = self.tmp_reg()
            koff = self.tmp_reg()
            self.line(f"{koff_ptr} = getelementptr %cls.{tname}, ptr null, i32 0, i32 1")
            self.line(f"{koff} = ptrtoint ptr {koff_ptr} to i64")
            rcword: int = self._mir_class_rc_word(tname)
            self._abi_decl("ps_dict_items", "ptr", ["ptr", "i64", "i64", "i64", "i64"])
            reg_items = self.tmp_reg()
            self.line(
                f"{reg_items} = call ptr @ps_dict_items("
                f"ptr {values[0]}, i64 {voff}, i64 {size}, i64 {koff}, i64 {rcword})"
            )
            tset(self.reg, dst, reg_items)
            return
        if symbol in {"ps_map_del", "ps_map_del_owning"}:
            key_slot = self._stash_map_key_tag(fn, i, args_i[1], tags[1], values[1], False)
            self._abi_decl(symbol, "void", ["ptr", "ptr"])
            self.line(f"call void @{symbol}(ptr {values[0]}, ptr {key_slot})")
            if tags[1] == MIR_S:
                self._release_str_value(values[1])
            return
        if symbol == "ps_str_slice_eq":
            self._abi_decl(symbol, "i32", ["i64", "ptr", "i64", "i64", "i64", "i64", "i64", "ptr"])
        if symbol == "ps_exc_release_current":
            # The exception spike stage 1: the nullary void release - the
            # generic path renders it but only `_abi_decl` writes the
            # declaration, so it is spelled here.
            self._abi_decl(symbol, "void", [])
        if symbol == "ps_map_new":
            # ps_map_new's first word is the i32 key-kind selector; the
            # remaining three stay i64.
            rendered = f"i32 {values[0]}, " + ", ".join(parts[1:])
        elif symbol == "ps_map_new_k":
            # The val-kind-tagged constructor: key-kind leads, val-kind
            # trails, both i32.
            self._abi_decl("ps_map_new_k", "ptr", ["i32", "i64", "i64", "i64", "i32"])
            rendered = f"i32 {values[0]}, " + ", ".join(parts[1:-1]) + f", i32 {values[4]}"
        else:
            rendered = ", ".join(parts)
        if tag == MIR_VOID:
            self.line(f"call void @{symbol}({rendered})")
        elif tag == MIR_B:
            raw: str = self.tmp_reg()
            self.line(f"{raw} = call i32 @{symbol}({rendered})")
            reg: str = self.tmp_reg()
            self.line(f"{reg} = icmp ne i32 {raw}, 0")
            tset(self.reg, dst, reg)
        else:
            llvm: str = _tag_llvm(tag)
            reg2: str = self.tmp_reg()
            self.line(f"{reg2} = call {llvm} @{symbol}({rendered})")
            tset(self.reg, dst, reg2)
        for position in range(len(args_i)):
            if tags[position] == MIR_S:
                self._release_str_value(values[position])
            elif tags[position] == MIR_P and args_i[position] in self._obj_consumable:
                # An object construction temporary passed to a runtime call
                # dies with the call - the callee's borrow ends there, and a
                # retaining callee (ps_seq_insert_obj) counted its own store.
                self._release_obj_value(values[position])

    def _emit_map_get(self, fn: MirFunction, i: int, dst: int, a1: int, a2: int, a3: int) -> None:
        """`MIR_MAP_GET`: the direct `emit_subscript` dict arm.

        The key stashes into its runtime cell first, then the result
        cell allocates, `ps_map_get` fills it, and the value reloads —
        a str result widens the `%ps.buf` cell through `_widen_str_cell`
        the way `_widen_cell` does. `a3` is the result tag.
        """
        needed: set[str] = self.needed
        needed.add("map")
        self.needed = needed
        key_tag: int = self._operand_tag(fn, a2)
        key = self.operand(fn, a2)
        key_slot: str = self._stash_map_key_tag(fn, i, a2, key_tag, key, False)
        out_slot: str = self._mir_alloca(_mem_llvm(a3))
        self.line(f"call void @ps_map_get(ptr {self.operand(fn, a1)}, ptr {key_slot}, ptr {out_slot})")
        if key_tag == MIR_S:
            self._release_str_value(key)
        if a3 == MIR_S:
            tset(self.reg, dst, self._widen_str_cell(out_slot))
            return
        llvm: str = _tag_llvm(a3)
        reg: str = self.tmp_reg()
        self.line(f"{reg} = load {llvm}, ptr {out_slot}")
        tset(self.reg, dst, reg)

    def _emit_map_has(self, fn: MirFunction, i: int, dst: int, a1: int, a2: int) -> None:
        """`MIR_MAP_HAS`: the direct `emit_contains` dict arm.

        The key stashes into its runtime cell, `ps_map_has` answers i32,
        and the flag is the `icmp ne` against zero.
        """
        needed: set[str] = self.needed
        needed.add("map")
        self.needed = needed
        key_tag: int = self._operand_tag(fn, a2)
        key = self.operand(fn, a2)
        key_slot: str = self._stash_map_key_tag(fn, i, a2, key_tag, key, False)
        raw: str = self.tmp_reg()
        self.line(f"{raw} = call i32 @ps_map_has(ptr {self.operand(fn, a1)}, ptr {key_slot})")
        if key_tag == MIR_S:
            self._release_str_value(key)
        reg: str = self.tmp_reg()
        self.line(f"{reg} = icmp ne i32 {raw}, 0")
        tset(self.reg, dst, reg)

    def _emit_method_call(self, fn: MirFunction, i: int, dst: int, args_i: list[int], name: str) -> None:
        """An admitted method call's emission: the direct `emit_method` arm.

        `join` is the str-join form; `split`/`rsplit` are the
        `ps_str_split_m` forms. Each spelling matches the direct
        emitter's `values[0]`/`values[1]` order.
        """
        if name.startswith("int.") or name.startswith("float."):
            # The scalar numeric queries: no ownership anywhere, the
            # runtime helper answers a plain i64 or the boolean flag.
            rk, _, mname = name.partition(".")
            num: str = self.operand(fn, args_i[0])
            llvm_num = "i64" if rk == "int" else "double"
            if mname == "is_integer":
                sym_num = f"ps_{rk}_is_integer"
                self._abi_decl(sym_num, "i64", [llvm_num])
                raw_num = self.tmp_reg()
                self.line(f"{raw_num} = call i64 @{sym_num}({llvm_num} {num})")
                reg_num = self.tmp_reg()
                self.line(f"{reg_num} = icmp ne i64 {raw_num}, 0")
                tset(self.reg, dst, reg_num)
                return
            sym_num = f"ps_{rk}_{mname}"
            self._abi_decl(sym_num, "i64", [llvm_num])
            reg_num = self.tmp_reg()
            self.line(f"{reg_num} = call i64 @{sym_num}({llvm_num} {num})")
            tset(self.reg, dst, reg_num)
            return
        if name == "join":
            needed: set[str] = self.needed
            needed.add("str")
            self.needed = needed
            sep: str = self.operand(fn, args_i[0])
            length, ptr = self._buf_parts(sep)
            seq: str = self.operand(fn, args_i[1])
            self._abi_decl("ps_str_join", "void", ["i64", "ptr", "ptr", "ptr"])
            tset(self.reg, dst, self._buf_out("ps_str_join", [f"i64 {length}", f"ptr {ptr}", f"ptr {seq}"]))
            return
        if name == "split" or name == "rsplit":
            # The direct `emit_method` split arm: the receiver's buffer
            # parts first, then the optional separator's, then the
            # `ps_str_split_m` call. `args_i[0]` is the receiver, a
            # lone argument means the whitespace split (`mode` 1,
            # `maxsplit` -1), and `rsplit` rides the `right` flag.
            needed = self.needed
            needed.add("str")
            self.needed = needed
            recv: str = self.operand(fn, args_i[0])
            length, ptr = self._buf_parts(recv)
            if len(args_i) == 1:
                sep_len, sep_ptr, mode, maxsplit = "0", "null", "1", "-1"
            else:
                sep_len, sep_ptr = self._buf_parts(self.operand(fn, args_i[1]))
                mode = "0"
                maxsplit = "-1"
                if len(args_i) > 2:
                    maxsplit = self.operand(fn, args_i[2])
            right = "1" if name == "rsplit" else "0"
            self._abi_decl("ps_str_split_m", "ptr", ["i64", "ptr", "i64", "ptr", "i64", "i64", "i64"])
            reg = self.tmp_reg()
            self.line(
                f"{reg} = call ptr @ps_str_split_m("
                f"i64 {length}, ptr {ptr}, i64 {sep_len}, ptr {sep_ptr}, "
                f"i64 {mode}, i64 {maxsplit}, i64 {right})"
            )
            tset(self.reg, dst, reg)
            return
        if name == "splitlines":
            # The line split: the receiver's buffer parts and the
            # keepends flag feed the one ps_str_splitlines construction,
            # the same borrowing contract the split arm documents.
            neededsl: set[str] = self.needed
            neededsl.add("str")
            self.needed = neededsl
            recvsl: str = self.operand(fn, args_i[0])
            slen, sptr = self._buf_parts(recvsl)
            if len(args_i) == 2:
                kraw: str = self.operand(fn, args_i[1])
                kwide = self.tmp_reg()
                self.line(f"{kwide} = zext i1 {kraw} to i64")
            else:
                kwide = "0"
            self._abi_decl("ps_str_splitlines", "ptr", ["i64", "ptr", "i64"])
            regsl = self.tmp_reg()
            self.line(f"{regsl} = call ptr @ps_str_splitlines(i64 {slen}, ptr {sptr}, i64 {kwide})")
            tset(self.reg, dst, regsl)
            return
        if name == "startswith" or name == "endswith":
            # The scalar predicates: both operands' buffer parts feed the
            # i32 query, and the consumption rule of the rc-word
            # discipline - the one the compare helper documents - ends
            # the references the evaluation owned once the answer exists.
            recv = self.operand(fn, args_i[0])
            rlen, rptr = self._buf_parts(recv)
            arg = self.operand(fn, args_i[1])
            alen, aptr = self._buf_parts(arg)
            if len(args_i) == 4:
                symbol = "ps_str_" + name + "_range"
                self._abi_decl(symbol, "i32", ["i64", "ptr", "i64", "ptr", "i64", "i64"])
                start = self.operand(fn, args_i[2])
                end = self.operand(fn, args_i[3])
                raw = self.tmp_reg()
                self.line(
                    f"{raw} = call i32 @{symbol}(i64 {rlen}, ptr {rptr}, i64 {alen}, ptr {aptr}, "
                    f"i64 {start}, i64 {end})"
                )
            else:
                symbol = "ps_str_" + name
                self._abi_decl(symbol, "i32", ["i64", "ptr", "i64", "ptr"])
                raw = self.tmp_reg()
                self.line(f"{raw} = call i32 @{symbol}(i64 {rlen}, ptr {rptr}, i64 {alen}, ptr {aptr})")
            reg = self.tmp_reg()
            self.line(f"{reg} = icmp ne i32 {raw}, 0")
            tset(self.reg, dst, reg)
            self._release_str_value(recv)
            self._release_str_value(arg)
            return
        if name in ("strip", "lstrip", "rstrip") and len(args_i) == 2:
            # The strip-chars forms: receiver and chars buffer parts feed
            # the one ps_str_strip_chars construction; both references end
            # with the call.
            neededsc: set[str] = self.needed
            neededsc.add("str")
            self.needed = neededsc
            recvsc: str = self.operand(fn, args_i[0])
            rlen9, rptr9 = self._buf_parts(recvsc)
            chars9: str = self.operand(fn, args_i[1])
            clen9, cptr9 = self._buf_parts(chars9)
            which9 = {"strip": 0, "lstrip": 1, "rstrip": 2}[name]
            self._abi_decl("ps_str_strip_chars", "void", ["i64", "ptr", "i64", "ptr", "i64", "ptr"])
            tset(
                self.reg,
                dst,
                self._buf_out(
                    "ps_str_strip_chars",
                    [f"i64 {rlen9}", f"ptr {rptr9}", f"i64 {clen9}", f"ptr {cptr9}", f"i64 {which9}"],
                ),
            )
            self._release_str_value(recvsc)
            self._release_str_value(chars9)
            return
        if name in ("upper", "lower", "strip", "lstrip", "rstrip", "title", "capitalize", "swapcase", "casefold"):
            # The buf-out case-mappings and whitespace strips: the
            # receiver's buffer parts feed the runtime, the result cell
            # widens the way join's does, and the consumption release
            # ends the reference the receiver evaluation owned.
            needed2: set[str] = self.needed
            needed2.add("str")
            self.needed = needed2
            recv2: str = self.operand(fn, args_i[0])
            rlen2, rptr2 = self._buf_parts(recv2)
            sym2 = "ps_str_" + name
            self._abi_decl(sym2, "void", ["i64", "ptr", "ptr"])
            tset(self.reg, dst, self._buf_out(sym2, [f"i64 {rlen2}", f"ptr {rptr2}"]))
            self._release_str_value(recv2)
            return
        if name in ("find", "rfind", "count", "index", "rindex"):
            # The scalar search: both operands' buffer parts feed the
            # i64 query, and the consumption release ends the references
            # the evaluations owned once the answer exists.
            recv3: str = self.operand(fn, args_i[0])
            rlen3, rptr3 = self._buf_parts(recv3)
            arg3: str = self.operand(fn, args_i[1])
            alen3, aptr3 = self._buf_parts(arg3)
            sym3 = "ps_str_" + name
            self._abi_decl(sym3, "i64", ["i64", "ptr", "i64", "ptr"])
            reg3 = self.tmp_reg()
            self.line(f"{reg3} = call i64 @{sym3}(i64 {rlen3}, ptr {rptr3}, i64 {alen3}, ptr {aptr3})")
            tset(self.reg, dst, reg3)
            self._release_str_value(recv3)
            self._release_str_value(arg3)
            return
        if name == "replace":
            # The three-str buf-out substitution: a str construction the
            # slot machinery counts the way the case-mappings' results
            # count; every operand's reference ends with the call.
            needed3: set[str] = self.needed
            needed3.add("str")
            self.needed = needed3
            recv4: str = self.operand(fn, args_i[0])
            rlen4, rptr4 = self._buf_parts(recv4)
            old4: str = self.operand(fn, args_i[1])
            olen4, optr4 = self._buf_parts(old4)
            new4: str = self.operand(fn, args_i[2])
            nlen4, nptr4 = self._buf_parts(new4)
            if len(args_i) == 4:
                count4: str = self.operand(fn, args_i[3])
                self._abi_decl("ps_str_replace_count", "void", ["i64", "ptr", "i64", "ptr", "i64", "ptr", "i64", "ptr"])
                tset(
                    self.reg,
                    dst,
                    self._buf_out(
                        "ps_str_replace_count",
                        [
                            f"i64 {rlen4}",
                            f"ptr {rptr4}",
                            f"i64 {olen4}",
                            f"ptr {optr4}",
                            f"i64 {nlen4}",
                            f"ptr {nptr4}",
                            f"i64 {count4}",
                        ],
                    ),
                )
            else:
                self._abi_decl("ps_str_replace", "void", ["i64", "ptr", "i64", "ptr", "i64", "ptr", "ptr"])
                tset(
                    self.reg,
                    dst,
                    self._buf_out(
                        "ps_str_replace",
                        [
                            f"i64 {rlen4}",
                            f"ptr {rptr4}",
                            f"i64 {olen4}",
                            f"ptr {optr4}",
                            f"i64 {nlen4}",
                            f"ptr {nptr4}",
                        ],
                    ),
                )
            self._release_str_value(recv4)
            self._release_str_value(old4)
            self._release_str_value(new4)
            return
        if name in ("ljust", "rjust", "center"):
            # The justify paddings: the receiver's buffer parts, the
            # width, and the optional fill character feed the one
            # ps_str_justify construction; a missing fill passes the
            # null length the runtime reads as the space default. Every
            # str reference the evaluation owned ends with the call.
            needed6: set[str] = self.needed
            needed6.add("str")
            self.needed = needed6
            recv8: str = self.operand(fn, args_i[0])
            rlen8, rptr8 = self._buf_parts(recv8)
            width8: str = self.operand(fn, args_i[1])
            side8 = {"ljust": 0, "rjust": 1, "center": 2}[name]
            if len(args_i) == 3:
                fill8: str = self.operand(fn, args_i[2])
                flen8, fptr8 = self._buf_parts(fill8)
                flen_render = f"i64 {flen8}"
                fptr_render = f"ptr {fptr8}"
            else:
                fill8 = ""
                flen_render = "i64 0"
                fptr_render = "ptr null"
            self._abi_decl("ps_str_justify", "void", ["i64", "ptr", "i64", "i64", "ptr", "i64", "ptr"])
            tset(
                self.reg,
                dst,
                self._buf_out(
                    "ps_str_justify",
                    [f"i64 {rlen8}", f"ptr {rptr8}", f"i64 {width8}", flen_render, fptr_render, f"i64 {side8}"],
                ),
            )
            self._release_str_value(recv8)
            if fill8:
                self._release_str_value(fill8)
            return
        if name in ("zfill", "expandtabs"):
            # The width paddings: the receiver's buffer parts and the
            # width integer feed the buf-out construction; the receiver
            # reference ends with the call.
            needed5: set[str] = self.needed
            needed5.add("str")
            self.needed = needed5
            recv7: str = self.operand(fn, args_i[0])
            rlen7, rptr7 = self._buf_parts(recv7)
            width7: str = self.operand(fn, args_i[1])
            sym7 = "ps_str_" + name
            self._abi_decl(sym7, "void", ["i64", "ptr", "i64", "ptr"])
            tset(self.reg, dst, self._buf_out(sym7, [f"i64 {rlen7}", f"ptr {rptr7}", f"i64 {width7}"]))
            self._release_str_value(recv7)
            return
        if name in ("removeprefix", "removesuffix"):
            # The affix removals: receiver and affix buffer parts feed
            # the buf-out construction; both references end with the call.
            needed4: set[str] = self.needed
            needed4.add("str")
            self.needed = needed4
            recv6: str = self.operand(fn, args_i[0])
            rlen6, rptr6 = self._buf_parts(recv6)
            affix6: str = self.operand(fn, args_i[1])
            alen6, aptr6 = self._buf_parts(affix6)
            sym6 = "ps_str_" + name
            self._abi_decl(sym6, "void", ["i64", "ptr", "i64", "ptr", "ptr"])
            tset(self.reg, dst, self._buf_out(sym6, [f"i64 {rlen6}", f"ptr {rptr6}", f"i64 {alen6}", f"ptr {aptr6}"]))
            self._release_str_value(recv6)
            self._release_str_value(affix6)
            return
        if name in (
            "isdigit",
            "isdecimal",
            "isnumeric",
            "isprintable",
            "istitle",
            "isidentifier",
            "isascii",
            "isalpha",
            "isalnum",
            "isspace",
            "isupper",
            "islower",
        ):
            # The lone-receiver boolean scans: the receiver's buffer
            # parts feed the i64 query, the i32-style boolean answer
            # renders through the nonzero compare, and the consumption
            # release ends the reference the receiver evaluation owned.
            recv5: str = self.operand(fn, args_i[0])
            rlen5, rptr5 = self._buf_parts(recv5)
            sym5 = "ps_str_" + name
            self._abi_decl(sym5, "i64", ["i64", "ptr"])
            raw5 = self.tmp_reg()
            self.line(f"{raw5} = call i64 @{sym5}(i64 {rlen5}, ptr {rptr5})")
            reg5 = self.tmp_reg()
            self.line(f"{reg5} = icmp ne i64 {raw5}, 0")
            tset(self.reg, dst, reg5)
            self._release_str_value(recv5)
            return
        raise IRError(f"the MIR lane has no method emission for {name}")

    def _emit_format_call(self, fn: MirFunction, i: int, dst: int, args_i: list[int], style: int) -> None:
        """An admitted `builtins.format` call: the direct `_emit_abi` arm.

        `args_i[0]` is the format string; the rest marshal into a
        `[{count} x %ps.arg]` array through `_store_fmt_arg`, then the
        `ps_str_format` buffer-out call. The style code and the zero
        keyword count ride the marker (`format_kwnames` is always 0 in
        the admitted shape). The `%ps.arg` global itself comes from the
        direct pass's global table, which already rendered this call.
        """
        count: int = len(args_i) - 1
        if count:
            fmt_slot: str = self.tmp_reg()
            self.line(f"{fmt_slot} = alloca [{count} x %ps.arg]")
            for index in range(count):
                base: str = self.tmp_reg()
                self.line(f"{base} = getelementptr [{count} x %ps.arg], ptr {fmt_slot}, i64 0, i64 {index}")
                arg_i: int = args_i[index + 1]
                self._store_fmt_arg(base, self.operand(fn, arg_i), self._operand_tag(fn, arg_i))
            arg_ptr: str = self.tmp_reg()
            self.line(f"{arg_ptr} = getelementptr [{count} x %ps.arg], ptr {fmt_slot}, i64 0, i64 0")
        else:
            arg_ptr = "null"
        flen, fptr = self._buf_parts(self.operand(fn, args_i[0]))
        self._abi_decl("ps_str_format", "void", ["i64", "ptr", "ptr", "i64", "i64", "i64", "ptr"])
        tset(
            self.reg,
            dst,
            self._buf_out(
                "ps_str_format",
                [f"i64 {flen}", f"ptr {fptr}", f"ptr {arg_ptr}", f"i64 {count}", "i64 0", f"i64 {style}"],
            ),
        )

    def _store_fmt_arg(self, base: str, value: str, tag: int) -> None:
        """One `%ps.arg` store for the admitted int/float kinds: the kind
        code at field 0, the payload at field 2 (i64) or 3 (double), the
        direct `_store_ps_arg` spelling."""
        code: int = 1 if tag == MIR_W else 2
        kind_ptr: str = self.tmp_reg()
        self.line(f"{kind_ptr} = getelementptr %ps.arg, ptr {base}, i32 0, i32 0")
        self.line(f"store i32 {code}, ptr {kind_ptr}")
        slot: str = self.tmp_reg()
        field: int = 2 if tag == MIR_W else 3
        piece: str = "i64" if tag == MIR_W else "double"
        self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 {field}")
        self.line(f"store {piece} {value}, ptr {slot}")

    def tmp(self) -> str:
        """The direct emitter spelling the tuple-key mixin uses."""
        return self.tmp_reg()

    def _alloca(self, llvm_type: str) -> str:
        """The tuple-key mixin's alloca adapter."""
        return self._mir_alloca(llvm_type)

    def _load(self, llvm_type: str, slot: str) -> str:
        """The tuple-key mixin's typed-load adapter."""
        reg: str = self.tmp_reg()
        self.line(f"{reg} = load {llvm_type}, ptr {slot}")
        return reg

    def _field(self, class_name: str, name: str) -> Dict[str, Any]:
        """The tuple-key mixin's field adapter, with the direct index key."""
        field, index = self._mir_field(class_name, name)
        merged: Dict[str, Any] = dict(field)
        tset(merged, "index", index)
        return merged

    def _field_ptr(self, class_name: str, obj: str, field: Dict[str, Any]) -> str:
        """The tuple-key mixin's field-address adapter."""
        reg: str = self.tmp_reg()
        index: int = tacc(field, "index")
        self.line(f"{reg} = getelementptr %cls.{class_name}, ptr {obj}, i32 0, i32 {index + 1}")
        return reg

    def _mir_class(self, name: str) -> Dict[str, Any]:
        """The module's class record for `name`, or an `IRError`."""
        for cls in _items(self.module, "classes"):
            if _opt_str(cls, "name") == name:
                return cls
        raise IRError(f"the MIR lane has no class record for {name}")

    def _scalar_only_class(self, name: Any) -> bool:
        """Whether every field of the named class is a scalar the
        counting discipline never walks: int, float or bool. Cached per
        module - the class table is frozen at emission time.
        """
        if not isinstance(name, str) or not name:
            return False
        cache = getattr(self, "_scalar_class_cache", None)
        if cache is None:
            cache = {}
            self._scalar_class_cache = cache
        if name in cache:
            return cache[name]
        answer = False
        for cls in _items(self.module, "classes"):
            if _opt_str(cls, "name") != name:
                continue
            answer = _counted_class_fields(cls) is not None
            break
        cache[name] = answer
        return answer

    def _mir_class_rc_word(self, name: str) -> int:
        """The ps_rc_new word of one class: count 1 and the layout id the
        declaration order assigns from PS_LAYOUT_USER_BASE (16) - the same
        numbering the direct lane's `_class_rc_word` uses, since both walk
        the same module class table. Nothing reads the word back yet."""
        if not hasattr(self, "_mir_layout_ids"):
            ids: Dict[str, int] = {}
            next_id = 16
            for cls in _items(self.module, "classes"):
                cls_name = _opt_str(cls, "name")
                if cls_name and cls_name not in ids:
                    ids[cls_name] = next_id if next_id < 64 else 0
                    next_id += 1
            self._mir_layout_ids = ids
        layout = self._mir_layout_ids.get(name, 0)
        return 1 | (layout << 32)

    def _mir_field(self, cls_name: str, field_name: str) -> tuple[Dict[str, Any], int]:
        """One class field record and its struct index, the direct
        `_field`'s enumerate order."""
        cls: Dict[str, Any] = self._mir_class(cls_name)
        fields: list[Dict[str, Any]] = _class_fields(cls)
        for index in range(len(fields)):
            field: Dict[str, Any] = fields[index]
            if _field_name(field) == field_name:
                return field, index
        raise IRError(f"{cls_name}.{field_name} is not a field")

    def _class_field_key(self, fn: MirFunction, operand: int) -> tuple[str, str]:
        """The `<class>.<field>` key a class op's `MIR_S` constant carries.

        Class names may themselves contain dots (`gen.count`,
        `gen.C.m`): the class is the longest module class name that
        prefixes the key at a `.` boundary, and the field is the
        remainder (field names keep their own leading dot, `.ps_state`).
        """
        const: MirConst = fn.consts[const_index(operand)]
        key: str = const.sval
        best: str = ""
        for cls in _items(self.module, "classes"):
            name: str = _opt_str(cls, "name")
            if name and key.startswith(name + ".") and len(name) > len(best):
                best = name
        if not best:
            raise IRError(f"the MIR lane cannot read class key {key!r}")
        return best, key[len(best) + 1 :]

    def _emit_newobj(self, fn: MirFunction, dst: int, a1: int) -> None:
        """A class constructor call: the direct `emit_constructor` shape.

        `ps_alloc` over the `%cls.<name>` struct size, three temporaries
        in the direct order (the size gep, the ptrtoint, the call). A
        class whose record carries `__init__` gets its init call as the
        next `MIR_CALL` (`cls.<name>.__init__`), the direct
        `emit_constructor`'s `init in self.functions` arm.
        """
        const: MirConst = fn.consts[const_index(a1)]
        name: str = const.sval
        self._mir_class(name)
        needed: set[str] = self.needed
        needed.add("alloc")
        self.needed = needed
        size_ptr: str = self.tmp_reg()
        self.line(f"{size_ptr} = getelementptr %cls.{name}, ptr null, i64 1")
        size: str = self.tmp_reg()
        self.line(f"{size} = ptrtoint ptr {size_ptr} to i64")
        reg: str = self.tmp_reg()
        self.line(f"{reg} = call ptr @ps_alloc(i64 {size})")
        self.line(f"store i64 {self._mir_class_rc_word(name)}, ptr {reg}")
        tset(self.reg, dst, reg)

    def _emit_initcall(self, fn: MirFunction, i: int, dst: int, a1: int) -> None:
        """A user-class constructor call: the direct `emit_constructor`.

        The same three `ps_alloc` temporaries `MIR_NEWOBJ` emits, then
        the `cls.<name>.__init__` call when the class defines one — the
        method record's params type each argument (`self` binds the
        fresh allocation) exactly as the direct `call_function` does.
        `arg1` is the `MIR_S` class-name constant; the constructor
        arguments ride `call_args`.
        """
        const: MirConst = fn.consts[const_index(a1)]
        name: str = const.sval
        cls: Dict[str, Any] = self._mir_class(name)
        init: Dict[str, Any] | None = None
        for method in _items(cls, "methods"):
            if _opt_str(method, "name") == "__init__":
                init = method
                break
        needed: set[str] = self.needed
        needed.add("alloc")
        self.needed = needed
        size_ptr: str = self.tmp_reg()
        self.line(f"{size_ptr} = getelementptr %cls.{name}, ptr null, i64 1")
        size: str = self.tmp_reg()
        self.line(f"{size} = ptrtoint ptr {size_ptr} to i64")
        mem: str = self.tmp_reg()
        self.line(f"{mem} = call ptr @ps_alloc(i64 {size})")
        self.line(f"store i64 {self._mir_class_rc_word(name)}, ptr {mem}")
        if init is not None:
            params: list[Dict[str, Any]] = tacc(init, "params")
            parts: list[str] = []
            parts.append(f"{_llvm_type(tacc(params[0], 'type'))} {mem}")
            args_i: list[int] = fn.call_args[i]
            for position in range(len(args_i)):
                param: Dict[str, Any] = params[position + 1]
                p_type: Dict[str, Any] = tacc(param, "type")
                parts.append(f"{_llvm_type(p_type)} {self.operand(fn, args_i[position])}")
            ret: str = _llvm_type(tacc(init, "returnType"))
            symbol: str = f"cls.{name}.__init__"
            rendered: str = ", ".join(parts)
            if ret == "void":
                self.line(f"call void @{symbol}({rendered})")
            else:
                call_reg: str = self.tmp_reg()
                self.line(f"{call_reg} = call {ret} @{symbol}({rendered})")
        tset(self.reg, dst, mem)

    def _emit_setattr(self, fn: MirFunction, a1: int, a2: int, a3: int) -> None:
        """A field store: object and value already evaluated, then the
        direct `emit_setattr`'s field gep and typed store."""
        obj: str = self.operand(fn, a1)
        value: str = self.operand(fn, a2)
        cls_name, field_name = self._class_field_key(fn, a3)
        field, index = self._mir_field(cls_name, field_name)
        field_type: Dict[str, Any] = _field_type(field)
        slot: str = self.tmp_reg()
        self.line(f"{slot} = getelementptr %cls.{cls_name}, ptr {obj}, i32 0, i32 {index + 1}")
        owns = tacc(field_type, "kind") in ("str", "bytes")
        owns_obj = tacc(field_type, "kind") in ("list", "dict", "class", "union")
        old_data = ""
        if owns_obj:
            # The object-field twin of the str backing store: the field
            # keeps the object past the statement, so the store retains
            # like every owning container store, and the overwrite ends
            # the field's reference to the object it held - released after
            # the store so the object stays counted across the swap no
            # matter how the two alias. The value itself is inside the
            # mir lane's counting discipline already, so nothing here
            # consumes it: retain-at-store always fires and the lane's
            # own bookkeeping carries the consume half.
            self._abi_decl("ps_obj_retain", "void", ["ptr"])
            self.line(f"call void @ps_obj_retain(ptr {value})")
            old_obj = self.tmp_reg()
            self.line(f"{old_obj} = load ptr, ptr {slot}")
            self.line(f"store ptr {value}, ptr {slot}")
            self._abi_decl("ps_obj_release", "void", ["ptr"])
            self.line(f"call void @ps_obj_release(ptr {old_obj})")
            if a2 in self._obj_consumable:
                # The consume half the comment above owes: a construction
                # (or owned object-field read) stored into the field dies
                # at the store exactly like the seqpush value does - the
                # field's retain is the reference that lives on, and the
                # evaluator's own reference ends here.
                self.line(f"call void @ps_obj_release(ptr {value})")
            return
        if owns:
            # The object keeps the field past the statement: the store
            # retains like every owning container store (stage 2 of #2337).
            ptr = self.tmp_reg()
            self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
            self._abi_decl("ps_rt_str_retain", "void", ["ptr"])
            self.line(f"call void @ps_rt_str_retain(ptr {ptr})")
            # The overwrite ends the field's reference to the backing it
            # held: the walker releases the field at teardown exactly
            # once, so a rebind that skipped this release would leak the
            # old backing for the instance's life (slice (c) of the
            # step-3 layout program). The load precedes the store, the
            # release follows it - the backing stays counted across the
            # swap no matter how the two alias.
            old_ptr = self.tmp_reg()
            old_data = self.tmp_reg()
            self.line(f"{old_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 1")
            self.line(f"{old_data} = load ptr, ptr {old_ptr}")
        if owns:
            length = self.tmp_reg()
            ptr = self.tmp_reg()
            self.line(f"{length} = extractvalue %ps.str {value}, 0")
            self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
            len_ptr = self.tmp_reg()
            self.line(f"{len_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 0")
            self.line(f"store i64 {length}, ptr {len_ptr}")
            data_ptr = self.tmp_reg()
            self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 1")
            self.line(f"store ptr {ptr}, ptr {data_ptr}")
            self._abi_decl("ps_rt_str_release", "void", ["ptr"])
            self.line(f"call void @ps_rt_str_release(ptr {old_data})")
            self._release_str_value(value)
        else:
            self.line(f"store {_llvm_field_type(field_type)} {value}, ptr {slot}")

    def _emit_getattr(self, fn: MirFunction, dst: int, a1: int, a2: int) -> None:
        """A field load: the direct `emit_attr`'s field gep and `_load`,
        the result register the `MIR_GETATTR` dst names."""
        obj: str = self.operand(fn, a1)
        cls_name, field_name = self._class_field_key(fn, a2)
        field, index = self._mir_field(cls_name, field_name)
        field_type: Dict[str, Any] = _field_type(field)
        slot: str = self.tmp_reg()
        self.line(f"{slot} = getelementptr %cls.{cls_name}, ptr {obj}, i32 0, i32 {index + 1}")
        fkind: str = tacc(field_type, "kind")
        if fkind in ("str", "bytes"):
            # The cell stores only the 16-byte %ps.buf prefix: the widen
            # reloads len and data, refills count and flags from the bytes
            # (`ps_str_counts`, the direct `_widen_cell`'s own recipe), and
            # retains - the read owns a reference, the same rule as the
            # cell reads.
            length = self.tmp_reg()
            self.line(f"{length} = load i64, ptr {slot}")
            data_ptr = self.tmp_reg()
            self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 1")
            ptr = self.tmp_reg()
            self.line(f"{ptr} = load ptr, ptr {data_ptr}")
            self._abi_decl("ps_rt_str_retain", "void", ["ptr"])
            self.line(f"call void @ps_rt_str_retain(ptr {ptr})")
            first = self.tmp_reg()
            second = self.tmp_reg()
            third = self.tmp_reg()
            self.line(f"{first} = insertvalue %ps.str poison, i64 {length}, 0")
            self.line(f"{second} = insertvalue %ps.str {first}, ptr {ptr}, 1")
            self.line(f"{third} = insertvalue %ps.str {second}, i64 0, 2")
            reg = self.tmp_reg()
            self.line(f"{reg} = insertvalue %ps.str {third}, i32 0, 3")
            if fkind == "str":
                slot_ptr = self._mir_alloca("%ps.str")
                count_ptr = self.tmp_reg()
                flags_ptr = self.tmp_reg()
                self.line(f"store %ps.str {reg}, ptr {slot_ptr}")
                self.line(f"{count_ptr} = getelementptr %ps.str, ptr {slot_ptr}, i32 0, i32 2")
                self.line(f"{flags_ptr} = getelementptr %ps.str, ptr {slot_ptr}, i32 0, i32 3")
                self._abi_decl("ps_str_counts", "void", ["i64", "ptr", "ptr", "ptr"])
                self.line(f"call void @ps_str_counts(i64 {length}, ptr {ptr}, ptr {count_ptr}, ptr {flags_ptr})")
                reg = self.tmp_reg()
                self.line(f"{reg} = load %ps.str, ptr {slot_ptr}")
            tset(self.reg, dst, reg)
            return
        if fkind in ("list", "dict", "class", "union"):
            # The object-field read owns a reference, the same rule as
            # the cell reads and the str backing reads: the register the
            # lane fills outlives the statement, and a rebind of the
            # field before the consume would otherwise drop the object
            # under the reader.
            reg: str = self.tmp_reg()
            self.line(f"{reg} = load ptr, ptr {slot}")
            self._abi_decl("ps_obj_retain", "void", ["ptr"])
            self.line(f"call void @ps_obj_retain(ptr {reg})")
            tset(self.reg, dst, reg)
            return
        reg: str = self.tmp_reg()
        self.line(f"{reg} = load {_llvm_type(field_type)}, ptr {slot}")
        tset(self.reg, dst, reg)

    def _block_of(self, fn: MirFunction, i: int) -> MirBlock:
        return fn.blocks[self._instr_block[i]]

    def _str_const(self, fn: MirFunction, const: MirConst) -> str:
        """Materialize a `MIR_S` constant as a `%ps.str` SSA value.

        The global already exists: the direct emitter interned the same
        literal into `@ps.str.N` while it built the text this lane
        splices into. `_str_seq` is that body's `@ps.str.N` references in
        emission order and `_str_n` counts this function's
        materializations, which is the direct path's `string_value`
        order. The four `insertvalue` lines mirror `string_value` byte
        for byte.
        """
        index = self._str_seq[self._str_n]
        self._str_n = self._str_n + 1
        text = const.sval
        data = text.encode("utf-8")
        count = len(text)
        ascii_flag = 1 if count == len(data) else 0
        parts = self.tmp_reg()
        first = self.tmp_reg()
        second = self.tmp_reg()
        third = self.tmp_reg()
        self.line(f"{parts} = insertvalue %ps.str poison, i64 {len(data)}, 0")
        # The backing array is the immortal-object shape the direct lane
        # emits: refcount word first, bytes after — the data pointer is
        # the array body at offset 8, the word at data - 8.
        self.line(
            f"{first} = insertvalue %ps.str {parts}, "
            f"ptr getelementptr inbounds ([{len(data) + 9} x i8], ptr @ps.str.{index}, i64 0, i64 8), 1"
        )
        self.line(f"{second} = insertvalue %ps.str {first}, i64 {count}, 2")
        self.line(f"{third} = insertvalue %ps.str {second}, i32 {ascii_flag}, 3")
        return third

    def _store_str_slot(self, fn: MirFunction, dst: int, a1: int) -> None:
        """A store of a `%ps.str` value into a `%ps.buf` name slot.

        The direct path's `store` extracts the length and data pointer
        and writes the two `%ps.buf` fields; the count and flags are not
        stored (the cell is the 16-byte prefix only).
        """
        value = self.operand(fn, a1)
        slot = self.reg[dst]
        length = self.tmp_reg()
        ptr_val = self.tmp_reg()
        self.line(f"{length} = extractvalue %ps.str {value}, 0")
        self.line(f"{ptr_val} = extractvalue %ps.str {value}, 1")
        len_ptr = self.tmp_reg()
        data_ptr = self.tmp_reg()
        self.line(f"{len_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 0")
        # The rebind rule of the rc-word discipline: the old backing's data
        # pointer loads before the overwrite, the release fires after the
        # new pair is in place so a self-aliasing rebind never use-after-frees.
        old_ptr = self.tmp_reg()
        self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 1")
        self.line(f"{old_ptr} = load ptr, ptr {data_ptr}")
        self.line(f"store i64 {length}, ptr {len_ptr}")
        self.line(f"store ptr {ptr_val}, ptr {data_ptr}")
        self._abi_decl("ps_rt_str_release", "void", ["ptr"])
        self.line(f"call void @ps_rt_str_release(ptr {old_ptr})")

    def _mir_alloca(self, llvm_type: str) -> str:
        """An alloca in the direct path's shape: inline in the entry
        block, hoisted to just before the entry terminator otherwise."""
        reg = self.tmp_reg()
        text = f"{reg} = alloca {llvm_type}"
        if self._in_entry:
            self.line(text)
        else:
            hoisted = self._hoisted
            hoisted.append(f"  {text}")
        return reg

    def _operand_tag(self, fn: MirFunction, operand: int) -> int:
        """The MIR tag of an operand the sequence stores stash."""
        if is_const_ref(operand):
            return fn.consts[const_index(operand)].typ
        current = self.fn
        if current is None:
            raise IRError("no function walk is active")
        ir_params: list[Dict[str, Any]] = tacc(self._ir_fn(current.name), "params")
        if operand < len(ir_params):
            p_type: Dict[str, Any] = tacc(tacc(ir_params, operand), "type")
            return _kind_tag(tacc(p_type, "kind"))
        if operand in self.slot_vid_set:
            return self._slot_tag(operand)
        return self._def_tag(operand)

    def _tuple_key_marker(self, fn: MirFunction, index: int) -> str:
        """The tuple-key class name a marked map op carries, or empty."""
        marker: str = fn.helpers.get(index, "")
        if marker.startswith("key "):
            return marker[len("key ") :]
        return ""

    def _stash_map_key_tag(self, fn: MirFunction, index: int, vid: int, tag: int, value: str, owning: bool) -> str:
        """Stash one map key, packing tuple keys into their runtime record.

        Packing borrows the tuple object: the record copies scalar fields
        and retains backing fields it copies. A consumable tuple temporary
        therefore dies immediately after packing, before the map operation
        can raise; a slot-owned tuple stays for the lane's ordinary scope
        teardown. The packed record itself is the runtime operation's
        ownership problem: stores transfer it into the row and probes are
        consumed inside the runtime, including raising paths.
        """
        class_name: str = self._tuple_key_marker(fn, index)
        if class_name != "":
            rec: str = self._pack_tuple_key(class_name, value)
            if vid in self._obj_consumable:
                self._release_obj_value(value)
            return self._stash_cell_tag(MIR_P, rec)
        if owning:
            return self._own_stash_cell_tag(tag, value)
        return self._stash_cell_tag(tag, value)

    def _stash_cell_tag(self, tag: int, value: str) -> str:
        """Stash one scalar/pointer value into a runtime cell, the direct
        path's `_stash_cell` shape for the non-str kinds this slice admits."""
        if tag == MIR_S:
            slot = self._mir_alloca("%ps.buf")
            length = self.tmp_reg()
            ptr = self.tmp_reg()
            self.line(f"{length} = extractvalue %ps.str {value}, 0")
            self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
            len_ptr = self.tmp_reg()
            data_ptr = self.tmp_reg()
            self.line(f"{len_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 0")
            self.line(f"store i64 {length}, ptr {len_ptr}")
            self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 1")
            self.line(f"store ptr {ptr}, ptr {data_ptr}")
            return slot
        llvm: str = _tag_llvm(tag)
        slot: str = self._mir_alloca(llvm)
        self.line(f"store {llvm} {value}, ptr {slot}")
        return slot

    def _own_stash_cell_tag(self, tag: int, value: str) -> str:
        """The owning-store twin of `_stash_cell_tag`: a str value the
        container keeps past the statement is retained, so the reference
        the store copies carries its own count (stage 2 of #2337)."""
        if tag == MIR_S:
            ptr = self.tmp_reg()
            self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
            self._abi_decl("ps_rt_str_retain", "void", ["ptr"])
            self.line(f"call void @ps_rt_str_retain(ptr {ptr})")
        return self._stash_cell_tag(tag, value)

    def _widen_str_slot(self, a1: int) -> str:
        """Read a str name slot: widen the `%ps.buf` cell to `%ps.str`."""
        return self._widen_str_cell(self.reg[a1])

    def _widen_str_cell(self, slot: str) -> str:
        """Widen one `%ps.buf` cell to a `%ps.str` value.

        Mirrors the direct path's `_widen_cell` for `str`: load the
        length and data pointer out of the cell, rebuild the aggregate
        with a zero count and flag, stage it through a `%ps.str` alloca,
        and let `ps_str_counts` refill the count and flags from the
        bytes. The staging alloca hoists out of non-entry blocks exactly
        like the direct path's.
        """
        length = self.tmp_reg()
        ptr = self.tmp_reg()
        self.line(f"{length} = load i64, ptr {slot}")
        data_ptr = self.tmp_reg()
        self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 1")
        self.line(f"{ptr} = load ptr, ptr {data_ptr}")
        first = self.tmp_reg()
        second = self.tmp_reg()
        third = self.tmp_reg()
        reg = self.tmp_reg()
        self.line(f"{first} = insertvalue %ps.str poison, i64 {length}, 0")
        self.line(f"{second} = insertvalue %ps.str {first}, ptr {ptr}, 1")
        self.line(f"{third} = insertvalue %ps.str {second}, i64 0, 2")
        self.line(f"{reg} = insertvalue %ps.str {third}, i32 0, 3")
        slot_ptr = self._mir_alloca("%ps.str")
        count_ptr = self.tmp_reg()
        flags_ptr = self.tmp_reg()
        self.line(f"store %ps.str {reg}, ptr {slot_ptr}")
        self.line(f"{count_ptr} = getelementptr %ps.str, ptr {slot_ptr}, i32 0, i32 2")
        self.line(f"{flags_ptr} = getelementptr %ps.str, ptr {slot_ptr}, i32 0, i32 3")
        self.line(f"call void @ps_str_counts(i64 {length}, ptr {ptr}, ptr {count_ptr}, ptr {flags_ptr})")
        final = self.tmp_reg()
        self.line(f"{final} = load %ps.str, ptr {slot_ptr}")
        # The read owns a reference (stage 2 of #2337): every consumption
        # release and scope-exit decref counts on the uniformity.
        final_ptr = self.tmp_reg()
        self.line(f"{final_ptr} = extractvalue %ps.str {final}, 1")
        self._abi_decl("ps_rt_str_retain", "void", ["ptr"])
        self.line(f"call void @ps_rt_str_retain(ptr {final_ptr})")
        return final

    def _emit_str_cmp(self, fn: MirFunction, dst: int, a1: int, a2: int, helper: str) -> None:
        """A str `==`/`!=`: the direct path's `ps_str_cmp` sequence.

        Both operands evaluate first (a const materializes, a slot read
        widens), then the result register is taken before the extract
        temporaries — the same `tmp()` order the direct emitter's
        `emit_compare` produces — and the sequence is `_buf_cmp`'s four
        extracts, the `ps_str_cmp` call, and the `icmp eq`/`ne` against
        0.
        """
        left = self.operand(fn, a1)
        right = self.operand(fn, a2)
        reg = self.tmp_reg()
        left_len = self.tmp_reg()
        left_ptr = self.tmp_reg()
        self.line(f"{left_len} = extractvalue %ps.str {left}, 0")
        self.line(f"{left_ptr} = extractvalue %ps.str {left}, 1")
        right_len = self.tmp_reg()
        right_ptr = self.tmp_reg()
        self.line(f"{right_len} = extractvalue %ps.str {right}, 0")
        self.line(f"{right_ptr} = extractvalue %ps.str {right}, 1")
        cmp = self.tmp_reg()
        self.line(f"{cmp} = call i32 @ps_str_cmp(i64 {left_len}, ptr {left_ptr}, i64 {right_len}, ptr {right_ptr})")
        pred = helper.rsplit("_", 1)[1]
        self.line(f"{reg} = icmp {pred} i32 {cmp}, 0")
        # The consumption rule of the rc-word discipline, the same one
        # the concat helper documents: the compare borrows both operands,
        # so the references the evaluation owned end when the result
        # exists. Without the pair a mapget-or-read feeding the compare
        # leaks one str reference per evaluation.
        self._abi_decl("ps_rt_str_release", "void", ["ptr"])
        for operand in (left, right):
            optr = self.tmp_reg()
            self.line(f"{optr} = extractvalue %ps.str {operand}, 1")
            self.line(f"call void @ps_rt_str_release(ptr {optr})")
        tset(self.reg, dst, reg)

    def _emit_str_contains(self, fn: MirFunction, dst: int, a1: int, a2: int, negated: bool) -> None:
        """A str `in`/`not in`: the direct path's `ps_str_find` sequence.

        `a1` is the haystack and `a2` the needle (the lowerer's operand
        order). The direct `emit_contains` evaluates the needle before
        the haystack — both already lowered — then emits the haystack's
        buffer parts, the needle's, the `ps_str_find` call and the
        `icmp sge`; `not in` adds the `xor i1` tail. The register order
        matches the direct `tmp()` sequence: found, flag, then the
        negation register.
        """
        needed: set[str] = self.needed
        needed.add("str")
        self.needed = needed
        hay = self.operand(fn, a1)
        needle = self.operand(fn, a2)
        hay_len, hay_ptr = self._buf_parts(hay)
        needle_len, needle_ptr = self._buf_parts(needle)
        found = self.tmp_reg()
        self.line(f"{found} = call i64 @ps_str_find(i64 {hay_len}, ptr {hay_ptr}, i64 {needle_len}, ptr {needle_ptr})")
        flag = self.tmp_reg()
        self.line(f"{flag} = icmp sge i64 {found}, 0")
        if negated:
            reg = self.tmp_reg()
            self.line(f"{reg} = xor i1 {flag}, true")
            tset(self.reg, dst, reg)
            return
        tset(self.reg, dst, flag)

    def operand(self, fn: MirFunction, operand: int) -> str:
        if is_const_ref(operand):
            const = fn.consts[const_index(operand)]
            # A bool const is the pool's own tag: the direct path spells it
            # `true`/`false`, and only a word const reads `ival` as-is. A
            # str const materializes as a `%ps.str` value.
            if const.typ == MIR_B:
                return "true" if const.ival else "false"
            if const.typ == MIR_S:
                return self._str_const(fn, const)
            return str(const.ival) if const.typ == MIR_W else _llvm_double(const.dval)
        if operand in self.reg:
            slot = self.reg[operand]
            if self._is_slot(operand):
                if self._slot_tag(operand) == MIR_S:
                    return self._widen_str_slot(operand)
                reg = self.tmp_reg()
                self.line(f"{reg} = load {_tag_llvm(self._slot_tag(operand))}, ptr {slot}")
                return reg
            return slot
        # A raw parameter read (the prologue store's source).
        return self.param_name(operand)

    def llvm_of(self, fn: MirFunction, operand: int) -> str:
        if is_const_ref(operand):
            return _tag_llvm(fn.consts[const_index(operand)].typ)
        if operand in self.slot_vid_set:
            return _tag_llvm(self._slot_tag(operand))
        if operand in self.reg and not self._is_slot(operand):
            # A value op result: infer its tag from the defining instr.
            return _tag_llvm(self._def_tag(operand))
        current = self.fn
        if current is None:
            raise IRError("no function walk is active")
        ir_params: list[Dict[str, Any]] = tacc(self._ir_fn(current.name), "params")
        if 0 <= operand < len(ir_params):
            # A raw parameter vid has no defining instruction; the slot
            # reuse in `mirlower` lets one reach `ret` directly.
            return _llvm_type(tacc(tacc(ir_params, operand), "type"))
        return "i64"

    def _def_tag(self, vid: int) -> int:
        index = self._dst_index.get(vid)
        if index is None:
            raise IRError(f"no definition of v{vid}")
        fn = self.fn
        if fn is None:
            raise IRError("no function walk is active")
        return _result_tag(fn, index)

    def _is_slot(self, vid: int) -> bool:
        return vid in self.slot_vid_set

    def param_name(self, vid: int) -> str:
        current = self.fn
        if current is None:
            raise IRError("no function walk is active")
        ir_fn = self._ir_fn(current.name)
        params: list[Dict[str, Any]] = tacc(ir_fn, "params")
        param: Dict[str, Any] = params[vid]
        pname: str = tacc(param, "name")
        return f"%{_param_reg(pname)}"

    def tmp_reg(self) -> str:
        nxt: int = self.tid + 1
        self.tid = nxt
        return f"%t{nxt}"

    def line(self, text: str) -> None:
        out: list[str] = self.out
        out.append(f"  {text}")
        self.out = out

    # ---- the entry points ----

    # ---- the entry points ----

    def emit_main(self, call: str, args: list[Any], library: bool) -> None:
        raise IRError("the MIR leaf slice does not emit a call entry yet")

    def emit_standalone(self, library: bool) -> None:
        raise IRError("the MIR leaf slice does not emit a standalone entry yet")

    def _abi_lines(self) -> list[str]:
        lines: list[str] = []
        for symbol, sig in self.abi_decls.items():
            ret: str = sig[0]
            params: list[str] = sig[1]
            rendered = ", ".join(params)
            lines.append(f"declare {ret} @{symbol}({rendered})")
        return lines


def _str_refs(lines: list[str]) -> list[int]:
    """The `@ps.str.N` indices a direct-emitted body references, in order.

    Every `string_value` materialization emits exactly one `ptr @ps.str.N`
    operand inside its `insertvalue` sequence, so the references in line
    order are the materializations in emission order — the sequence the
    MIR lane's str constants consume.
    """
    refs: list[int] = []
    marker = "@ps.str."
    for line in lines:
        pos = line.find(marker)
        if pos < 0:
            continue
        tail = line[pos + len(marker) :]
        digits = ""
        for ch in tail:
            if not ch.isdigit():
                break
            digits += ch
        refs.append(int(digits))
    return refs


def _kind_tag(kind: str) -> int:
    """The MIR tag an HIR type kind lowers to: the `_param_tag` spelling
    `mirlower` applies on the lowerer side, kept local so the emitter
    reads no lowerer internals."""
    if kind == "float":
        return MIR_D
    if kind == "bool":
        return MIR_B
    if kind in ("str", "bytes"):
        return MIR_S
    if (
        kind == "list"
        or kind == "dict"
        or kind == "class"
        or kind == "union"
        or kind == "buffer"
        or kind == "iter"
        or kind == "bytearray"
    ):
        return MIR_P
    return MIR_W


def _tag_llvm(tag: int) -> str:
    """The LLVM spelling of a MIR tag: w -> i64, b -> i1, d -> double,
    s -> the `%ps.str` aggregate, p -> ptr."""
    if tag == MIR_D:
        return "double"
    if tag == MIR_B:
        return "i1"
    if tag == MIR_S:
        return "%ps.str"
    if tag == MIR_P:
        return "ptr"
    return "i64"


def _mem_llvm(tag: int) -> str:
    """The LLVM spelling of a MIR tag at rest in a name slot: a str narrows
    to the 16-byte `%ps.buf` prefix the runtime cells carry; every other
    tag is its SSA spelling."""
    if tag == MIR_S:
        return "%ps.buf"
    return _tag_llvm(tag)


def _result_tag(fn: MirFunction, i: int) -> int:
    """The result tag of the value an instruction defines.

    Only a `MIR_COPY` carries its tag out of band (in `arg2`, or beside a
    helper name); every other value op takes its tag from the vocabulary's
    result-type table, so a compare is a `MIR_B` (i1) and a word op is a
    `MIR_W` whatever its operands happen to be.
    """
    op = fn.ops[i]
    if op == MIR_COPY:
        return copy_result_type(fn, i)
    if op == MIR_CALL:
        return fn.arg2[i]
    if op == MIR_SEQGET:
        return fn.arg3[i] if i < len(fn.arg3) else MIR_W
    if op == MIR_MAP_GET:
        return fn.arg3[i] if i < len(fn.arg3) else MIR_W
    if op == MIR_GETATTR:
        return fn.arg3[i] if i < len(fn.arg3) else MIR_W
    if op == MIR_RETLOD:
        # The propagated-return load's true tag rides arg2.
        return fn.arg2[i]
    tag: int = op_result_type(op)
    if tag < 0:
        raise IRError(f"no result tag for op {op}")
    return tag


def _llvm_of(fn: MirFunction, operand: int) -> str:
    if is_const_ref(operand):
        const: MirConst = fn.consts[const_index(operand)]
        return _tag_llvm(const.typ)
    return "i64"


def _llvm_of_dst(fn: MirFunction, dst: int) -> str:
    return "i64"


def emit_llvm_mir(
    module: Dict[str, Any],
    call: str | None = None,
    args: list[Any] | None = None,
    standalone: bool = False,
    debug_info: bool = False,
    library: bool = False,
    binding: bool = False,
    wasm: bool = False,
) -> str:
    """The MIR lane's `emit_llvm`. Same contract, same bytes, opt-in only."""
    assert_same_cpython(module)
    if _name_list(module, "fences"):
        raise IRError("refusing to emit LLVM while fences are present")
    # boxed:begin
    # The island top level (issue #613) has no MIR lane: the module body
    # runs island-side, so the program is the island seed alone. The MIR
    # lane falls through to the direct emitter's island-only shape, the
    # same bytes `PYSC_MIR=0` produces.
    fallback = _opt_module_fallback(module)
    if (
        fallback is not None
        and _opt_str_or_none(fallback, "moduleTopLevel") == "island"
        and call is None
        and not (library or binding)
    ):
        dwarf = DwarfEmitter(_opt_str(module, "sourceFile")) if debug_info else None
        # The branch only fires with library and binding both off, which
        # are the Emitter defaults, so no visibility flags are set here.
        island_emitter = Emitter(module, dwarf, wasm=wasm)
        return island_emitter.emit_top_island()
    # boxed:end
    source_file: str = tacc(module, "sourceFile")
    dwarf = DwarfEmitter(source_file) if debug_info else None
    emitter: MirEmitter = MirEmitter(module, dwarf, wasm=wasm)
    call_args: list[Any] = []
    if args is not None:
        call_args = args
    return emitter.emit(call, call_args, standalone, library, binding)
