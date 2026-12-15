# sherlocknative verdict: sherlock's core probe loop migrates compile-native

## What was proven

The compiled static binary probes live sites with sherlock's exact
verdict semantics, byte-identical to the CPython twin running the same
file:

```
github/espetro:  claimed 200      (both worlds)
github/zzghost:  available 404    (both worlds)
```

The migration thesis validated end-to-end: sherlock's architecture was
already the compile-native shape - a fixed catalog as data, one typed
HTTP probe per row, status/string matching. The catalog (481 sites)
embeds as a JSON constant and typed-parses in microseconds; nothing in
the core loop needed invention, only respelling.

## What does not migrate (and is not the core)

- pandas xlsx/csv export - incidental output machinery, not the probe
- requests_futures threading - concurrency is a substrate conversation;
  the reference slice is serial (correctness is what the receipt pins)
- colorama - ANSI decoration

## Compiler findings (all filed)

1. **#1896** - runtime: `exc.status` off a caught HTTPError segfaults
   compiled; the raise path never populates the payload record. The
   receipt parses the status out of the exception message instead -
   exact semantics in both worlds, documented hack.
2. **#1897** - cross-module field metadata does not export for reads
   off a typed_loads-hydrated chain unless a constructor-path read
   primes it. The receipt routes catalog access through package-side
   accessor functions (`probe_site`), which is the cleaner API anyway.
3. Confirmed working substrate: `except urllib.error.HTTPError` catch,
   `str(exc)` of exceptions, the `#1891` module-init machinery for
   cross-module constants, 88KB embedded catalog constants.

## Recipes validated (for the migration cookbook)

- status-of-error-response without `.code`: parse the exception
  message digits (exact in both worlds until #1896 lands)
- big-catalog embedding: JSON string constant + one typed_loads per
  call, never a module-scope typed construction (#1892's family
  segfaults at runtime)
- the probe seam: consumers call `probe_site(name, user)` and read
  fields off the direct return, never off the hydrated catalog rows
