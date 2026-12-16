# yougetnative: the you-get-core receipt verdict

The outreach doc's lane-1 question for you-get: does the download core
compile native? **Yes - the extract-then-download chain runs byte-identical
in both worlds against a live HTTP server, and the downloaded media file is
byte-exact.**

## The receipt

The probe runs the real chain end-to-end against a live server: fetch the
page with the browser UA you-get always applies, extract the media URL off
the og:video meta tag through the match1 fallback chain, derive container
and title, download the media with the resumable engine. Both worlds print
the identical trace and the file on disk is byte-exact against the origin:

```
page bytes: 113
hit url: http://127.0.0.1:8971/media/clip.mp4
hit container: mp4
hit title: clip
downloaded: 311000
```

## What the core is (the extracted semantics)

- **match1** is the universal extraction primitive: first capture group of
  the first match. Every extractor in the 99-module zoo is chains of these
  over page HTML - and chains of re.search over strings are squarely in the
  compiled regex subset.
- **extract_direct** is the extractor skeleton as a closed-world pattern
  chain with first-hit-wins - the og:video/og:image fallback shape - with
  the product typed as a MediaHit dataclass. you-get's heterogeneous
  `streams` dict-of-dicts is exactly the dynamic-tree wall (#1611); the
  typed hit is the compilable product shape, the same answer the json lane
  already gave.
- **download** is the engine: incremental read() off the lazy response
  file-like, resume off the existing file size with a Range header, append
  only when the server answers 206. Media-scale IO compiles and streams.

## v1 scope (honest)

In: the extraction primitives, the download engine with resume semantics,
the dispatch skeleton, end-to-end proof. Out, deliberately: the 99 site
extractors themselves (they migrate one at a time behind the typed-wire
pattern; most of their complexity is per-site regex curation, not compile
surface), multi-part ffmpeg merging, the playlist machinery, dash/hls
manifest parsing (a typed-loads-shaped follow-up).

## Lane recipes (new, validated)

1. **HttpResponse.read() takes no size argument** - the compiled surface
   answers incrementally what arrived since the last call, empty at EOF,
   CPython's exact lazy-file semantics. Chunked download loops shape as
   `while: chunk = resp.read(); if not chunk: break`. Wire-sized chunks,
   no userland buffering control - fine for media where the copy is the
   cost anyway.
2. **`open()` mode must be a string literal** - a computed `"ab"/"wb"`
   variable fences. Branch the open call instead; the branch also makes
   the truncation semantics explicit, which is arguably clearer.
3. **Request headers are constant-keyed dict displays inline in the
   constructor** - mutating a headers dict after creation fences. The
   compilable shape for conditional headers is branching the whole
   Request construction per variant (confirmed again; already known from
   llmclient but the Range-resume shape is the canonical instance).
4. **`match.group(1)` is Optional in the compiled surface** even when the
   pattern guarantees the group - the None handling must be explicit.
   Cheap, and it documents the invariant at the extraction site.
