# twinenative: the publishing-lane verdict

The outreach doc's lane 3 named poetry/twine as keyring-blocked. With
keyringnative answering the credential surface, the remaining question was
twine's actual core: does the upload flow compile native? **Yes - the
whole pipeline compiles and the upload wire is byte-identical in both
worlds against a capture server: same multipart body, same field order,
same auth header.**

## What twine's core actually is

Read off the flow: extract the metadata out of the dist archive, encode
the multipart/form-data body the PyPI legacy upload API expects, POST
with basic auth, interpret the status. Every element is a pure typed
transform or an already-lowered lane:

- **Archive metadata extraction**: wheels are zips (`*.dist-info/METADATA`),
  sdists are tars (`PKG-INFO`) - `zipfile.ZipFile`/`tarfile.open` both
  lower read-only, which is all publishing needs.
- **RFC-822 header parsing**: continuation lines, blank-line termination -
  a plain string scan.
- **multipart/form-data encoding**: bytes concatenation over a static
  boundary - the typed-transform shape the compiler exists for.
- **basic auth**: base64 is *not* in the lowered subset, so the encoder
  is hand-rolled (~30 lines, static alphabet table) - itself a perfect
  compile-native transform, validated against the RFC vectors.
- **The POST**: urllib.request with data+headers, the llmclient-proven
  lane.

## The receipt

`tests/test_two_worlds.py` spins a capture server (http.server in a
thread), builds a fixture wheel, and uploads it from both worlds. The
captured wires compare byte-for-byte: multipart encoding, field ordering,
authorization header. The metadata surface (name/version/summary) parses
identically, and the base64 encoder passes the RFC test vectors.

## Lane recipes surfaced

- **Exception payload attributes don't lower** (`exc.code` on HTTPError -
  the #1896 family). The v1 shape: let upload rejections raise honestly
  loud rather than catch-and-degrade. When #1896 lands, the
  status-driven retry/report path becomes available.
- **base64 is a gap worth a stdlib lane eventually** - hand-rolling is
  fine for one encode, but twine-adjacent tooling (auth headers, MIME,
  hashing pipelines) will keep hitting it. The encoder here is the
  reference implementation if the lane is ever taken.
- **tarfile.extractfile answers a BytesIO-shaped handle** - read()
  returns bytes, decode utf-8 for text metadata.

## What remains for a full twine/poetry receipt

Volume, not fences: the `.pypirc`/config-file resolution (compile-native
already - ini parsing is a string scan), hash computation for the
integrity fields PyPI accepts (sha256 - check the hashlib lane), and the
auxiliary metadata fields (classifiers etc., mechanical). Poetry adds its
own lock/export surface on top but consumes the same upload core.
