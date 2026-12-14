---
title: HTTP
description: The native urllib.request client, what it covers, and where it still differs from CPython.
---

HTTP goes through a native client: `urllib.request` and `urllib.error` compile to `urlopen` calls served by `ps_http.c`, with no subprocess and no host `curl`.
This page shows what compiles, the caveats that remain, and the `curl` escape hatch for the cases the client does not cover.

## What compiles

`urlopen(url)` returns an `HttpResponse` with `status`, `headers` and `body` (`bytes`), plus `getcode()`, `info()` and `read()`.
`data` sends a POST, `timeout` bounds the whole request and raises `TimeoutError` on expiry.

```python
import json
import urllib.request


def fetch(url: str) -> str:
    resp: urllib.request.HTTPResponse = urllib.request.urlopen(url)
    body: bytes = resp.read()
    return body.decode("utf-8")


def status(body: str) -> str:
    doc: dict[str, str] = json.loads(body)
    return doc["status"]
```

`json.loads` takes a result annotation (`dict[str, str]` above) or, unannotated, produces the tagged dynamic value, which `isinstance` narrows at the use site. The decoded string must be UTF-8, since `bytes.decode` compiles the `utf-8` encoding only.

`Request(url, data=..., headers=..., method=...)` builds the request record that `urlopen` consumes, for methods beyond GET and POST and for custom headers.
Redirects (301, 302, 303, 307, 308) follow CPython's method rules, relative `Location` resolution included, with a 10-hop cap.
Chunked transfer-encoding is decoded.

## Streaming responses and server-sent events

The response object is the lazy file-like CPython spells ([issue #1835](https://github.com/sigilco/pyscriptc/issues/1835)): `urlopen` returns when the response head arrives and the body streams off the wire as it is consumed. `read()` drains everything remaining, `readline()` answers the next line as it arrives — the newline is kept, so a blank line answers `b"\n"` and only EOF answers empty — and `close()` releases the connection, stopping the transfer promptly even when the server holds the stream idle. Server-sent events are the userland parse they are in CPython; no client construct is needed, and the same file runs interpreted:

```python
import urllib.request

req = urllib.request.Request(url, headers={"Accept": "text/event-stream"})
stream = urllib.request.urlopen(req)
while True:
    line: bytes = stream.readline()
    if line == b"":
        break  # EOF; a blank keepalive line answers b"\n" instead
    ...
stream.close()
```

SSE event reassembly (accumulate `data:` lines until the blank delimiter) is ordinary string work in the program. The transport is the libcurl one, so TLS and proxies behave as they always did for `urlopen`.

## Divergences from CPython

- TLS is not there yet: an `https://` URL raises `OSError`.
  TLS via mbedTLS is [#235](https://github.com/sigilco/pyscriptc/issues/235).
- `urlopen` takes `url`, `data` and `timeout`; other keywords are unsupported.
  Headers go on the `Request`, as a dict display with constant string keys and values; a header dict built at run time stops the compile.
- 4xx and 5xx raise `HTTPError` carrying `status`, `headers` and a readable body; malformed URLs and connection failures raise `URLError`.
  Both catch through the `OSError` chain like CPython, but the error types are synthetic records, not the full `urllib.error` class surface.
- Only `urlopen` and `Request` compile; the rest of `urllib.request` (`urlretrieve`, openers, proxies) is unsupported, and `http.client` is not supported (#237).
- A spelled `timeout` bounds the wait for the response head; the streaming reads after it block by design, the way a socket read blocks in CPython when no timeout is set on the file object.
- `read()` consumes: a second `read()` answers what arrived since the first, not the whole body again — CPython's exact semantics, and a change from the buffered client this replaces.
- These are the numbered divergences 27 and 28 in the [divergence list](../reference/divergences.md).

## The curl escape hatch

For the cases the native client does not cover, such as an unusual TLS configuration or a proxy setup, the `curl` bridge still works by running the call through embedded CPython (fallback mode):

```python
import subprocess


def fetch(url: str) -> str:
    out: bytes = subprocess.check_output(["curl", "-s", url])
    return out.decode("utf-8")
```

It needs `curl` on `PATH` at run time and the libpython-linked binary shape; see divergence 15 in the [divergence list](../reference/divergences.md).
