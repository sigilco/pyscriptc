# Exception-region teardown spike - the try/except container leak

Status: spike output, evidence and design options. No implementation commitment.
Feeds: #2330 (stage-3 frontier: try/except containers, ~2.6 MB per 20k rounds on the census shapes).

## 1. The measurement

Verified on master c3faa673 with the smallest possible shape (a 3-int list constructed inside a try body, no exception ever raised):

```
20k rounds: 4096 KB max RSS
40k rounds: 6512 KB max RSS
```

~120 bytes leaked per round with zero exceptions in flight. The exceptional path is strictly worse. This is not an edge case shape: try/except around parsing and conversion is everyday Python, and the frontier census already measured it at 2.6 MB per 20k rounds on realistic composites.

## 2. The mechanism (why the leak is structural, not a missing entry)

Try bodies are outlined: the direct emitter extracts each try body into a synthetic `ps.try.N` function, and the parent calls it through `ps_try_call(outline, env, flow)` where env is a `[N x ptr]` array of pointers to the parent's slots (the `MIR_TRYPACK` instruction) and flow is the nonlocal-exit channel. Verified in the MIR of the probe above: `v13:p = trypack acc xs` then `v14:w = trycall v13 ps.try.0`.

The interaction that defeats counting:

1. Variables assigned inside the try are hoisted: `xs` lives in a parent-function slot, and the construction inside the outline stores through the env pointer. To the parent's escape analysis the store is invisible (it happens in another function through a pointer array); to the outline's analysis the slot is borrowed memory it does not own. Neither side counts the construction.
2. Even if the store were visible, the teardown walk in the parent runs at scope exit in straight-line code. An exceptional exit does not pass through it: `ps_try_call` returns the flow code and the dispatch jumps to handlers or re-raises, bypassing whatever release sequence the normal path carries.
3. The borrow-kernel cannot rescue the shape: the env array is a variadic pack of raw pointers, not a typed parameter list the interprocedural analysis can prove positions for.

So unlike every leak the counting waves fixed this year, this one is not a missing table entry or admission gap. It is a structural mismatch between the exception-lowering architecture (outlining plus env pointers) and the ownership architecture (per-function escape analysis plus straight-line scope-exit teardown).

## 3. Design options, honestly compared

### Option A: region-aware teardown in the parent (count the try region as a scope)

Track which slots are live-in-the-region at each trycall; on every flow exit path (normal, handled, re-raise) emit the release walk for exactly the containers constructed since region entry. Cost: the analysis must understand region entry/exit as scope boundaries - new MIR-level machinery but no restructuring of the try lowering. Risk: the env-pointer store invisibility remains - the parent still cannot see which constructions happened inside. Would need the outline to write back ownership provenance, which is most of the complexity of option B without its cleanliness.

### Option B: count inside the outlines as ordinary functions (make outlining invisible to ownership)

Treat each `ps.try.N` as what it already is - a function - and make the ownership analysis see through the env pack: the slots it names are the parent's, the stores through them are stores to those slots. Concretely: teach the escape scan that a trypack pointer at index i aliases parent slot s_i, so a construction stored through it counts as a construction-store of s_i in the parent at the trycall point. Then normal counting applies on every exit path the parent already distinguishes. Cost: alias reasoning in the escape scan, plus ordering - the teardown must run on all four flow exits (fall-through, return, handled, re-raise), which is real emission surgery in the tryne/tryicmp dispatch. This is the correct-shape fix: no new runtime machinery, no semantic divergence, and the outlined form survives.

### Option C: stop outlining (inline try bodies into the parent CFG)

Flatten the outline back into the parent with explicit exceptional edges. The escape analysis then just works - it already understands branches and merges. Cost: rewrites the exception lowering wholesale (setjmp/longjmp flow is deeply tied to the outline shape on wasm, and the trypack exists precisely because outlining was the tractable lowering). Highest risk, highest blast radius, and throws away a working architecture to avoid teaching the analysis one aliasing fact.

### Recommendation

Option B, staged: (1) the aliasing fact first - trypack index i aliases the named slot - which by itself lets the parent see construction-stores and fixes the no-exception case (the common one by far); (2) teardown emission on the handled/re-raise flow exits second, which fixes the exceptional paths. Stage 1 is independently shippable and covers the majority of real programs (try bodies that usually succeed). Estimated at the wave cadence: days for stage 1, about a week for stage 2, dominated by validation.

## 4. What this spike did not resolve

- Whether the flow-slot channel can ever carry a partially-constructed object across the exceptional boundary (the raise-in-constructor shape) - needs a dedicated probe when stage 2 starts.
- Interaction with `finally`: finally bodies are outlined the same way and inherit every fact above, but the re-raise-through-finally ordering needs its own measurement before stage 2 is scoped.
- The trypack's return-slot trailing entry (non-void functions) aliases too; whether return-value ownership needs a fourth kind of position in the analysis.
