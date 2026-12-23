# SPDX-License-Identifier: Apache-2.0
"""Draft-contract inference for migration adoption (host-side tooling).

The adoption cost the industrial verification literature names first is
specification writing: teams do not author contracts, they abandon them.
This module attacks that cost for the standard-Python-3 migration path:
scan one already-typed module, read how annotated parameters are actually
used, and emit draft `requires` clauses the team reviews instead of
authors. The drafts are suggestions as data — nothing rewrites source —
and every suggestion names the usage line that justifies it, so review is
a per-line accept/drop decision, not trust in the tool.

Inference rules, v1 (deliberately conservative: a suggestion must be
justified by a use the verifier's own vocabulary can express — comparisons,
arithmetic, boolean operators, len() of a list parameter):

- an int-typed parameter used as the divisor of `/`, `//` or `%` suggests
  `requires(<name> != 0)`: the mir lane traps ZeroDivisionError, so the
  precondition is semantic, not cosmetic;
- an int-typed parameter indexing a list-typed parameter suggests
  `requires(0 <= <name> and <name> < len(<container>))`: the boundary
  condition the mir lane checks at runtime and the verifier can then
  discharge;
- an int-typed parameter passed as the stop argument of `range(<name>)`
  in a loop whose body indexes a list parameter with the loop variable
  suggests `requires(<name> <= len(<container>))`: the shape of the
  dominant iteration idiom, and the clause that makes the loop body's
  indexing provable end to end.

Everything else is silence, not a guess: rules only fire on shapes the
verifier reads, and a shape the rules do not know produces no output.
Host-side tooling: not part of the compilable kernel.
"""

from __future__ import annotations

import ast

_CONTRACT_INFER_VERSION = 1


class Suggestion:
    """One draft contract: the clause, the kind of evidence, the lines."""

    function: str
    clause: str
    rule: str
    evidence_line: int

    def __init__(self, function: str, clause: str, rule: str, evidence_line: int) -> None:
        self.function = function
        self.clause = clause
        self.rule = rule
        self.evidence_line = evidence_line


def _annotation_name(node: ast.expr | None) -> str:
    """The plain spelling of a simple annotation, or '' when not simple."""

    if node is None:
        return ""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        return node.value.id
    return ""


class _ParamUse(ast.NodeVisitor):
    """Collects how one function body uses its int/list parameters."""

    def __init__(self, int_params: list[str], list_params: list[str]) -> None:
        self.int_params = int_params
        self.list_params = list_params
        self.divisor_uses: list[tuple[str, int]] = []
        self.index_uses: list[tuple[str, str, int]] = []
        self.range_index_loops: list[tuple[str, str, int]] = []

    def visit_BinOp(self, node: ast.BinOp) -> None:
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            if isinstance(node.right, ast.Name) and node.right.id in self.int_params:
                self.divisor_uses.append((node.right.id, node.lineno))
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if (
            isinstance(node.value, ast.Name)
            and node.value.id in self.list_params
            and isinstance(node.slice, ast.Name)
            and node.slice.id in self.int_params
        ):
            self.index_uses.append((node.slice.id, node.value.id, node.lineno))
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        # for v in range(N): ... body uses xs[v] with xs a list parameter
        if (
            isinstance(node.iter, ast.Call)
            and isinstance(node.iter.func, ast.Name)
            and node.iter.func.id == "range"
            and len(node.iter.args) == 1
            and isinstance(node.iter.args[0], ast.Name)
            and node.iter.args[0].id in self.int_params
            and isinstance(node.target, ast.Name)
        ):
            bound = node.iter.args[0].id
            loopvar = node.target.id
            for stmt in ast.walk(node):
                if (
                    isinstance(stmt, ast.Subscript)
                    and isinstance(stmt.value, ast.Name)
                    and stmt.value.id in self.list_params
                    and isinstance(stmt.slice, ast.Name)
                    and stmt.slice.id == loopvar
                ):
                    self.range_index_loops.append((bound, stmt.value.id, node.lineno))
                    break
        self.generic_visit(node)


def infer_contracts(source: str, filename: str = "<infer>") -> list[Suggestion]:
    """Draft requires clauses for every annotated function in one module.

    `source` is ordinary Python 3 (the migration input: standard typed
    Python, not yet pyscriptc-shaped). Parse errors propagate as
    SyntaxError — the input must at least parse.
    """

    del filename  # the suggestions key on function names, not the path
    tree = ast.parse(source)
    out: list[Suggestion] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        int_params: list[str] = []
        list_params: list[str] = []
        args = node.args.args + node.args.posonlyargs + node.args.kwonlyargs
        for arg in args:
            kind = _annotation_name(arg.annotation)
            if kind == "int":
                int_params.append(arg.arg)
            elif kind in ("list", "List"):
                list_params.append(arg.arg)
        if not int_params:
            continue
        uses = _ParamUse(int_params, list_params)
        uses.visit(node)
        seen: set[str] = set()
        drafts: list[tuple[str, str, int]] = []
        for name, line in uses.divisor_uses:
            drafts.append((f"requires({name} != 0)", "divisor-nonzero", line))
        for index, container, line in uses.index_uses:
            drafts.append(
                (
                    f"requires(0 <= {index} and {index} < len({container}))",
                    "index-in-range",
                    line,
                )
            )
        for bound, container, line in uses.range_index_loops:
            # Negative bounds are semantically fine (the loop body never
            # runs); the provable half is the upper one. Both halves are
            # spelled so the verifier reads the full domain.
            drafts.append((f"requires(0 <= {bound} and {bound} <= len({container}))", "range-bound", line))
        for clause, rule, line in drafts:
            if clause in seen:
                continue
            seen.add(clause)
            out.append(Suggestion(node.name, clause, rule, line))
    return out


def render_suggestions(suggestions: list[Suggestion]) -> str:
    """The review surface: one line per draft, grouped in source order.

    Format: `<function>:<evidence line>: <clause>  # rule`. Paste the
    clause at the head of the function body (after the docstring), under
    `from pyscriptc.contracts import requires` — or drop it. The evidence
    line is where the justifying use sits.
    """

    lines: list[str] = []
    for suggestion in suggestions:
        lines.append(f"{suggestion.function}:{suggestion.evidence_line}: {suggestion.clause}  # {suggestion.rule}")
    return "\n".join(lines)


def contract_infer_version() -> int:
    """The rule-vocabulary version: bumps when rules change meaning."""

    return _CONTRACT_INFER_VERSION
