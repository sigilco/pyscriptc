---
title: The service framework
description: serve(routes) compiles a declarative route table into a native validated HTTP service.
---

`pyscriptc.service` is the compile-native answer to the web microframework: the route table is data the compiler walks, the handler signatures are the schema, and validation and serialization are generated, not imported. A service is one file:

```python
from dataclasses import dataclass, field
from typing import Annotated
from pyscriptc.service import serve


def Field(ge: int = 0, le: int = 0, pattern: str = "") -> int:
    return 0


@dataclass
class User:
    name: str
    age: Annotated[int, Field(ge=0, le=150)]
    email: str
    tags: list[str] = field(default_factory=list)


def get_user(id: int) -> User:
    return User(name="ada", age=id, email="a@b.c", tags=[])


def create_user(body: User) -> User:
    return body


routes = [
    ("GET", "/users/{id}", get_user),
    ("POST", "/users", create_user),
]
serve(routes, host="127.0.0.1", port=8000)
```

`pyscriptc compile service.py --emit bin` produces the static binary; running it serves the routes. The spelling above is the whole framework — there is no app object, no decorator registration, no dependency injection, no middleware chain.

## The compile-time composition

`serve` is a compiler intrinsic, not a runtime call. The route table must be visible statically — a list literal inline in the `serve` call, or a module-level assignment of one — because the compiler walks it before lowering and composes the dispatch statically. Every entry is a `(method, path, handler)` triple of two string constants and a direct reference to a module-level function. GET, POST, PUT, DELETE and PATCH are covered.

The annotation is the schema, read straight off the handler signature:

- A parameter whose name appears in the path pattern (`{id}`) is the extraction seam, typed `int`, `float` or `str`. Non-numeric conversions fail the request as a 404, matching the framework behavior of a failed route match.
- One further parameter typed as a dataclass is the body: the request parses directly into the struct through the typed-parse generator, with the full validation seam — `Annotated` constraints from `Field(ge=..., le=..., min_length=..., pattern=...)`, nested models, optional fields, defaults. A violation answers 422 with the per-field detail message; a body can never appear on a GET route.
- The return annotation drives the response: a dataclass serializes through the model dumps mirror as JSON, `str` is written raw.

`serve` keyword arguments are constants: `host` (default `"127.0.0.1"`) and `port` (default `8000`).

## What is deliberately out

The slice boundary is the acceptance surface of [issue #1676](https://github.com/sigilco/pyscriptc/issues/1676): no middleware chains, no dependency injection, no OpenAPI emission, no websockets. Spellings outside the static contract fence at compile time with a PS2002 or PS2003 naming the rule — the import without a `serve` call, a second `serve` call, a route table that is not a constant, an unannotated handler. The substrate is the single-threaded `http.server` runtime surface, so concurrency is one connection at a time; the threaded server is outside the lowered runtime surface by design.
