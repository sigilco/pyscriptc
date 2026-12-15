# keyringnative: the twine/poetry credential-lane verdict

The outreach doc's lane 3 named keyring as the blocker for the poetry/twine
publishing receipts. The question: what does the keyring API surface those
tools actually consume cost in the compiled subset? **The surface is four
verbs — get_password, set_password, delete_password, get_credential keyed
by (service, username) — and all four compile native in pure Python, no FFI
needed, byte-identical in both worlds.**

## What twine and poetry actually use

Read off twine 7.0.0 and poetry 2.5.3: the entire keyring consumption is
`keyring.get_password(system, username)`, `get_credential(name, username)`
and, on the poetry write side, `set_password`/`delete_password`. Nothing
else. The OS-keychain backends (secret-service over dbus, macOS Security,
WinCred) are an FFI+IPC integration whose cost buys nothing for the
publishing workload — headless CI is the center of gravity there, and CI
injects tokens as environment secrets.

## The package shape

`keyringnative` answers the four verbs in pure Python, closed-world backend
resolution:

1. **Environment override**: `KEYRINGNATIVE_PASSWORD_<SERVICE>` (service
   uppercased, non-alphanumerics folded to `_`) answers reads for any
   username under the service — the CI publishing shape.
2. **File store**: a flat tab-separated file at `$KEYRINGNATIVE_STORE` or
   `~/.local/share/keyringnative/store`, written with 0600 permissions —
   the keyrings.alt file-backend shape headless publishing already uses.

Same file runs under CPython for debugging and lowers unmodified through
pyscriptc — the package-shape rule for everything shipped on top of
pyscriptc.

## The receipt

`tests/test_two_worlds.py` compiles the CLI harness as a program directory
and diffs the compiled binary's output against the interpreted package:
the full verb sequence (set/get/get_credential/rotate/delete), the
environment override, and the store-file permission check. Byte-identical
in both worlds; the compiled binary's store file is 0600 exactly like the
interpreted one's.

## Lane recipes surfaced

- **`os.environ` reads lower; mutation does not** (PS2001) — credential
  stores take their configuration from the environment, never write it.
  The CLI harness shape is: read env vars directly, let the process env
  carry all configuration in.
- **os.chmod lowers** — file-permission hardening compiles native.
- **Program-directory staging for a package that is also the CLI**: stage
  a root `__main__.py` beside the copied package tree (the ansiblemod
  shape); compiling the package directory itself leaves the package
  unresolvable as an import name inside the program and the binary runs
  silent. The staging dir name must be a python identifier.
