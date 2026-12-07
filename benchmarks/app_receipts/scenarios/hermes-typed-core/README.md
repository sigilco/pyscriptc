# Hermes typed-core offload receipt

This is a kernel offload receipt, not whole-Hermes native compilation.

The scenario keeps the Hermes server-core shape but bounds the kernel semantics to typed, deterministic implementations: flat config parsing, session-key hashing, table-driven service dispatch, daily cron arithmetic, suffix stemming, sqlite/FTS5 persistence, search and retention sweep.

It proves the offload direction the backend lanes enable: all sixteen definitions compile native, no definition is demoted to the island, the artifact does not require libpython, and output remains byte-identical to pinned CPython.

Dynamic plugin dispatch, complete YAML, full cron syntax and Snowball stemming remain outside this kernel boundary; those are application/dependency semantics, not a claim of pyscriptc compatibility here.
