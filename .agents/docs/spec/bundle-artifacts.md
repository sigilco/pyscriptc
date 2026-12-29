# Bundle dependency artifacts (issue #1461)

Which exact locked wheel can the bundle runtime load? This layer answers that from a PEP 751 lock and a declared target. It does not read dependency inputs (#1466) and it does not stage files into a bundle (#1462).

Code: `src/pyscriptc/bundletarget.py` (target descriptor) and `src/pyscriptc/bundleartifacts.py` (selection, verification, manifest). Pylock parsing and selection, wheel tags and markers come from the `packaging` library.

## API

| Call | Does | I/O |
| ---- | ---- | --- |
| `bundletarget.target_from_lock(embed.read_lock(), platform_key)` | Builds the `BundleTarget` of a runtime lock row | none |
| `bundleartifacts.select_wheels(lock_text, target, extras=, dependency_groups=)` | Returns one `SelectedWheel` per applicable package | none |
| `bundleartifacts.fetch_artifacts(wheels, cache, offline=)` | Fetches or reuses each blob and verifies it | cache, network on a miss |
| `bundleartifacts.resolve_manifest(lock_text, target, cache, offline=, ...)` | Both steps, returns an `ArtifactManifest` | as above |
| `bundleartifacts.load_wheel(artifact, cache)` | The verified bytes of a manifest entry, re-hashed | cache only |

`cache` is `deps.cache_root()`. The blobs are the ones `pyscriptc deps` writes (`blobs/sha256/<xx>/<sha256>.whl`), so a populated cache needs no network. The input of #1466 is the lock text. The stager of #1462 iterates `manifest.artifacts` and calls `load_wheel`.

## Target descriptor

A runtime lock row (`runtime.lock.toml`, `[runtime."<version>".<platform>]`) declares the target. The lock's `cpython` key gives the full Python version.

| Row key | Value | Required |
| ------- | ----- | -------- |
| `implementation` | `cpython` | always |
| `abi` | `cp314`, or `cp314t` for a free-threaded runtime | always |
| `system` | `macos` or `linux` | always |
| `arch` | `arm64` or `x86_64` | always |
| `macos_floor` | oldest macOS, `11.0` | macOS only |
| `libc` | `glibc` or `musl` | Linux only |
| `libc_floor` | oldest libc, `2.17` | Linux only |

The floor is what the runtime pack itself needs: `LC_BUILD_VERSION minos` of `libpython` on macOS and the highest `GLIBC_` symbol version of the pack on Linux (both read from the 20261021 assets: 11.0 and 2.17). A pack bump re-checks them. A caller may raise a floor with `dataclasses.replace`, which also raises the oldest machine the bundle runs on.

The PyPy engine rows are not described, so artifact selection for them is refused.

## Selection rules

1. Selection is the PEP 751 install algorithm (`Pylock.select`): lock `requires-python` and `environments`, package markers and `requires-python`, one instance per name, then the best wheel.
2. Tag order is the installer order for the target: exact ABI, then `abi3` from the target minor downward, then `none`, then the pure tags. Compressed tag sets match through any member. A free-threaded target takes `cp314t` and never `abi3`; a standard target never takes `cp314t`.
3. macOS takes platform tags at or below `macos_floor`, including the universal variants. Linux takes `manylinux` (with the legacy aliases) or `musllinux` tags at or below `libc_floor`. A bare `linux_<arch>` wheel is refused because it promises nothing about the libc.
4. Markers are answered from `BundleTarget.marker_environment()`, which covers every PEP 508 variable, so nothing falls back to the compiler host. `platform_release` and `platform_version` are not declared: a marker whose answer depends on them is refused, and one whose answer is the same either way is evaluated.
5. Extras are empty and dependency groups are the lock's `default-groups` unless the caller passes others.
6. An sdist is never built. A VCS, directory or archive source is refused. A wheel needs a sha256 hash in the lock.

## Verification

`verify_wheel` checks, in order: the lock sha256, the lock size when recorded, a readable zip with no duplicate member, `deps.inspect_wheel` (no unsafe path or symlink, one `.dist-info`, every member matches its RECORD hash), the `.dist-info` name and version, a `WHEEL` file, and no hashed RECORD row without a member. `.data` schemes are not judged here: the stager decides what it installs.

Matching tags are necessary, not sufficient. Whether a wheel loads is proven by receipts (#1463).

## Manifest schema, version 1

The machine-readable contract is `schema/bundle-artifacts.schema.json`; the prose below is its meaning. `ArtifactManifest.to_json()` is deterministic: sorted keys, artifacts sorted by distribution, one trailing newline, no timestamps, paths or URLs.

| Key | Type | Meaning |
| --- | ---- | ------- |
| `schema` | string | `pyscriptc.bundle-artifacts` |
| `schemaVersion` | integer | `1` |
| `lockSha256` | string | sha256 of the lock text selected from, UTF-8 |
| `target` | object | see below |
| `artifacts` | array | one object per wheel, see below |

`target`: `platform`, `implementation`, `pythonVersion`, `abi`, `freeThreaded` (boolean), `system`, `arch`, `macosFloor`, `libc`, `libcFloor`. The floors and `libc` are `null` where they do not apply.

| Artifact key | Type | Meaning |
| ------------ | ---- | ------- |
| `distribution` | string | normalized project name |
| `version` | string | locked version |
| `filename` | string | wheel filename |
| `sha256` | string | lock hash of the wheel, lowercase hex |
| `tag` | string | the best tag of the wheel that the target loads |
| `marker` | string or null | the package marker of the lock, normalized |
| `size` | integer | wheel bytes |
| `uncompressedSize` | integer | sum of the member sizes |
| `importNames` | array of strings | `top_level.txt` names (else RECORD top level) plus root extension modules; empty when unknown |
| `pure` | boolean | purelib with no extension module |

Wheel URLs stay out of the manifest because an index URL can carry credentials.

Versioning: adding an optional key keeps the version and readers ignore keys they do not know. Removing or renaming a key, or changing a type or meaning, increments `schemaVersion`, and a reader refuses a version it does not know.

## Diagnostics

| Code | Raised for |
| ---- | ---------- |
| `PS3101` | fetch and integrity failures: hash, size, RECORD, unsafe archive, cache miss when offline |
| `PS3105` | missing or unsupported target descriptor, or a marker that depends on an undeclared variable |
| `PS3106` | no compatible locked wheel, a non-wheel source or an unusable lock |
| `PS3107` | a wheel the manifest carries cannot be staged: tag mismatch or an unsupported `.data` scheme |

## Staging (issue #1462)

`bundlestaging.stage_artifacts` installs the manifest's wheels into the bundle's `lib/python3.14/site-packages`. It never runs an installer, a hook or a build backend.

- **Fail closed first.** Every wheel's bytes are re-hashed on load (`load_wheel` reads the blob cache offline) and every member is checked — `deps._safe_member` for traversal and symlinks, then the layout rules — before a byte is staged. A refusal leaves no half-installed tree; the staged result lands in one rename inside the staging directory, which `stage_bundle` itself moves atomically.
- **Layout.** Members under the wheel root land relative to `site-packages` and `.dist-info` is preserved, so license staging and `importlib.metadata` keep working. A `<dist>-<ver>.data/<scheme>/` member flattens into `site-packages` only for `purelib` and `platlib`; any other scheme (`scripts`, `headers`, `data`, a root the island layout has no answer for) is refused with `PS3107`, never guessed.
- **Compatibility.** A wheel whose tag is not in `target.wheel_tags()` refuses with `PS3107` — it cannot happen from `resolve_manifest`, only from a manifest built for another target.
- **Scope.** `resolve_manifest` consumes the lock for the target — selection and verification cover every locked wheel that applies; that is the manifest #1461 defines. What the bundle *stages* is then narrowed to the transitive closure the program needs: `bundlestaging.select_artifacts` matches a scanned import root against each wheel's verified `import_names` (so `yaml` stages `PyYAML` and `PIL` stages `Pillow`) or distribution spelling, then follows each staged wheel's `Requires-Dist` — read from its METADATA — with requirement markers answered for the target (extras are never requested). A locked wheel outside the closure — a dev tool in the project's own lock, say — is verified like the rest but is never read for layout, so its `.data` schemes cannot refuse a compile that does not need it.
- **Legacy fallback.** When the compile has no declared dependency source (`deps.compile_report` is `None`), or a scanned root is covered by no locked wheel, `--embed-python=bundle` keeps the host site-packages scan (`sitedeps.stage_site_packages`) for those roots with a stderr warning. `check_pure` does not run against locked wheels (a native wheel the target accepts is a valid payload); it still guards host-staged roots. `--no-host-deps` suppresses only this fallback for a self-contained vendored closure: locked wheels still stage, uncovered roots are left absent, and the compile report records `hostDependencyStaging: "disabled"`; a compile that uses the fallback records `"host-site-packages"`.
- **`--bundle-exclude`.** The option drops manifest wheels by import name or distribution spelling (`bundlestaging.exclude_artifacts`), so the opt-out stays explicit about which host-provided or dead import it covers. A scanned third-party root no staged wheel provides warns on stderr.
- **The staged record.** `bundlestaging.write_manifest` writes `dependency-manifest.json` at the bundle root: the manifest itself plus one optional `sizes` object — `dependencyBytes`/`dependencyFiles` of the staged `site-packages` and `runtimeBytes`/`runtimeFiles` of the rest of the bundle — so the size report accounts the dependency payload separately.
