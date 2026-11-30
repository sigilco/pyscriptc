---
title: Example programs
description: Programs in the repository that compile today, with the value each one prints.
---

# Example programs

The programs below, from [`examples/`](https://github.com/sigilco/pyscriptc/tree/master/examples), are an invoice, an access-log gate, a log token, a release note, a record digest, a URL allow-list, a route label, a hostname lookup, and a log pipeline. Each one compiles, and the printed value matches CPython.

`--args` passes `int`, `float`, `bool`, and `str`. Lists and bytes are built inside the function.

## Invoice

`examples/invoice.py` bills a meter and totals cents with a floor-divided tax. A negative line returns `-1`.

```bash
uv run pyscriptc compile examples/invoice.py --run --call charge --args '[10, 2, 50]' -o /tmp/charge
uv run pyscriptc compile examples/invoice.py --run --call invoice --args '[10]' -o /tmp/invoice
uv run pyscriptc compile examples/invoice.py --run --call bad_invoice -o /tmp/bad-invoice
```

`charge` prints `600` (`(10 + 2) * 50`). `invoice` prints `4290` (lines of 1000, 2500, and 400 cents, plus 10 percent). `bad_invoice` prints `-1`.

## Access log

`examples/access_log.py` admits one JSON object of strings. GET, a path under `/api`, and status `200` return `0`. Anything else returns `1`.

```bash
uv run pyscriptc compile examples/access_log.py --run --call admit \
  --args '["{\"method\":\"GET\",\"path\":\"/api/health\",\"status\":\"200\"}"]' \
  -o /tmp/admit
```

A POST to the same path prints `1`. A missing field raises `KeyError`.

## Request id

`examples/request_id.py` returns the first digit run in a log line.

```bash
uv run pyscriptc compile examples/request_id.py --run --call request_id \
  --args '["id=88421 status=500"]' -o /tmp/request-id
```

That prints `88421`. A line with no digits prints an empty line.

## Release note

`examples/release_note.py` adds whole days to an ISO date, writes the result, and reads it back.

```bash
uv run pyscriptc compile examples/release_note.py --run --call stamp \
  --args '["2020-01-01", 40, "/tmp/release.txt"]' -o /tmp/stamp
```

That prints `2020-02-10`, and `/tmp/release.txt` contains the same text.

## Record digest

`examples/blob_digest.py` packs two integers, checks a base64 round trip, and returns the SHA-256 hex digest.

```bash
uv run pyscriptc compile examples/blob_digest.py --run --call fingerprint \
  --args '[1, 2]' -o /tmp/fingerprint
```

That prints `34fb5c825de7ca4aea6e712f19d439c1da0c92c37b423936c5f618545ca4fa1f`.

## URL gate

`examples/url_gate.py` matches a URL path with `fnmatch` and percent-encodes a path.

```bash
uv run pyscriptc compile examples/url_gate.py --run --call allow \
  --args '["https://example.com/api/health", "/api/*"]' -o /tmp/allow
uv run pyscriptc compile examples/url_gate.py --run --call quote_path \
  --args '["https://example.com/a b"]' -o /tmp/quote
```

`allow` prints `1`. The same host with pattern `/api/*` and path `/health` prints `0`. `quote_path` prints `/a%20b`.

## Route label

`examples/route_label.py` takes the last segment of a path and a status. The status defaults to `200`.

```bash
uv run pyscriptc compile examples/route_label.py --run --call label \
  --args '["/api/health", 201]' -o /tmp/label
```

That prints `health 201`. Omitting the status prints `health 200`.

## Hostname

`examples/hostname.py` runs through embedded CPython (fallback mode). The binary links libpython.

```bash
uv run pyscriptc compile examples/hostname.py --run --call hostname -o /tmp/hostname
```

It prints the same name `socket.gethostname()` prints under CPython.

## Word count (a program directory)

`examples/wordcount/` is a program: `__main__.py` is the entry point and `tally.py` is imported by its plain name. The whole tree compiles into one binary.

```bash
uv run pyscriptc compile examples/wordcount --run -o /tmp/wordcount
```

It prints `three 3`, the word that appears most often in the sentence and how often it appears.

## Log pipeline

`examples/log_pipeline.py` reads a CSV of access logs (`timestamp,method,path,status,bytes,latency_ms`), aggregates by status class and by path, computes percentile latencies, and writes a JSON report. It needs no package outside the standard library: `csv`, `json`, `dataclasses`, `dict`, `list` and `float`.

```bash
uv run pyscriptc compile examples/log_pipeline.py --run --call pipeline \
  --args '["examples/access_logs.csv"]' -o /tmp/pipeline
```

The fixture `examples/access_logs.csv` holds 4000 rows. The run prints the report, which is byte-identical to the one CPython prints:

```text
{"total_records": 4000, "total_bytes": 65566670, "status_classes": {"2xx": 1579, "3xx": 529, "4xx": 1079, "5xx": 813}, "paths": {"/api/v1/checkout": 424, ...}, "latencies": {"p50": 125.23, "p90": 221.89, "p95": 236.96, "p99": 247.11}}
```

Pass a second path in `--args` to write the report to a file as well. The same function is the `pipeline` workload of `benchmarks/baseline`, which carries the speed and memory numbers into the nightly gate.

## Multi-target: one source, several tiers

`examples/multitarget/` is one annotated program compiled per deployment tier: a native CPU binary, a WASI preview1 module and a WASI 0.2 component for gateways (run under a real wasmtime, as a subprocess or as an embedded library), and compiled kernels loaded in process beside real numpy, whose output the example compares against. Two FFI examples link real ecosystem libraries: the system SQLite and the OpenMP runtime.

```bash
uv run pyscriptc compile examples/multitarget/ingest_logic.py --emit bin -o /tmp/ingest_server
uv run pyscriptc compile examples/multitarget/ingest_logic.py --emit bin --target wasm32-wasi-musl -o /tmp/ingest.wasm
uv run pyscriptc compile examples/multitarget/ingest_logic.py --emit bin --target wasm32-wasi-p2 -o /tmp/ingest_p2.wasm
mkdir -p /tmp/ib && uv run pyscriptc compile examples/multitarget/kernels.py --emit binding -o /tmp/ib/kern
uv run --with numpy python examples/multitarget/gpu_host.py /tmp/ib
```

Every tier prints the same lines CPython prints from the same source. The WASI runs need a WASI runtime (`wasmtime`) and the p2 wrap needs `wasm-tools` on PATH. The FFI legs need the real libraries (Homebrew sqlite and libomp on macOS; the apt/dnf packages on Linux). See [proven patterns](../guide/proven-patterns.md#pattern-4-one-typed-core-three-deployment-tiers) for the shape and the limits.
