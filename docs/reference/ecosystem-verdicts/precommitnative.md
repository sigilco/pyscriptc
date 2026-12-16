# precommitnative: the pre-commit-core receipt verdict

The outreach doc's lane-1 question: does pre-commit's core hook loop compile
native? **Yes - the semantic core compiles and runs byte-identical in both
worlds, subprocess execution included, in one static binary.**

## The receipt

The probe (`/tmp/pcprog` shape, not committed): a program-dir compile whose
config names two local system hooks over a python file - a passing
`python3 -m py_compile` and a deliberately failing entry. Both worlds print
the identical report, pre-commit's exact dots-column format:

```
python syntax check..................................Passed
failing check........................................Failed
RESULT: failed
```

byte-identical between the compiled static binary and CPython. The binary
spawns real subprocesses, captures their output, and applies the full
classify/filter/run/report chain - the thing pre-commit's `run` command IS
underneath the environment machinery.

## What the core is (the extracted semantics)

- **Classification** rides identify's tables (439 rows: 343 extensions + 96
  exact names), distilled to compile-time row models. Exact basename lookup
  first, then extension - identify's own precedence.
- **Filtering** is the exact chain of `Classifier.by_types`: include/exclude
  regex on the path, then `types` as subset, `types_or` as intersection,
  `exclude_types` as disjointness.
- **Execution** composes entry+args+filenames as argv (the compiled
  subprocess surface is argv-only, no `shell=True` - see recipes) with
  `pass_filenames` and `always_run` honored.
- **Reporting** reproduces the dots-column layout with the column-width
  arithmetic pre-commit uses.

## v1 scope (honest)

In: `repo: local` hooks with `language: system` - the subset of pre-commit
that is pure dispatch semantics. Config input is JSON, itself valid YAML
1.2, so the same file loads in upstream pre-commit. Out, deliberately: hook
environment installation (virtualenv/nodeenv - the lane this receipt does
not enter), remote repo cloning (the Store), language-specific runtimes,
xargs batching (v1 composes one argv per hook; filenames-per-invocation
limits are a follow-up), shell metacharacters inside entries (the compiled
surface is argv-only, so entries split shlex-style; upstream composes
through the shell). The yamlio-typed config load is the natural follow-up
once the yaml adapter lands - the interaction the outreach doc predicted.

## Lane recipes (new, validated)

1. **subprocess compiles as argv lists** - `subprocess.run(argv,
   capture_output=True, text=True)`; there is no `shell=True` in the
   compiled surface. Shell-shaped command strings split at the composer
   layer. This is the right substrate shape (injection-safe by
   construction) and every process-spawning tool migration hits it.
2. **typed_loads accepts no dict fields at all** - even
   `Dict[str, List[str]]` fences (`the typed parse is scalars, optional
   scalars, scalar lists and nested models`). Catalog tables shape as
   lists of row models; lookups scan or the composer builds its own typed
   dict. Confirms the sherlocknative pattern is THE catalog shape.
3. **`Field(alias=...)` spelling**: `Annotated[str, Field(alias="wire")]`
   with the field renamed python-side - needed when the wire name is a
   compile-hostile identifier, though see recipe 4 for the surprise.
4. **Compiler bug filed (#new)**: a parameter literally named `entry`
   collides with the LLVM `entry:` block label - the IR emitter writes
   parameter names raw into the per-function namespace. Workaround:
   rename the parameter. The `entry` dataclass field was innocent; the
   `_split_command(entry: str)` parameter was the culprit.
5. **`and/or` across two types fences** - `opt is not None and
   opt.search(x)` mixes None and Match in one boolean op. Nested `if`s
   with `is None`/`is not None` comparison against the call result are
   the compilable spelling.
