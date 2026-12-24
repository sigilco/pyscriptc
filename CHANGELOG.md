# Changelog

## [0.13.1] - 2026-12-24

0.13.1 is the distribution-weight and correctness patch on the memory release. Compiled binaries drop 80-90% of their size as the DWARF strips by default. Two zero-friction crashes close: int timestamps at the datetime rows no longer read register garbage, and a use-after-free family in dynamic string reads closes with it. Partially bare nested annotations - `list[list]`, `dict[str, list]` - compile native at function and module scope instead of fencing to the island plane. And the research surface opens: the compiler pipeline is importable as a blessed-unstable API with the MIR frozen at schema epoch 1.

### Highlights

- Binary sizes drop 80-90%: native hello-world 22.4 MB to 2.8 MB, wasip1 hello under 100 KB, wasip2 component 127 KB - `--debug-info` keeps the DWARF for debugging builds.
- `list[list]` and `dict[str, list]` pin their inner slots from the writes the program provably makes - function-locally and at module scope - instead of fencing every read to the island plane. Contradicting writes stay type errors; unproven shapes keep their fence.
- Two crash families closed: int arguments at float-typed stdlib rows (the `datetime.fromtimestamp(0)` segfault) and the dynval narrowed-string use-after-free.
- The pipeline opens for researchers: `pyscriptc.pipeline` is importable as a blessed-unstable API, the MIR freezes at schema epoch 1, and draft-contract inference suggests migration-path contracts as data.

### Fixes and features

- fix(emit): strip the DWARF out of compiled outputs - 80-90% binary size reduction (#2465)
- fix(lower): int arguments widen at the float sig rows - the fromtimestamp segfault (#2471)
- fix(lower)+feat(runtime): partially bare nested annotations pin from the writes, function and module scope (#2469)
- fix(emit): own narrowed dynamic string reads (#2406)
- fix(embed): honor the linux bundle glibc floor (#2404)
- bench(os-files): deterministic workload state (#2463)
- feat(embed): byte-compile the dependency payload (#2410)
- feat(lower): the single-file sibling closure - import closure hygiene (#2393)
- feat(pipeline): researcher extensibility stage 1 - the importable API, MIR schema epoch 1, contract inference (#2468)
- docs(readme): the five-minute trial (#2421)

## [0.13.0] - 2026-12-23

0.13.0 is the memory release. pyscriptc-compiled programs now manage memory: every heap object carries a reference-count word, class instances, tuples, dict items, coroutine frames and caught exceptions release deterministically, and the compiler proves borrow positions across method boundaries instead of assuming escape. Application-shaped workloads that leaked linearly before now run flat across scale-ups, byte-identical throughout. The runtime core itself moved to zig under ReleaseSafe. And the compiler compiles itself: the 0.13.0 distribution receipt is a mixed native+island binary whose output is byte-identical to the CPython-run compiler, validated in both distribution shapes and reproduced nightly.

### Highlights

- Memory management: reference counting across the object core - class instances, tuples, items() rows, coroutine frames and exception records release deterministically; constructor container fields infer their element types from the mutation writes, so the common Python class shapes stay in the counted lane.
- The borrow proof: object arguments to user functions and methods pass under an exact borrow contract verified on the IR - the dominant real-world leak hole closed, and a latent use-after-free in stashing constructors closed with it.
- Measured: application-shaped workloads (constructor container fields, class churn, dict writes, exceptions) are memory-flat across scale-ups with byte-identical output throughout - the composite shape holds 16.8 MB peak whether the run is 2000 or 4000 rounds, and the method-call families sit flat at the ~2 MB zig plateau; pre-0.13 these shapes leaked linearly per round.
- The runtime core is zig under ReleaseSafe: memory-critical object operations, exceptions and method surfaces ported with the sanitizer lanes green (ASan, UBSan, TSan, Valgrind memcheck).
- The compiler compiles itself: byte-identical self-compile output in both distribution shapes, reproduced nightly in CI.

### Measured receipt

- Composite application shape (constructor-parameter container fields, mutation, dict writes, sorted keys; byte-exact vs the CPython oracle): peak RSS 16896 KB at 2000 rounds vs 16768 KB at 4000 rounds - flat across a 2x scale-up on the release commit, where the pre-0.13 compiler leaked linearly per round on these shapes.
- Method-call and getter-chain loop shapes are byte-exact and flat at the ~2 MB zig plateau across scales (they previously grew without bound).
- The dict items() / tuple-element family improved ~30x on the worst measured shape.
- Self-compile receipt: the compiler compiles itself byte-identically in both distribution shapes (embed-python bundle and host-libpython), reproduced nightly in CI.

### Features
- the memory-critical object core + exceptions and method surfaces in zig under ReleaseSafe (#2416)
- the memory-management wave series on the zig runtime core - #2330 (#2457)
- contract verification end to end - pyscriptc prove, the contracts package, the verdict battery (experimental) (#2451)
- the layout descriptor table - one dispatch, iter as the first descriptor-driven family - step 2 of the layout spike (#2441)
- guard-aware optional imports drop from bundles instead of refusing - the dependency staging hygiene item of #2365 (#2439)
- unannotated module-global containers type from the writes - cache and registry patterns join the slot path (#2437)
- the nullary container constructors compile - list(), dict(), set() typed from the writes (#2434)
- every dict admits to the map teardown - the scalar display shells count - #2330 (#2431)
- read-only try captures count - the write-capture annotation - #2330 (#2427)
- transfer-once per construction root - the aliasing gate retires - #2330 (#2426)
- the bzip2 and xz tar modes read through libbz2 and liblzma (#2397)
- typed scalar exports in the library archive (#2388)
- the options consolidation — host implies acceptance, four spellings retire (#2386)
- the node store and the expression parser, byte-exact with the ast oracle (#2400)
- list.copy in the MIR lane - counting wave 3 - #2330 (#2405)
- the native-parser tokenizer, byte-exact with the tokenize oracle (#2392)
- shell element kinds in the sequence admission - list[dict] rows count - #2330 (#2399)
- per-store-site ownership discrimination - borrowed members retain, constructions transfer - #2330 (#2396)
- sequence membership in the MIR lane - the set shapes count - #2330 (#2391)
- str-valued dict member teardown - the val_kind 1 walk - #2330 (#2390)
- the discarded-result release + the str.split counting admission - #2330 (#2385)
- the pass-through fixpoint - chains into qualifying positions stay local - #2330 (#2384)
- pass-through widening of the interproc borrow kernel - value-position stores and shell returns - #2330 (#2383)
- caller-side result counting, narrowed to the container shell types - #2330 (#2378)
- the interprocedural borrow kernel - call arguments in borrow-only positions stay local - #2330 (#2376)
- escaping-container counting + the ps.user.main splice fix - #2330 (#2375)
- object-member insert and pop - the mutation family's first counted slice - #2330 (#2374)
- shell-valued dict teardown - the map half of the object slice - #2330 (#2373)
- the coherent object-member slice - nested containers count (#2372)
- scalar-element container teardown - the first stage-3 slice of #2330 (#2371)
- the counting discipline's first insertion slice — stage 2 of #2337 (#2362)
- compile-time constants are immortal heap objects — stage 1 of #2337 (#2360)
- the string backing object — stage 1 of #2337 (#2357)
- the windowed size-class allocator core — stage 1 of #2337 (#2352)
- the refcount word contract and the container headers — stage 1 of #2337 (#2354)
- ps-clif-driver — the CLIF text → object shim of the dev-tier backend (#2342)
- the fixed-lane migration wave — 76 members across 14 modules to generated rows (#2325)
- the templated kind-dispatch row class, copy.copy first customer (#2319)
- the consolidation big-bang - build polymorphism, audit envelope, doctor operations, strictness family (#2315)
- the diagnostic and audit envelope schema (#2277) (#2282)
- migrate shutil.rmtree to a lowering row (#2313)
- check() - the compile verdict as a library call (#2314)
- the WASI parity battery leg (#2304)
- build/run/verify/audit as library functions (#2283)
- the check command - diagnostics without artifact or execution (#2284)
- the zipfile is_zipfile row (#2307)
- the keyword-default vocabulary, os.makedirs first (#2232) (#2275)
- the prebuilt runtime object tier - mechanism and builder (#2306)
- the selfhost ratchet informational lane (#2305)
- pathlib rows - Path.cwd and Path.home (#2285)
- the scalar migration wave 2 - eight modules rowed (#2270)
- the object vocabulary pilot - class-returning rows, datetime first (#2271)
- --strict-modules, the per-module strictness granularity (#2268)
- the fixed-lane migration wave - eleven modules rowed (#2266)
- generate the compile-positive and negative probes from the rows (#2262)
- the compile always compiles - island by default, strictness the opt-in (#2231) (#2255)
- the lowering-rows schema and validator, piloted on secrets+binascii (#2253)
- lower TarFile.getmembers as the materialized TarInfo list (#2247)
- the machine-readable audit stream of compile notes (#2250)
- lower choices with the host-spelled invalid-choice message (#2248)
- the migration-tail estimator (distribution plan B2) (#2252)
- lower os.environ.keys() and .values() over the snapshot (#2245)
- lower sys.stdout, sys.stderr and sys.stdin as handle values (#2243)

### Fixes
- the windows-arm64 probe leg stays out of the release bundle - the checksums count gate (#2460)
- the onefile distribution carries the zig runtime units - the rehearsal smoke link (#2458)
- sanitizer executables link non-PIE on linux - the pre-main ASan segfault flake (#2454)
- the email header scan stays inside its length - the rfc2047 over-read (#2453)
- the return-handoff incref fires only where a release balances it - the direct-feed return leak - #2330 (#2446)
- the unannotated dict accumulator pins its key type from the writes - int-keyed accumulators join the mir lane (#2432)
- the list(xs) conversion copies in the MIR lane - 243 B/round leak closed - #2330 (#2423)
- forward list iteration re-reads the length every step - CPython listiterator semantics (#2419)
- for x in reversed(xs) desugars to live reverse-index iteration - no copy, no record - #2330 (#2418)
- the print(container) repr callees borrow their container - the fail-closed borrow invariant (#2415)
- drop the loop-target zero pre-bind nobody can observe - the callee iteration leak - #2330 (#2389)
- invoke the console script attribute in the whole-program island + the #2365 receipt harness (#2380)
- hoist the loop-target zero prebind to the function entry - the iteration leak and the stale-binding divergence - #2330 (#2377)
- int(text) converts the Unicode Nd digits; divergence 127 retires (#2351)
- emit_clif_module threads the HIR module through (#2348)
- typed slot loads, hex-float constants; roundtrip widens to 6 fixtures (#2346)
- module-scope container values keep one identity (#2318) (#2324)
- detect the windows build arch from the runner, not the emulated shell (#2303)
- _dependency_roots self-loads the compiler globals (#2308)
- seed the random noise mix without clock(3) on WASI (#2302)
- the split family returns tuples, and len of a fixed tuple folds (#2269)
- the byte-exec comparison sees the oracle's world (#2265)
- the empty program compiles - the no-op main answers a zero-function module (#2259) (#2260)
- repair the prepare path the v0.12.0 cut exercised (#2246)

### Internal
- Internal changes: 22 areas (architecture, benchmarks, changelog, ci, emit, ffi, lower, lowering, memory, memory-model, nightly, oracle, packaging, plans, project, reference, release, runtime, selfcompile, selfhost, support-tiers, urllib.parse). Summarize before publishing.
- fix(emit)+feat(runtime): the rebind retain takes the identity guard - the backedge residual closes - #2330 (#2442)
- feat(lower)+feat(runtime): the iterator shell retype - iter state as a first-class runtime object, next-with-default in the mir lane (#2438)
- fix(emit)+feat(lower): scalar container deletes count - the ps_map_del/ps_seq_del borrow classifications - #2330 (#2435)
- fix(runtime)+feat(lower): the dict(d) copy constructor counts in the MIR lane - 848 B/round leak closed - #2330 (#2424)
- fix(lower)+feat(runtime): list.clear empties the sequence in place - the alias semantics fix (#2422)
- feat(lower)+feat(emit): the remaining str shape methods count - counting wave 4 - #2330 (#2407)
- feat(lower)+feat(emit): scalar min/max, list.extend, and the transient-construction release - #2330 (#2401)
- feat(lower)+feat(emit): dict.values iteration counts in the MIR lane - #2330 (#2394)
- regenerate the TIR baseline for the rows-wave canonical IR (#2343)
- spike(packaging): windows-arm64 onefile through the clang backend (#2294) (#2317)

## [0.12.0] - 2026-12-19

v0.12.0 is the application-offload release.

A Python application can now ship as a relocatable mixed-plane artifact from its own project setup. The dependency resolver reads PEP 723, pyproject, uv.lock, pylock and requirements spellings through one pipeline, console scripts compile through the main pipeline, and locked artifacts stage into island bundles that stay hermetic on a foreign host. PyYAML is the reference receipt: installed hash-verified from the lock, running byte-identical standalone.

The breadth wave around that core is the largest yet. The datetime family compiles byte-identical, aware or naive. The async machinery gained TaskGroup structured concurrency, async generators and except*. A compile-time constant evaluator folds module-scope imperative code. Twenty application cores compile byte-identical in both worlds, among them markdown, pelican, jinja2, ansible, twine, beets and pre-commit. vtlib emulates a VTxxx terminal compile-native, and the pty seam spawns processes in pseudo-terminals.

The compute plane opened late in the cycle: numpy's array-api tiers compile exact where glibc is the oracle, ONNX Runtime inference runs with no Python in the process, and the dynamic-payload idioms real services spell compile natively. All of it sits on the typed-HIR migration, which rebuilt the compiler's intermediate representation end to end.

### Highlights

- **numpy compiles:** the array-api surface - elementwise tiers, broadcasting, reductions, joins, shape manipulation, matmul vector forms - exact where glibc is the oracle, weak promotion end to end, crossing the production-WIT island boundary both ways (#2160, #2192, #2152).
- **ONNX Runtime inference with no Python in the process:** float64, int32 and bool tensors, multi-output models, input/output introspection - the compile-native inference lane (#2143, #2147).
- **Dynamic payload code compiles:** truthiness and `and`/`or` over `json.loads`-shaped values and class instances, the `dict(d)` / `dict(k=v)` constructors, static `callable()` (#2199-#2204) - the shapes hermes-scale services spell most.
- **Applications ship as relocatable mixed-plane artifacts:** the unified dependency resolver reads PEP 723 / pyproject / uv.lock / pylock / requirements through one pipeline (#1470), console scripts compile through the main pipeline (#1486), and locked artifacts stage into island bundles (#1472, #1487) that stay hermetic on the host - the embed bundle seeds its site-packages ahead of every host path (#2057). The PyYAML reference receipt installs hash-verified from the lock and runs byte-identical standalone.
- **The datetime family is byte-identical, aware or naive:** aware construction through `datetime.UTC` / `now(tz)` / isoformat offsets (#2030), print and str as the isoformat spelling (#2036), the timedelta full constructor, fixed-offset timezones, structural equality and the `with urlopen` / isinstance-tuple breadth batch (#2042, #2043) - the persistence lifecycle of a real application (write `now(UTC).isoformat()`, read back, compare, restamp) compiles native end to end.
- **The async machinery completes:** TaskGroup structured concurrency with failure aggregation and sibling cancel (#1767, #1789, #1805, #1806), async generators as the hybrid frame kind with asend/athrow/aclose (#1747, #1762, #1759, #1763) including cross-unit iteration (#1801, #1804), except* splitting exception groups (#1792), and the descriptor protocol under `__get__`/`__set__` (#1782, #1783).
- **A compile-time constant evaluator** folds dataclass defaults, enum members, module-scope user-function calls and imperative module statements at compile time (#1775, #1986, #1987, #1989, #1993) - definition-only modules construct through synthetic-init relocation, including comprehensions and variadic tuples at module scope (#2009, #2021, #2043).
- **Twenty application cores compile byte-identical in both worlds:** markdown (#1906), pelican's static-site pipeline (#1907), ahead-of-time jinja2 (#1905), ansible modules on python-less targets (#1910), twine upload (#1915), beets' library store and buku's bookmarks over the sqlite lane (#1916, #1911), sherlock (#1899), you-get (#1903), pre-commit (#1902), difflib (#1923), unidecode (#1921), configparser (#1919), glob/fnmatch (#1918), the credential store (#1913) - every one a package that still runs pure-Python for debugging and lowers under pyscriptc.
- **The terminal plane is real:** vtlib, the clean-room compile-native VTxxx terminal emulation library (#1935) with scrollback capture (#1940), mouse and bracketed paste (#1945); the ptylib port spawning processes in real pseudo-terminals (#1928). Compiled vtlib feeds at 8 MB/s - ahead of its interpreted form - after the fill-emission and bulk-slice performance wave (#2051-#2060).
- **The FFI seam proves itself on real native libraries:** vendored whisper.cpp for speech-to-text (#1900) and capstone for the pwndbg lane (#1908), pyscriptc-width through the wasm2c pipeline (#1887) and pyscriptc-pty (#1884), with sqlite FTS5 in pyscriptc-sqlite (#1471) and the typed row veneer (#1877).
- **Targets multiply:** the wasi-sdk lane compiles to wasm32-wasip2/3 components (#1772), Windows gained the full compile+run release smoke and the arm64 native-compile lane (#1758).
- **The agent-facing compile loop is a product:** `pyscriptc explain` carries message-keyed rewrite recipes (#1886) - measure-mechanical-convergence on real scripts is the #1863 verdict - and the assess offload-boundary report (#1485) reads a real tree's fence surface.

### Receipt

- Visible corpus score on the release parent (`nightly` visible-score job, run 50298488783, CPython 3.14.9 oracle): 13,851 probes scored, 2,600 pass, 9,704 fence, 1,448 excluded, 57 crash, 35 wrong-output, 6 build-error, 1 timeout, weighted pass 1937.5. The 0.11.0 release measured 2,564 pass and weighted pass 1903.3.
- Self-host fences (`tests/census_pins/` pin sum): 4,290 at v0.11.0 and 7,098 on the release parent. The sum grows because new language features add self-host code; it is not a quality score.
- Boxed ledger window (`mise run boxed:cost`, newest window a9285c6eda3e..336eebda4f40, 10 commits): code 4.1%, churn 0.0%, bugs 0.0%, tax 0.0%, drop flag false.
- Release rehearsal on the release parent `336eebda4f40e98213c9fc5997e9a80f401df52e` (run 50429915114): the build matrix, smoke and wheel verify pass.

### Features
- lower secrets.token_urlsafe and repin the callable/dict rows (#2204)
- fold callable(x) statically on the values type (#2203)
- the dict(k=v) keyword constructor (#2202)
- and/or joins over class instances (#2201)
- the dict(d) shallow copy constructor (#2200)
- truthiness of the tagged dynamic value (#2199)
- materialize os.environ snapshots for copy, items and dict() (#1819) (#2198)
- lower dataclasses.fields as the static Field records (#1819) (#2197)
- dtype objects - np.int32 as a value, arr.dtype answering it (#2192)
- str and print of island handles through the island-side str invoke (#2191)
- fold inspect.isawaitable statically on the value type (#1819) (#2196)
- lower threading.Timer as a delay-armed thread (#2195)
- lower os.environ writes and setdefault through setenv (#2194)
- lower posixpath.normcase as the fspath identity (#2189)
- input_array - the duck-typed ndarray interop of layer 3 (#2190)
- lower urllib.parse.urlparse with the uses_params split (#2186)
- numpy idioms on island handles - operators, indexing, nested marshalling (#2160)
- narrow generator-frame fields off the iterator cursor (issue #1925) (#2159)
- compile-time execution of the set_name protocol (#2151)
- the typed-HIR migration - typed construction through emit end to end (#2156)
- the island component - production WIT, implementation, build and validation (#2152)
- input and output introspection (#2146)
- float64, int32 and bool tensors, multi-output models (#2144)
- the ONNX Runtime inference lane - layer 1 MVP (#2139)
- dot - the vector product and the matrix forms (#2138)
- unique - the sorted unique values, bare form (#2137)
- flatnonzero and count_nonzero - the index selection without the tuple (#2136)
- split - the first composite return through the abi (#2135)
- the module arithmetic aliases, and the divide promotion corrected (#2133)
- tolist nests to the full rank (#2132)
- stack - the new-axis join (#2131)
- concatenate, vstack and hstack - the join family (#2130)
- prod, take and pad - the reduction and indexing remainder (#2129)
- expand_dims, squeeze, tile and repeat - the shape manipulation batch (#2128)
- diag, trace, the triangle masks, flip and roll (#2127)
- eye and identity - the diagonal constructors (#2126)
- the matmul vector forms - matrix @ vector is the idiom (#2125)
- the scalar forms across the elementwise binaries (#2124)
- fmod, fmax, fmin and heaviside - the exact family remainder (#2123)
- the where scalar forms - weak promotion end to end (#2122)
- ldexp, nextafter, gcd and lcm - the misc exact remainder (#2121)
- broadcast the elementwise pairs the numpy way (#2120)
- the scalar exponent - x ** 2 is the idiom (#2119)
- nan_to_num and the degree conversions - exact elementwise remainder (#2118)
- the bitwise and power operator spellings - the mask idiom compiles (#2117)
- the transcendental tier and the binary float family - exact where glibc is the oracle (#2116)
- the bit-test and bit-operation elementwise batch - isnan/isinf/isfinite, copysign/signbit/reciprocal (#2115)
- negative, positive, square, maximum, minimum - the exact batch (#2114)
- cumsum and cumprod, exact in every dtype (#2113)
- sort and argsort over the flat array (#2112)
- where - the three-array elementwise selection (#2111)
- the elementwise unary tier of the array-api surface (#2109)
- the widget surface and the genUI renderer (issue #1865 slice 4) (#2106)
- the line-diff screen model and immediate-mode lifecycle (#1865 slices 2+3) (#2101)
- the public tui package, both-worlds over the _tui seam (#2100)
- catalogue program units reachable only through dead guard branches (#2099)
- iterate list[bool] in plain for and itertools.chain (#2097)
- fence the inheritance static-dispatch wrong answer (#2078)
- Path.open over the carried path (#2081)
- usage= on the parser, metavar= on add_argument (#2082)
- the open_connection connect is non-blocking (#2076)
- input(prompt) writes the prompt and flushes before the read (#2073)
- list, sorted, min and max take str and bytes iterables (#2049)
- from_bytes + bytes of a tuple of int (#2048)
- the kwargs-acceptance batch - write_text encoding, unlink missing_ok, sort keys, makedirs exist_ok, split maxsplit (#2044)
- datetime tz surface, module comprehensions, variadic module tuples, with-urlopen breadth batch (#2043)
- timedelta full ctor, with-lock, %-format breadth, isinstance tuples (#2042)
- bind class-typed constant values in from-imports (#2041)
- repr of list-of-models lowers as the elementwise repr join (#2038)
- print and str of the datetime family lower as the isoformat spelling (#2036)
- aware construction - datetime.UTC, now(tz), isoformat offsets (#2030)
- module containers with nested constant tuples construct at init (#2021)
- tuple literals beside variadic tuples coerce to the list representation (issue #2014) (#2016)
- the variadic tuple type tuple[X, ...] in practice (issue #2007) (#2009)
- lower the three-argument getattr through static resolution (#2002)
- the --exclude drop list for fixture trees and test venvs (#1998)
- execute imperative module statements at compile time (#1993)
- concurrent.futures' thread pool as a both-worlds package (#1992)
- fold module-scope user-function calls through the compile-time executor (#1989)
- type constructor fields from same-module call returns (#1983)
- fold computed enum members through the compile-time evaluator (#1987)
- fold dataclass default expressions through the compile-time evaluator (#1986)
- lower tomllib.load over the binary file object (#1985)
- infer constructor-call constant containers at scan time (#1980)
- infer constructor fields from module constants (#1970)
- sqlite3.complete_statement over the amalgamation tokenizer (#1971)
- re-export imported classes through the package export table (#1969)
- the terminal seam - poll_key lowering and the terminal abstraction (#1967)
- message-keyed recipe triggers and the R6/R7/R9 batch (#1863) (#1886)
- the glob/fnmatch matching core, compile-native both worlds (#1918)
- the mouse and bracketed-paste mode surface (#1945)
- scrollback capture in a flat ring, xterm semantics (#1940)
- the exclude/include/exclude_none filter keywords of typed_dumps (#1904)
- lower os.rmdir and os.removedirs through rmdir(2) (#1929)
- the clean-room compile-native VTxxx terminal emulation library (#1935)
- pre-commit's semantic core, compile-native both worlds (#1902)
- the ptylib port - posix pseudo-terminals with the full spawn contract (#1928)
- the capability-flag probe fold — compile-time probe resolution (#1862) (#1880)
- the difflib SequenceMatcher core, compile-native both worlds (#1923)
- the compile-native ansible module harness, proven on python-less targets (#1910)
- the unidecode transliteration core over compile-time data tables (#1921)
- the configparser-shaped ini core, compile-native both worlds (#1919)
- beets' library store core over the sqlite lane, byte-identical both worlds (#1916)
- twine's upload core, compile-native both worlds (#1915)
- the compile-native credential store for the publishing lane (#1913)
- buku's bookmark store core over the sqlite lane, byte-identical both worlds (#1911)
- the pwndbg-lane FFI seam over vendored capstone (#1908)
- the static-site pipeline receipt, byte-identical both worlds (#1907)
- the compile-native markdown renderer, byte-identical both worlds (#1906)
- you-get's download core, compile-native both worlds (#1903)
- the ahead-of-time jinja2 compiler prototype, three-way byte-identical (#1905)
- the STT FFI seam over vendored whisper.cpp (#1900)
- sherlock's core probe loop, compile-native both worlds (#1899)
- scalar and scalar-list roots in typed_loads/typed_dumps (#1894)
- hasattr over module objects folds statically (#1862) (#1885)
- the pyscriptc-width adapter — unicode-width through the wasm2c pipeline (#1881) (#1887)
- the pyscriptc-pty adapter — process management in a real pseudo-terminal (#1884)
- the typed row veneer — db_query/db_query_one/db_execute (#1877)
- the cascade partition is file-scoped and coverage shares it (#1866) (#1876)
- the recipe depth — kinds, before/after pairs, JSON output (#1863) (#1874)
- module-slot dependency transitivity — the cascade root binds (#1873)
- strftime for date/datetime/time, utcnow (#1855)
- the decorator fold widens to helper calls and factories (#1867)
- the flat compat surface loads lazily — the minimal base (#1856)
- the statically-applied class-decorator fold (#1854)
- basicConfig lowers level and format onto one root configuration (#1850)
- typed_loads/typed_dumps — the cpython-comptime packaging model (#1848)
- class tokens in the executor's value domain (#1852)
- the agent loop speaks the live-provider wire — the #1837 receipt (#1851)
- compile-time unrolled for loops in class bodies (#1845)
- streaming urlopen — incremental read/readline like CPython, SSE as userland parsing (#1841)
- len of a compile-time-sized value folds in the constant algebra (#1846)
- the JSON-RPC 2.0 protocol layer over newline-delimited stdio (#1843)
- Field(alias=...) renames the wire key both directions (#1839)
- bare Any erases to the tagged dynamic value (#1820) (#1827)
- constant-folded if in a class body inlines the taken branch (#1828)
- AfterValidator custom validators weave after the typed parse (#1840)
- Path.parts reprs as the tuple CPython answers (#1832)
- dataclasses.replace spells the constructor positionally (#1833)
- the Logger level methods take format arguments (#1831)
- iterate a homogeneous tuple-typed name (#1830)
- class-body values read the class-locals the body bound earlier (#1825)
- gather parks the awaiting frame on its child tasks (#1812) (#1822)
- the materialize primitive — compile-time values as literal IR (#1817)
- lower asyncio.timeout and timeout_at (#1813) (#1815)
- deliver the cancellation inside the cancelled frame (#1750) (#1810)
- module-level class-instance assignments interleave with the script entry (#1715) (#1809)
- call instances through their __call__ method (#1808)
- cancel the siblings at the failure completion, closing the TaskGroup discovery window (#1806)
- erase the typeshed __aexit__ spellings onto the exit carrier, per parameter (#1807)
- cross-unit asend/athrow/aclose through AsyncGenerator[Y, S] (#1804)
- the TaskGroup body-exception composition (#1805)
- cross-unit async generators through AsyncIterator[T] parameters (#1801)
- cache and lru_cache lower as compiler-synthesized memoization (#1796)
- implicit union aliases, Union[] tagged sums and the str-mixin enum (#1794)
- except* splits exception groups, the last mechanism of #1750 (#1792)
- root list-of-models typed parse and dumps (#1795)
- the statement executor, phase 2 core (issue #1774) (#1793)
- user exception classes construct as values (#1790)
- TaskGroup failure aggregation, sibling cancel and the CancelledError parentage (#1789)
- ExceptionGroup construction, str, the diamond catch and .exceptions (#1787)
- sorted, min and max take a key held in a variable (#1785)
- exception containers iterate, exceptions type class fields (#1786)
- exception constructors as values, and the generalized raise (issue #1750 slice 1) (#1784)
- the descriptor protocol dispatches under the Owner | None spelling (#1783)
- dispatch instance attribute access to descriptor __get__ and __set__ (#1782)
- the module fold, argparse and annotated metadata delegate to the evaluator (#1781)
- the shared compile-time constant evaluator, phase 1 (#1775)
- the wasi-sdk lane and wasm32-wasip2/3 component targets (#1772)
- user-class instances as class-body runtime attributes (#1769)
- TaskGroup as the structured-concurrency surface (#1767)
- lower the asyncio.sleep result keyword (#1764)
- aclose for async generators as the caller-side desugar (#1763)
- asend for async generators + the .ps_send initialization fix (#1762)
- full compile+run release smoke and the arm64 native-compile lane (#1758)
- athrow on async generators, exact edge semantics (#1759)
- ROUND status invariant, async generator methods, debugging docs (#1751)
- lower compact separators (#1728)
- async generators as the hybrid frame kind (#1747)
- async with on asyncio.Lock and asyncio.Semaphore (#1740)
- the PS_DEBUG_RT invariant layer (#1748)
- async for over the user-class iterator protocol (#1738)
- correctness and async wave (starred calls, sorted keys, type-object methods, async with, boolop fence, cls-value divergence) (#1736)
- erase functools.wraps to the identity inside typed decorators (#1725)
- bind module-level instances and annotated call results in one global slot (#1720)
- fire __init_subclass__ at subclass creation (#1709) (#1719)
- lower Path.parts as the anchor plus each name (#1716)

### Performance
- answer contained-suffix string scans from the memo (#2205)
- build the module fold literal splice without the repr round trip (#2184)
- index the fence cascade partition in one role-tracked pass (#2183)
- hoist the stdin probe out of the module-closed recursion (#2178)
- scan the utf-8 bytes of the feed instead of indexing the str (#2157)
- intern constants through tables, not a pool scan (#2095)
- emit a direct fill for the xs[a:b] = [v] * k splice shape (#2060)
- the sequence repeat copies exponentially (#2058)
- the draw run writes colors and attrs in bulk slices (#2054)
- the scroll capture and blank paths write in bulk slices (#2052)
- the same-length splice skips the tail memmove (#2051)
- ascii lines convert the utf16 column in one width check (#2050)
- the single-file compile reads exactly that file (#2047)
- scan for marker imports without descending into expressions (#2029)
- construct hot IR nodes as direct dicts, skipping the typed round-trip (#2027)
- copy the dispatch tables into parser instance state (#1951)
- bulk row blanking and batched scroll dirty-tracking (#1950)
- bulk-scan printable runs in the ground state (#1948)
- fan the compat probe tables out over the cores (#1882)

### Fixes
- pre-create AppData\Local in the hermetic windows home; split tool overrides backslash-safe (#2226)
- the windows smoke environment spells windows throughout (#2224)
- the smoke captures explain output and spells USERPROFILE windows-native (#2223)
- survive a home-less process, and spell the smoke home per platform (#2222)
- repair the mobile-symbol pin and let emit_lib collect off-macOS (#2218)
- walk typed type records in the signature-class install (#2212)
- hash typed records in leftover-dict positions through the serde (#2211)
- compare class rows semantically in the merge (#2210)
- keep the reflection family notes inside the lowered inspect module, and the release-audit test repairs (#2208)
- seed __file__ in the per-module island namespace (#2206)
- bind dataclasses.replace in the from-import spelling (#2187)
- the lane-move provisioning fallout - clang driver, libcurl, -lm order, census pin (#2185)
- repin the census and compat shards for the repair series, rewire the generator pin test (#2182)
- the typevar tree walk descends into typed type records (#2181)
- drop int() from the island-conversion fusion - bool and float sources broke at runtime (#2179)
- the generic IR walks read typed nodes through the serializer - signal safepoint polls and try-env slot packing restored (#2177)
- the _static_int unary-negative gate - constant negative exponents fold again (#2176)
- the stub return-key mapping, the shim home, handler serde, island membership (#2175)
- the remaining type-position dict gates - init-field inference, path constants, elementwise repr (#2173)
- dep-ir-cache canonical comparisons; ndarray dot/argsort support rows (#2172)
- the typevar walks read typed tuple-template fields (#2171)
- keys/items/values on typed records - dict copies and splats read the dict-IR spelling (#2170)
- handle params seed the borrow set on typed types (#2169)
- the to_thread frame digest serializes typed types (#2168)
- the json lane reads typed const defaults and codec types (#2167)
- the kernel type accessors read typed records - typevar substitution, const folding, temp scans (#2166)
- the sleep-result branch reads typed markers - asyncio.sleep(result=...) types again (#2165)
- the frame-copy crossing reads typed types - generator callables segfaulted post-migration (#2164)
- read marker keys through the typed-node extra channel - generator send values arrive again (#2163)
- the executor accepts typed nodes - the dict gates silently killed compile-time execution (#2162)
- process exit joins non-daemon threads, like CPython (#2061) (#2149)
- the type-record heuristic excludes Stub - the thread shim carries params+ret but no kind (#2161)
- repair the ruff redness of the hermes census merge (#2153)
- the vendoring fetch, verified end to end (#2145)
- shim the transcendentals to the system libm - the compiler-rt override undone (#2134)
- fence the nonblocking-connect symbols; repair the master ruff redness (#2110)
- compile the runtime with -ffp-contract=off so float arithmetic keeps the oracle's rounding (#2108)
- the plain codec gates exempt the synthetic optional cells (#2107)
- the int-timeout cast of urlopen emits int_to_float, not an empty op (#2105)
- repair the master redness batch - the _tui rename fallout and stale expectations (#2103)
- evaluate the self-reading handle rebind before the overwrite free (#2092)
- marshal the handle return off the type mark, not the thunk name (#2090)
- drop the single-dot segments of join operands (#2088)
- scale the fd poller past the 64-row ceiling (#2069)
- the bundle site-packages leads sys.path ahead of host entries (#2057)
- register inference-derived optionals under the canonical name (#2034)
- the sha-ni message-schedule ordering defect, found by the new parity probe (#2033)
- resolve --call through the unit prefix of the merged module (#2024)
- relocate module call assigns with temporary values into a synthetic init (#2023)
- mint the finally outcome-site outlines at their walks, not upfront (#2006)
- disable the x86 SHA-NI sha256 path until hardware can verify it (#2000)
- keep the dataclass fold to the scalar concrete spellings (#1999)
- run the threading stress suite in the TSan lane (#1994)
- drop the unused compile result in the def-after-use pin (#1995)
- pin the stdlib zip member timestamps off the build wallclock (#1981)
- extract empty directory records as directories (#1976)
- regenerate the kernel inventory for restlower/_tui.py (#1972)
- refuse global-after-use, the CPython SyntaxError (#1959)
- the xterm pending-wrap and charset semantics, pinned by a 64-case differential corpus (#1957)
- prime container-nested class fields cross-module (#1949)
- four slots and evict-smallest for the scan memos (#1953)
- closed container literals exempt the first-binding diversion (#1939) (#1941)
- remove the carried-over LGPL/GPL files, rewrite control clean-room (#1943)
- an explicit import of a primed class rebinds idempotently (#1942) (#1944)
- mangle parameter registers off the block-label namespace (#1930)
- prime the class shapes of imported field types cross-module (#1932)
- memoize the string scans behind iteration (#1938)
- the diversion hidden scan counts stores, not reads (#1892) (#1924)
- build the payload record of a runtime-raised synthetic exception (#1931)
- the Field constraint slice validates under CPython too (#1893)
- module init ordering and relative-import leaf binding across packages (#1891)
- nested-model field defaults + the layer-4 agent loop receipt (#1844)
- a str field with a default parses its wire value (#1842)
- the unread typed-parse binding fences the constant verdict, not the scan order (#1670) (#1823)
- move the cut-release placeholder guard to the tag stage (#1718) (#1821)
- register the bare `x = yield v` target's frame local (#1802)
- iterate lists of synthetic annotation classes without a zero pre-bind (#1799)
- module containers of user-class objects bind through the optimistic scan (#1771)
- a sent value is consumed by exactly one resumption (#1761)
- dispatch do_HEAD handlers (#1723)
- name the rejected entry points when the bench finds nothing compilable (#1743)
- fence the asyncio.sleep result keyword instead of dropping it (#1741)
- write the terminal state when a resumable completes (#1737) (#1739)
- resolve a module-class annotation before the class pass (#1714)
- rfile.read cursor + headers.get absent/empty distinction (#1713)
- key checker expression facts by exact span (#1712)

### Internal
- Internal changes: 39 areas (app-receipts, architecture, authorship, band, benchmarks, census, changelog, ci, class-attr, cli, compat, compat2, ctfe, data, diagnostics, e1, ecosystem, examples, ffi, imports, json, lane, llmclient, mise, model, packaging, pyscriptc-onnxruntime, reexports, release, scripting, skills, stdlib-bench, style, test, threads, tir, tui, vtlib, wasm). Summarize before publishing.
- bench(hermes-census): the repeatable compile census of espetro/hermes-agent (#2155)
- probe(onnxruntime): lean the macos build - skip unit tests and contrib ops (#2147)
- probe(onnxruntime): the macos source-build lane of issue 2102 (#2143)
- llmclient: the catalog-driven reference LLM client (#1898)

## [0.11.0] - 2026-12-11

v0.11.0 turns pyscriptc into a service compiler. The typed-parse model landed slice by slice until `json.loads` under a class annotation parses straight into the struct, the `serve()` framework composes validated routes at compile time behind the FastAPI decorator spelling, and a compiled binary can serve an endpoint whose handler calls a live LLM API over TLS. The language itself took the largest step since the project started: discriminated unions are a real tagged-sum type, operators dispatch to user-class dunders, and the walrus, dict unpacking, literal constructor fields, global mutation and exhaustive-match return flow all lower. Programs embed back into stock CPython as abi3 extension modules importing on 3.11 through 3.14, and the compiler itself now runs natively on Windows.

### Highlights

- **The compile-native service shape lands:** `serve()` composes routes at compile time behind the FastAPI decorator spelling, with query-parameter extraction, compile-time middleware hooks, response-header hooks, status codes and a raw-body escape hatch (#1682). The reference receipt: one static binary serving a validated `POST /ask` endpoint whose handler calls a live LLM API over TLS.
- **Typed parse becomes the model:** `json.loads` under a class annotation parses directly into the struct (#1668), growing slice by slice through optional, scalar-list and nested-model arms (#1669), fused annotated constraints (#1671, #1674), Literal field arms (#1673) and dynamic-value iteration (#1672); `orjson.dumps` serializes a model straight off the struct (#1675, #1683), including list-of-model fields both directions.
- **Discriminated unions are a real type:** `Cat | Dog` forms a tagged sum with construction, return and argument boxing, isinstance as tag test and branch narrowing (#1687), and the typed parse reads discriminator keys into union fields (#1689).
- **The language wave:** arithmetic operators dispatch to user-class dunders including in-place and reflected arms (#1691, #1695), the walrus binding lowers with if-tests in evaluation order (#1690), dict displays unpack left to right (#1692), constructor fields infer from literal assignments (#1694), identity numeric conversions lower (#1693), annotated module scalars bind under `global`, and exhaustive matches read as exhaustive in the return-flow scan.
- **Extension modules import on CPython 3.11 through 3.14 from one artifact** (#1656, #1685): the abi3 floor drops to 3.11 with the import matrix verified in CI — a pyscriptc-compiled validation module inside a stock FastAPI+uvicorn app runs the validate-serialize roundtrip 2.2x faster than pydantic.
- **The compiler runs natively on Windows** (#1681), compiling emitted programs through zig with the runtime surface verified (#1667).
- **Annotated metadata survives** onto dataclass field entries (#1662), non-literal module constants evaluate once at module init (#1665), and the json runtime scans strings once with floats parsed through a stack buffer (#1663).

### Receipt

- Visible corpus score on the release parent (`nightly` visible-score job, run 48665895663, CPython 3.14.9 oracle): 13,851 probes scored, 2,564 pass, 9,741 fence, 1,448 excluded, 57 crash, 35 wrong-output, 6 build-error, weighted pass 1903.3. The 0.10.0 release measured 1,727 pass and weighted pass 1026.3 - pass count grew 48% and the weighted score 85% in one cycle.
- Self-host fences (`tests/census_pins/` pin sum): 3,740 at v0.10.0 and 4,290 on the release parent. The sum grows because the new language features and the service framework add self-host code; it is not a quality score.
- Boxed ledger window (`mise run boxed:cost`, newest window 98c219e39c74..bdbda61217e3, 10 commits): code 4.4%, churn 0.0%, bugs 0.0%, tax 0.0%, drop flag false.
- Release rehearsal on the release parent `7c46cf5a9d687027470ee27ee37d83633c6035e5` (run 48695684589): the build matrix, smoke and wheel verify pass.

### Features
- bind annotated module scalars under a global declaration
- dispatch operators to the reflected dunders second
- unpack dicts in displays left to right
- infer constructor fields from literal assignments
- lower the identity numeric conversions
- dispatch augmented assignment to the in-place dunders
- dispatch arithmetic operators to user-class dunders
- the walrus binding, with if-tests lowered in evaluation order
- parse and dump discriminated-union model fields (#1677 slice 2)
- discriminated unions of model classes as tagged sums (slice 1)
- the abi3 floor drops to CPython 3.11 (#1685)
- serialize list-of-model fields off the struct
- parse list-of-model fields, and runtime-valued request headers
- serialize models straight off the struct through orjson.dumps (#1683)
- the raw-body escape hatch
- response-header hooks
- compile-time middleware hooks
- the FastAPI decorator spelling and status codes
- compile emitted programs natively on a Windows host through zig (#1681)
- query-parameter extraction
- dispatch the do_PUT, do_DELETE and do_PATCH verbs
- the serve() compile-time route composition
- the dumps mirror - serialize a model straight off the struct (#1675)
- fuse the Field pattern constraint into the typed parse (#1674)
- Literal field arms in the typed-parse model (#1673)
- fuse annotated constraints into the typed parse (#1671)
- optional, scalar-list and nested-model arms in the typed-parse model (#1669)
- parse json.loads under a class annotation directly into the struct (#1668)
- preserve Annotated metadata on dataclass field entries (#1662)
- the CPython extension-module output mode (--emit ext) (#1656)
- multi-target tier examples + the wasm wheel packaging fix (#1488) (#1478)
- integration wave 3 (scalar numerics, rindex, isidentifier, strip/replace optional args) (#1642)
- the versioned browser-compiler wasm bundle (#1645)
- copy-box concrete scalar containers into the dynamic sum (#1618)
- lower re.finditer and Pattern.finditer as the materialized match list
- lower html.unescape with the full HTML5 table
- dynamic equality and inferred json typing
- count explain tier usage (#1580)
- landing hero, measured bars, terminal replay and section order (#1572) (#1576)
- examples funnel and playground install panel (#1577)
- shell polish for navbar, theme switch, footer and mobile spacing (#1574)
- playground on the shared shell with gated WASM compiler (#1536 slice 9) (#1553)
- scripted terminal preview on the landing (#1535 slice 8) (#1551)
- agent-first setup prompt, agent.md and pyscriptc skill (#1534 slice 7) (#1549)
- compare index and per-tool pages (#1533 slice 6) (#1548)
- landing editor with preset selector and compiler-verified output (#1530 slice 3) (#1547)
- rebuild the compat page as a searchable coverage explorer (#1544)
- /examples page with real compiled-program cards (#1532) (#1545)
- landing sections for hero, gains, taxonomy, measured, FAQ and CTA (#1529 slice 2) (#1543)
- theme shell — tokens, light/dark toggle, pill nav, footer (#1528 slice 1) (#1539)
- enable warm live compiler preview (#1527)
- add foreign delegate target surface
- gate custom capability manifests
- add asymmetric signing primitives
- add OpenSSL primitive backend pilot
- consolidate client semantics on libcurl
- add pilot capability provenance contract
- add string and byte binding ABI
- refuse island-crossing foreign bindings
- stage locked dependency artifacts into island bundles
- route console scripts through the main compile pipeline
- offload-boundary report for divergence-59 cascades (#1458)
- add the application receipt runner and versioned schema
- add app receipt scenario manifests and dependency providers
- select locked wheel artifacts for bundle targets
- describe the bundle runtime target in the runtime lock
- enable FTS5 in the pyscriptc-sqlite adapter
- consume existing dependency manifests and locks
- add the dependency-source key
- named PS4305 diagnostic when a native Windows compile is attempted
- the call-site type pins are the default (slice A) (#1420)
- the strong receipt, a pure dependency compiles from source and matches CPython (#415) (#1410)
- @specialize and the specialization report (#1309) (#1409)
- the data formats over code points (#477, S5) (#1408)
- G2b generator throw/close semantics with GeneratorExit (#438) (#1407)
- __setattr__ writes lower to a direct hook call with a constant name (#436, D3) (#1405)
- typing.NamedTuple class base as a tuple record (construct, field read, unpack) (#1402)
- property setters lower, c.a = v dispatches to the setter (#439, D4a) (#1401)
- str() of a dynamic value, a dynval class attribute and defaults (#1226) (#1395)
- G3b pass-through decorators and nested generator defs lifted with closure capture (#442) (#1400)
- the O3b container, iter and with protocol dispatch for user classes (#446) (#1399)
- the strictness levels of the typing quality lane (#1315) (#1396)
- a shape-aware first-run toolchain hint instead of a hard ziglang dependency (#1291) (#1391)
- S4 ps_unicode over code points with generated full-range tables (#476) (#1394)
- functools.cached_property instance slot with first-read compute (D4b, #440) (#1388)
- tuple dict keys for setitem, get and in (#1368) (#1390)
- generator methods, self as a copy-in/copy-out frame local and the frame crossings (G3a, #441) (#1389)
- a None-initialised local widens to T | None from its later typed bindings (#1370) (#1387)
- the enum member surface, the StrEnum and flag bases (O5a, #451) (#1384)
- static protocol dispatch for compare, ordering, hash, bool and format (O3a, #445) (#1381)
- per-target probe receipts, the nightly JSON and the static table page (#1380)
- O2b - the cheap class-field refusals lift (constant defaults in any order, tuple defaults, the Optional class attribute) (#1379)
- classmethod calls deliver the class as a compile-time class id (fixes divergence 10) (#1378)
- G2a - yield as an expression lowers, the send receipt byte-matches CPython (#1377)
- the sqlite3 subset for a job queue (#1343) (#1374)
- Popen env=, cwd=, start_new_session= and text mode (#1344) (#1376)
- nargs= on add_argument and the remaining subparser surface (#1373) (#1375)
- the Popen child-handle surface (pid, poll, wait, signals, incremental pipes) (#1366)
- the subparser surface (#1346) (#1371)
- SIGTERM/SIGINT handlers that call a compiled function (#1347) (#1365)
- a pure-dependency IR cache keyed by wheel hash and compiler version (#1364)
- lower the issue #493 tail (dist, ulp, nextafter, modf, frexp, ldexp, expm1, log1p, fma, sumprod) (#1358)
- the log pipeline reference app, the CPU-bound beta showcase (#1361)
- the numeric tower and container algebra match CPython (#504) (#1357)
- a differential probe lane in the nightly that byte-compares against CPython (#523) (#1362)
- UTF-8 text I/O default, strict at the OS boundaries (#478) (#1355)
- the residual TypeVar shapes for #412 — tuple fields, the homogeneous tuple, the lazy bound (#1356)
- close the M1 gaps of #496 (axis argmin/argmax, the dtype alias, the demo) (#1353)
- the math surface completion widens the closed surface (#493) (#1350)
- lower asyncio.to_thread as a synthesized coroutine frame (#1352)
- OrderedDict and defaultdict in the value form, over the closed collections subset (#1351)
- named events for the dependency and package paths (deps.*, package.*) (#1349)
- N3 small-gaps batch - enum-as-int, enum subclass, bool fields, one-field tuples (#1329)
- per-class island demotion plans for the class-base wall (#1326)
- route the @island marker definitions to the island lane (#1322)
- per-base-kind census of the PS2002 class-base fences (#1324)
- add the inert pyscriptc._annotations shadow module (Refs #1306) (#1321)
- the inference coverage report as infer --report (#1304) (#1320)
- the asyncio.start_server server surface lowers (issue #1281) (#1300)
- time.process_time, json bytes input and ensure_ascii=False (#503, #495) (#1299)
- accept any CPython 3.14.x oracle silently and opt in to an older one (#1294)
- the http.server handler surface lowers (the loopback subset, issue #1270) (#1295)
- open_connection and the StreamReader / StreamWriter pair (#1281) (#1288)
- island-side type promotion, isinstance narrows an object value into its arm (#1287)
- dataclasses.field(default_factory=...) lowers to a per-instance default (#1286)
- add --version and -V (#1284)
- the blocking TCP surface (bind, listen, accept, connect, recv, send) (#1275)
- the email builder surface (EmailMessage, set_content, as_string) (#1272)
- subprocess stdout/stderr pipes and Process.communicate (#1266) (#1271)
- json.loads into the tagged dynamic value and its print (#1267) (#1269)

### Performance
- scan json strings once and parse floats through a stack buffer (#1663)
- vectorize the ascii scan behind every str op (#1626)
- gc unused runtime sections (#1568)
- narrow browser compiler kernel payload (#1542)
- minimize browser compiler payload (#1526)
- the per-module fact cache takes the repeat compile off the checker (issue #1318) (#1327)
- the compile-time inference suite, report-only (issue #1319) (#1328)
- the skip fast path takes the engine out of annotated trees (issue #1317) (#1325)

### Fixes
- read a constant-true branch as taken in the return-flow scan
- re-pin the tir baseline for the language wave from the canonical CI generator
- re-pin the tir baseline from the canonical CI generator
- unresolvable union arms keep the erasure, and regenerate the fence surface
- mangle the per-route extraction slots
- strip the query string before the segment match
- iterate list[dynval] and len() of a dynamic value (#1672)
- open files in CRT binary mode and verify the windows runtime surface (#1667)
- evaluate non-literal module constants once at module init (#1665)
- match the re runtime declares to their C signatures (#1654)
- record self-disagreeing oracle probes as flaky in calibration (#1652)
- rebase the native plane's frozen program paths onto the staged data tree (#1649)
- regenerate the tir baseline under the pinned 3.14.9 oracle (#1648)
- lower the ascii encode and decode codecs
- lower the latin-1 encode and decode codecs
- answer the case predicates from the generated case tables
- ride data-carrying programs on the whole-program island
- declare the nightly score source in the regenerated file
- carry the nightly language rows through the union regeneration
- answer str.isprintable from the category table
- report scan errors in CPython's words and positions (#1622)
- type sorted of a set as the element list (#1623)
- answer the str digit predicates from the Unicode tables
- release pin-rescued definitions from the island plan
- append through subscript and call receivers
- answer the str is* predicates from the Unicode tables
- scope comprehension targets to the comprehension
- scale the regex fuel budget with the scan length
- fence the concrete-container dynamic box miscompile (#1613)
- copy homogeneous tuples in list() (#1615)
- fold module-level path constants
- close the union CI gaps
- batch posthog events and count ci usage
- route the elem read through the ir seam; repin for the merged master
- lower rglob, relative_to, is_symlink and dict key iteration (#1603)
- raise the errno's OSError subclass with CPython's message
- freeze __file__ as the source path (#1604)
- fold identity and equality with None on non-optional values
- place the probe lint pin ahead of the imports
- render scalar-member list and dict containers
- lower open errors policies (#1589)
- reify tuple module constants (#1583)
- accept leading inline regex flags
- accept stdio reconfigure errors (#1585)
- lower regex lookaround assertions (#1587)
- capture forward local bindings (#1581)
- bind live dict keyword splats (#1579)
- bind optional import fallbacks (#1578)
- route relative imports to project mode (#1575)
- keep module logger globals in slots (#1570)
- allow scorer island libpython links (#1567)
- decode regex hex and octal escapes (#1565)
- accept hyphenated console scripts (#1564)
- fence module tuple temporaries (#1563)
- print bool results from call entries (#1562)
- enforce supported zig versions (#1561)
- avoid memfs directory stat assertions (#1538)
- avoid pre-hydration playground clicks (#1525)
- keep target resources self-pack compatible
- order delegate artifact output before execution
- harden delegate artifact contracts
- isolate delegate build side effects
- tighten delegate handoff validation
- keep entry initializer execution order
- run program module bodies once
- load config ffi manifests once
- use stable LLVM target ABI wrappers
- make backend receipt host independent
- ignore type-checking imports in cycle detection
- lazy-load artifact staging in self-host binaries
- route packaging through the self-host island
- curated pack modules are not external imports, so a demo importing pyscriptc_ndarray no longer resolves the project lock
- restore PS3103/PS3104 diagnostics and keep wheel URLs out of the cached manifest
- check requirement schemes before at-splitting so bare wheel URLs and local paths parse correctly
- accept the empty cursor slot in the cursor close thunk
- walk returned values without recursion in typing levels
- key the run cache on the dependency inputs
- honor extern manifests in plane and libpython reporting
- bind --ffi manifests in the program catalog pass
- keep the environment marker out of the report's wheel column
- ship runtime lock in the wheel for clean island bundles
- make Iterator[TypeVar] a template instead of invalid IR (#1432)
- fence an attribute write to a class whose collection fenced (#1432)
- fence the zero of a bare Callable annotation (#1432)
- probe the zig candidate and fall back to clang when it is broken
- pass --allow-host-libpython for island benches; fail the check gate on errored benches
- accept PYSC_ORACLE as an oracle path in typeshed probe versioning
- the ndarray receipt times the arithmetic in-process, not only the process
- abort the divergence ledger generator on a broken C toolchain
- sweep temp leftovers a killed compile leaves in the caches
- do not cache a transient build failure (#1437)
- stop redirecting import numpy onto the ndarray pack
- bytes methods use bytes semantics, not str semantics (#1428)
- try-outline env keeps None-typed slots; thread stubs return void (#1427)
- bytes len/slice/index count bytes, not code points (#1416) (#1423)
- drop unused Path import in test_divergences_doc (S7, #479)
- disarm the to_thread waiter when the task runs on, so it resumes once (#1296) (#1421)
- send signal 0 in the os call-table probes, signal 19 stops Linux runs (#1415)
- wake the parked to_thread task the exit check stranded (#1296) (#1414)
- one dest a parent and a subcommand register is one namespace slot (#1404)
- renumber the object/Any divergence to D105 after the D104 collision with #442 (#1403)
- a cross-module class base keeps the inherited method's owner (#732) (#1393)
- carry the island routing notes through every compile path (Refs #1308) (#1323)
- the default driver resolves the ziglang PATH shim (#1292)
- asyncio.gather answers a list, the way CPython does (#1278) (#1285)

### Internal
- The wasm browser-compiler slices land end to end: the versioned wasm bundle, output-perf lane, port isolation and payload narrowing across nine waves (#1645, #1644, #1555-#1559, #1526, #1542).
- The site and docs plane ships wholesale: the theme shell, landing, examples funnel, compare pages, coverage explorer and playground (#1539-#1553, #1572-#1577).
- Nightly, census, tir and fence-surface regeneration infrastructure plus the crypto/delegate/embedded-engine pilots and the boxed-cost ledger tooling.



## [0.10.0] - 2026-11-16

v0.10.0 widens what compiles and runs without a Python install. The tool host now runs on any CPython 3.11-3.15 host with the C toolchain one `zig` extra away, while compiled programs still target 3.14. More of the stdlib lowers natively (bisect, the finite itertools names, os.symlink and readlink, tempfile.mkstemp, uuid, binascii, shlex and secrets), inference picks up chained facts from pyrefly and an own-inference arm, decorators and class bodies lower further, and the embed engine grows a capability manifest, an engine descriptor with `--island-engine` and a PyPy seam.

### Highlights

- **The tool runs on any CPython 3.11-3.15 host** while compiled programs still target 3.14 (#1202); `pip install pyscriptc[zig]` pulls the C toolchain in one step (#1196, #1198).
- **The embed engine grows a seam:** capability manifest v1 with the imports and assess consumers (#669), engine descriptor schema v1 with the loader and `--island-engine` (#1181), and the `ps_island.c` engine seam for PyPy with the driver-emitted `-DPS_ENGINE_PYPY` (#1193).
- **More of the stdlib lowers natively:** bisect.insort over int, float and str lists (#945), the remaining finite itertools eager names (#946), os.symlink and os.readlink (#1164), tempfile.mkstemp returning the (fd, path) tuple (#1177), and the uuid, binascii, shlex and secrets subsets (#806).
- **Class bodies and decorators lower further:** class-body assignments with a runtime value become class attributes (#1204), class-body constants lower (#1166), stacked user decorators lower (#1163), and method and function decorators outside the closed set are erased (#1200).
- **Inference grows two arms:** chained param and return facts arrive via pyrefly infer, and `infer --bridge own` runs the own-inference arm (#731, #1165, #1184).
- **Scripts that shell out, serve files and read mail compile:** `os.system` (#503), `os.pipe`, `os.dup`, `os.dup2`, `os.kill` and `os.killpg` (#1244, #1245), `subprocess.run(timeout=)` with `TimeoutExpired` (#1223), `asyncio.create_subprocess_exec` (#1224), the streaming `hashlib` object (#1249), `tarfile` and `zipfile` reads (#1253), `file.read(n)` (#1227), `sys.stdin.readline` and the stdout and stderr flush (#1225), the `email` read subset (#1228) and the json file surface with non-ASCII input (#495).
- **Annotations accept more shapes:** unions, generic aliases and forward references erase as annotations (#413), `collections.abc` annotations and common `TypeVar` shapes lower (#412), and `object` erases to a tagged dynamic value (#1226).
- **More stdlib subsets:** `heapq` (#487), `selectors` over the loop (#485), `statistics`, `csv.DictReader` and `csv.DictWriter`, `random` choices, samples and distributions (#494), `struct.calcsize` and `unpack_from` (#489), and the `math` inverse and hyperbolic helpers.
- **Packaging and data plane:** a post-link audit refuses a binary that links host libpython (#1247), a pinned static CPython build (#1210), the `pyscriptc-arrow` Arrow C Data adapter (#1229) and the `pyscriptc-ndarray` M1 surface (#1230).

### Receipt

- Visible corpus score on the release commit (`nightly` visible-score job, run 43900530732, CPython 3.14.9 oracle): 13,798 probes scored, 1,727 pass, 10,662 fence, 1,398 excluded, 11 build-error, weighted pass 1026.3. The 0.10.0 beta checkpoint measured 1,671 pass and weighted pass 972.1.
- Self-host fences (`tests/census_pins/` pin sum): 3,414 at v0.9.0 and 3,740 on the release commit. The sum grows because the new stdlib families and the host-only runtime files add self-host code; it is not a quality score.
- Boxed ledger window (`mise run boxed:cost`, newest window `fab0df01a254..682c91a4328f`, 10 commits): code 5.4%, churn 0.0%, bugs 0.0%, tax 0.0%, drop flag false.
- Release rehearsal on the release commit `682c91a4328f9d566671a8abb237d9dbec49a2f4` (run 43803028514): the build matrix, smoke and wheel verify pass.

### Features
- `os.system` shells out through the host shell (#503) (#1265)
- unions, generic aliases and forward references as erased annotations (#413) (#1264)
- the email read subset, `message_from_string` and the MIME walk (#1263)
- json bytes input, `ensure_ascii=False` and the non-ASCII reader contract (#495) (#1262)
- `asyncio.create_subprocess_exec` lowers the spawn and the awaited wait (#1224) (#1260)
- `str.find` with a start, starred list displays, dataclass repr and `except json.JSONDecodeError` (#1246) (#1261)
- `subprocess.run(timeout=)` bounds the child and raises `TimeoutExpired` (#1223) (#1259)
- `sys.stdin.readline` and the stdout and stderr flush (#1225) (#1258)
- `file.read(n)`, the bounded read over a file handle (#1227) (#1257)
- `object` erases to the tagged dynamic value (#1226) (#1256)
- `os.pipe`, `os.dup` and `os.dup2` over the fd runtime (#1245) (#1255)
- a base-annotated slot accepts a field-less nominal subclass (#1243) (#1254)
- the archive surface an installer needs, `tarfile` and `zipfile` reads (#1253)
- `os.kill`, `os.killpg` and the `signal` POSIX constants (#1244) (#1251)
- the streaming hash object, a zero-argument constructor with `update` and `digest` (#1249)
- post-link audit refuses a binary that links host libpython (#1247) (#1250)
- the `/compare` page, the unlisted-is-a-bug pull-quote and the live hero (#1234, #1237, #1238)
- `csv.DictReader` and `csv.DictWriter` over the `ps_csv` core (#1199)
- a closed `heapq` subset (#487) (#1207)
- `collections.abc` annotations and `TypeVar` common shapes (#412) (#1220)
- the `pyscriptc-ndarray` M1 surface, the pack and the perf receipt (#1230)
- `statistics` subset over `list[int]` and `list[float]` (#1231)
- `pyscriptc-arrow`, the Arrow C Data and C Stream data-plane adapter (#1229)
- the `ps_loop` fd poller and the closed `selectors` subset (#1215, #485) (#1219)
- `random` choices, sample, randbytes and the distribution draws (#494) (#1222)
- `struct.calcsize` and `struct.unpack_from` with a literal format (#489) (#1221)
- static single-binary CPython from a pinned source build (#1210)
- PyPy runtime pack, engine GIL discipline and language gate (#1213)
- the `math` inverse, hyperbolic, integer and float helpers (#1217)
- publish the island verdict and the plane split next to the native verdict (#804)
- onefile output for island bundles, composite passes both baselines (#802)
- class-body assignments with a runtime value lower as class attributes (#732) (#1204)
- uuid, binascii, shlex and secrets subsets, and the yt-dlp wall measurement (#806)
- module-scope call results bind a global slot (#502) (#1183)
- the tool host runs on CPython 3.11-3.15, the program still targets 3.14 (#1202)
- the zig extra, one install for the tool and the C toolchain (#1196, #1198)
- hash typed nodes in schema field order without the dict round-trip (#830 P2) (#1201)
- erase method and function decorators outside the closed set (#732) (#1200)
- ps_island.c engine seam for PyPy, driver-emitted -DPS_ENGINE_PYPY (#1193)
- capability manifest v1 and the imports and assess consumers (#669) (#1192)
- the own-inference arm as infer --bridge own (#731) (#1184)
- erase non-dataclass class decorators with a PS3099 divergence note (#732) (#1188)
- engine descriptor schema v1, loader and --island-engine (#1181)
- lower the remaining finite itertools eager names (#946)
- tempfile.mkstemp returns the (fd, path) tuple natively (#1177)
- an R0 real-scripts lane in the nightly ladder (#1172)
- lower bisect.insort over int, float and str lists (#945)
- break the infer fence delta down by family and code (#1173)
- privacy-respecting PostHog analytics for the public site (#760)
- Polar sponsor link, badges and CTA button (#755)
- a Flask and a FastAPI app compiled to one binary, with the bundle walk fixed (#775)
- lower class-body constant attributes (#1166)
- lower os.symlink and os.readlink (#1164)
- supply chained param and return facts via pyrefly infer (#731) (#1165)
- lower stacked user decorators on module and nested defs (#1163)

### Fixes
- the qualified `module.Class` annotation names a cross-module class (#1252)
- model `try`/`finally` in `_always_terminates` in the IR verifier (#1185) (#1218)
- anchor the hero CTA scrim to the button row (#1233)
- stop inferring an island top level from closed-import-table fences (#1175)
- next(iter(d)) peeks the first key instead of materializing it (#1170)
- a module island-value binding adopts the seed's object (#769)
- keep the hero backdrop behind the CTA row (#754)
- count four doc-coupled seams tests after the first_class_scripts removal (#762)
- skip .py files CPython cannot name in tree scans (#764) (#1162)
- hash the scorer cache key once, the cache post step failed re-evaluating hashFiles (#1143) (#1148)
- do not stage a bundle for programs without island references (#1146)

### Internal
- the emit/llvm mixins read the typed `_irnode` record on the `_stmts`, `_exprs` and `_funcs` slices, with the TIR hash gate on the PR path (#829, #830).
- the architecture inventory, the plane-map guide and the v0.10.0 release-notes draft land as documents (#785, #799, #1205).

## [0.9.0] - 2026-11-08

0.9.0 makes the new compiler architecture the default. Programs now compile through the typed HIR, a three-address MIR with a control-flow graph, a verifier (MVS codes) and a printable IR, and `PYSC_MIR=0` keeps the old direct path as an escape hatch until it is removed in 0.10.0. Output speed is unchanged against the old path (geomean 1.02); the gains are in what compiles natively, the island floor, and compile-side speed and distribution.

### Highlights

- **New architecture is the default:** the MIR lane, its verifier and printable IR replace the direct path (#1067).
- **Mixed programs stay mostly native:** a fenced module no longer demotes the whole program, and island classes cross module boundaries (86% of yt-dlp top levels native) (#793, #1071, #1099).
- **No Python needed to run the compiler:** a self-compiled `pyscriptc` bundle (#1068).
- **More code lowers natively:** unannotated code via `--infer` pins and global export slots, inferred generator element types, bare `list`/`dict`/`set` annotations (#792, #1042, #1107).
- **Faster compile steps:** cached typeshed, overlapped type check and emit, and a precompiled island code cache (#1077, #1082, #1083).

### Receipt

- Flip receipts: MIR slice coverage 42/42; `runtime_ab` (stdout, stderr, exit code) 67 PASS, 0 FAIL, 0 ERROR, 1 SKIP (`json_like_dump`, PS1104/PS2002 on `object`/`isinstance`).
- Speed: MIR versus the direct path, perf geomean 1.02 (`scripts/mir_perf_ratio.py`). No speedup is claimed.
- Self-host fences (`benchmarks.compat2.census_self`): about 4041 to 3328 on the new architecture.
- Boxed ledger (`mise run boxed:cost`, window `13163f86b304..15ca4f824cfe`): code 5.4%, churn 0%, bugs 0%, tax 0%, drop flag false.
- Release rehearsal: build matrix, smoke and wheel verify passed on `5048a563`.

### Features
- native lowering for binary_trees, exceptions_flow, generators_comp (runtime_ab 64->67 PASS) (#1124)
- a divergence ledger with a probe per entry (#1109)
- fence mutations and copy-aliases of module-scope container constants (#1111)
- bare list/dict/set annotations as Any-slot containers (#1107)
- coverage and assess survive a real package tree (#1102)
- a bytecode-backed lazy island seed (#1101)
- route import cycles island-side so the plane split engages on yt-dlp (#1099)
- strict corpus A/B lane over unstripped stdout bytes (#1095)
- island classes cross the module boundary, 86% of yt-dlp top levels native (#1071)
- self-host fence batch B2 (-61: attribute receivers for append/add, write_text/update kwargs) (#1079)
- verdict ratchet ages persistent wrong-output rows into findings (#1090)
- MIR lane becomes the default (MIR_DEFAULT = True) (#1067)
- self-compiled pyscriptc bundle that runs with no Python installed (#1068)
- per-module plane split, clean modules stay native beside a fenced module (#793)
- global export slots and --infer pins, so unannotated code lowers natively (#792)
- resolve global-aliased imports at module scope (fence T4) (#1064)
- admit linked_list and quicksort into the MIR leaf slice (#1047)
- infer unannotated generator element types; fix send-None recv path (#1042)
- lower print() of list, dict and set values (#1049)
- admit list[bool] into the slice, unfencing sieve and nqueens (#1031)
- zip() over 2+ sources and str sources, enumerate() over str (#1046)
- admit dict ops and str.split into the leaf slice (#1037)
- admit user-class values and non-module callees in the leaf slice (#1035)
- admit str subscript, chr and ord into the leaf slice (#1033)
- lower try statements and exception flow through the MIR lane (#1030)
- admit dict values, list[str], str.join and builtins.format into the leaf slice (#1029)
- admit str values, concat, compares and builtins through the MIR lane (#1022)
- lower tuple-class values through newobj/setattr/getattr (#1025)
- admit recursive calls and int bitwise ops into the leaf slice (#1023)
- per-function MIR-or-direct adapter with fallback telemetry (B11) (#1018)
- admit runtime-ABI module calls and nested list shapes (#1021)
- lower none-typed print builtin calls into the leaf slice (#1017)
- lower list[int] and list[float] through the MIR lane (A9 step 1) (#1019)
- admit int & and int_to_float casts into the leaf slice (#1016)
- str value type (A8 step 1, M-1) (#1015)
- admit short-circuit, ternary and augmented assignment into the leaf slice (A6/A7) (#1014)
- lower calls of scalar user functions through the MIR lane (#1013)
- add MIR_CALL with builder emission and verifier rules (#1012)
- --emit mir prints the leaf-slice MIR as text (#991)
- compat_mir_flip receipt driver for the MIR default flip (#1009)
- out-of-slice reasons table in compiler_progress (#993)
- MIR vs direct perf ratio receipt (#977)
- report outcome flips both directions (#982)
- MIR slice coverage metric in the compiler trend table (#944)
- accept None returns in the MIR leaf slice (#941)

### Performance
- idle-skip the dict conversion; typed constructors for the coro helpers (#1118)
- persist compiler identity and overlap pyrefly with emit/link (#1082)
- write .ir.json only when asked (#1092)
- cache the patched typeshed content-addressed (#1077)
- embed a validated precompiled code cache for the program island (#1083)
- reuse a name's live value for reads inside one block (#1063)

### Fixes
- rewrite the stdlib.sys.argv probe without len(argv[0]) (#924) (#1135)
- disable the uv cache in the release checksums job (post-step failed with nothing to cache) (#1142)
- run the release notes script on Python 3.14, the runner python3 rejects PEP 758 syntax (#935)
- int() separator, Unicode strip and repr'd message for the base form (#1119)
- run a peeked call value once, not twice (#1098) (#1117)
- run multiprocessing -c children inside the island (#1105)
- read dotted class names in attr keys; unfence sum over generators (#1103)
- str.rsplit maxsplit; print() of nested list/dict/set values (#1084)
- defer resolution diagnostics to the lowerer (#1088)
- __name__/pickle/atexit island floor fix (#1087)
- a bare isinstance dict target no longer crashes type_key (#1085)
- realpath keeps the resolved prefix; triage of the #924 nightly rows (#1080)
- island argv[0] keeps the binary path; report why the plane map demotes a function (#1076)
- unblock flip receipt tooling (#1060)
- pkg class export on module.Class calls, isinstance bare-container fold (#1061)
- compile and run yt-dlp end to end on the island tier (#791)
- unfence augmented assignment on subscript/attribute targets and str-iterating accumulators (#1028)
- skip shared ast context singletons when picking the deepest-node span (#1026)
- CPython 3.14 int() literal parity and shutil.which None (#965)
- sort synthetic class install so .ll is PYTHONHASHSEED independent (#817) (#936)

### Internal
- Internal changes: 49 areas (agents, assess,reduce, binding,boxed, check, ci, cli, config, coro, coverage, debug, decisions, docs, dwarf, e1, emit/llvm, emit/llvm _abi,_calls, emit/llvm _calls, emit/llvm _core, emit/llvm _exprs, emit/llvm _funcs, emit/llvm _print, emit/llvm _stdlib, emit/llvm _stmts, factsbridge, ffi, ffi_manifest, ir, irverify, lower, mir, mirverify, module, nightly, notes, p6, package, plan, plans, project, refactor, release, restlower, runtime-ab, selfhost, stdlib_queue, stubs, test, tests, verify). Summarize before publishing.
- bench(ytdlp): composite benchmark, first result FAIL (1.36 to 1.47) (#1100)
- selfpack: the self-hosted compiler as a single binary, and the PS1104 receipt (#773)
- test+docs: TIR/IR hash coverage pin and retirement cross-links (#830 follow-through) (#1006)
## [0.8.0] - 2026-11-05

0.8.0 is the architecture release. The compiler's lowering stage is split into typed HIR and MIR slices behind opt-in lanes, with fixed-point, per-function IR digest and TIR gates guarding that the output stays byte-identical. Users get `https://` over libcurl, native `super()` with two arguments, frozen and slots dataclasses, `while` and `for range` loops in the MIR lane, an opt-in project bundler and a Windows install script. Measured against 0.7.0 on the same scorer, probes and workloads, compat outcomes and speed are unchanged within noise (see Receipt).

### Highlights

- **https:// works natively,** over libcurl linked at build time and a registered TLS backend interface (#881, #884, #235).
- **More Python lowers natively:** two-argument `super()`, frozen and slots dataclasses, statically-lengthed starred call arguments and `dict[K, Any]` / `list[Any]` bridge reads (#815, #814, #837).
- **Opt-in MIR lane (`PYSC_MIR`)** emits byte-identical output to the direct path and now covers `while`, `break`, `continue` and `for range` (#813, #906, #911, #916).
- **Opt-in AST-level project bundler** and a Windows install script (#846).
- **Debuggable compiler:** per-stage rss and IR counters in `--debug=stages`, and per-function IR digests that name the first differing unit (#847, #866).

### Receipt

- Compat (scorer v2, 13,798 visible probes, CPython 3.14.9 oracle, baseline v0.7.0): pass 1635 and weighted pass 919.0 of 8429.4 (10.90%) on both 0.7.0 and this release, with 0 outcome flips in either direction. Expected for a behavior-preserving architecture release.
- Speed (`benchmarks.baseline`, 20 runs per workload, ratio pyscriptc / CPython, lower is faster, baseline v0.7.0): kernel 0.0358 to 0.0363, stdlib 0.0764 to 0.0757, scripting 0.0454 to 0.0435, island 0.4697 to 0.4640. All inside the noise: no regression and no gain.
- Release rehearsal: build matrix, runtime packs, smoke and wheel verify passed on the base commit `f782151c`.
- The full tables are recorded on #852 and #924.

### Features

- **https://** over libcurl linked at build time, on a transport interface with a registered TLS backend (#235, #881, #884).
- **Native `super()`** with two arguments, and frozen and slots dataclasses (#815).
- **Starred call arguments** of known length lower natively (#814).
- **Bridge-resolved reads** of `dict[K, Any]` and `list[Any]` (PS1104 option B) (#837).
- **`text=True` and `encoding=`** are honored in native `run` (#736).
- **MIR leaf lane:** the `PYSC_MIR` opt-in lane, plus `while`, `break`, `continue` and `for range` (#813, #906, #911, #916).
- **`--debug=stages`** reports per-stage rss and IR counters (#847).
- **Per-function IR digests** name the first differing unit (#820, #866).
- **Opt-in AST-level project bundler** (R7) (#846).
- **Windows install script**, and generated CLI, config and diagnostics reference pages.
- **Streaming TIR gate, stage-2 fixed-point lane and progress tables** in the nightly and fixpoint job summaries (#834, #841, #840, #867, #887).
- **Typed HIR node module** and the first `lower/_core` slice (#839).
- **Landing page** redesign with new Open Graph cards.

### Fixes

- **Binary operands** evaluate in source order (#905).
- **Typed lowering regressions** restored: subscript, call extras, `ffi_manifest` and island call keys (#869, #861).
- **MIR leaf emitter:** bool consts, helper-copy result tags and negative leaf constants (#889, #873).
- **PEP 585 `dict`** spelling lowers like the `typing` spelling (#855).
- **Protocol receiver dispatch** and the memoized self census (#801, #835).
- **Island call inside an f-string** placeholder lowers (#734).
- **Linux bundle** is trimmed under the size gate and a red embed acceptance is surfaced (#888).
- **Release and nightly pipeline:** compat site data step, TIR hash baselines, rehearsal version stamp, Windows stamp shell and runtime pack extraction (#790, #925, #926, #928, #929, #930, #931).
- **Landing copy** corrected to measured claims.

### Internal

- Lowering split into mixin modules under `lower/`, with per-seam fences and a progress table (#852).
- Release preflight job and macos-26 runners (#932, #933).
- Nightly builds the site over the exact snapshot the bot PR carries.

## [0.7.0] - 2026-10-27

### Receipt
- Boxed ledger (window of 10 commits, `benchmarks/compat2/boxed_cost.py`): code share 5.0%, churn 7.7%, bug share 20% (1 of 5), iteration tax 10%, drop flag false. Earlier windows had bug shares of 75% and 100% on tiny samples, so the trend is watched, not yet a trigger.
- Dogfood: 8 of 8 corpus scripts and 8 of 8 libraries run at least on the island floor.
- Django assessment: 84.4% of definitions run on the island, 55.2% natively.
- Release rehearsal: build matrix, smoke and wheel verify passed on the base commit `954d6943`.

### Added
- os.walk, json.load, json.dump and the time clocks (#509) (#724)
- stage license texts into share/licenses of bundle outputs (#718)
- trimmed stdlib zip and bundled pure-Python dependencies (#659, #660) (#716)
- the pinned CPython runtime pack and the --embed-python seam (#657, #658) (#707)
- relocate program data files and __file__ under the program island (#665) (#708)
- pin unannotated parameters from argparse namespace fields (#703)
- mechanical deltas for real-script ports (narrowing, kwargs order, argparse, class loops) (#654)
- run multi-module programs whole on the island (#656)
- route fenced class definitions to the island floor (#628) (#637)
- native ports of real sibling scripts and delta receipts (#633)
- foldable unannotated module constants and stdlib import rows (#631)
- route module-level import fences to island top level (#627) (#630)
- cascade island caller definitions to native siblings (#620, #621, #622) (#625)
- support keyword arguments and varargs forwarding at island call sites (#605) (#624)
- suppress checker diagnostics in island definitions (#623)
- island module top level (#619)
- per-definition plane map and run --report (#618)
- per-definition fallback planner routes fenced definitions to the island (#612) (#617)
- unmarshal function return values into typed locals (#602) (#607)
- lower stdlib keywords and format Path/exc in f-strings (#595, #596) (#616)
- closed surface for script CLIs (#510) (#565)
- fast shutil.copyfile using platform ladder (#581)
- enforce refuse lane from imports policy table (#406) (#577)
- nativeDefinitions positive count in summary, report, and telemetry (#470) (#576)
- compile with --emit binding to produce ctypes loader module (#457) (#573)
- filter self routes, report import share, and cap output in assess (#570) (#572)
- assess PATH for native gains and island routes (#558) (#569)
- call-table rows for int base, open encoding and subprocess check (#563)
- requests.get pilot, generic trampoline and call wiring (#553) (#567)
- name runtime reflection and add the capability ladder (#564)
- differential receipt against the pinned CPython oracle (#555) (#559)
- island as per-import policy only, requires libpython label and reach export (#157) (#566)
- must-fence adversarial corpus and soundness ratchet gate (#560)
- stage a package's data files at the compile-time path (importlib.resources) (#550)
- S3, format, the is* predicates and repr over code points (#552)
- S2, the code-point runtime for constructors and the case family (#547)

### Fixed
- pass pbs_licenses to Nuitka as a file glob, not a directory (#718) (#726)
- realpath(strict=False) joins a missing tail lexically (#714) (#723)
- match CPython 3.14 platform.platform() output (#713) (#722)
- mirrored returns int where CPython expects (#712) (#721)
- default argparse prog keeps the source .py name (#711) (#720)
- help-probe no longer crashes on repeated add_argument registration (#710) (#719)
- refuse cross-package island imports with a named PS2002; route module assignments to the island top level (issue #641) (#705)
- island module handles re-entered from a nested def scope (#702) (#704)
- lower -> NoReturn and sys.exit(str) instead of fencing (#645) (#701)
- set island sys.executable and register the seed module (#698)
- route user-decorated module functions to the island (#676) (#694)
- island module handle peeked outside a lowering scope (#650, #643) (#691)
- island function calls see process argv; native function values demote (#635, #675) (#692)
- route unbounded annotated int growth to the island (issue #677) (#685)
- demote native callers that pass mutable containers to island callees (#674) (#684)
- carry SystemExit str payloads across the island seam (#683)
- fence untyped decorator expressions with PS2006 (#644)
- environment alignment, dependency search path and CLI routing (#615)
- report a compiled raise to the ctypes caller (#604) (#610)
- distinguish submodule relative imports from cycles (#598, #599) (#608)
- exit with the SystemExit value, not 1, when uncaught (#603) (#609)
- backfill .imports for older unpack cache entries (#562) (#584)

### Performance
- double the set index table instead of re-deriving it (#646)
- add ARMv8 and SHA-NI hardware dispatch for SHA-256 (#583)
- stat-based cache key and lazy compiler imports on warm run path (#580)

### Changed
- use docmd's llms plugin and append only the data files section (#640)

### Docs
- runtime pack licensing, security cadence and the embed CI jobs (#706)
- remove owner machine and identity leaks from notes and plans (#699)
- the native Python typing guide, and the typing framing fix (#697)
- assess nono sandbox for bounding agent sessions (#696)
- analyze mixed-plane modules, the 58.4 vs 18.4 gap and multiprocessing (#678, #641) (#687)
- measure the island remainder across scripts, libraries and packages (#682)
- record the accepted boxed churn and the lowered drop flag (#655)
- assess compiler and user-code profiling and idiom preferences (#647)
- evaluate fence lowering sequencing options (#634)
- assess compiling the harness session CLI (#649)
- add pytest native-compile assessment note (#648)
- split documentation by update cadence and align with typed subset scope (#632)
- island floor user guide for weekly use (#629)
- island floor granularity, per-definition fallback design (#597) (#611)
- document stability tiers, contracts, and packaging hygiene (#465) (#582)
- the first-class script bar and beta-readiness checklist (#507) (#579)
- renumber divergences 35-41 down to 34-40 after 34 was dropped (#578)
- generate what-will-fail page from R0 corpus fences (#508) (#574)

### CI
- drop the 5-day minimum between minors (#725)
- nightly compat snapshot 2026-10-24 (#549)

### Other
- bench(real): time the native ports and keep one island floor page (#639)
- bench(real): island floor performance on the eight dogfood scripts (#636)
- bench(scaling): add data-shaped scaling cases and complexity guards (#387) (#589)
- docs+fix(divergences): floordiv-by-zero doc, os.mkdir FileExistsError, and chr fences (#529) (#575)
- dx(compile): print the root fence and count the cascade (#511) (#571)
- bench: the library receipt, certifi compiles and matches CPython (#409) (#561)
- lower: local, parameter and return inference from the bound value (#500) (#551)

## [0.6.1] - 2026-10-24

### Added
- S1, the decision record, the fence fixes, and the interim warning (#538)
- __getattr__ reads lower to a direct hook call with a constant name (#434, D2) (#542)
- prune the unreached dependency fences by reach (#424) (#535)
- a re-export in an __init__.py binds like CPython (#516)
- the four generator statement shapes lower (G1) (#482)
- migrate pyscriptc-orjson onto the #377 pack format (#471)
- feed the deps report sourceRoots into the compile path (#398) (#463)
- refuse the dynamic attribute protocol hooks by name (PS42xx) (#461)
- skip tests, test_*.py and dist-info when unpacking pure wheels (#431)

### Fixed
- byte-parity with CPython 3.14 for sum, round, tuple display, NUL in str and universal newlines (#514, #517, #518, #519, #528) (#544)
- module-scope containers keep reference semantics (#512), plus sort, mutators, assert and bare-raise (#541)
- bare deque annotation crash, regenerate IR_HASHES for IR_VERSION 2 (#545)
- compute the snapshot date in the shell, env values are not expanded (#462)

### Performance
- the map and set indexes replace the linear scans (#464)

### Docs
- the real-script support statement and the beta scope expectation (#537)
- the 2026-10-24 CPython divergence audit (#536)
- the packages and apps page, the tiering policy for the blessed list (#521)
- the code-point str model plan and the owner decision (#480)
- the pack format spec for #377 (#460)

### Other
- lower: local, parameter and return inference from the bound value (#500) (#540)
- deps: map import names to distributions from top_level.txt, recorded at unpack (#539)

## [0.6.0] - 2026-10-23

### Added
- wasm32-wasi modules via zig cc (stacked on #249) (#313)
- windows portability and zig driver preference (#249)
- the network receipt, a loopback HTTP client and server harness (#389)
- the asyncio Lock, Event, Semaphore, Queue and to_thread (#180 D3) (#379)
- the sqlite end-to-end pilot, host and musl (#66) (#367)
- await inside with and the child's failure reaches the awaiter (#337 C1) (#365)
- beta channel tooling (v0.6.0-beta.N tags, beta bar, tester docs) (#362)
- lower asyncio.wait_for, task.cancel and CancelledError (#179 D2) (#363)
- --emit lib, the static-library mode for the mobile triples (#364)
- list and dict marshalling for manifest functions (#236)
- link manifest sources and archives in link_binary (#220) (#349)
- lower asyncio.create_task and Task handles (#179 D1) (#350)
- str, bytes and opaque handle marshalling with borrows and consumes (#224) (#348)
- lower queue.Queue, LifoQueue and SimpleQueue (#172 Stage C) (#346)
- lower yield inside try/except/finally with a susp-guarded finally (#345)
- lower @contextmanager through the generator frame (#343)
- --ffi flag with scalar manifest call lowering, nativeprobe as a manifest (#218) (#339)
- lower cross-module await through the export table (#338)
- lower orjson.dumps / orjson.loads through the pyscriptc-orjson pack over ps_json (#330)
- lower jwt.encode / jwt.decode for the HS* family through the pyscriptc-jwt pack (#328)
- project mode, one binary per [project.scripts] entry point (#325)
- lower async def as a class method on the coroutine frame (#335)
- split generators and contextmanager families (#336)
- PSxxxx histogram, binary size and the run.finished event (#257) (#331)
- generator protocol surface - send, throw, close, next with default (#333)

### Fixed
- capture the snapshot PR number from gh pr create output (#397)
- guard ps_http.c for targets without BSD sockets (#376)
- coverage_map SHARED_CORE names the emitter package over the llvm.py shim (#375)
- anchor every sequence and map in an exit registry (#370)
- a wasm target refuses the thread primitives at link time (#352)
- tempdir trailing slash and stderr print link on Darwin (#344)
- a thread target that raises does not kill the process (#342)
- replace stale argparse fence pin with sqlite3 (#341)
- master test failures: typeshed Iterator rows and jwtapp package shape (#340)

### Performance
- generator receipt tool and three perf fixes in the try path (#351)

### Docs
- complete the 0.6.0 section and record the network receipt (#418)
- DRAFT root PRIVACY.md, needs owner approval (#297)
- 0.6.0 support-state sweep (#369)
- the boxed window after the stage C merges (#371)
- the boxed window after the threading stages (#359)

### Build
- make mise.toml the default task runner (#360)

### CI
- the ThreadSanitizer receipts (#172 Stage D) (#347)

## [0.6.0] - Unreleased

### Added
- `urllib.request` and `urllib.error` through a native HTTP/1.1 client (`ps_http.c`): `urlopen` with `data`, `timeout`, headers and method via `Request`, redirects, chunked decoding, `HTTPError` and `URLError`; `https://` stays fenced until TLS (#235) lands (#322)
- threads: `threading.Thread`, `Condition`, `Semaphore`, `Event` and `queue.Queue`, `LifoQueue`, `SimpleQueue`; on `wasm32` the link is refused with a diagnostic (#172 stages C/D, #353, #346)
- asyncio surface: `asyncio.run`, `asyncio.sleep`, `asyncio.gather`, `asyncio.create_task` with `Task` handles, `asyncio.wait_for`, `task.cancel` and `CancelledError`, `async def` as a class method, cross-module await through the export table, `await` inside `with` (#335, #338, #350, #363, #365)
- generators: the protocol surface (`send`, `throw`, `close`, `next` with default), `yield` inside `try`/`except`/`finally` with a suspension-guarded `finally`, and `@contextmanager` through the generator frame (#333, #343, #345, #367)
- FFI: the `--ffi` flag with scalar manifest-call lowering, `nativeprobe` as a manifest, `str`/`bytes`/opaque-handle marshalling with borrows and consumes, list and dict marshalling, and linking manifest sources and archives in `link_binary` (#339, #348, #361, #349)
- project mode: one binary per `[project.scripts]` entry point (#325)
- `--emit lib` static-library mode for the mobile triples (iOS, iOS simulator, Android), a smaller artifact than the full mobile build (#364)
- `jwt.encode` / `jwt.decode` for the HS* family through the `pyscriptc-jwt` pack (#328)
- `orjson.dumps` / `orjson.loads` through the `pyscriptc-orjson` pack over `ps_json` (#330)
- PSxxxx fence-code histogram, binary size and the `run.finished` telemetry event (#331)
- asyncio `Lock`, `Event`, `Semaphore`, `Queue` and `to_thread` (#379)
- Windows and `wasm32-wasi` cross-compilation via zig cc, experimental (#249, #283, #313); see divergences 30-33
- FFI F3 sqlite pilot (#367)
- `PRIVACY.md` at the repo root documenting telemetry (#297)
- beta channel tooling: `v0.6.0-beta.N` tags, a beta bar, tester docs (#362)

### Fixed
- a thread target that raises no longer kills the process (#342)
- a `wasm32` target refuses the thread primitives at link time with a diagnostic instead of a link failure (#353)
- tempdir trailing slash and stderr print link on Darwin (#344)
- master test failures: typeshed `Iterator` rows and the `jwtapp` package shape (#340)

- `ps_http.c` is guarded on WASI and Windows and raises `URLError` there (#376)
- ASan exit-registry fix for runtime allocations (#370)
- nightly snapshot PR number capture (#397)

### Changed
- coverage `SHARED_CORE` prefix helper (#375)
- `.python-version` pinned 3.14 for tooling (#393); removed 2026-10-27 when the site build went python-free (mise.toml pins the version)
- `mise.toml` is the default task runner (#360)

### Performance
- network receipt (#389), compiled client vs CPython wall, median of 5: sequential GET 56.7 vs 99.2 ms, POST 40.4 vs 84.3 ms, threaded GET 55.6 vs 95.8 ms, POST 30.4 vs 76.0 ms (1.3x to 2.5x). Run `uv run python -m benchmarks.net.run`
- generator receipt tool and three perf fixes in the try path (#351)

### Docs
- the boxed window after the threading stages (#359)

### Internal
- generator and contextmanager coverage families split (#336), bridged fence census (#329), PyreflyBridge checker lane (#327), checker version in the irscore baseline header (#326)

Receipt: the network benchmark above (perf number with a CPython baseline).

## [0.5.1] - 2026-10-23

### Added
- bridged fence census, with the measured param-inference and uninitialized-field verdicts (#329)
- PyreflyBridge, the pyrefly lane behind the CheckerBridge surface (#327)
- record the checker version in the irscore baseline header (#326)
- lower generators in package units and as methods (#165) (#324)
- native HTTP client with redirects and request control (#322)
- the R2 tree corpus and the adoption ladder on the compat page (#323)
- lower yaml.safe_load through a C YAML-to-JSON pass (part of #62) (#315)
- lower dotenv_values / load_dotenv through a C dotenv-to-JSON pass (#314)
- assemble one site: landing, docs and compat at pyscriptc.pages.dev (#305)
- --debug-info emits DWARF so a debugger names the Python line (#299)
- add a test-case reducer (pyscriptc reduce) (#300)
- build the compat site data file and update it nightly (#298)
- --timings per-stage wall times (#277)

### Fixed
- regenerate compat.json after the generator census change (#332)

### Changed
- move docmd build and node workspace under docs/.docmd (#310)
- split llvm.py into the emit package with an IR-reader seam (#303)

### Docs
- move ARCHITECTURE.md into .agents/docs (#308)
- unify the documentation sources (#302)
- minimal hand-edited README, generator retired (#296)
- add security policy (#281)

### Build
- move .agents/docker to top-level docker/ (#282)

### CI
- install wrangler with npm, not pnpm (#307)
- put the pnpm global bin on PATH for wrangler (#306)

### Other
- D3: emitter seam tests and per-branch golden corpus (#317)
- Docs: backend contract and the curl HTTP bridge (#316)
- Make pip install ziglang satisfy which(zig): PATH shim, version pin, support matrix (#311)
- IR verifier in debug mode plus LLVM verification of the emitted .ll (#278)
- D3: emitter unit-test seam and per-node-kind golden IR corpus (#279)
- Add --sanitize=address,undefined to compile plus an ASan+UBSan CI job (#276)

## [0.5.0] - 2026-10-22

### Added
- checker bridge — feed mypy's inferred-type map into lowering (#202)
- lower tomllib.loads through a C TOML-to-JSON pass (part of #62) (#252)
- typed extern manifest parser and validator (#182)
- pyscriptc-sqlite adapter (manifest, pyi, thunk, pinned sqlite) (#247)
- allow urllib.parse.SplitResult in annotations and imports (#248)
- native Thread, Event, Condition and Semaphore (P2a phase 2) (#194)
- minimal async/await on coroutine frames (P3a) (#193)
- native Lock, RLock, get_ident and current thread (P2a phase 1) (#190)
- pin the scorer oracle to CPython 3.14 (#210)
- math and operator families (#201)
- script stdlib families (os, pathlib, shutil, subprocess, datetime, itertools) (#188)
- exception hierarchy, object surface, and try/finally semantics (E2 M2-M5) (#186)
- coroutine lowering decision doc and reserved coroutine exception codes (#200)
- stub-path and ffi keys, PEP 723 dependency lanes (#199)
- pyscriptc run FILE with a content-hash binary cache (#198)
- resolve PyPI dependencies and cache pure-Python wheels (partial) (#138)
- multi-file programs with __main__.py as the entry point (R2) (#191)
- script corpus for the R1 rung of the adoption ladder (P6) (#185)
- per-import lane classifier for the adoption ladder (#184)
- stub discovery and typed-signature registry (partial) (#140)
- generator frames pass skeleton (P0) (#142)
- PEP 723 + pyproject/pyscriptc.toml config surface with imports policy table (#187)

### Fixed
- evaluate module-call arguments once (#245)
- require Python 3.14, the version the source and parser need (#244)
- write every fixture atomically so the tar writer never reads a truncated file (#205)
- write bundle.tar atomically so xdist workers never read a partial archive (#197)

### Docs
- add logo assets and wire into README and docs site (#256)
- generated support status tables (#246) (#251)
- point to GitHub milestones and Horizon instead of release versions (#216)
- GitHub Project line names only v0.5.0, v0.6.0 and Future (#214)
- state the CPython 3.14 pin and parity contract (W1, W3) (#209)
- re-census PS4xxx refused-features + T0-T3 tier model (#203)
- plan lives in GitHub milestones and project, drop roadmap file (#206)

### CI
- regenerate IR_HASHES on Linux and enforce in CI (#212)

## [0.4.1] - 2026-10-22

### Added
- erase ABC/Protocol bases and typing overloads (T2-2) (#124)
- T2-5 static folds for builtin calls on constants (#123)
- normalize positional-only and keyword-only parameters (T2-3) (#122)
- Optional widening (nested None arms, PS1102 for multi-arm optionals) (#136)
- **kwargs params lower as dict[str, T] + leftover-keyword packing (#121)

### Fixed
- smoke compiles its own hello(n) fixture, not the first-run demo (#189)
- v0.4.1 alpha first-run package (#133)
- first-run notice, no events before it (#56) (#131)

### Performance
- cache the Nuitka onefile payload under the user cache dir (#135)
- runtime object cache with parallel builds (#132)

### Docs
- delegation models and subprocess harnesses (#141)
- project board scheme, PR-only master rule, active plan pointer
- PR-only master ruleset, cut-release bypass path, threshold explainer
- bar-gated release policy, milestones, rehearsal requirement
- note the retroactive GitHub releases for 0.2.x

### CI
- add content-keyed caches (zig, ccache/Nuitka, scorer) (#134)
- rehearsal dispatch, bar-gated cut-release, publish gate (#130)
- shard macos-safe with pytest-split and xdist (#128)

## [Unreleased]

First-run fixes for the v0.4.1 alpha.

- New: `pyscriptc imports FILE|DIR` classifies every import of a program or package tree into its compat lane: standard library, native-backed (a C, C++ or Rust extension), curated-replacement (a planned pack) or pure Python. The verdict comes from the closed import table, a data file of known native-backed distributions, and offline distribution metadata (the wheel `RECORD`, an unpacked tree). Nothing reaches the network. See `.agents/docs/spec/import-classifier.md`.
- Fix: `compile FILE --run` without `--call` now runs the file's own script, including the body of `if __name__ == "__main__":` when the module also defines `main`. Before, it compiled a no-op binary and exited 0 silently. When there is nothing to run it prints a note naming `--call` on stderr.
- `compile` checks for the C driver (clang, or zig with `--driver zig` / `PYSC_CC`) before doing any work when the output needs one, and points at `pyscriptc doctor` instead of failing deep in the link step. `--emit ir|llvm` need no toolchain.
- Fence messages name operators and constructs as written in source (`` `*` on str and float``, `f-string`, `starred expression`) instead of AST class names (`Mult`, `JoinedStr`, `Starred`).
- Docs: README and getting-started now agree with the changelog (binaries bundle pyrefly, macOS x86_64 is built, emitted programs cannot compile on Windows yet) and lead with `pyscriptc coverage`. New `examples/hello.py`.

## [0.4.0] - 2026-10-21

The rest-of-stdlib lowering moved out of one 5000-line file into a package, with no behavior change.

- Refactor: `restlower.py` is now the `restlower/` package (one module per stdlib area: datetime, pathlib, hmac, time, random, csv, textwrap, copy, collections, itertools, functools, operator, min/max/sum/sorted, builtins, io, subprocess and resource, ctypes), with registry-based dispatch instead of long if-chains. Generated IR is byte-identical (IR hashes unchanged).
- Dev: `pytest-xdist` is a dev dependency; the full suite runs in about 10 minutes with `-n 6` instead of 40.
- Fix: the release workflow no longer counts the wheel and sdist as binaries, so the GitHub draft release is created again.
- Self-host census re-pinned: 47 modules, 1382 fences.

## [0.3.0] - 2026-10-21

pyrefly is the only runtime oracle, and the release binaries work on Linux x86_64.

- Fix: the Linux x86_64 release binary did nothing and exited 0. mypy's compiled extension crashed at import inside the Nuitka build; release binaries now ship without mypy and bundle the vendored typeshed.
- The facts provider defaults to `pyrefly-tsp` (97.5% of mypy's typed positions, 85.9% kind agreement on the 14-file corpus; see `benchmarks/factsdiff.py --corpus`).
- mypy and pyright are optional extras (`oracle-mypy`, `oracle-pyright`); `--checker mypy|pyright` without the extra stops with an install hint. See `.agents/docs/spec/external-oracles.md`.
- The checker's stdlib patches (`range`, `frozenset`, `str.split`) now apply to a vendored typeshed copy (`pyscriptc/_typeshed`, from mypy 2.4) through pyrefly's `typeshed-path`, so mypy is no longer needed for the default lane. Larger wheel.
- Removed the mypy, pyright and pyright-typeserver facts adapters (about 1260 lines).
- Release 0.2.1 went to PyPI first; its Linux x86_64 binary was broken, so its GitHub Release (added retroactively) carries only the wheel and sdist.

## [0.2.1] - 2026-10-21

Release binaries work. The 0.2.0 Nuitka binaries failed their smoke test because the default checker (pyrefly, a native executable) was not inside them.

- Fix: the release binaries bundle the pyrefly executable and use it by default; `PYREFLY_BIN` still overrides.
- `pyscriptc doctor [--json]` reports the checker (path, version, resolution source), the C toolchain, cache dir, target default and install shape.
- `PYSC_TARGET`, `PYSC_CC` and `PYSC_LINKER` set the matching flag defaults; `--linker`, `--emit asm,obj` and `--out-dir` are new.
- Telemetry v1 (`compile.finished`, `coverage.reported`): anonymous, opt out with `PYSC_NO_TELEMETRY=1` or `pyscriptc telemetry disable`. See `docs/project/telemetry.md`.
- GitHub Release notes are now built from the matching CHANGELOG.md section.
- Nightly and manual cut-release workflows (`.agents/docs/release/release-process.md`).

## [0.2.0] - 2026-10-21

Installs work. Every install path from 0.1.0 failed on the default checker, and no binaries were published (its GitHub Release, added retroactively, has the wheel and sdist only).

- Fix: the pyrefly checker is found in the installed environment instead of by bare PATH lookup, so `uv tool install pyscriptc` then `pyscriptc compile` works. `PYREFLY_BIN` still overrides.
- Fix: pyrefly checks against the running interpreter's site-packages, not the host Python's.
- Fix: the pysa facts adapter matches reports by their `source_path`, so it works on real packages instead of failing on every non top-level file.
- `compile --run -- ARGS` forwards arguments to the produced binary.
- `compile --print diagnostics` prints the coverage JSON report (exit 3 when there are fences).
- `coverage --fail-on blockers|any` exits 1 when fences exceed the threshold.
- CI: a wheel smoke job builds the wheel, installs it in a fresh venv with a stripped PATH, and compiles a fixture on every PR that touches the checker, CLI or packaging.
- README: install instructions point at PyPI and GitHub Releases.

## [0.1.0] - 2026-10-17

Initial release.

- `pyscriptc` CLI (`compile`, `coverage`, `explain`): lowers an annotated Python subset to typed IR, then to LLVM, and links emitted programs against the bundled C runtime.
- CPython island: calls outside the subset (`subprocess`, `socket`, `threading`, `inspect`, `logging`, `asyncio`, `ssl`, `ctypes`) embed libpython only when the emitted code uses them.
- Closed stdlib surface: `math`, `re`, `json`, `urllib.parse`, `base64`, `hashlib`, `hmac`, `struct`, `datetime`, `collections`, `itertools`, `os`, `pathlib`, `tempfile`, `atexit`, `shutil`, `enum`, `dataclasses`. Anything outside the table fences instead of guessing.
- `try`/`except` for builtin exceptions and user subclasses; `sys.argv` as `list[str]`.

[0.9.0]: https://github.com/sigilco/pyscriptc/compare/v0.8.0...v0.9.0
[0.10.0]: https://github.com/sigilco/pyscriptc/compare/v0.9.0...v0.10.0
[0.8.0]: https://github.com/sigilco/pyscriptc/compare/v0.7.0...v0.8.0

[0.11.0]: https://github.com/sigilco/pyscriptc/compare/v0.10.0...v0.11.0

[0.12.0]: https://github.com/sigilco/pyscriptc/compare/v0.11.0...v0.12.0

[0.13.0]: https://github.com/sigilco/pyscriptc/compare/v0.12.0...v0.13.0

[0.13.1]: https://github.com/sigilco/pyscriptc/compare/v0.13.0...v0.13.1
