# Spike: self-hosting fence-family estimator (2026-12-19)

## Question
Of the fences gating the top-10 critical-path modules, how many fall with the
migration tail vs mechanical work vs genuine architectural dynamism?
(The B2 estimator from the dist-plan, run against the fresh assess json.)

## Measured classification — 1,425 fences across the top-10 modules

| share | fence family | class |
|---|---|---|
| **821 (58%)** | "a dict of any cannot box into the dynamic value sum" | **migration tail** — heterogeneous dict values ARE the legacy IR node representation; typed construction eliminates the shape |
| **258 (18%)** | `os.environ` not in the lowered subset | **bounded stdlib gap** — the compiler reads env flags pervasively; needs either the os.environ read subset lowered (small) or config injection. User-program leverage never touches this — self-hosting-specific |
| 127 (9%) | dict entries must have one key/one value type | mixed: partially migration (typed nodes), partially genuine typing work on compiler data structures |
| 101 (7%) | missing return annotations | **purely mechanical** — annotate the functions, no design at all |
| 81 (6%) | annotations naming `ast.FunctionDef` et al — types not lowered | bounded-architectural: the compiler's parse layer manipulates CPython AST types; needs the ast type surface lowered or the layer isolated |
| ~20 (1.5%) | conditional-across-types, class-body assigns, misc | small, case-by-case |
| **7 (0.5%)** | true reflection (runtime getattr, type() reads) | genuinely dynamic — but negligible |

## Verdict — strong positive feasibility signal

- **~65-75% of the critical-path fences are migration tail + mechanical +
  one bounded stdlib addition.** Not death-by-a-thousand-cuts, and not
  architecture either: a finite, classifiable program.
- The genuinely-dynamic reflection surface is 0.5% — the compiler is NOT a
  dynamic program wearing a static costume; it is a static program written
  in untyped idioms.
- Sequencing confirmed with sharper teeth: migration-tail completion first
  (58% directly), mechanical annotation pass (7%, trivially parallelizable),
  os.environ read-subset lowering (18% — and note this also benefits USER
  programs, a small census win), ast-type surface decision last (6%).
- The brute-force question from B1 is answered: no brute force needed. The
  families are few, regimented, and mostly already-planned work.
