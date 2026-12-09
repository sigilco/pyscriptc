# SPDX-License-Identifier: Apache-2.0
"""The serve() compile-time route composition (issue #1676).

`from pyscriptc.service import serve` plus `serve(routes)` is a compiler
intrinsic: the desugar walks the static route table, reads the handler
signatures out of the module tree and splices a generated service of
ordinary lowered-subset Python into the module AST. These tests pin the
behavioral contract of the generated dispatch - typed path extraction,
the typed-parse validation seam, the model serialization - and the
compile-time fences for the spellings outside the intrinsic.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from tests.test_gates import ROOT

ZIG = shutil.which("zig") is not None

SERVICE = """
import json
from dataclasses import dataclass, field
from typing import Annotated
from pyscriptc.service import serve


def Field(ge: int = 0, le: int = 0, pattern: str = "") -> int:
    return 0


@dataclass
class Address:
    street: str
    city: str
    zipcode: Annotated[str, Field(pattern=r"^\\d{5}$")]


@dataclass
class User:
    name: str
    age: Annotated[int, Field(ge=0, le=150)]
    email: str
    address: Address
    tags: list[str] = field(default_factory=list)


def get_user(id: int) -> User:
    return User(name="ada", age=id, email="a@b.c", address=Address("s", "c", "12345"), tags=[])


def create_user(body: User) -> User:
    return body


def health() -> str:
    return '{"status":"ok"}'


routes = [
    ("GET", "/health", health),
    ("GET", "/users/{id}", get_user),
    ("POST", "/users", create_user),
]
serve(routes, port=%d)
"""


def compile_binary(tmp_path: Path, name: str, body: str) -> Path | None:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    import os

    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    binary = tmp_path / (name + ".bin")
    proc = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(path), "--emit", "bin", "-o", str(binary)],
        cwd=ROOT,
        env=env,
        capture_output=True,
    )
    if proc.returncode != 0 or not binary.exists():
        return None
    return binary


def compile_error(tmp_path: Path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    import os

    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(path), "--emit", "bin", "-o", str(tmp_path / "x.bin")],
        cwd=ROOT,
        env=env,
        capture_output=True,
    )
    return proc.stderr.decode("utf-8", "replace")


def fetch(url: str, payload: dict | None = None) -> tuple[int, str]:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


@pytest.fixture()
def service(tmp_path: Path) -> object:
    binary = compile_binary(tmp_path, "svc.py", SERVICE % 8471)
    if binary is None:
        pytest.fail("the service probe failed to compile")
    proc = subprocess.Popen([str(binary)])
    base = "http://127.0.0.1:8471"
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "/health", timeout=1)
            break
        except Exception:
            import time

            time.sleep(0.1)
    yield base
    proc.kill()
    proc.wait()


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_get_route_serializes_the_model(service) -> None:
    status, body = fetch(service + "/users/36")
    assert status == 200
    got = json.loads(body)
    assert got["name"] == "ada" and got["age"] == 36


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_query_string_does_not_break_routing(service) -> None:
    status, body = fetch(service + "/users/36?x=1")
    assert status == 200
    assert json.loads(body)["age"] == 36


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_bad_path_param_is_a_404(service) -> None:
    status, _ = fetch(service + "/users/abc")
    assert status == 404


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_unknown_path_is_a_404(service) -> None:
    status, body = fetch(service + "/nope")
    assert status == 404
    assert json.loads(body)["error"] == "not found"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_post_valid_body_round_trips(service) -> None:
    payload = {
        "name": "x",
        "age": 3,
        "email": "e",
        "address": {"street": "s", "city": "c", "zipcode": "12345"},
        "tags": [],
    }
    status, body = fetch(service + "/users", payload)
    assert status == 200
    assert json.loads(body)["age"] == 3


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_post_constraint_violation_is_a_422(service) -> None:
    payload = {
        "name": "x",
        "age": 200,
        "email": "e",
        "address": {"street": "s", "city": "c", "zipcode": "12345"},
        "tags": [],
    }
    status, body = fetch(service + "/users", payload)
    assert status == 422
    assert "le constraint" in body


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_post_nested_pattern_violation_is_a_422(service) -> None:
    payload = {
        "name": "x",
        "age": 3,
        "email": "e",
        "address": {"street": "s", "city": "c", "zipcode": "abc"},
        "tags": [],
    }
    status, body = fetch(service + "/users", payload)
    assert status == 422
    assert "pattern constraint" in body


def test_import_without_serve_call_fences(tmp_path: Path) -> None:
    err = compile_error(
        tmp_path,
        "noservecall.py",
        "from pyscriptc.service import serve\n\nprint('x')\n",
    )
    assert "PS2002" in err and "never called" in err


def test_non_constant_table_fences(tmp_path: Path) -> None:
    err = compile_error(
        tmp_path,
        "nonconst.py",
        "from pyscriptc.service import serve\n\n"
        "def health() -> str:\n"
        "    return 'ok'\n\n"
        "def build():\n"
        '    return [("GET", "/health", health)]\n\n'
        "serve(build())\n",
    )
    assert "PS2002" in err and "compile time" in err


def test_missing_path_param_in_handler_fences(tmp_path: Path) -> None:
    err = compile_error(
        tmp_path,
        "missingparam.py",
        "from pyscriptc.service import serve\n\n"
        "def get_user(other: int) -> str:\n"
        "    return 'x'\n\n"
        'serve([("GET", "/users/{id}", get_user)])\n',
    )
    assert "PS2003" in err and "no matching handler parameter" in err


def test_unannotated_handler_fences(tmp_path: Path) -> None:
    err = compile_error(
        tmp_path,
        "noann.py",
        "from pyscriptc.service import serve\n\n"
        "def get_user(id) -> str:\n"
        "    return 'x'\n\n"
        'serve([("GET", "/users/{id}", get_user)])\n',
    )
    assert "PS2003" in err and "annotation" in err


def test_double_serve_fences(tmp_path: Path) -> None:
    err = compile_error(
        tmp_path,
        "double.py",
        "from pyscriptc.service import serve\n\n"
        "def health() -> str:\n"
        "    return 'ok'\n\n"
        'serve([("GET", "/a", health)])\n'
        'serve([("GET", "/b", health)])\n',
    )
    assert "PS2002" in err and "once per program" in err


VERBS = """
import json
from dataclasses import dataclass
from pyscriptc.service import serve


@dataclass
class Item:
    name: str


def put_item(id: str, body: Item) -> Item:
    return body


def delete_item(id: float) -> str:
    return '{"deleted":true}'


def patch_item(id: int, body: Item) -> Item:
    return Item(name=body.name + str(id))


serve([
    ("PUT", "/items/{id}", put_item),
    ("DELETE", "/items/{id}", delete_item),
    ("PATCH", "/items/{id}", patch_item),
], port=8473)
"""


def verb_fetch(url: str, method: str, payload: dict | None = None) -> tuple[int, str]:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


@pytest.fixture()
def verb_service(tmp_path: Path) -> object:
    binary = compile_binary(tmp_path, "svcverbs.py", VERBS)
    if binary is None:
        pytest.fail("the verbs probe failed to compile")
    proc = subprocess.Popen([str(binary)])
    base = "http://127.0.0.1:8473"
    import time

    time.sleep(1.0)
    yield base
    proc.kill()
    proc.wait()


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_put_str_param_round_trips(verb_service) -> None:
    status, body = verb_fetch(verb_service + "/items/abc", "PUT", {"name": "n"})
    assert status == 200
    assert json.loads(body)["name"] == "n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_delete_float_param(verb_service) -> None:
    status, body = verb_fetch(verb_service + "/items/2.5", "DELETE")
    assert status == 200
    assert json.loads(body)["deleted"] is True


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_patch_int_param_composes(verb_service) -> None:
    status, body = verb_fetch(verb_service + "/items/7", "PATCH", {"name": "p"})
    assert status == 200
    assert json.loads(body)["name"] == "p7"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_delete_bad_float_is_a_404(verb_service) -> None:
    status, _ = verb_fetch(verb_service + "/items/xy", "DELETE")
    assert status == 404


QUERY = """
from pyscriptc.service import serve


def search(q: str, limit: int = 10) -> str:
    return '{"q":"' + q + '","limit":' + str(limit) + "}"


def needit(q: str) -> str:
    return q


serve([
    ("GET", "/search", search),
    ("GET", "/need", needit),
], port=8475)
"""


@pytest.fixture()
def query_service(tmp_path: Path) -> object:
    binary = compile_binary(tmp_path, "svcquery.py", QUERY)
    if binary is None:
        pytest.fail("the query probe failed to compile")
    proc = subprocess.Popen([str(binary)])
    import time

    time.sleep(1.0)
    yield "http://127.0.0.1:8475"
    proc.kill()
    proc.wait()


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_query_param_present(query_service) -> None:
    status, body = fetch(query_service + "/search?q=hi")
    assert status == 200
    assert json.loads(body)["q"] == "hi"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_query_param_default_applies(query_service) -> None:
    status, body = fetch(query_service + "/search?q=hi")
    assert json.loads(body)["limit"] == 10


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_query_param_override(query_service) -> None:
    status, body = fetch(query_service + "/search?q=hi&limit=3")
    assert json.loads(body)["limit"] == 3


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_query_param_percent_decoding(query_service) -> None:
    status, body = fetch(query_service + "/search?q=a+b%20c")
    assert json.loads(body)["q"] == "a b c"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_query_param_bad_conversion_is_a_422(query_service) -> None:
    status, body = fetch(query_service + "/search?q=hi&limit=xy")
    assert status == 422
    assert "query parameter limit" in body


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_query_param_required_missing_is_a_422(query_service) -> None:
    status, body = fetch(query_service + "/need")
    assert status == 422
    assert "missing required query parameter q" in body


def test_bool_query_param_fences(tmp_path: Path) -> None:
    err = compile_error(
        tmp_path,
        "boolquery.py",
        "from pyscriptc.service import serve\n\n"
        "def search(flag: bool) -> str:\n"
        "    return 'x'\n\n"
        'serve([("GET", "/search", search)])\n',
    )
    assert "PS2003" in err and "bool" in err


DECORATOR = """
import json
from dataclasses import dataclass
from pyscriptc.service import App, serve


@dataclass
class User:
    name: str
    age: int


app = App()


@app.get("/users/{id}")
def get_user(id: int) -> User:
    return User(name="ada", age=id)


@app.post("/users", status_code=201)
def create_user(body: User) -> User:
    return body


@app.get("/health")
def health() -> str:
    return '{"status":"ok"}'


serve(app, port=8477)
"""


@pytest.fixture()
def decorator_service(tmp_path: Path) -> object:
    binary = compile_binary(tmp_path, "svcdec.py", DECORATOR)
    if binary is None:
        pytest.fail("the decorator probe failed to compile")
    proc = subprocess.Popen([str(binary)])
    import time

    time.sleep(1.0)
    yield "http://127.0.0.1:8477"
    proc.kill()
    proc.wait()


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_decorator_get_route(decorator_service) -> None:
    status, body = fetch(decorator_service + "/users/36")
    assert status == 200
    assert json.loads(body)["age"] == 36


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_decorator_status_code_honored(decorator_service) -> None:
    status, body = fetch(decorator_service + "/users", {"name": "x", "age": 3})
    assert status == 201
    assert json.loads(body)["age"] == 3


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_decorator_str_route(decorator_service) -> None:
    status, body = fetch(decorator_service + "/health")
    assert status == 200
    assert json.loads(body)["status"] == "ok"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_decorator_404_still_falls_through(decorator_service) -> None:
    status, _ = fetch(decorator_service + "/nope")
    assert status == 404


def test_app_without_serve_call_fences(tmp_path: Path) -> None:
    err = compile_error(
        tmp_path,
        "noappclose.py",
        "from pyscriptc.service import App\n\napp = App()\n\ndef health() -> str:\n    return 'ok'\n",
    )
    assert "PS2002" in err and "never called" in err


def test_mixed_spellings_fence(tmp_path: Path) -> None:
    err = compile_error(
        tmp_path,
        "mixed.py",
        "from pyscriptc.service import App, serve\n\n"
        "app = App()\n\n"
        '@app.get("/a")\n'
        "def a() -> str:\n"
        "    return 'a'\n\n"
        "def b() -> str:\n"
        "    return 'b'\n\n"
        'serve([("GET", "/b", b)])\n',
    )
    assert "PS2002" in err and "not both" in err


HOOKS = """
from pyscriptc.service import App, serve

app = App()


def auth(method: str, path: str) -> int:
    if path == "/admin":
        return 403
    return 0


def logger(method: str, path: str) -> int:
    return 0


app.use(auth)
app.use(logger)


@app.get("/admin")
def admin() -> str:
    return '{"secret":true}'


@app.get("/open")
def open_route() -> str:
    return '{"ok":true}'


serve(app, port=8479)
"""


@pytest.fixture()
def hook_service(tmp_path: Path) -> object:
    binary = compile_binary(tmp_path, "svchook.py", HOOKS)
    if binary is None:
        pytest.fail("the hook probe failed to compile")
    proc = subprocess.Popen([str(binary)])
    import time

    time.sleep(1.0)
    yield "http://127.0.0.1:8479"
    proc.kill()
    proc.wait()


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_hook_rejects_with_its_status(hook_service) -> None:
    status, body = fetch(hook_service + "/admin")
    assert status == 403
    assert json.loads(body)["error"] == "rejected"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_hook_passes_through_on_zero(hook_service) -> None:
    status, body = fetch(hook_service + "/open")
    assert status == 200
    assert json.loads(body)["ok"] is True


def test_hook_wrong_signature_fences(tmp_path: Path) -> None:
    err = compile_error(
        tmp_path,
        "badhook.py",
        "from pyscriptc.service import App, serve\n\n"
        "app = App()\n\n"
        "def bad(x: int) -> int:\n"
        "    return 0\n\n"
        "app.use(bad)\n\n"
        '@app.get("/a")\n'
        "def a() -> str:\n"
        "    return 'a'\n\n"
        "serve(app)\n",
    )
    assert "PS2003" in err and "method: str, path: str" in err


CORS = """
from pyscriptc.service import App, serve

app = App()


def cors(method: str, path: str) -> dict[str, str]:
    h: dict[str, str] = {}
    h["Access-Control-Allow-Origin"] = "*"
    return h


app.use(cors)


@app.get("/open")
def open_route() -> str:
    return '{"ok":true}'


serve(app, port=8481)
"""


@pytest.fixture()
def cors_service(tmp_path: Path) -> object:
    binary = compile_binary(tmp_path, "svccors.py", CORS)
    if binary is None:
        pytest.fail("the cors probe failed to compile")
    proc = subprocess.Popen([str(binary)])
    import time

    time.sleep(1.0)
    yield "http://127.0.0.1:8481"
    proc.kill()
    proc.wait()


def fetch_headers(url: str) -> tuple[int, dict]:
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers)


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_header_hook_lands_on_success(cors_service) -> None:
    status, headers = fetch_headers(cors_service + "/open")
    assert status == 200
    assert headers.get("Access-Control-Allow-Origin") == "*"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_header_hook_lands_on_the_404(cors_service) -> None:
    status, headers = fetch_headers(cors_service + "/nope")
    assert status == 404
    assert headers.get("Access-Control-Allow-Origin") == "*"


RAW = """
from pyscriptc.service import App, serve

app = App()


@app.post("/webhook", status_code=202)
def webhook(payload: bytes) -> str:
    return '{"bytes":' + str(len(payload)) + "}"


serve(app, port=8485)
"""


@pytest.fixture()
def raw_service(tmp_path: Path) -> object:
    binary = compile_binary(tmp_path, "svcraw.py", RAW)
    if binary is None:
        pytest.fail("the raw probe failed to compile")
    proc = subprocess.Popen([str(binary)])
    import time

    time.sleep(1.0)
    yield "http://127.0.0.1:8485"
    proc.kill()
    proc.wait()


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_raw_bytes_body_receives_non_json(raw_service) -> None:
    req = urllib.request.Request(raw_service + "/webhook", data=b"plain text not json at all", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            status, text = response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        status, text = exc.code, exc.read().decode()
    assert status == 202
    assert json.loads(text)["bytes"] == 26


MULTIBODY = """
from dataclasses import dataclass
from pyscriptc.service import App, serve


@dataclass
class Item:
    name: str


app = App()


@app.post("/items", status_code=201)
def create_item(body: Item) -> Item:
    return body


@app.post("/hooked", status_code=202)
def hooked(payload: bytes) -> str:
    return str(len(payload))


serve(app, port=8489)
"""


@pytest.fixture()
def multibody_service(tmp_path: Path) -> object:
    binary = compile_binary(tmp_path, "svcmulti.py", MULTIBODY)
    if binary is None:
        pytest.fail("the multibody probe failed to compile")
    proc = subprocess.Popen([str(binary)])
    import time

    time.sleep(1.0)
    yield "http://127.0.0.1:8489"
    proc.kill()
    proc.wait()


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_model_and_bytes_bodies_share_one_method(multibody_service) -> None:
    req = urllib.request.Request(
        multibody_service + "/items",
        data=json.dumps({"name": "x"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as response:
        assert response.status == 201
        assert json.loads(response.read().decode())["name"] == "x"
    req2 = urllib.request.Request(multibody_service + "/hooked", data=b"rawbytes!", method="POST")
    with urllib.request.urlopen(req2, timeout=5) as response:
        assert response.status == 202
        assert response.read().decode() == "9"
