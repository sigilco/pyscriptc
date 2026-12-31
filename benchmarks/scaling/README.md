# Scaling probes

scriptc's `benchmarks/scaling/run.mjs` builds each probe, runs every case at increasing sizes under the compiled binary and under Node, checks stdout, and reports in-process time from a `T=<ms>` line on stderr.

`numeric.py` is the part of that suite that lowers. Cases:

| Case | Sizes | Growth |
| --- | --- | --- |
| `sum_squares` | 2e4, 2e5, 1e6, 2e6 | linear integer loop, kept inside i64 |
| `floor_sum` | same | linear `//` |
| `horner` | same | linear float recurrence |
| `dot_product` | same | linear list[float] element reads and multiply-adds |
| `writeback` | same | linear list[int] element writes |
| `refill` | same | spare-capacity list[int] appends after clear |
| `repeat_len` | 100, 200, 400, 800 | quadratic concatenation |

`data.py` (and individual files in `workloads/`) adds the data-shaped cases:

| Case | Sizes | Growth |
| --- | --- | --- |
| `dict_grow` | 1e4, 2e4, 5e4, 1e5 | linear map insertion and key scan |
| `set_grow` | same | linear set addition and iteration |
| `dict_lookup` | same | linear map lookup |
| `list_append` | 2e4, 5e4, 1e5, 2e5 | linear sequence append |
| `json_loads` | 2e3, 5e3, 1e4, 2e4 | linear JSON object parse |
| `str_build` | 1e4, 2e4, 5e4, 1e5 | linear string list join |
| `copyfile` | 1e5, 2e5, 5e5, 1e6 | linear file copy throughput |
| `sha256_blocks` | 5e3, 1e4, 2e4, 5e4 | linear SHA-256 block hashing |
| `bytes_rfind` | 1e4, 2e4, 5e4, 1e5 | reverse byte search near the end |

Wall time includes process startup. This subset has no clock, so there is no in-process `T=` line. The exponent is the median of the adjacent-interval growth exponents, which keeps one noisy few-millisecond endpoint from fabricating superlinear growth. The line prints `speed=` as `Nx CPython`. The `>3x` flag still means the stored native/CPython ratio of the largest size is above 3. The other flags match scriptc's names: `FAIL`, `MISMATCH`, and `SUPERLINEAR`.

```bash
uv run python -m benchmarks.scaling.run --only=numeric:sum_squares --reps=3 --json=scaling.json
```

Arguments are baked into the binary. The runner compiles once per size. scriptc's probes read `argv` instead; that is why one binary there covers every size.


## Optimization-regime spike (#373)

Measured on 2026-12-26 on this Linux x86_64 VM with zig 0.16.0 as the default host driver. `opt_spike.py` rewrites only the subprocess argv inside a compile shim; it does not change compiler defaults or `src/`. The conceptual `-march` rows are spelled `-mcpu` for zig (`native`, `x86_64_v3`). Runtime zig units stay at `ReleaseSafe`; the C runtime and emitted LLVM object are the rows affected by these flags. No fast-math flag is used, and the runtime's `-ffp-contract=off` stays in place.

Each row compiles once into a fresh runtime-object cache, then compiles again warm. Package prebuilt objects are disabled inside the shim so every regime has the same cold-cache shape; 76 cc jobs cold means 75 runtime objects plus the emitted object, and 1 warm job means every runtime object hit the cache. Runtime is median wall clock over 30 round-robin samples and includes process startup. `bit-exact` means identical stdout to the unoptimized row; the four scalar numeric rows also matched the CPython oracle byte-for-byte.

The array row is `workloads/ndarray_elementwise.py`: 1M float64 elements, ten elementwise multiply passes and ten whole-array sums. No separate FFI scaling workload exists under `benchmarks/`; this ndarray row is the array-heavy case.

| case | regime | runtime ms | vs default | cold compile ms | warm compile ms | cc jobs cold/warm | cache MB | binary bytes | bit-exact |
| --- | --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |
| sum_squares | o2-default | 1.908 | 1.000x | 7413 | 466 | 76/1 | 12.4 | 3105144 | yes |
| sum_squares | o3 | 1.835 | 0.962x | 7273 | 523 | 76/1 | 12.4 | 3105144 | yes |
| sum_squares | o3-march-native | 1.804 | 0.945x | 12763 | 497 | 76/1 | 12.5 | 3106296 | yes |
| sum_squares | o3-march-x86-64-v3 | 1.765 | 0.925x | 7564 | 557 | 76/1 | 12.5 | 3106216 | yes |
| sum_squares | o3-march-native-lto | 1.952 | 1.023x | 7915 | 974 | 76/1 | 12.3 | 1785128 | yes |
| floor_sum | o2-default | 2.064 | 1.000x | 7164 | 450 | 76/1 | 12.4 | 3105160 | yes |
| floor_sum | o3 | 1.988 | 0.963x | 7097 | 529 | 76/1 | 12.4 | 3105160 | yes |
| floor_sum | o3-march-native | 2.018 | 0.978x | 7261 | 508 | 76/1 | 12.5 | 3106312 | yes |
| floor_sum | o3-march-x86-64-v3 | 2.035 | 0.986x | 6656 | 464 | 76/1 | 12.5 | 3106232 | yes |
| floor_sum | o3-march-native-lto | 2.070 | 1.003x | 7470 | 946 | 76/1 | 12.3 | 1785128 | yes |
| horner | o2-default | 5.418 | 1.000x | 7091 | 523 | 76/1 | 12.4 | 3105208 | yes |
| horner | o3 | 5.412 | 0.999x | 6939 | 546 | 76/1 | 12.4 | 3105208 | yes |
| horner | o3-march-native | 5.399 | 0.996x | 7080 | 1012 | 76/1 | 12.5 | 3106360 | yes |
| horner | o3-march-x86-64-v3 | 5.566 | 1.027x | 8345 | 518 | 76/1 | 12.5 | 3106296 | yes |
| horner | o3-march-native-lto | 5.629 | 1.039x | 7790 | 1074 | 76/1 | 12.3 | 1785208 | yes |
| repeat_len | o2-default | 1.290 | 1.000x | 7267 | 462 | 76/1 | 12.4 | 3105848 | yes |
| repeat_len | o3 | 1.307 | 1.013x | 7413 | 550 | 76/1 | 12.4 | 3105848 | yes |
| repeat_len | o3-march-native | 1.261 | 0.978x | 6900 | 490 | 76/1 | 12.5 | 3107000 | yes |
| repeat_len | o3-march-x86-64-v3 | 1.223 | 0.948x | 7382 | 470 | 76/1 | 12.5 | 3106920 | yes |
| repeat_len | o3-march-native-lto | 1.351 | 1.047x | 6967 | 1071 | 76/1 | 12.3 | 1786056 | yes |
| ndarray_elementwise | o2-default | 143.122 | 1.000x | 6779 | 446 | 76/1 | 12.4 | 3114952 | yes |
| ndarray_elementwise | o3 | 139.787 | 0.977x | 6769 | 508 | 76/1 | 12.4 | 3114952 | yes |
| ndarray_elementwise | o3-march-native | 150.989 | 1.055x | 7245 | 559 | 76/1 | 12.5 | 3117736 | yes |
| ndarray_elementwise | o3-march-x86-64-v3 | 140.676 | 0.983x | 6924 | 472 | 76/1 | 12.5 | 3117704 | yes |
| ndarray_elementwise | o3-march-native-lto | 120.036 | 0.839x | 7651 | 1074 | 76/1 | 12.3 | 1791160 | yes |

Geomeans across the five cases, relative to `o2-default`: `o3` runtime 0.983x, warm compile 1.133x, binary 1.000x; `o3-march-native` runtime 0.990x, warm compile 1.254x, binary 1.000x; `o3-march-x86-64-v3` runtime 0.973x, warm compile 1.056x, binary 1.000x; `o3-march-native-lto` runtime 0.987x, warm compile 2.190x, binary 0.575x.

Verdict: **revisit-with-conditions**. Reject plain `-O3` and the `-march` rows as defaults: their scalar deltas are small and inconsistent, the ndarray row does not improve enough to offset the worst case, and native CPU targeting adds portability risk for no binary-size win. LTO is the only useful signal: the array-heavy row improves 16.1% and binaries shrink 42.5%, but every scalar row is neutral-to-slower (up to 4.7%) and the warm link cost more than doubles. Revisit LTO as an opt-in size/whole-program experiment only after measuring thin LTO, isolating the scalar regressions, and checking cache behavior on a wider workload set. This spike changes no default.

Reproduce with:

```bash
uv run python benchmarks/scaling/opt_spike.py --out /tmp/opt-spike.json --markdown /tmp/opt-spike.md
```

Not lowered, and not timed: `arrays.ts`, `strings.ts` beyond concatenation, `collections.ts`, `misc.ts`, and `async-io.ts`.
