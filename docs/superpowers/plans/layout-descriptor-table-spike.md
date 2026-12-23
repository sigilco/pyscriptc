# Layout descriptor table spike - tuples, class instances, iterator records on one walker

Status: spike output, design recommendation only. No implementation commitment.
Feeds: #2330 (stage-3 generalized ARC), the owner's open design questions on layout-id space and `__del__` timing.

## 1. Why this spike exists

The stage-3 frontier is not ARC logic but object-model completion: tuples, class instances, and compiler-internal iterator records have no rc-integrated teardown path. The measured cost of the gap (20k-round growth, post wave-4 master): reversed/iter materialization ~6.8 MB, dict.items pairs ~13.7 MB, tuple keys ~11.3 MB. The question this spike answers: is there one mechanism that covers all three families, and what exactly does it cost?

Answer: yes - a universal layout-descriptor table in the runtime, one walker interpreting it, and every object family registered once. The details below are the evidence and the design.

## 2. Current state inventory (verified against master c3faa673)

- `ps_obj_release` (ps_rt.c ~1527) dispatches on the rc word's layout id with a hardcoded if-chain: `PS_LAYOUT_LIST` walks seq cells, `PS_LAYOUT_DICT` walks map rows. Every other layout leaks deliberately, the leak-safe direction.
- The walkers key on per-container tags (`cell_kind` 0/1/2 on PsSeq, `val_kind` on PsMap) written at construction from the static type. This is already a rudimentary descriptor system - it is just per-family, hand-coded, and unable to describe heterogeneous layouts.
- Layout ids are fixed small integers in ps_rc.h: STR=1, INT=2, FLOAT=3, LIST=4, DICT=5, SET=6, TUPLE=7, BYTES=8, BOOL=9, USER_BASE=16. TUPLE has an id reserved but no object carries it yet. User classes count from USER_BASE with compiler-assigned numbers.
- Class instances allocate with raw `ps_alloc` and never write an rc word at all (restlower class construction), so they cannot even enter the dispatch today.
- Iterator records (reversed/iter) are class instances of compiler-internal synthetic classes (restlower/_iterators.py): {seq, idx} for sequences. They inherit the class-instance problem wholesale.
- dict.items pairs lower through tuple machinery that has no rc integration; tuple dict keys use the ps_tuple_key record family (key_kind 4), its own ad-hoc layout.

## 3. The design

### 3.1 The descriptor

One runtime-visible struct per layout:

```
field_count: u8
fields: array of {offset: u16, kind: u8}
kind: 0 scalar (no memory), 1 str/bytes backing (release at data - 8),
      2 object pointer (recursive release), 3 weak/borrowed pointer (no release)
```

Plus per-layout: total allocation size (or a size function for var-length families), and the constructor-time flags the family needs.

### 3.2 The table

A static registry indexed by layout id: `ps_layouts[layout]` -> descriptor pointer. Built-in families register at compile time (constant tables emitted into the runtime or the program); user classes register one descriptor per class, emitted by the compiler next to the class's vtable/shape tables - the compiler already knows every field's static type, which is exactly the information the walker needs.

### 3.3 The walker

`ps_obj_release` becomes: read layout id, look up descriptor, for each field of kind 1 release the backing, kind 2 recurse, then free. One loop replaces the per-family hand-written walks for every family that is a record of fields. PsSeq/PsMap stay custom-walked (their variable-length cell arrays are not a fixed field layout) but register a custom-walk hook in the same table, unifying the dispatch: the table entry is either a field descriptor or a custom walker function pointer.

### 3.4 How each family rides it

- Tuples: one descriptor per arity-x-kind combination is impossible statically, so tuples carry a small dynamic descriptor: allocate with a per-tuple kinds array, the walker reads the array. Cost: one extra pointer per tuple. Alternative evaluated below (section 4).
- Class instances: the compiler emits one static descriptor per class next to the class tables, assigns the layout id from USER_BASE, construction writes the rc word (the one-line change with wide blast radius - see risks).
- Iterator records: do NOT need the class machinery at all. Adversarial simplification validated in the spike: make iter state a first-class runtime shell type `ps_iter` with its own layout id and rt accessors (ps_iter_new/ps_iter_next/ps_iter_done). The records are compiler-internal; no user-visible layout contract exists. mirlower emits rt calls instead of field reads. This removes the need for generalized container-typed-field support in user classes for the iterator slice specifically - the riskiest generalization in the original plan.

## 4. Adversarial evaluation: tuples as PsSeq

The strongest shortcut candidate: represent tuple_N as a PsSeq with fixed length, reusing the entire container counting machinery (cell_kind tags, teardown walk, iteration) for zero new layout design. Honest assessment:

- Wins: zero new walker code; cell_kind machinery already handles str/object members; iteration and indexing already exist.
- Costs: PsSeq header is ~80 bytes plus the index fields vs a minimal tuple header of ~24; tuple-key hashing/equality (ps_tuple_key) already exists separately and would need reconciliation, not deletion; type identity must remain distinguishable for repr/isinstance-shaped behavior ((1, 2) must repr as a tuple), so a layout or tag bit is still needed.
- Verdict: not worth it. The memory overhead is real but secondary; the killer is that tuple-key records already exist as a parallel implementation and unifying them onto PsSeq is its own migration. The descriptor table subsumes tuples for less total work. Keep tuples on the descriptor plan.

## 5. The layout-id space question (owner decision input)

The open question posted on #2330: how user-class layout ids are assigned without colliding across compilation units and the runtime. Options analyzed:

1. Compiler-assigned small integers from USER_BASE (today's reservation): simple, but ids are per-program - fine because pyscriptc is whole-program compiled; there is no separate compilation unit boundary across which objects travel. Recommendation: keep it, no change needed.
2. Runtime registration with dynamic ids: needed only if objects cross a shared-library boundary (the libpyscriptc exports lane). Not needed for 0.13.
3. The frozen bit + immortal pattern already handles constants; descriptors do not interact with it.

Recommendation: option 1 stands. The real design work is not id assignment but descriptor emission - and that is compiler-side, where all the type information already lives.

## 6. The `__del__` timing question (owner decision input)

CPython runs finalizers at refcount zero; the subset currently has no __del__ support. The descriptor table makes the hook point obvious (the walker, pre-free). Recommendation: defer __del__ entirely to post-0.13; it interacts with the cycle collector's resurrection semantics and buys nothing for the memory program's acceptance. Document the hook point in the walker so the insertion point is ready.

## 7. Risks and the honest cost

- The construction-write of the rc word for class instances is one line with a wide blast radius: every instance suddenly enters the dispatch, and every path that treats instances as immortal-by-absence must be audited. This is the same shape as the wave-1 container work and should carry the same discipline: rc word first with zero counting, then teardown, then admission waves.
- The variance: class instances in the subset have scalar fields today (the fence is container-typed fields). The descriptor table admits container fields incrementally - which is exactly where the memory risk concentrates. Recommendation: admit scalar-only classes first (descriptor with kind-0 fields is trivially safe), gate container fields behind the same escape analysis containers already pass.
- Effort estimate, honestly: the runtime half (table + walker + registration) is small, days. The compiler half (descriptor emission, construction rc write, iter shell retype, admission waves) is the bulk - one to two weeks at the wave cadence, dominated by validation matrix cost, exactly like the counting waves.

## 8. Sequencing recommendation

1. Iterator shell retype first (no dependency on the table; biggest measured leak per unit of risk; see section 3.4).
2. Table + walker + seq/map custom-hook unification (runtime-only, behavior-preserving, validated by every existing plateau).
3. Class-instance rc word + scalar-field descriptors (small blast radius).
4. Tuple descriptors (dict.items pairs, tuple keys - the two biggest remaining measured leaks).
5. Container-typed class fields last, behind escape analysis.
