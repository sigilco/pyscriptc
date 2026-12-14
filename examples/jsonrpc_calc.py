"""A JSON-RPC 2.0 server over newline-delimited stdio (issue #1836).

The MCP plumbing shape end to end: requests arrive one per line on
stdin, responses go back one per line on stdout. The dispatch is the
two-pass pattern — the envelope parse picks the method, the second
parse types the params — and every spec failure shape answers its
coded error instead of dying.
"""

import json
import sys
from dataclasses import dataclass

from pyscriptc import typed_dumps, typed_loads

# ----- the JSON-RPC 2.0 protocol layer (issue #1836) -----
# Envelope types and encode helpers: pure typed-parse plus string
# composition, transport-independent. A second consumer extracts this
# block into a vendored module; the compile-native ecosystem pattern is
# that libraries lower into the consumer's binary, not install.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


@dataclass
class Envelope:
    method: str = ""
    id: int | None = None


def parse_envelope(line: str) -> Envelope:
    msg = typed_loads(Envelope, line)
    return msg


def encode_result(id: int, result_json: str) -> str:
    return '{"jsonrpc":"2.0","id":' + str(id) + ',"result":' + result_json + "}"


def encode_error(id: int | None, code: int, message: str) -> str:
    if id is None:
        head = '{"jsonrpc":"2.0","id":null'
    else:
        head = '{"jsonrpc":"2.0","id":' + str(id)
    return head + ',"error":{"code":' + str(code) + ',"message":' + json.dumps(message) + "}}"


def encode_notification(method: str, params_json: str) -> str:
    return '{"jsonrpc":"2.0","method":' + json.dumps(method) + ',"params":' + params_json + "}"


@dataclass
class AddParams:
    a: int
    b: int


@dataclass
class AddRequest:
    id: int
    params: AddParams


@dataclass
class AddResult:
    sum: int


@dataclass
class EchoParams:
    text: str


@dataclass
class EchoRequest:
    id: int
    params: EchoParams


@dataclass
class EchoResult:
    text: str


def handle(line: str) -> str:
    try:
        env = parse_envelope(line)
    except Exception:
        return encode_error(None, PARSE_ERROR, "Parse error")
    if env.method == "add":
        try:
            req = typed_loads(AddRequest, line)
        except Exception:
            if env.id is None:
                return ""
            return encode_error(env.id, INVALID_PARAMS, "Invalid params")
        result: AddResult = AddResult(sum=req.params.a + req.params.b)
        return encode_result(req.id, typed_dumps(result))
    if env.method == "echo":
        try:
            ereq = typed_loads(EchoRequest, line)
        except Exception:
            if env.id is None:
                return ""
            return encode_error(env.id, INVALID_PARAMS, "Invalid params")
        eresult: EchoResult = EchoResult(text=ereq.params.text)
        return encode_result(ereq.id, typed_dumps(eresult))
    if env.method == "":
        if env.id is None:
            return ""
        return encode_error(env.id, INVALID_PARAMS, "Invalid params")
    if env.id is None:
        # A notification for an unknown method answers nothing.
        return ""
    return encode_error(env.id, METHOD_NOT_FOUND, "Method not found")


def main() -> int:
    while True:
        line: str = sys.stdin.readline()
        if line == "":
            break
        line = line.strip()
        if line == "":
            continue
        out: str = handle(line)
        if out != "":
            print(out)
    return 0


main()
