# Ecosystem verdicts: the dissolved ports

The port-and-reimplementation fleet was dissolved in the 0.12.0 ecosystem
triage. The verdicts stay here as documents: each carries the fence
inventory and the migration log that was the port's real finding. The
packages themselves are deleted — none was multi-case, each mirrored a
living upstream that would drift within months, and the durable value
(the recipes and the measurements) is text, not code.

## Why they were dissolved

The triage classification, decided 2026-12-15:

1. **Durable infrastructure** stays in `packaging/` as products: the
   sqlite adapter and db veneer, the pty adapter, keyring, the ansible
   module harness, vtlib, llmclient.
2. **Frozen-spec stdlib fillers** (the ini/difflib/unidecode/glob cores)
   consolidate into one shims package — zero staleness, wrong shape as
   micro-packages.
3. **Few-shot learning examples** — at most four exemplars, frozen and
   marked as examples, never maintained: sherlock's probe loop (simplest
   complete migration receipt), the capstone adapter (the FFI lane
   exemplar), llmclient (compile-time-data embedding), buku's store core
   (the db-lane exemplar).
4. **Everything else dissolves** — harvest the recipes, delete the
   package, keep the verdict. This directory is group 4 plus the two
   FFI adapters the corrected lane direction retired: pyscriptc-whisper
   (vendored whisper.cpp — pyscriptc does not host vendored C/C++
   codebases, and sherpa-onnx/audio.cpp-class alternatives serve the
   audio lane when it matters) and pyscriptc-arrow (dead per the same
   direction: adapters consume external or prebuilt dependencies).

## The verdicts

| Document | Upstream | What the verdict carries |
|---|---|---|
| [yougetnative](yougetnative.md) | you-get | download-core fence inventory |
| [precommitnative](precommitnative.md) | pre-commit | hook-pipeline migration log |
| [pelicannative](pelicannative.md) | pelican | static-site pipeline receipt, jinja2-consumer fence family |
| [beetsnative](beetsnative.md) | beets | library-store migration log |
| [twinenative](twinenative.md) | twine | upload-core wire notes (multipart/base64 salvage folds into the http substrate) |
| [markdownnative](markdownnative.md) | markdown | renderer surface inventory |
| [pyscriptc-whisper](pyscriptc-whisper.md) | whisper.cpp | FFI seam receipt — the lane lesson, not the product |

pyscriptc-arrow shipped no verdict file; its measurement lives in the
divergence ledger entry 64 and the closing comment on issue #1209.

## The finding the fleet was the instrument for

Across every port the same five fence families recurred — the import
cascade (#1818), module-level execution patterns (#1890), generators
with `.send()` (#1925), cross-module priming (#1926, fixed), exception
payloads (#1896). Those are the compiler roadmap; the ports were the
measuring instrument.
