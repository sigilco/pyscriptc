# Network receipt

The network receipt: loopback HTTP, compiled against CPython, in two
parts. Opt-in: nothing in CI or `benchmarks.baseline.run --check` reads
this package, so the frozen baseline gates are untouched.

```bash
uv run python -m benchmarks.net.run
uv run python -m benchmarks.net.run --runs=3 --json=net.json
```

A full matrix run takes about 20 s. Port selection is the kernel's (the
server binds port 0); every connection stays on 127.0.0.1 and nothing
touches an external network.

## Part 1: the script-based client

`workloads/client.py` is one annotated script. It runs as a compiled
binary and as CPython against the same local `http.server`, over four
modes: sequential GET, sequential POST, threaded GET and threaded POST
(real `threading.Thread` objects, four workers). The runner compiles the
script, checks both sides print the same request and byte counts, then
times `--runs` interleaved rounds per side and compares the medians.

Each row reports wall time (whole process, both sides), the client's own
in-process elapsed time on stderr (startup excluded, so it reads as the
per-request CPU: the row divides it by the request count), and requests
per second over the in-process window.

What the compiled side exercises: `urllib.request.urlopen` with the
native HTTP client (`ps_http.c`: blocking sockets, no keep-alive), and
`threading.Thread` through `ps_thread.c`. The sequential rows are
mostly the HTTP client; the threaded rows add the thread fan-out.

## Part 2: sustained server throughput

`http.server` is still a fence in the compiler: the import is outside
the table (PS2001), and the server-side lowering tracks #227-230. Until
that lands, the sustained rows time CPython's `http.server` - once as
the single-threaded `HTTPServer`, once as `ThreadingHTTPServer` - under
a fixed load: 600 GET and 300 POST requests at 4 concurrent
connections, driven by `workloads/load_client.py`. The rows report
requests per second and p50/p99 request latency.

The compiled server row reads `pending` with a pointer at #227-230.
`--compiled-server PATH` times a server binary in the same row shape
when one exists, so the compiled row slots in without touching the
runner again.

## Nightly reference and regression margin

The hard-regression reference is recorded in `reference.json` and checked
by `benchmarks.net.check`. It was measured by hand on 2026-12-26 on a
Linux x86_64 cloud VM under CPython 3.14.11. Machine-independent client
rows use the native/CPython per-request CPU ratio; server rows are
loopback throughput and p99 latency.

| row | reference |
| --- | ---: |
| single seq-get CPU ratio | 1.459 |
| single seq-post CPU ratio | 1.877 |
| single thread-get CPU ratio | 0.791 |
| single thread-post CPU ratio | 0.554 |
| threaded seq-get CPU ratio | 1.308 |
| threaded seq-post CPU ratio | 1.232 |
| threaded thread-get CPU ratio | 1.191 |
| threaded thread-post CPU ratio | 1.223 |
| single server GET / POST | 2887.3 / 2424.4 req/s |
| threaded server GET / POST | 2497.9 / 2171.5 req/s |
| single server GET p99 | 4.725 ms |
| threaded server GET p99 | 6.739 ms |

The nightly lane is a hard-regression receipt, not a noise gate. It fails
when a client row's native/CPython CPU ratio is more than 2x its reference
ratio, when server throughput drops below 1/4 of its reference, or when
server GET p99 latency is more than 4x its reference. Movement inside
those margins is noise and stays report-only.

## Notes

- The load client prints one latency line per request in seconds, and
  the runner converts. The earlier millisecond format read 1000x too
  large in the runner's percentile math; keep the unit in the line name
  (`latency_s=`).
- The client's threaded fan-out is written out as four named threads.
  The compiler does not track a thread list grown by `append` (the list
  binding fences, PS2002), and four workers is the receipt's shape.
- `bytes * int` is a fence on the compiled side (PS2004), so the fixed
  request body is written out as adjacent literals, which fold at parse
  time on both sides.
- The measured matrix (2026-10-23, macOS arm64, CPython 3.14): the
  compiled client is faster than CPython on every mode, roughly 1.1x
  sequential GET to 2.8x threaded POST, and CPython's own threaded
  `http.server` serves about 3000 req/s at p50 1.1 ms under this load.
