---
title: Dependencies
description: "Which dependency manifest or lock pyscriptc reads, what wins on conflict, what it caches and what it refuses."
---

# Dependencies

pyscriptc reads the dependency declaration a project already has.
`pyscriptc deps`, `compile`, `run`, `verify`, `coverage` and `build` share one resolution, so they see the same packages.

## Inputs

| Name | Input | How it is resolved | Cache lock written |
| ---- | ----- | ------------------ | ------------------ |
| `pep723` | the `# /// script` block of a script | `uv pip compile` | `pylock.<script>.toml` |
| `uv.lock` | `uv.lock` of the project or its uv workspace root, or `<script>.py.lock` | `uv export --frozen` | none |
| `pylock.toml` | a [PEP 751](https://peps.python.org/pep-0751/) lock | read directly, without uv | none |
| `pyproject.toml` | `[project].dependencies` | `uv pip compile` | `pylock.pyscriptc.toml` |
| `requirements.in` | the file and what it includes | `uv pip compile` | `pylock.pyscriptc.toml` |
| `requirements.txt` | the file and what it includes | `uv pip compile` | `pylock.pyscriptc.toml` |

`uv.lock` and `pylock.toml` are never written or rewritten.
The cache lock is pyscriptc output: it is not read as a user input, and you can delete it.

## Which project a source belongs to

A script with a `# /// script` block stands alone, as PEP 723 requires: the surrounding project does not apply to it, even when the block declares no dependencies.

Any other source belongs to the nearest directory at or above it that holds `pyproject.toml`, `uv.lock` or `pylock.toml`.
Requirements files count in the source's own directory and at a repository root.
The search stops at a repository root (a `.git` entry) and does not reach the home directory from below.
A uv workspace member without its own `uv.lock` uses the lock of the workspace root that lists it in `[tool.uv.workspace].members`.

`deps` also accepts a requirements file, a `pylock*.toml` or a `uv.lock` as its argument, and then reads exactly that file.
A requirements file with another name caches into `pylock.<name>.toml`.

## Precedence and conflicts

1. `dependency-source`, when set.
2. A lock artifact: `uv.lock` or `pylock.toml`. A lock wins over every loose manifest.
3. A loose manifest: `pyproject.toml`, then `requirements.in`, then `requirements.txt`. This order only applies when all of the present ones declare the same requirements, constraints and index options.

Two cases are refused with `PS3103` and name the sources, because choosing would be a guess:

- both `uv.lock` and `pylock.toml` are present,
- loose manifests declare different dependencies. A pip-tools pair (`requirements.in` and the pinned `requirements.txt` generated from it) is such a case.

A `pyproject.toml` without a `[project].dependencies` key declares nothing and does not compete.
An explicit empty list does.

A lock that wins is checked against `[project].dependencies` (or the script block): a declared requirement without an environment marker that the lock does not hold is `PS3104`.

## Choose the source

```toml
[tool.pyscriptc]
dependency-source = "requirements.txt"
```

| Value | Effect |
| ----- | ------ |
| `auto` | the precedence above (default) |
| `uv.lock`, `pylock.toml`, `pyproject.toml`, `requirements.in`, `requirements.txt` | that source of the owning project |
| a path, such as `requirements/prod.txt` or `pylock.prod.toml` | that file, relative to the config file |
| `pep723` | the script block |
| `none` | no dependency resolution during a compile |

Selecting `pyproject.toml` beside a lock resolves the manifest into the cache lock and leaves the lock artifact unused.
A script with a block reads this key only from its own `[tool.pyscriptc]` table inside the block.

## When a compile resolves

A PEP 723 script resolves what its block declares.
A project source resolves only when the program, followed through its local modules, imports something that is neither the standard library nor found beside the source or under the project's module roots.
A compile that needs nothing external reads no lock, runs no uv and reports no conflict.
Each console script of `pyscriptc build` compiles as a program inside its project, so it resolves the project's inputs under the same precedence and only when it imports something external.

Declared pure-Python dependencies become compile-from-source roots, exactly as for a PEP 723 script, so an import that used to take the default island route can now stop on a fence inside the dependency.
Keep one on the island with `[tool.pyscriptc.imports]` (`name = "island"`), or turn resolution off with `dependency-source = "none"`.

## Requirements files

`-r` includes add requirements and `-c` includes add constraints; both resolve relative to the including file, and an include inside a constraints file stays a constraint.
`${NAME}` in an include path expands from the environment.
Index options (`--index-url`, `--extra-index-url`, `--find-links`) and format options are passed to uv as written.

## Freshness and caching

A cache lock stores a digest of its inputs: the requirement strings, `requires-python`, the target Python and, for requirements files, the content of every included file.
It is reused while the digest matches and resolved again when it does not.
New releases on the index do not make it stale; `pyscriptc deps SOURCE --upgrade` moves to them, and `--frozen` fails on a stale lock without resolving.
`--upgrade` is refused when a lock artifact wins, because the tool that owns the lock updates it.
Wheels are cached by their sha256 under `$PYSC_CACHE_DIR/deps`.
The `run` cache is keyed on the selected input files and the cache lock, so a changed lock rebuilds.

## Provenance

`pyscriptc deps --json` reports a `provenance` object:

| Field | Meaning |
| ----- | ------- |
| `kind` | `pep723`, `pyproject`, `uv.lock`, `pylock`, `requirements` or `none` |
| `status` | `uv.lock`, `pylock`, `resolved` (cache lock written), `lock` (cache lock reused) or `none` |
| `manifest` | the file that declares the dependencies |
| `requirementFiles` | the include closure of a requirements input |
| `lock` | the lock artifact consumed, or the cache lock |
| `resolver` | the uv command that produced the lock; null for a lock read directly |
| `inputDigest` | digest of the declared inputs |
| `lockDigest` | sha256 of the lock |
| `shadowed` | sources that are present and not used |

`artifactManifest` names the dependency artifact manifest, a content-addressed JSON file in the cache.
It holds the same provenance (without `status`) and, for each locked distribution, its lane, the chosen pure wheel and the file name and sha256 of every locked wheel.
Wheel URLs are left out, because an index URL can carry credentials.

## Absence-tolerated third-party imports

The bundle scan treats a third-party import root as optional only when every static import site of that root is absence-tolerated.
The recognized guard shapes are a `try` whose handler catches `ImportError` or `ModuleNotFoundError` (including catch-all handlers), `if TYPE_CHECKING:`, and the same-module availability-check idiom where a guarded probe is followed by function-level imports of the same root.

The census of deliberately unrecognized shapes is part of the contract: a module-level unguarded import stays required, function-level imports without guard evidence stay required, guard evidence does not cross module boundaries, `with contextlib.suppress(ImportError):` is not read as a guard, and a conditional `importlib.util.find_spec` check does not make a later static import optional.
This conservative lexical boundary is why `--no-host-deps` is the right answer for a fully vendored closure: the closure, not the compiler host, decides which missing module is real.

## Refusals and known gaps

- No source distribution is built and no build backend runs. Editable installs, local paths, VCS references, archives and direct URLs other than `https` wheel URLs are refused in every input.
- A lock entry that is a local directory, a VCS checkout or a source archive (including a uv workspace sibling) is reported on the `sdist` lane and contributes no source root. The project's own entry is ignored.
- A lock wheel given as a local `path` is not read; only `https` wheel URLs are fetched.
- Extras and dependency groups are not selected: `[project].dependencies` and the runtime set of `uv.lock` only. `[project.optional-dependencies]`, `[dependency-groups]` and `tool.uv.default-groups` are left out.
- Environment markers are not evaluated: every distribution a lock lists is classified, including those for other platforms.
- The staleness check compares names. A changed version specifier that the locked version no longer satisfies is not detected; run `uv lock`.
- Dynamic `dependencies` of a `pyproject.toml` are not read, because that needs the build backend. Provide a lock or a requirements file.
- Poetry, PDM, Hatch and Pipenv lock formats are not read.
- An `--embed-python=bundle` compile of a program with no declared dependency source still stages its third-party imports from the compiler host's own site-packages (the legacy path, with a warning); declaring dependencies switches the bundle to the locked, verified wheels. `--no-host-deps` disables that legacy host scan for a fully vendored closure: locked wheels still stage, while imports missing from the closure are absent at runtime exactly as they would be in the source environment. The compile report marks the posture as `hostDependencyStaging: "disabled"`; a compile that does use the legacy scan records `"host-site-packages"` instead.
- Bundle staging refuses a wheel carrying a `.data` scheme outside `purelib`/`platlib` (`PS3107`): the island site tree has no answer for installer-owned roots such as `scripts` or `headers`.
