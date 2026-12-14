"""The layer-4 agent receipt (issue #1837): a tool-using agent loop in the
compile-native subset.

The loop is the pydantic-ai value shape designed compile-native:
- wire exchange as typed models both directions (no dicts anywhere)
- tools as typed functions dispatched by name
- the final answer validated through the typed-parse generator, with one
  retry feeding the validation error back to the model
- transport over urllib + libcurl TLS

Against a live provider, `main()` reads the base URL, key and model from
argv; the test harness points it at a mock server speaking the exact wire
shape. The wire shaping, schema-bearing retry feedback and markdown-fence
extraction are what a live provider actually requires — the receipt on
issue #1837 walks the rounds.
"""

import json
import sys
import urllib.request
from dataclasses import dataclass, field

from pyscriptc import typed_dumps, typed_loads

# ---------------------------------------------------------------------------
# The wire models - the OpenAI-style chat-completions shape, typed end to end.


@dataclass
class ToolCallFunction:
    name: str
    arguments: str  # the provider ships the arguments as a JSON-encoded string


@dataclass
class ToolCall:
    id: str
    type: str
    function: ToolCallFunction


@dataclass
class Message:
    role: str
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None


@dataclass
class Choice:
    index: int
    message: Message


@dataclass
class ChatResponse:
    id: str
    choices: list[Choice]


@dataclass
class ChatRequest:
    model: str
    messages: list[Message]


# ---------------------------------------------------------------------------
# The tool: a typed function plus its schema row. The schema table is the
# shape ctfe materialization will bake compile-time; spelled by hand here.


@dataclass
class WeatherArgs:
    city: str


@dataclass
class WeatherResult:
    temp_c: int
    conditions: str
    city: str


def get_weather(args: WeatherArgs) -> str:
    return typed_dumps(WeatherResult(temp_c=21, conditions="clear", city=args.city))


TOOLS_SCHEMA = (
    '[{"type":"function","function":{"name":"get_weather",'
    '"description":"Current weather in a city",'
    '"parameters":{"type":"object","properties":{"city":{"type":"string"}},'
    '"required":["city"]}}}]'
)

# ---------------------------------------------------------------------------
# The agent's typed output. The retry loop validates the model's final answer
# into this shape.


@dataclass
class WeatherReport:
    city: str
    temp_c: int
    summary: str


# ---------------------------------------------------------------------------


def dump_tool_call(call: ToolCall) -> str:
    return (
        '{"id":'
        + json.dumps(call.id)
        + ',"type":"function","function":{"name":'
        + json.dumps(call.function.name)
        + ',"arguments":'
        + json.dumps(call.function.arguments)
        + "}}"
    )


def dump_message(msg: Message) -> str:
    # Providers are strict about the wire shape: an empty tool_calls array on
    # an assistant message is a 400, and absent fields must be absent rather
    # than null. The user owns the wire shape — the conditional composition
    # here is the compile-native answer to the SDK's serializer.
    out = '{"role":' + json.dumps(msg.role)
    if msg.content is not None:
        out += ',"content":' + json.dumps(msg.content)
    elif msg.role == "assistant":
        out += ',"content":null'
    if len(msg.tool_calls) > 0:
        parts: list[str] = []
        for call in msg.tool_calls:
            parts.append(dump_tool_call(call))
        out += ',"tool_calls":[' + ",".join(parts) + "]"
    if msg.tool_call_id is not None:
        out += ',"tool_call_id":' + json.dumps(msg.tool_call_id)
    return out + "}"


def post_chat(base: str, key: str, req: ChatRequest) -> ChatResponse:
    parts = []
    for msg in req.messages:
        parts.append(dump_message(msg))
    body = '{"model":' + json.dumps(req.model) + ',"messages":[' + ",".join(parts) + "]"
    # The tools array is a constant string the provider expects verbatim; it
    # merges into the serialized request by composition, exactly like the
    # JSON-RPC envelope helpers.
    body = body[:-1] + '],"tools":' + TOOLS_SCHEMA + "}"
    http_req = urllib.request.Request(
        base + "/v1/chat/completions",
        data=body.encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
        method="POST",
    )
    resp: urllib.request.HTTPResponse = urllib.request.urlopen(http_req)
    text = resp.read().decode("utf-8")
    out = typed_loads(ChatResponse, text)
    return out


def run_tool(call: ToolCall) -> str:
    if call.function.name == "get_weather":
        args = typed_loads(WeatherArgs, call.function.arguments)
        return get_weather(args)
    return '{"error": "unknown tool"}'


def strip_markdown_fence(text: str) -> str:
    # Real models wrap JSON in ```json fences even when told not to; the
    # extraction layer real frameworks carry. Strip one leading fence block.
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    first_newline = stripped.find("\n")
    if first_newline == -1:
        return stripped
    body = stripped[first_newline + 1 :]
    if body.endswith("```"):
        body = body[:-3]
    return body.strip()


def agent_loop(base: str, key: str, question: str, model: str) -> WeatherReport:
    messages: list[Message] = []
    messages.append(Message(role="user", content=question))
    attempts = 0
    while attempts < 6:
        attempts += 1
        resp = post_chat(base, key, ChatRequest(model=model, messages=messages))
        msg = resp.choices[0].message
        messages.append(msg)
        if len(msg.tool_calls) > 0:
            for call in msg.tool_calls:
                result = run_tool(call)
                messages.append(Message(role="tool", content=result, tool_call_id=call.id))
            continue
        if msg.content is not None:
            try:
                report = typed_loads(WeatherReport, strip_markdown_fence(msg.content))
                return report
            except Exception as exc:
                messages.append(
                    Message(
                        role="user",
                        content="Your answer did not validate as WeatherReport JSON: "
                        + str(exc)
                        + '. Answer with only the JSON object: {"city": str, "temp_c": int, "summary": str}.',
                    )
                )
                continue
    raise ValueError("the agent loop did not converge")


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8400"
    key = sys.argv[2] if len(sys.argv) > 2 else "mock-key"
    model = sys.argv[3] if len(sys.argv) > 3 else "mock-model"
    report = agent_loop(base, key, "What is the weather in Lisbon?", model)
    print("city:", report.city)
    print("temp_c:", report.temp_c)
    print("summary:", report.summary)
    return 0


main()
