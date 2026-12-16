"""llmclient: the compile-native reference LLM client over the models.dev catalog.

The package shape every pyscriptc ecosystem package follows: the same
`import llmclient` runs on CPython for debugging and lowers when compiling.
The architecture is the honest version of the 100-provider promise: a
few closed-world dialect implementations (code) - openai and anthropic,
with google riding its openai-compatible endpoint - plus the catalog as pure
data layered on top, so the 88% of the catalog that is openai-compatible
works day-zero with zero per-provider code.

`completion("provider/model", messages)` resolves the provider row out of
the embedded catalog - base URL, env var name, dialect - reads the key
from the environment, POSTs the dialect's wire shape and typed-parses the
response back. The catalog is a regenerable lock file
(`catalog.lock.json` next to this module), synced on demand by
sync_catalog.py against a fresh models.dev api.json - the pnpm-lock
shape: the repo pins one lock for reproducibility, regeneration is the
workflow. The reader narrows the json into typed parallel tables inside
each function that needs them, so the same file runs under CPython for
debugging and lowers unmodified through pyscriptc.
"""

from __future__ import annotations

import dataclasses
import os
import time
import urllib.error
import urllib.request
from collections.abc import Iterator

from llmclient._lock import load as _load_catalog_tables

# The catalog is data, not code: the regenerable lock file
# (`catalog.lock.json`, synced on demand by sync_catalog.py) is the
# source of truth. The tables load inside each function that needs
# them (module-level dynamic bindings are invisible to function bodies
# in the compile-native world); the reader caches behind the first
# parse, so repeat access is a dict lookup.
from pyscriptc import typed_loads


@dataclasses.dataclass
class Message:
    role: str
    content: str


@dataclasses.dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclasses.dataclass
class Response:
    content: str
    model: str
    input_tokens: int
    output_tokens: int
    finish_reason: str = ""
    microdollars: int = 0


@dataclasses.dataclass
class Route:
    base: str
    env_var: str
    dialect: str
    model_id: str
    provider: str


def resolve(model: str) -> Route:
    """Resolve a `provider/model` string into its route through the catalog."""
    if "/" not in model:
        raise ValueError(f"llmclient: model {model!r} is not a provider/model string")
    provider, _, model_id = model.partition("/")
    provider_base, provider_env, provider_dialect, _ctx, _ci, _co = _load_catalog_tables()
    base = provider_base.get(provider)
    if base is None:
        raise ValueError(f"llmclient: provider {provider!r} is not in the catalog")
    return Route(
        base=base,
        env_var=provider_env.get(provider, ""),
        dialect=provider_dialect.get(provider, ""),
        model_id=model_id,
        provider=provider,
    )


def cost_per_million(model: str) -> str:
    """The catalog's cost row as a compact display string, when carried."""
    _pb, _pe, _pd, model_context, model_cost_in, model_cost_out = _load_catalog_tables()
    if model not in model_context:
        return ""
    ctx = model_context.get(model, 0)
    cin = model_cost_in.get(model, 0) / 1000000
    cout = model_cost_out.get(model, 0) / 1000000
    return f"ctx={ctx} in={cin} out={cout}"


def cost_microdollars(model: str, input_tokens: int, output_tokens: int) -> int:
    """The cost of one call in micro-dollars, off the static pricing table.

    The catalog carries micro-dollars per million tokens; the integer
    math keeps the compile side free of floats. A zero means the model
    is free or the catalog carries no pricing row for it.
    """
    _pb, _pe, _pd, _mc, model_cost_in, model_cost_out = _load_catalog_tables()
    cin = model_cost_in.get(model, 0)
    cout = model_cost_out.get(model, 0)
    return (cin * input_tokens + cout * output_tokens) // 1000000


def _json_escape(text: str) -> str:
    out = ""
    for ch in text:
        if ch == '"':
            out += '\\"'
        elif ch == "\\":
            out += "\\\\"
        elif ch == "\n":
            out += "\\n"
        elif ch == "\r":
            out += "\\r"
        elif ch == "\t":
            out += "\\t"
        else:
            out += ch
    return out


def _openai_body(messages: list[Message], model_id: str) -> bytes:
    """The chat-completions wire body, hand-encoded.

    The wire shape is fixed and flat, so a hand encoder beats dragging a
    dynamically typed json payload through the boundary - and the compile
    side has no Any to refuse.
    """
    parts = ""
    first = True
    for m in messages:
        if not first:
            parts += ","
        first = False
        parts += '{"role":"' + _json_escape(m.role) + '","content":"' + _json_escape(m.content) + '"}'
    return ('{"model":"' + _json_escape(model_id) + '","messages":[' + parts + "]}").encode("utf-8")


def _post_openai(url: str, key: str, body: bytes) -> str:
    req = urllib.request.Request(
        url,
        data=body,
        headers={"content-type": "application/json", "authorization": "Bearer " + key},
        method="POST",
    )
    resp = urllib.request.urlopen(req)
    return resp.read().decode("utf-8")


@dataclasses.dataclass
class _WireMessage:
    content: str = ""


@dataclasses.dataclass
class _WireChoice:
    message: _WireMessage
    finish_reason: str = ""


@dataclasses.dataclass
class _WireUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclasses.dataclass
class _WireCompletion:
    usage: _WireUsage
    model: str = ""
    choices: list[_WireChoice] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class _AnthropicContent:
    text: str = ""


@dataclasses.dataclass
class _AnthropicUsage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclasses.dataclass
class _AnthropicResponse:
    content: list[_AnthropicContent]
    usage: _AnthropicUsage
    model: str = ""
    stop_reason: str = ""


def _anthropic_body(messages: list[Message], model_id: str) -> bytes:
    parts = ""
    first = True
    for m in messages:
        if not first:
            parts += ","
        first = False
        parts += '{"role":"' + _json_escape(m.role) + '","content":"' + _json_escape(m.content) + '"}'
    return ('{"model":"' + _json_escape(model_id) + '","max_tokens":1024,"messages":[' + parts + "]}").encode("utf-8")


def _post_anthropic(url: str, key: str, body: bytes) -> str:
    req = urllib.request.Request(
        url,
        data=body,
        headers={"content-type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"},
        method="POST",
    )
    resp = urllib.request.urlopen(req)
    return resp.read().decode("utf-8")


@dataclasses.dataclass
class _StreamDelta:
    content: str = ""


@dataclasses.dataclass
class _StreamChoice:
    delta: _StreamDelta
    finish_reason: str | None = None


@dataclasses.dataclass
class _StreamChunk:
    choices: list[_StreamChoice] = dataclasses.field(default_factory=list)


def _stream_body(messages: list[Message], model_id: str) -> bytes:
    parts = ""
    first = True
    for m in messages:
        if not first:
            parts += ","
        first = False
        parts += '{"role":"' + _json_escape(m.role) + '","content":"' + _json_escape(m.content) + '"}'
    return ('{"model":"' + _json_escape(model_id) + '","stream":true,"messages":[' + parts + "]}").encode("utf-8")


def stream(model: str, messages: list[Message], api_key: str = "") -> Iterator[str]:
    """The streaming completion: yields content deltas as they arrive.

    Server-sent events are the userland parse they are in CPython - the
    response streams off the wire line by line, each `data:` frame is a
    typed-parsed chunk, and the deltas yield in arrival order until the
    `[DONE]` sentinel. The same spelling runs interpreted for debugging.
    """
    route = resolve(model)
    key = api_key or os.environ.get(route.env_var, "")
    if not key:
        raise ValueError(f"llmclient: no key for {route.provider}; set {route.env_var}")
    if route.dialect != "openai":
        raise ValueError(f"llmclient: streaming is implemented for the openai dialect, not {route.dialect!r}")
    url = route.base.rstrip("/") + "/chat/completions"
    req = urllib.request.Request(
        url,
        data=_stream_body(messages, route.model_id),
        headers={"content-type": "application/json", "authorization": "Bearer " + key},
        method="POST",
    )
    resp = urllib.request.urlopen(req)
    while True:
        line: str = resp.readline().decode("utf-8").strip()
        if line == "":
            continue
        if not line.startswith("data:"):
            continue
        payload: str = line[len("data:") :].strip()
        if payload == "[DONE]":
            return
        chunk: _StreamChunk = typed_loads(_StreamChunk, payload)
        if chunk.choices:
            delta: str = chunk.choices[0].delta.content
            if delta:
                yield delta


def _complete_once(route: Route, key: str, messages: list[Message], model: str) -> Response:
    if route.dialect == "openai":
        url = route.base.rstrip("/") + "/chat/completions"
        text = _post_openai(url, key, _openai_body(messages, route.model_id))
        document = typed_loads(_WireCompletion, text)
        if not document.choices:
            raise ValueError("llmclient: the response carries no choices")
        first = document.choices[0]
        return Response(
            content=document.choices[0].message.content,
            model=document.model or route.model_id,
            input_tokens=document.usage.prompt_tokens,
            output_tokens=document.usage.completion_tokens,
            finish_reason=first.finish_reason,
            microdollars=cost_microdollars(model, document.usage.prompt_tokens, document.usage.completion_tokens),
        )
    if route.dialect == "anthropic":
        url = route.base.rstrip("/") + "/v1/messages"
        text = _post_anthropic(url, key, _anthropic_body(messages, route.model_id))
        adoc = typed_loads(_AnthropicResponse, text)
        if not adoc.content:
            raise ValueError("llmclient: the response carries no content blocks")
        return Response(
            content=adoc.content[0].text,
            model=adoc.model or route.model_id,
            input_tokens=adoc.usage.input_tokens,
            output_tokens=adoc.usage.output_tokens,
            finish_reason=adoc.stop_reason,
            microdollars=cost_microdollars(model, adoc.usage.input_tokens, adoc.usage.output_tokens),
        )
    raise ValueError(f"llmclient: dialect {route.dialect!r} is not implemented yet")


@dataclasses.dataclass
class _ModelRow:
    id: str = ""


@dataclasses.dataclass
class _ModelList:
    data: list[_ModelRow] = dataclasses.field(default_factory=list)


def list_models(model: str, api_key: str = "") -> list[str]:
    """Runtime model discovery off the provider's `/models` endpoint.

    Discovery of models-as-data was never under the closed-world rule -
    a static binary fetching and typed-parsing a JSON document is the
    most compilable thing there is. The openai dialect's `/models` shape
    is what every openai-compatible endpoint answers; anthropic speaks
    its own `/v1/models` with the same row shape.
    """
    route = resolve(model)
    key = api_key or os.environ.get(route.env_var, "")
    if not key:
        raise ValueError(f"llmclient: no key for {route.provider}; set {route.env_var}")
    if route.dialect == "anthropic":
        url = route.base.rstrip("/") + "/v1/models"
        text = _post_anthropic_get(url, key)
    else:
        url = route.base.rstrip("/") + "/models"
        text = _get_openai(url, key)
    document = typed_loads(_ModelList, text)
    out: list[str] = []
    for row in document.data:
        out.append(row.id)
    return out


def _get_openai(url: str, key: str) -> str:
    req = urllib.request.Request(
        url,
        headers={"authorization": "Bearer " + key},
        method="GET",
    )
    resp = urllib.request.urlopen(req)
    return resp.read().decode("utf-8")


def _post_anthropic_get(url: str, key: str) -> str:
    req = urllib.request.Request(
        url,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
        method="GET",
    )
    resp = urllib.request.urlopen(req)
    return resp.read().decode("utf-8")


def complete(model: str, messages: list[Message], api_key: str = "", max_retries: int = 2) -> Response:
    """One non-streaming completion through the resolved dialect.

    The key resolution order: the explicit argument, then the provider's
    catalog env var. Retries ride a doubling backoff (1s, 2s, 4s) over
    the transient statuses - 429s are the shape of every free tier, and
    the compile side has the same time.sleep the interpreter does.
    """
    route = resolve(model)
    key = api_key or os.environ.get(route.env_var, "")
    if not key:
        raise ValueError(f"llmclient: no key for {route.provider}; set {route.env_var}")
    attempt = 0
    while True:
        try:
            return _complete_once(route, key, messages, model)
        except Exception as exc:
            if attempt >= max_retries:
                raise ValueError(f"llmclient: {model} failed after {attempt + 1} attempts: {exc}")  # noqa: B904 - raise-from does not lower in the compiled subset
            delay = 1
            for _ in range(attempt):
                delay = delay * 2
            time.sleep(delay)
            attempt += 1
    raise ValueError("llmclient: unreachable: the retry loop only leaves through return or raise")


def complete_any(models: list[str], messages: list[Message], api_key: str = "", max_retries: int = 2) -> Response:
    """The fallback chain: the first model in the list that answers.

    A chain is typed config, not discovery - the list is closed at the
    call site and each entry still resolves through the catalog. The
    first success returns; a model that raises for any reason yields to
    the next, and a chain that exhausts raises the last error.
    """
    if not models:
        raise ValueError("llmclient: the fallback chain is empty")
    failures = ""
    for candidate in models:
        try:
            return complete(candidate, messages, api_key=api_key, max_retries=max_retries)
        except Exception as exc:
            if failures:
                failures += "; "
            failures += candidate + ": " + str(exc)
    raise ValueError("llmclient: every fallback failed - " + failures)
