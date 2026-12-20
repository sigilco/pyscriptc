# Memory-management microbenchmarks

The measurements behind `docs/superpowers/plans/arc-port-design.md` (issue #2327)
and the #1861 spike:

- `arcbench.c` / `arcbench2.c` — the spike's allocation-heavy and dense-copy shapes
  (the 65–78% inversion and the 0.3–2.8% non-atomic bound).
- `arcatomic.c` — the threading-decision microbenchmark: base vs non-atomic vs
  atomic (seq_cst and ARC orderings) refcount traffic on the dense-copy shape.
  Verdict: atomic RMW is ~28x the non-atomic cost on x86-64 regardless of ordering.
- `arcbiased.c` — the biased-refcounting variant: owner-branch fast path costs
  ~1.1–1.3x the non-atomic traffic.
- `leakproof.py` — the RSS-plateau decision-gate workload: leaks ~887 MB/s today;
  stage 2 must make its RSS plateau.

Build and run: `gcc -O2 -o /tmp/arcatomic arcatomic.c && /tmp/arcatomic` (same for
`arcbiased`). Times are best-of-5 on the box that measured the design doc's table;
absolute numbers vary by host, the ratios are the evidence.
