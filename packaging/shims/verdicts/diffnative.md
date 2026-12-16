# diffnative: the difflib lane verdict

The third stdlib-adjacent lane (#1920: aws-cli/tox diff error output).
**The SequenceMatcher core - longest contiguous match dp, matching-block
halving, opcodes, unified_diff hunking - is integer/string dynamic
programming, zero compiler work, byte-identical both worlds, and
oracle-exact against real difflib on a 200-case random fuzz battery
including the grouped-hunk edge cases (context trimming, 2n gap
splitting, empty-output for identical inputs).**

## Scope

Line-oriented comparison (the diff use case), autojunk OFF — the junk
heuristic is a layer a caller adds, not semantics. `find_longest_match`
uses the rolling-row dp with window clamping; `_line_index` is parallel
arrays with linear scan, honest for diff-sized inputs.

## Lane recipes surfaced

- **Port the upstream algorithm, don't reinvent it**: the first
  hand-rolled hunking logic disagreed with difflib on context trimming;
  the faithful port of `get_grouped_opcodes` converged to byte-exact in
  one iteration. For stdlib-shaped lanes the oracle IS the spec.
- **Upstream edge semantics matter**: identical inputs emit nothing at
  all (not even headers) — the header lines are inside the group loop
  upstream. The fuzz battery catches these.
