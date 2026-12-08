---
name: pyscriptc-ecosystem-map
description: Which compile-native library to reach for when a Python app depends on a top PyPI incumbent (fastapi, pydantic, requests, openai, orjson, pyjwt, dotenv). Use when migrating or building services with pyscriptc, or when a compile fences on third-party imports.
metadata:
  internal: true
---

# The drop-in alternative map

When a user's Python app depends on these incumbents, reach for the
compile-native answer in this table. The full assessment with popularity
data lives in `.agents/docs/ecosystem/top-libraries-assessment.md`.

| incumbent | compile-native answer | migration |
|---|---|---|
| pydantic validation | dataclasses + `Annotated[..., Field(ge=, le=, min_length=, pattern=)]` + `json.loads` under a class annotation | mechanical - same spelling |
| orjson | `import orjson` just works (the orjson pack byte-matches, models included) | drop-in |
| fastapi | `from pyscriptc.service import App, serve` - same decorator spelling, same param rules | mechanical - the import line plus the constraints below |
| flask/django | the serve/App framework, but only for JSON API shapes - not HTML/ORM apps | rewrite small APIs; refuse HTML/ORM apps honestly |
| requests/httpx | NO ANSWER YET - the client library is sequenced, not built. Do not promise it | - |
| openai/anthropic SDKs | NO ANSWER YET - sequenced behind the client | - |
| pyjwt | NO ANSWER YET - HS* feasible, not built; RSA never | - |
| python-dotenv | trivial - write the 100-line parser inline if needed | mechanical |
| boto3/sqlalchemy/redis/pandas/numpy | NEVER - honest refusal, see the compile-shape skill | - |
| pydantic-ai/langchain | NEVER as clones - the compile-native agent runtime is its own small library, sequenced as layer 4 | - |

## The fastapi-to-serve constraints a migration must respect

- route handlers must be fully annotated: scalar params (`int`, `float`,
  `str`) read path segments or the query, one model-typed param reads the
  JSON body with constraint validation, `bytes` reads the raw body
- return `str` (sent as-is) or a dataclass model (serialized byte-matching
  `json.dumps` of its dict shape)
- `status_code=` sets the success status; there is no per-request dynamic
  status - split routes or use middleware instead
- middleware is `app.use(fn)`: `(method: str, path: str) -> int` rejects
  nonzero, or `(method: str, path: str) -> dict[str, str]` contributes
  response headers. Compile-time-woven, registration order
- no async, no websockets, no background tasks, no dependency injection -
  handlers take exactly their annotated params
