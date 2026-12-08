# Top-libraries drop-in assessment

Researched 2026-12-08. Popularity: hugovk top-pypi-packages, 30-day downloads.
The question for every library: can a compile-native consumer get what this
library gives them, through a drop-in or mechanically-migratable alternative
with a small maintainable surface a coding agent can tweak - never a
full-surface clone (the perryTS antipattern).

## The inventory, by service-app relevance

| rank | library | M/mo | verdict |
|---|---|---|---|
| 16/17 | pydantic + pydantic-core | ~1500 | ALREADY BEATEN - typed-parse generator exceeds it in both directions on the canonical surface |
| 63/39/43 | fastapi/starlette/uvicorn | ~1400 | never compiles; the compile-native answer shipped (serve/App); behavior parity is the assurance shape |
| 8/31 | requests/httpx | ~2100 | the biggest gap: no compile-native HTTP CLIENT exists. Small-surface client is feasible and high-value |
| 96/166 | openai/anthropic SDKs | 600 | thin generated wrappers over httpx - buildable small-surface once the client exists; the hermes path |
| 580 | pydantic-ai-slim | 37 | never compiles (async + dynamic validation); but its output shape is what typed-parse serves - the compile-native agent runtime is a NEW small library, not a clone |
| 155 | orjson | 226 | DONE - the orjson pack byte-matches loads/dumps including model direct-struct both directions |
| 35 | pyjwt | ~400 | HS256/HS384/HS512 feasible pure-subset (hmac+hashlib+base64); RSA/EC need bignum - out for now |
| 34 | python-dotenv | ~500 | trivial - a 100-line parser; easy drop-in |
| 110/339 | mcp/fastmcp | 428 | protocol is JSON-RPC over stdio/sse - feasible small-surface once client exists; fastmcp itself never compiles |
| 85/138 | sqlalchemy/redis | 682 | redis: RESP is a simple wire protocol, small client feasible over sockets. sqlalchemy: never - the answer is purpose-built minimal drivers, much later |
| 18/40/41 | numpy/pandas/pillow | huge | not service-ecosystem; out of scope for this program |
| 1/27 | boto3/botocore | ~2000 | generated mega-surface - never. S3-compatible signing is mechanical but low value for services |
| 19/55 | click/rich | - | CLI surface, not service-critical |
| 21/25/32/124/129 | anyio/h11/httpcore/uvloop/httptools | - | the async substrate - replaced by design, not cloned |

## The uvicorn/starlette backend question

Verbatim question: can we use uvicorn/starlette or compat what they use, so
apps behave the same as the CPython ecosystem.

**uvicorn can never compile.** It is an asyncio application top to bottom:
the event loop, protocol classes, the h11/httptools parsers driven through
async transport callbacks. asyncio is the fence of fences for a statically
compiled monomorphic subset - it is dynamic dispatch, callbacks, and the C
event loop. httptools is a C extension over llhttp; h11 is pure-python but
asyncio-shaped in use. There is no mechanical migration, only multi-year
reimplementation, which is the perryTS antipattern at infrastructure scale.

**The assurance users want is behavior parity, not implementation identity.**
What "behaves the same" means at the wire level: status lines, header
semantics, error shapes, validation-failure status codes, JSON spelling.
The compile-native framework matches those by oracle-matching CPython's own
spellings, and 201/422/404/403 behaviors are byte-verified. That is the
honest parity claim.

**Three lanes cover the compatibility spectrum:**

1. **compile-native** (greenfield services): the serve/App framework - the
   FastAPI spelling, strictly typed, 3x throughput, single static binary.
2. **extension-module offload** (existing FastAPI/uvicorn apps): #1236's
   extension mode compiles the hot paths - validation, serialization,
   business logic - into a native CPython extension the unmodified
   uvicorn-hosted app imports. Users keep the entire ecosystem AND get
   pyscriptc performance where it matters. This is the broad-compatibility
   answer and needs a receipt demonstrating a FastAPI app importing a
   pyscriptc-built validation module.
3. **stay-CPython** (what neither covers): boto3-scale surfaces, asyncio-
   native apps, ORM-dependent apps. The honest answer is no - and the docs
   should say so plainly rather than promise migration.

## The library-by-library deep dives

### pydantic - alreadywon territory

The typed-parse generator beats pydantic-core's Rust in both directions on
the canonical nested payload (parse+constraints 1.77us vs >2.91us; serialize
0.36us vs 1.30us). The migration spelling IS pydantic's own spelling:
dataclasses + Annotated[..., Field(...)]. Remaining gaps: discriminated
unions (#1677, the deep one), custom validators, field aliases. The parity
bar here is met for the mass-market payload shapes.

### requests/httpx - the biggest real gap

Every service calls other services. pyscriptc has NO HTTP client today.
Analysis of the client shape:
- the substrate exists: sockets compile on posix (http.server proves it;
  Windows sockets fence pending the winsock port)
- the 90% surface is small: get/post/put/delete with headers, json bodies,
  query params, timeouts, byte/text/json responses
- TLS is the hard part - pure-python TLS is out of the question; the honest
  answers are linking OpenSSL/mbedTLS through the runtime (like CPython's
  ssl module does) or fetch-handler-shaped delegation on targets without it.
  This is THE design question for the client library.
- extensibility per the established pattern: auth signing, retries and
  middleware as compile-time-composed typed hooks, same as serve()

Verdict: build `pyscriptc.net` (or similar) small-surface client with the
requests spelling for the 90% case. High value, feasible, correct size.

### openai/anthropic SDKs - thin and buildable

These are generated wrappers: `client.chat.completions.create(model=...,
messages=...)`. Once the client + typed-parse exist, a small-surface clone
covering chat completions + streaming is mechanical. The structured-output
path (response_format=json_schema) is EXACTLY typed-parse's home turf.
This is the hermes-agent enabling path. Sequenced behind the client.

### pydantic-ai - a new small library, not a clone

pydantic-ai itself can never compile: async throughout, dynamic validation,
introspection-heavy DI, model-provider abstraction over every backend.
But its VALUE shape - agents returning typed structured outputs, tools as
typed functions, retry-on-validation-failure - is small. The compile-native
answer is a new small agent-runtime library: compile-time tool registration
(the serve() pattern), typed-parse output validation, hook-shaped retry.
This is layer-4 of the ecosystem epic and belongs there, not in a clone.

### pyjwt - feasible for HMAC, honest refusal for RSA

HS256 verification/signing is hmac+hashlib+base64url+json - all compilable
or trivially implementable in subset. RSA/ECDSA need bignum arithmetic -
out until a bigint lane exists (never prioritized for services). The small
surface: encode/decode with HS* + claim validation. Feasible, correct size,
medium value (auth middleware in compile-native services wants it).

### mcp/fastmcp - protocol feasible, frameworks not

MCP is JSON-RPC over stdio or SSE. The protocol surface is small and
mechanical; a compile-native MCP server for exposing tools is feasible once
the client/JSON-RPC plumbing exists. fastmcp (the framework) never compiles.
Sequenced behind the client; high strategic value for the agent ecosystem.

## The extensibility design principle (cross-cutting)

Every library in this program follows the serve() pattern: compile-time
composition of strictly-typed user code. Hooks and callbacks are ordinary
typed functions woven at compile time; nothing is a framework-internal
abstraction users cannot read. Coding agents can tweak the generated surface
because the libraries are SMALL - each is a fraction of its incumbent's
surface covering the mass-market case, with the escape hatches (raw bodies,
raw sockets eventually) documented for the rest.

## Skill updates for coding agents

Two repo skills ship with this assessment:
1. the drop-in alternative map - which library to reach for when a user's
   app depends on an incumbent, per the table above
2. the compile-shape decision - compile-native vs extension-offload vs
   stay-CPython, with the honest no answer documented
