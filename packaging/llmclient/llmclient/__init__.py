"""llmclient: the compile-native reference LLM client over the models.dev catalog.

The package shape every pyscriptc ecosystem package follows: the same
`import llmclient` runs on CPython for debugging and lowers when compiling.
The architecture is the honest version of the 100-provider promise: a
few closed-world dialect implementations (code) plus the catalog as pure
data layered on top, so the 88% of the catalog that is openai-compatible
works day-zero with zero per-provider code.

`completion("provider/model", messages)` resolves the provider row out of
the embedded catalog - base URL, env var name, dialect - reads the key
from the environment, POSTs the dialect's wire shape and typed-parses the
response back. The catalog snapshot refreshes at build time through
distill_catalog.py; a runtime refresh is data, never code, so it is as
compilable as the snapshot.
"""

from __future__ import annotations

import dataclasses
import json
import os
import urllib.request
from typing import Any, Dict, List, Optional

from llmclient._catalog import MODEL_CONTEXT, MODEL_COST_IN, MODEL_COST_OUT, PROVIDER_BASE, PROVIDER_DIALECT, PROVIDER_ENV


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
    usage: Usage
    finish_reason: str = ""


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
    base = PROVIDER_BASE.get(provider)
    if base is None:
        raise ValueError(f"llmclient: provider {provider!r} is not in the catalog")
    return Route(
        base=base,
        env_var=PROVIDER_ENV.get(provider, ""),
        dialect=PROVIDER_DIALECT.get(provider, ""),
        model_id=model_id,
        provider=provider,
    )


def cost_per_million(model: str) -> str:
    """The catalog's cost row as a compact display string, when carried."""
    if model not in MODEL_CONTEXT:
        return ""
    ctx = MODEL_CONTEXT.get(model, 0)
    cin = MODEL_COST_IN.get(model, 0.0)
    cout = MODEL_COST_OUT.get(model, 0.0)
    return f"ctx={ctx} in={cin} out={cout}"


def _post_json(url: str, key: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "content-type": "application/json",
            "authorization": "Bearer " + key,
        },
        method="POST",
    )
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _openai_wire(messages: List[Message], model_id: str) -> Dict[str, Any]:
    return {
        "model": model_id,
        "messages": [{"role": m.role, "content": m.content} for m in messages],
    }


def complete(model: str, messages: List[Message], api_key: str = "") -> Response:
    """One non-streaming completion through the resolved dialect.

    The key resolution order: the explicit argument, then the provider's
    catalog env var. Streaming is the SSE substrate's slice and lands as
    its own layer; v0 is the sync path the shapes pin.
    """
    route = resolve(model)
    key = api_key or os.environ.get(route.env_var, "")
    if not key:
        raise ValueError(f"llmclient: no key for {route.provider}; set {route.env_var}")
    if route.dialect == "openai":
        url = route.base.rstrip("/") + "/chat/completions"
        document = _post_json(url, key, _openai_wire(messages, route.model_id))
        choices = document.get("choices") or []
        if not choices:
            raise ValueError("llmclient: the response carries no choices")
        first = choices[0]
        usage_doc = document.get("usage") or {}
        usage = Usage(
            input_tokens=int(usage_doc.get("prompt_tokens") or 0),
            output_tokens=int(usage_doc.get("completion_tokens") or 0),
        )
        message = first.get("message") or {}
        return Response(
            content=str(message.get("content") or ""),
            model=str(document.get("model") or route.model_id),
            usage=usage,
            finish_reason=str(first.get("finish_reason") or ""),
        )
    raise ValueError(f"llmclient: dialect {route.dialect!r} is not implemented yet")
