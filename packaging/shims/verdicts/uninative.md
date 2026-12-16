# uninative: the unidecode lane verdict

beets' dependency lane — and the compile-time-data showcase: 47,616
transliteration entries embedded as literal tables in the flat
parallel-array shape the llmclient catalog proved. **The whole package
compiles into the static binary; 3,000 random codepoints across the
unicode sweep agree with real unidecode exactly, byte-identical both
worlds.**

## What the lane proves

1. **Compile-time data at scale works.** 186 non-empty blocks × 256
   entries of string literals materialize into a 6.9MB static binary.
   The compile cost is real (~33s on an 8-core box — a compiler-perf
   data point, the biggest literal corpus embedded so far) but the
   binary is instant at runtime: zero I/O, zero table loading.
2. **The distillation shape generalizes**: any PyPI package whose value
   is a big static table (unidecode, slugify data, unicode categories)
   ports by distilling tables into flat arrays + stride indexing, no
   compiler work.
3. beets' `unidecode` import respells 1:1.

## Lane recipes surfaced

- **Homogeneous literal types only**: upstream's `None`-for-unassigned
  mixed with strings fences the list materializer (PS1003) — distill to
  a uniform type (empty string) at generation time.
- **Stride alignment**: upstream tables run 255 entries with direct
  positional indexing; a flat 256-stride layout must pad, or every
  block after the first short one reads shifted (the 'Zmmthxkle'
  corruption).
- **Oracle validation pays**: the corruption was invisible in the
  latin-1 smoke (`Æüme` correct) and only the unicode sweep caught it.
