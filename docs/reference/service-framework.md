---
title: The service framework
description: serve(routes) compiles a declarative route table into a native validated HTTP service.
---

`pyscriptc.service` is the compile-native answer to the web microframework: the route registration is data the compiler walks, the handler signatures are the schema, and validation and serialization are generated, not imported. The spelling is FastAPI's own - a service is one file:

```python
from dataclasses import dataclass, field
from typing import Annotated
from pyscriptc.service import App, serve


def Field(ge: int = 0, le: int = 0, pattern: str = "") -> int:
    return 0


@dataclass
class User:
    name: str
    age: Annotated[int, Field(ge=0, le=150)]
    email: str
    tags: list[str] = field(default_factory=list)


app = App()


@app.get("/users/{id}")
def get_user(id: int) -> User:
    return User(name="ada", age=id, email="a@b.c", tags=[])


@app.post("/users", status_code=201)
def create_user(body: User) -> User:
    return body


serve(app, host="127.0.0.1", port=8000)
```

Migration of a pure declarative FastAPI service is the import line: the decorators, the path patterns, the query extraction rule, the status codes and the validation behavior all read the way the incumbent spells them. What is deliberately different is the close - `serve(app)` compiles the service into the binary, there is no external server process.

## The two spellings

The decorator spelling above is the primary surface. The equivalent explicit form composes the same table out of `(method, path, handler)` triples, and exists for the cases a program builds its routing deliberately:

```python
routes = [
    ("GET", "/users/{id}", get_user),
    ("POST", "/users", create_user),
]
serve(routes, host="127.0.0.1", port=8000)
```

A program composes one way: mixing the decorators and the table fences at compile time.

`pyscriptc compile service.py --emit bin` produces the static binary; running it serves the routes. The spelling above is the whole framework — there is no app object, no decorator registration, no dependency injection, no middleware chain.

## The compile-time composition

`serve` is a compiler intrinsic, not a runtime call, and the decorators are read syntactically - they never exist at runtime. The route registration must be visible statically — a list literal inline in the `serve` call, or a module-level assignment of one — because the compiler walks it before lowering and composes the dispatch statically. Every entry is a `(method, path, handler)` triple of two string constants and a direct reference to a module-level function. GET, POST, PUT, DELETE and PATCH are covered.

The annotation is the schema, read straight off the handler signature:

- A parameter whose name appears in the path pattern (`{id}`) is the extraction seam, typed `int`, `float` or `str`. Non-numeric conversions fail the request as a 404, matching the framework behavior of a failed route match.
- A scalar parameter matching no path segment is the query seam, FastAPI's own rule: a default makes it optional (the absent case applies the default), without one it is required (the absent case answers 422 naming the parameter), and a failed conversion answers 422 rather than the path's no-match 404. Values percent-decode the urlencoded form.
- One further parameter typed as a dataclass is the body: the request parses directly into the struct through the typed-parse generator, with the full validation seam — `Annotated` constraints from `Field(ge=..., le=..., min_length=..., pattern=...)`, custom validators from `Annotated[int, AfterValidator(fn)]` (the bare module function transforms or raises over the parsed value, in field order), nested models, optional fields, defaults. A violation answers 422 with the per-field detail message; a body can never appear on a GET route.
- The return annotation drives the response: a dataclass serializes through the model dumps mirror as JSON, `str` is written raw.

`serve` keyword arguments are constants: `host` (default `"127.0.0.1"`) and `port` (default `8000`). The decorator's `status_code` keyword sets the success status of its route - `@app.post("/users", status_code=201)` - as an int constant.

## Middleware hooks

Parity with the incumbent middleware corpus is unreachable by design, so the architecture's answer is that middleware is user code with a contract. `app.use` registers a hook the compiler weaves into the generated dispatch ahead of routing, in registration order:

```python
def auth(method: str, path: str) -> int:
    if path.startswith("/admin"):
        return 403
    return 0


app.use(auth)
```

The contract is the fixed signature `(method: str, path: str) -> int`: zero continues the chain, any other integer answers the request there with that status. Auth, rate limiting and method filtering are this shape; hooks compose because they are ordinary typed functions, not framework magic. The registration is compile-time like everything else - `app.use` calls are read syntactically, in source order, and never exist at runtime.

A hook returning `dict[str, str]` instead is the header hook: the pairs land on every response of the request, whatever the answer turns out to be - the success, a validation 422, a rejection, the fallthrough 404. CORS is this shape:

```python
def cors(method: str, path: str) -> dict[str, str]:
    h: dict[str, str] = {}
    h["Access-Control-Allow-Origin"] = "*"
    return h


app.use(cors)
```

The escape hatch for what the extraction seam does not cover is the raw body: annotate the body parameter `bytes` and the handler receives the request body unparsed - non-JSON payloads, custom validation, manual parsing.

```python
@app.post("/webhook")
def webhook(payload: bytes) -> str:
    return str(len(payload))
```

The two contracts mix in one chain: the return annotation is what makes a hook one kind or the other, and both weave in registration order.

## What is deliberately out

The slice boundary is the acceptance surface of [issue #1676](https://github.com/sigilco/pyscriptc/issues/1676): no middleware chains, no dependency injection, no OpenAPI emission, no websockets. Spellings outside the static contract fence at compile time with a PS2002 or PS2003 naming the rule — the import without a `serve` call, a second `serve` call, a route table that is not a constant, an unannotated handler. The substrate is the single-threaded `http.server` runtime surface, so concurrency is one connection at a time; the threaded server is outside the lowered runtime surface by design.
