"""diffnative: the difflib SequenceMatcher core, compile-native in both worlds.

The third stdlib-adjacent lane (#1920: aws-cli/tox diff their error output
through difflib). The core algorithm - longest contiguous match, opcodes,
unified diff - is integer-indexed dynamic programming over strings, the
typed-transform shape.

Scope: line-oriented comparison (the diff use case), SequenceMatcher's
opcode contract, unified_diff output. Autojunk and the char-level fast
paths are out of v1 - the heuristic layer, not the semantics.
"""

from __future__ import annotations

import sys


class Match:
    """One matching block: a[starta:starta+size] == b[startb:startb+size]."""

    starta: int
    startb: int
    size: int

    def __init__(self, starta: int, startb: int, size: int) -> None:
        self.starta = starta
        self.startb = startb
        self.size = size


def _line_index(b: list[str]) -> tuple[list[str], list[list[int]]]:
    """The b2j table as parallel arrays: distinct lines, each with its
    position list. Linear scan lookup - honest for diff-sized inputs."""
    lines: list[str] = []
    positions: list[list[int]] = []
    j = 0
    for line in b:
        found = -1
        k = 0
        for existing in lines:
            if existing == line:
                found = k
                break
            k += 1
        if found < 0:
            lines.append(line)
            positions.append([j])
        else:
            positions[found].append(j)
        j += 1
    return lines, positions


def find_longest_match(a: list[str], b: list[str], alo: int, ahi: int, blo: int, bhi: int) -> Match:
    """SequenceMatcher.find_longest_match: the longest contiguous block
    in a[alo:ahi] that appears in b[blo:bhi], leftmost in a then b."""
    lines, positions = _line_index(b)
    best_a = alo
    best_b = blo
    best_size = 0
    # lengths of longest matching suffixes ending at each b position,
    # one rolling row of the dp table
    row: list[int] = []
    for _ in b:
        row.append(0)
    i = alo
    while i < ahi:
        newrow: list[int] = []
        for _ in b:
            newrow.append(0)
        # positions of a[i] within b
        idx = -1
        k = 0
        for line in lines:
            if line == a[i]:
                idx = k
                break
            k += 1
        if idx >= 0:
            for j in positions[idx]:
                if j < blo or j >= bhi:
                    continue
                length = 1
                if j > 0 and row[j - 1] > 0:
                    length = row[j - 1] + 1
                # only counts when the match stays inside the windows
                if i - length + 1 < alo:
                    length = i - alo + 1
                newrow[j] = length
                if length > best_size:
                    best_a = i - length + 1
                    best_b = j - length + 1
                    best_size = length
        row = newrow
        i += 1
    return Match(best_a, best_b, best_size)


def _matches_rec(a: list[str], b: list[str], alo: int, ahi: int, blo: int, bhi: int, out: list[Match]) -> None:
    """The recursive halving of get_matching_blocks."""
    m = find_longest_match(a, b, alo, ahi, blo, bhi)
    if m.size == 0:
        return
    if alo < m.starta and blo < m.startb:
        _matches_rec(a, b, alo, m.starta, blo, m.startb, out)
    out.append(m)
    if m.starta + m.size < ahi and m.startb + m.size < bhi:
        _matches_rec(a, b, m.starta + m.size, ahi, m.startb + m.size, bhi, out)


def get_matching_blocks(a: list[str], b: list[str]) -> list[Match]:
    """SequenceMatcher.get_matching_blocks: the matching blocks ascending,
    ending with the (len(a), len(b), 0) sentinel exactly like upstream."""
    out: list[Match] = []
    _matches_rec(a, b, 0, len(a), 0, len(b), out)
    # upstream collapses adjacent matches
    collapsed: list[Match] = []
    for m in out:
        n = len(collapsed)
        if n > 0:
            last = collapsed[n - 1]
            if last.starta + last.size == m.starta and last.startb + last.size == m.startb:
                collapsed[n - 1] = Match(last.starta, last.startb, last.size + m.size)
                continue
        collapsed.append(m)
    collapsed.append(Match(len(a), len(b), 0))
    return collapsed


class Op:
    """One opcode: tag, a[alo:ahi], b[blo:bhi]."""

    tag: str
    alo: int
    ahi: int
    blo: int
    bhi: int

    def __init__(self, tag: str, alo: int, ahi: int, blo: int, bhi: int) -> None:
        self.tag = tag
        self.alo = alo
        self.ahi = ahi
        self.blo = blo
        self.bhi = bhi


def get_opcodes(a: list[str], b: list[str]) -> list[Op]:
    """SequenceMatcher.get_opcodes: the edit script, upstream's exact
    boundary arithmetic."""
    out: list[Op] = []
    ai = 0
    bj = 0
    for m in get_matching_blocks(a, b):
        tag = ""
        if ai < m.starta and bj < m.startb:
            tag = "replace"
        elif ai < m.starta:
            tag = "delete"
        elif bj < m.startb:
            tag = "insert"
        if tag != "":
            out.append(Op(tag, ai, m.starta, bj, m.startb))
        ai = m.starta + m.size
        bj = m.startb + m.size
        if m.size > 0:
            out.append(Op("equal", m.starta, ai, m.startb, bj))
    return out


def _format_range(start: int, stop: int) -> str:
    """difflib's _format_range_unified: `start,length`, bare start for
    length 1, and empty ranges begin at the line just before."""
    beginning = start + 1
    length = stop - start
    if length == 1:
        return str(beginning)
    if length == 0:
        beginning -= 1
    return str(beginning) + "," + str(length)


def unified_diff(a: list[str], b: list[str], fromfile: str, tofile: str, n: int) -> list[str]:
    """difflib.unified_diff, a faithful port of the grouping algorithm:
    leading/trailing equal runs trim to n lines of context, an equal run
    longer than 2n splits the hunk."""
    ops = get_opcodes(a, b)
    if len(ops) == 0:
        ops = [Op("equal", 0, 1, 0, 1)]
    first_op = ops[0]
    if first_op.tag == "equal":
        sa = first_op.alo
        sb = first_op.blo
        if first_op.ahi - n > sa:
            sa = first_op.ahi - n
        if first_op.bhi - n > sb:
            sb = first_op.bhi - n
        ops[0] = Op("equal", sa, first_op.ahi, sb, first_op.bhi)
    last_op = ops[len(ops) - 1]
    if last_op.tag == "equal":
        ea = last_op.ahi
        eb = last_op.bhi
        if last_op.alo + n < ea:
            ea = last_op.alo + n
        if last_op.blo + n < eb:
            eb = last_op.blo + n
        ops[len(ops) - 1] = Op("equal", last_op.alo, ea, last_op.blo, eb)

    nn = n + n
    out: list[str] = []
    group: list[Op] = []
    groups: list[list[Op]] = []
    for op in ops:
        if op.tag == "equal" and op.ahi - op.alo > nn:
            cuta = op.alo + n
            cutb = op.blo + n
            if cuta > op.ahi:
                cuta = op.ahi
            if cutb > op.bhi:
                cutb = op.bhi
            group.append(Op(op.tag, op.alo, cuta, op.blo, cutb))
            groups.append(group)
            group = []
            ta = op.ahi - n
            tb = op.bhi - n
            if ta < op.alo:
                ta = op.alo
            if tb < op.blo:
                tb = op.blo
            group.append(Op(op.tag, ta, op.ahi, tb, op.bhi))
        else:
            group.append(op)
    if len(group) > 0 and not (len(group) == 1 and group[0].tag == "equal"):
        groups.append(group)

    if len(groups) == 0:
        # upstream emits nothing at all - not even the header lines -
        # when the inputs are identical
        return out
    out.append("--- " + fromfile)
    out.append("+++ " + tofile)
    for g in groups:
        first = g[0]
        last = g[len(g) - 1]
        out.append("@@ -" + _format_range(first.alo, last.ahi) + " +" + _format_range(first.blo, last.bhi) + " @@")
        for op in g:
            if op.tag == "equal":
                i = op.alo
                while i < op.ahi:
                    out.append(" " + a[i])
                    i += 1
                continue
            if op.tag == "replace" or op.tag == "delete":
                i = op.alo
                while i < op.ahi:
                    out.append("-" + a[i])
                    i += 1
            if op.tag == "replace" or op.tag == "insert":
                j = op.blo
                while j < op.bhi:
                    out.append("+" + b[j])
                    j += 1
    return out


def main(argv: list[str]) -> int:
    """CLI receipt: opcodes + unified diff of the probe pair."""
    a = ["one", "two", "three", "four", "five"]
    b = ["one", "two", "3", "four", "six"]
    if len(argv) > 2:
        a = argv[1].split(",")
        b = argv[2].split(",")
    for m in get_matching_blocks(a, b):
        print("match", m.starta, m.startb, m.size)
    for op in get_opcodes(a, b):
        print("op", op.tag, op.alo, op.ahi, op.blo, op.bhi)
    for line in unified_diff(a, b, "a.txt", "b.txt", 3):
        print("diff", line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
